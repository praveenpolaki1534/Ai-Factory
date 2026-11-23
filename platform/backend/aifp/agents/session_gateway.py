"""The LLM gateway with one-shot Claude session answers (``AIFP_AGENT_BACKEND=claude_session``).

Coding tasks run their turn loop in a session (:mod:`aifp.agents.session_runtime`). The rest of
a build asks the model for one JSON document at a time: the task graph (planner), a triage
report, extracted requirements and a document's classification. Those calls go through
:meth:`LLMGateway.call` with an ``output_schema`` and no tools. For an organization that builds
with the session, :class:`SessionGateway` answers them with a one-shot session instead of the
provider key, so a build spends no API credit at all.

The answer comes back as a normal :class:`~aifp.llm.gateway.GatewayResult`: the callers parse
``response.text`` and repair rejected answers exactly as they do with a provider. Errors use the
gateway's types: the plan's usage limit is :class:`~aifp.llm.types.QuotaExhausted` (the run
pauses with the reason), a missing sign-in :class:`~aifp.llm.types.AuthError`, a failed CLI
:class:`~aifp.llm.types.ProviderUnavailable` (the job retries).

The answer is one model call and is accounted as one (:mod:`aifp.agents.session_spend`): counted
towards ``max_llm_calls_per_run``, reserved on the budget chain before the session starts (a
refusal is the gateway's :class:`~aifp.llm.types.BudgetDenied`,
:class:`~aifp.llm.types.CallLimitReached` or :class:`~aifp.llm.types.RoleTokenLimitReached`),
and settled with its tokens at the served model's list price. That imputed cost is in
``model_usage.cost_usd`` with ``metadata.cost_basis = "imputed"``; a served model without a
registry price gets a row with ``cost_usd`` NULL (``cost_basis = "unknown"``), never zero.

Calls with tools, calls without a schema and organizations that chose their provider key go to
the provider exactly as before.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import session_spend
from aifp.agents.session import ORG_SETTING, PROVIDER, ClaudeCodeBackend
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.llm import ledger, policies, registry
from aifp.llm.gateway import CallContext, GatewayResult, LLMGateway
from aifp.llm.router import AttemptCtx, RouteDecision, TaskCtx, base_route
from aifp.llm.types import (
    ContentBlock,
    LLMError,
    LLMRequest,
    LLMResponse,
    Message,
    Role,
    StopReason,
    Usage,
)

log = get_logger(__name__)
UNREGISTERED = UUID(int=0)  # a route decision's model id when the registry has no such model
DEFAULT_TIER = "t2_balanced"  # the tier written for a served model the registry does not know
PREVIOUS = "Your previous answer was:"


async def uses_session(sessions: async_sessionmaker[AsyncSession], org_id: UUID) -> bool:
    """Whether the organization builds with the session (the default where it is offered)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        chosen = await session.scalar(
            text("SELECT settings->>:key FROM organizations WHERE id = :id"),
            {"key": ORG_SETTING, "id": org_id},
        )
    return bool(chosen != "api")


async def routed_tier(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    *,
    task_type: str,
    complexity_score: int = 0,
    attempt_no: int = 1,
    failure: Literal["quality", "infrastructure"] | None = None,
) -> tuple[str, str]:
    """The tier and effort the API router gives this call under the organization's routing
    policy (06 §6.4-6.6): the task type's route, effort by complexity, one effort level up on a
    second attempt after a quality failure and one tier up from the third. A session runs that
    tier's model (:data:`~aifp.agents.session.TIER_MODELS`), so tests, reviews and documents get
    the balanced model and only the work routed to t3 gets the strongest."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        rules = await policies.effective_rules(session, org_id)
    base = base_route(rules, TaskCtx(task_type, complexity_score), AttemptCtx(attempt_no, failure))
    return base.tier, base.effort


@dataclass(frozen=True, slots=True)
class Recorded:
    """A session's ledger row: the registry row it was priced by (``None``: the served model is
    not registered), the tier written, and the cost (``None``: unknown)."""

    usage_id: UUID
    model_config_id: UUID | None
    tier: str
    cost_usd: Decimal | None


async def record_usage(
    sessions: async_sessionmaker[AsyncSession],
    *,
    organization_id: UUID,
    model: str,
    usage: Usage,
    status: str,
    latency_ms: int,
    preferred_tier: str | None = None,
    project_id: UUID | None = None,
    run_id: UUID | None = None,
    task_id: UUID | None = None,
    agent_execution_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
    spent: session_spend.Spent | None = None,
) -> Recorded:
    """A session's tokens as one ``model_usage`` row, always.

    ``spent`` is what the session's calls were settled at (an attempt, settled call by call);
    without it the row is priced here, at the served model's list price. Either way the cost is
    imputed (``metadata.cost_basis``), or NULL when the model has no registry row or no price:
    unknown is never written as zero. The reservations are settled by the caller, so the row
    is written already settled."""
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=organization_id),
    ):
        candidates = await registry.candidates_for(session, organization_id)
        served = session_spend.registered(model, candidates)
        if spent is None:
            cost = session_spend.imputed_cost(usage, served)
            basis = session_spend.IMPUTED if cost is not None else session_spend.UNKNOWN
        else:
            cost, basis = spent.cost_usd, spent.basis
        if served is None:
            log.warning(
                "session.usage_unregistered",
                model=model,
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.output_tokens,
            )
            cost, basis = None, session_spend.UNKNOWN  # no registry row: nothing to price by
            tier = preferred_tier or DEFAULT_TIER
        else:
            tier = preferred_tier if preferred_tier in served.tiers else served.tiers[0]
        config_id = served.model_config_id if served is not None else None
        usage_id = await ledger.record_usage(
            session,
            ledger.UsageRow(
                organization_id=organization_id,
                project_id=project_id,
                run_id=run_id,
                task_id=task_id,
                agent_execution_id=agent_execution_id,
                model_config_id=config_id,
                provider=PROVIDER,
                model=model,
                tier=tier,
                status=status,
                reason_codes=(PROVIDER,),
                usage=usage,
                cost_usd=cost,
                latency_ms=latency_ms,
                metadata={"billing": "subscription", "cost_basis": basis, **(metadata or {})},
            ),
        )
        await session.execute(
            text("UPDATE model_usage SET settlement_status = 'settled' WHERE id = :id"),
            {"id": usage_id},
        )
    return Recorded(usage_id, config_id, tier, cost)


def _text(message: Message) -> str:
    return "\n\n".join(b.text or "" for b in message.content if b.type == "text")


def render_prompt(messages: tuple[Message, ...]) -> str:
    """The conversation as one prompt: each call is a fresh session. A repair round reads as the
    first message, the rejected answer and what was wrong with it."""
    parts: list[str] = []
    for message in messages:
        body = _text(message)
        parts.append(f"{PREVIOUS}\n{body}" if message.role is Role.ASSISTANT else body)
    return "\n\n".join(p for p in parts if p.strip())


class SessionGateway(LLMGateway):
    def __init__(self, *, backend: ClaudeCodeBackend, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.backend = backend

    async def call(self, ctx: CallContext, request: LLMRequest) -> GatewayResult:
        if (
            request.output_schema is None
            or request.tools
            or not await uses_session(self._sessions, ctx.organization_id)
        ):
            return await super().call(ctx, request)
        schema = request.output_schema
        tier, effort = await routed_tier(
            self._sessions,
            ctx.organization_id,
            task_type=ctx.task_type,
            complexity_score=ctx.complexity_score,
            attempt_no=ctx.attempt_no,
            failure=ctx.failure,
        )
        guards = session_spend.Guards(self._call_guard, self._reserve_guard)
        expected = Usage(
            input_tokens=self._heuristic.request_tokens(request), output_tokens=request.max_tokens
        )
        candidates = await session_spend.load_candidates(self._sessions, ctx.organization_id)
        # One model call: counted and reserved before the session starts, like any other.
        reservation = await session_spend.admit(
            self._sessions,
            ctx,
            guards,
            tokens=session_spend.counted_tokens(expected),
            amount_usd=session_spend.imputed_cost(
                expected, session_spend.for_tier(tier, candidates)
            )
            or Decimal(0),
        )
        try:
            answer = await self.backend.answer(
                system="\n\n".join(b.text or "" for b in request.system),
                prompt=render_prompt(request.messages),
                schema=schema.json_schema,
                effort=request.effort or effort,
                tier=tier,
            )
        except LLMError:
            # No answer and no usage reported: nothing was spent that the platform can count.
            await session_spend.release(
                self._sessions, ctx, reservation, note="the session gave no answer"
            )
            raise
        model = answer.model or PROVIDER
        usage = answer.usage or Usage(input_tokens=0, output_tokens=0, source="estimated")
        recorded = await record_usage(
            self._sessions,
            organization_id=ctx.organization_id,
            model=model,
            usage=usage,
            status="success",
            latency_ms=answer.latency_ms,
            preferred_tier=tier,
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            agent_execution_id=ctx.agent_execution_id,
            metadata={"agent_role": ctx.agent_role, "task_type": ctx.task_type},
        )
        await session_spend.settle(
            self._sessions,
            ctx,
            reservation,
            cost=recorded.cost_usd,
            tokens=session_spend.counted_tokens(usage),
            reported=answer.usage is not None,
        )
        config_id, tier = recorded.model_config_id or UNREGISTERED, recorded.tier
        log.info(
            "session.answered",
            task_type=ctx.task_type,
            schema=schema.name,
            model=model,
            latency_ms=answer.latency_ms,
            output_tokens=usage.output_tokens,
        )
        return GatewayResult(
            response=LLMResponse(
                content=(ContentBlock.of_text(answer.text),),
                stop_reason=StopReason.END_TURN,
                stop_details=None,
                usage=usage,
                provider_model_id=model,
                provider_request_id=None,
                latency_ms=answer.latency_ms,
            ),
            decision=RouteDecision(
                model_config_id=config_id,
                model_id=model,
                provider_key=PROVIDER,
                tier=tier,
                effort=request.effort,
                max_tokens=request.max_tokens,
                cache_ttl="5m",
                fallback_chain=(),
                reason_codes=(PROVIDER,),
                routing_reason="default",
                estimated_cost_usd=reservation.amount_usd,
            ),
            served_model_config_id=config_id,
            cost_usd=recorded.cost_usd or Decimal(0),
            usage_ids=(recorded.usage_id,),
            events=(),
        )
