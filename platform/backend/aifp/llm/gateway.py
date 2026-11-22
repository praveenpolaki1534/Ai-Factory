"""LLM gateway: route → reserve → call → record → settle (06 §2, 03 §8.3, 07 §7.3-7.4).

One :meth:`LLMGateway.call` is one model call for one agent attempt:

1. **Route and reserve**, in one tenant transaction. Load the effective routing rules, the models
   the organization can use (with circuit-breaker health) and the budget chain. The router picks
   ``(model, effort)`` within the remaining budget (06 §6.8), and the budget manager reserves the
   estimate: heuristic input (07 §6) plus ``max_tokens`` output. A call that continues a
   conversation of a run's agent is estimated with the share of input the role's recent calls
   in that run read from the cache (:mod:`aifp.llm.cacheshare`); any other call as a cache miss.
   Among candidates that are equal in every other respect the router prefers the one with the
   lower recent median latency (:func:`aifp.llm.ledger.recent_latency`, read at most once a
   minute per organization).
2. **Call** through the :class:`~aifp.llm.resilient.ResilientCaller`: the routed model, then its
   fallback chain, with retries and the breaker. The :class:`~aifp.llm.caching.CachePlanner`
   fits the request's cache breakpoints to each model's caching capability first (07 §3.2-3.4).
   Every transport attempt becomes a ``model_usage`` row with that model's ``cache_plan`` and the
   prefix fingerprint, priced from its own usage with its own model's prices (06 §7.1). A success
   served partly by a server-side fallback model is priced per model where that model is in the
   registry.
3. **Settle** the reservation with the sum of every attempt's cost and tokens, in a tenant
   transaction that also marks the usage rows settled and publishes ``budget.warning`` /
   ``budget.exhausted`` events for the project. A call that fails is settled the same way (failed
   requests are a tracked cost) before the error propagates.

A model whose provider cannot be built (no API key, no adapter yet) is left out of the chain.
A cancelled call is not settled here: its reservation expires and the reaper releases it.
An optional call guard runs first in that transaction for calls made for a run: the
orchestrator counts the run's model calls there and refuses one over its limit
(:class:`~aifp.llm.types.CallLimitReached`, 07 §7.7). A refused reservation rolls the count back.
An optional reserve guard runs in the same transaction after the reservation, so the budgets it
reads already hold this call: the orchestrator refuses a call that would take an agent role past
its tokens for the run there (:class:`~aifp.llm.types.RoleTokenLimitReached`, 07 §7.2). A refusal
rolls the reservation and the count back.

Routing and budget denials (:class:`NoRouteAvailable`, :class:`BudgetDenied`) raise before any
spend; the orchestrator (P3) turns them into task states and approvals.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.events import service as events
from aifp.llm import budget, cacheshare, ledger, policies, registry, router
from aifp.llm.caching import CachePlanner, PlannedRequest
from aifp.llm.health import CircuitBreaker
from aifp.llm.pricing import cost_usd
from aifp.llm.provider import LLMProvider
from aifp.llm.resilient import Attempt, ResilientCaller, Target
from aifp.llm.retry import RetryPolicy
from aifp.llm.router import AttemptCtx, Candidate, CapabilityNeeds, RouteDecision, TaskCtx
from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic
from aifp.llm.types import AllRoutesFailed, LLMError, LLMRequest, LLMResponse, Refused, Usage

log = get_logger(__name__)
ZERO = Decimal(0)
LATENCY_TTL_S = 60.0  # how long an organization's latency snapshot is reused


@dataclass(frozen=True, slots=True)
class CallContext:
    organization_id: UUID
    task_type: str
    project_id: UUID | None = None
    run_id: UUID | None = None
    task_id: UUID | None = None
    agent_execution_id: UUID | None = None
    agent_role: str = ""
    complexity_score: int = 0
    attempt_no: int = 1
    failure: Literal["quality", "infrastructure"] | None = None
    needs: CapabilityNeeds = field(default_factory=CapabilityNeeds)
    budgets_enforced: bool = True


# Runs in the reservation transaction, before routing (``call_guard``, 07 §7.7) or after the
# reservation (``reserve_guard``, 07 §7.2); raises to refuse the call.
CallGuard = Callable[[AsyncSession, CallContext], Awaitable[None]]


class ProviderFactory(Protocol):
    async def provider(self, candidate: Candidate, organization_id: UUID) -> LLMProvider:
        """A provider able to serve ``candidate`` (it resolves ``str(model_config_id)``)."""
        ...


@dataclass(frozen=True, slots=True)
class GatewayResult:
    response: LLMResponse
    decision: RouteDecision
    served_model_config_id: UUID
    cost_usd: Decimal
    usage_ids: tuple[UUID, ...]
    events: tuple[budget.BudgetEvent, ...]
    # Whether the model that answered reads images: a tool may then show it a picture.
    served_vision: bool = False


def _price(candidate: Candidate | None, usage: Usage | None) -> Decimal:
    if candidate is None or candidate.pricing is None or usage is None:
        return ZERO
    return cost_usd(usage, candidate.pricing) or ZERO


@dataclass
class _Tally:
    usage_ids: list[UUID] = field(default_factory=list)
    cost: Decimal = ZERO
    tokens: int = 0
    reported: bool = False

    def add(self, usage_id: UUID, row: ledger.UsageRow) -> None:
        self.usage_ids.append(usage_id)
        self.cost += row.cost_usd or ZERO
        self.tokens += row.budget_tokens  # cache reads at their price (ledger)
        self.reported = self.reported or row.usage is not None


class LLMGateway:
    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        providers: ProviderFactory,
        breaker: CircuitBreaker,
        retry_policy: RetryPolicy | None = None,
        call_timeout_s: float = 600.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
        heuristic: Heuristic = DEFAULT_HEURISTIC,
        cache_planner: CachePlanner | None = None,
        call_guard: CallGuard | None = None,
        reserve_guard: CallGuard | None = None,
    ) -> None:
        self._sessions = sessions
        self._call_guard = call_guard
        self._reserve_guard = reserve_guard
        self._planner = cache_planner or CachePlanner()
        self._providers = providers
        self._breaker = breaker
        self._retry_policy = retry_policy
        self._call_timeout_s = call_timeout_s
        self._sleep = sleep
        self._rng = rng
        self._heuristic = heuristic
        self._latency: dict[UUID, tuple[float, dict[UUID, int]]] = {}

    async def _recent_latency(self, session: AsyncSession, org: UUID) -> dict[UUID, int]:
        """The organization's latency snapshot, read from the ledger once per
        :data:`LATENCY_TTL_S`: the router stays pure, and a call does not pay for a query."""
        cached = self._latency.get(org)
        now = time.monotonic()
        if cached is not None and now - cached[0] < LATENCY_TTL_S:
            return cached[1]
        snapshot = await ledger.recent_latency(session, org)
        self._latency[org] = (now, snapshot)
        return snapshot

    async def call(self, ctx: CallContext, request: LLMRequest) -> GatewayResult:
        est_input = self._heuristic.request_tokens(request)
        org = ctx.organization_id
        async with (
            self._sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            if self._call_guard is not None and ctx.run_id is not None:
                await self._call_guard(session, ctx)
            rules = await policies.effective_rules(session, org)
            candidates = await registry.candidates_for(session, org, breaker=self._breaker)
            chain = await budget.ensure_chain(
                session,
                org_id=org,
                project_id=ctx.project_id,
                task_id=ctx.task_id,
                run_id=ctx.run_id,
                agent_execution_id=ctx.agent_execution_id,
            )
            view = budget.view_of(await budget.load_rows(session, chain.budget_ids))
            share = cacheshare.DEFAULT_SHARE
            if ctx.run_id is not None and ctx.agent_role and len(request.messages) > 1:
                share = await cacheshare.observed(
                    session, project_id=ctx.project_id, run_id=ctx.run_id, agent_role=ctx.agent_role
                )
            plan = router.select(
                TaskCtx(
                    task_type=ctx.task_type,
                    complexity_score=ctx.complexity_score,
                    est_context_tokens=est_input,
                    needs=ctx.needs,
                    budgets_enforced=ctx.budgets_enforced,
                    cache_read_share=share,
                ),
                AttemptCtx(ctx.attempt_no, ctx.failure),
                rules,
                candidates,
                view if ctx.budgets_enforced else None,
                await self._recent_latency(session, org),
            )
            decision = plan.decision
            reservation = await budget.reserve(
                session,
                chain,
                amount_usd=decision.estimated_cost_usd,
                tokens=est_input + decision.max_tokens,
                is_retry=ctx.attempt_no >= 2,
            )
            if self._reserve_guard is not None and ctx.run_id is not None:
                await self._reserve_guard(session, ctx)

        by_id = {c.model_config_id: c for c in candidates}
        tiers = {e.candidate.model_config_id: e.tier for e in plan.evaluations}
        metadata = {
            key: str(value)
            for key, value in {
                "org_id": org,
                "project_id": ctx.project_id,
                "run_id": ctx.run_id,
                "task_id": ctx.task_id,
                "agent_execution_id": ctx.agent_execution_id,
                "task_key": f"{ctx.agent_role}:{ctx.task_id}" if ctx.task_id else None,
                "attempt_no": ctx.attempt_no,
            }.items()
            if value is not None
        }
        call_request = replace(
            request,
            max_tokens=decision.max_tokens,
            effort=decision.effort,  # type: ignore[arg-type]
            metadata={**request.metadata, **metadata},
        )
        targets: list[Target] = []
        plans: dict[str, PlannedRequest] = {}
        unbuildable: list[str] = []
        for model_id in (decision.model_config_id, *decision.fallback_chain):
            candidate = by_id[model_id]
            try:  # a missing key or adapter removes that model, not the whole call
                provider = await self._providers.provider(candidate, org)
            except LLMError as exc:
                unbuildable.append(f"{candidate.model_id}: {exc.code}")
                log.warning("llm.provider_unavailable", model=candidate.model_id, code=exc.code)
                continue
            planned = self._planner.plan(call_request, candidate.capabilities)
            plans[str(model_id)] = planned
            targets.append(Target(str(model_id), candidate.model_id, provider, planned.request))
        if not targets:
            await self._settle(ctx, reservation, _Tally())
            raise AllRoutesFailed(
                "No provider could be built for any routed model",
                errors=tuple(unbuildable),
                unbuildable=True,
            )
        tally = _Tally()
        retries: dict[str, int] = {}
        success: list[Attempt] = []

        def row_metadata(seq: int) -> dict[str, object]:
            extra = {"agent_role": ctx.agent_role, "task_type": ctx.task_type}
            return {
                "reservation_id": reservation.id,
                "attempt_seq": seq,
                **{key: value for key, value in extra.items() if value},
            }

        def row_for(attempt: Attempt) -> ledger.UsageRow:
            config_id = UUID(attempt.model_config_id)
            candidate = by_id.get(config_id)
            retry_no = retries.get(attempt.model_config_id, -1) + 1
            retries[attempt.model_config_id] = retry_no
            is_fallback = attempt.reason_code.startswith("fallback")
            planned = plans[attempt.model_config_id]
            return ledger.UsageRow(
                organization_id=org,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                agent_execution_id=ctx.agent_execution_id,
                model_config_id=config_id,
                provider=attempt.provider_key,
                model=attempt.provider_model_id,
                tier=tiers.get(config_id, decision.tier),
                effort=decision.effort,
                routing_reason="fallback" if is_fallback else decision.routing_reason,
                reason_codes=(*decision.reason_codes, attempt.reason_code),
                retry_no=retry_no,
                usage=attempt.usage,
                estimated_cost_usd=decision.estimated_cost_usd if attempt.seq == 1 else ZERO,
                cost_usd=_price(candidate, attempt.usage),
                latency_ms=attempt.latency_ms,
                status=attempt.status,
                error_code=attempt.error_code,
                cache_plan=planned.plan or None,
                prompt_sha256=planned.prompt_sha256,
                metadata=row_metadata(attempt.seq),
            )

        async def write(row: ledger.UsageRow) -> None:
            async with (
                self._sessions() as session,
                tenant_transaction(session, user_id=None, org_id=org),
            ):
                tally.add(await ledger.record_usage(session, row), row)

        async def on_attempt(attempt: Attempt) -> None:
            if attempt.status == "skipped":
                return
            if attempt.status == "success":
                success.append(attempt)  # written with the response details below
                return
            await write(row_for(attempt))

        caller = ResilientCaller(
            breaker=self._breaker,
            policy=self._retry_policy,
            call_timeout_s=self._call_timeout_s,
            sleep=self._sleep,
            rng=self._rng,
            on_attempt=on_attempt,
        )
        try:
            result = await caller.call(call_request, targets)
        except LLMError as exc:
            if isinstance(exc, Refused) and exc.category:
                log.info("llm.refused", category=exc.category, task_type=ctx.task_type)
            await self._settle(ctx, reservation, tally)
            raise

        response = result.response
        attempt = success[-1]
        row = row_for(attempt)
        served = by_id.get(UUID(attempt.model_config_id))
        if response.usage_by_model:
            by_model = {c.model_id: c for c in candidates}
            row = replace(
                row,
                cost_usd=sum(
                    (
                        _price(by_model.get(model) or served, usage)
                        for model, usage in response.usage_by_model
                    ),
                    ZERO,
                ),
                metadata={
                    **row.metadata,
                    "served_by": [model for model, _ in response.usage_by_model],
                },
            )
        row = replace(
            row,
            model=response.provider_model_id,
            served_by_fallback=response.served_by_fallback,
            stop_reason=response.stop_reason.value,
            provider_request_id=response.provider_request_id,
        )
        await write(row)
        events_out = await self._settle(ctx, reservation, tally)
        return GatewayResult(
            response=response,
            decision=decision,
            served_model_config_id=UUID(attempt.model_config_id),
            cost_usd=tally.cost,
            usage_ids=tuple(tally.usage_ids),
            events=tuple(events_out),
            served_vision=served is not None and served.capabilities.vision,
        )

    async def _settle(
        self, ctx: CallContext, reservation: budget.Reservation, tally: _Tally
    ) -> list[budget.BudgetEvent]:
        async with (
            self._sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            crossed = await budget.settle(
                session,
                reservation,
                actual_usd=tally.cost,
                actual_tokens=tally.tokens,
                usage_source="provider" if tally.reported else "unknown",
                model_usage_ids=tuple(tally.usage_ids),
            )
            if ctx.project_id is not None:
                for event in crossed:
                    await events.emit(
                        session,
                        organization_id=ctx.organization_id,
                        project_id=ctx.project_id,
                        run_id=ctx.run_id,
                        task_id=ctx.task_id,
                        type=event.type,
                        data={
                            # 13 §3.3 names, plus the earlier ``scope`` / ``budget_id``.
                            "scope_type": event.scope_type,
                            "scope_id": str(event.scope_id),
                            "scope": event.scope_type,
                            "budget_id": str(event.budget_id),
                            "pct": event.pct,
                            "spent_usd": str(event.spent_usd),
                            "limit_usd": str(event.limit_usd) if event.limit_usd else None,
                        },
                    )
        return crossed
