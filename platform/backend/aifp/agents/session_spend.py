"""What a Claude session spends against the platform's limits (07 §7; gap analysis G-06).

A session is billed to the signed-in account, not per token, and for that reason it used to pass
every limit: no budget reservation, no count towards ``max_llm_calls_per_run`` or
``max_tokens_per_agent_role``, a cost of zero. A build on a subscription could not be bounded,
estimated or compared with one on an API key. This module puts a session's model calls through
the same accounting as a gateway call:

- **One reservation per model call.** Before the session starts, and again each time a new model
  call is seen (a new assistant message), the call is admitted in one transaction exactly like a
  gateway call: the run's call count (the call guard), the budget chain's room for the call's
  estimate (:func:`aifp.llm.budget.reserve`: organization, project, run, task, and the retry
  share), then the role's tokens for the run (the reserve guard). A refusal raises the gateway's
  own errors (:class:`~aifp.llm.types.CallLimitReached`,
  :class:`~aifp.llm.types.BudgetDenied`, :class:`~aifp.llm.types.RoleTokenLimitReached`), so the
  attempt ends the way an API attempt does and the orchestrator needs no new path.
- **Turn boundaries.** The CLI runs the turn loop, so the platform sees a call when its message
  arrives: the check is at the boundary between calls, not before the call. The call that is
  refused has started; the attempt is interrupted and what that call used is settled from the
  hold of the call before it (a new call is admitted *before* the previous hold is settled, so
  there is always a reservation to settle and never spend without one). The overshoot is at
  most one call.
- **Imputed cost.** Tokens are priced at the list price of the served model's registry row
  (the longest ``model_id`` that prefixes the served name). That amount is what the budgets
  count and what ``model_usage.cost_usd`` holds, with ``metadata.cost_basis = "imputed"`` and
  ``metadata.billing = "subscription"`` (and ``provider = "claude_session"``) to tell it from
  billed cost; no new column. Dashboards, the run's spend and the estimate's history read
  ``cost_usd`` and so include it.
- **Unknown, never zero.** A served model the registry does not know, or one without a price,
  has no cost to impute: its row is written with ``cost_usd`` NULL and
  ``metadata.cost_basis = "unknown"`` (and no registry row when there is none). Its tokens still
  count against the token limits; the USD budgets cannot count an unknown amount, and the
  settlement's note says so.
- **Not twice.** A call the gateway makes (an organization on its API key, a call with tools or
  without a schema, anything inside a tool) is reserved, counted and recorded by the gateway
  and never passes through here; a session call never passes through the gateway's reserve
  path. Each model call has one reservation, one settlement and one count.

Counted tokens are the budget's: input, cache writes and output in full, cache reads at a tenth
(:data:`aifp.llm.ledger.CACHE_READ_DIVISOR`).

A hold lives :data:`HOLD_TTL`, not the gateway's 15 minutes: between two messages of a session
the CLI runs the tools (a test run can take many minutes), and a hold the reaper released in
the meantime could not be settled. An attempt cannot outlast it (45 minutes of wall clock). A
worker that dies mid-session leaves one call's estimate reserved until then; what the session
had used up to its last boundary is already settled.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.events import service as events
from aifp.llm import budget, registry
from aifp.llm.gateway import CallContext, CallGuard
from aifp.llm.ledger import CACHE_READ_DIVISOR
from aifp.llm.pricing import cost_usd
from aifp.llm.router import Candidate
from aifp.llm.types import Usage
from aifp.orchestrator import guards as run_guards

ZERO = Decimal(0)
NO_USAGE = Usage(input_tokens=0, output_tokens=0)
# Output assumed for the call in flight when it is reserved: the runtime's output ceiling.
HOLD_OUTPUT_TOKENS = 16_000
HOLD_TTL = timedelta(hours=2)
IMPUTED = "imputed"
UNKNOWN = "unknown"
UNPRICED_NOTE = "session usage of a model with no registry price: tokens counted, cost unknown"


@dataclass(frozen=True, slots=True)
class Guards:
    """The gateway's two guards (07 §7.7, §7.2), applied to a session's calls."""

    call: CallGuard | None = None
    reserve: CallGuard | None = None


# What the worker's gateway is built with (aifp.main_worker): the run's call limit and the
# role's tokens.
RUN_GUARDS = Guards(run_guards.count_call, run_guards.check_role_tokens)


def counted_tokens(usage: Usage) -> int:
    """The tokens a budget counts for ``usage`` (cache reads at a tenth, as they are priced)."""
    return (
        usage.input_tokens
        + usage.cache_write_input_tokens
        + usage.cache_read_input_tokens // CACHE_READ_DIVISOR
        + usage.output_tokens
    )


def since(total: Usage, charged: Usage) -> Usage:
    """``total`` minus what was already charged, never negative: a session's running total can
    be corrected downwards for one part (a result replaces its messages' snapshots) while the
    whole only grows."""

    def more(now: int, before: int) -> int:
        return max(0, now - before)

    return Usage(
        input_tokens=more(total.input_tokens, charged.input_tokens),
        output_tokens=more(total.output_tokens, charged.output_tokens),
        cache_read_input_tokens=more(
            total.cache_read_input_tokens, charged.cache_read_input_tokens
        ),
        cache_write_input_tokens=more(
            total.cache_write_input_tokens, charged.cache_write_input_tokens
        ),
        cache_write_5m_tokens=more(total.cache_write_5m_tokens, charged.cache_write_5m_tokens),
        cache_write_1h_tokens=more(total.cache_write_1h_tokens, charged.cache_write_1h_tokens),
    )


def plus(a: Usage, b: Usage) -> Usage:
    return Usage(
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cache_read_input_tokens=a.cache_read_input_tokens + b.cache_read_input_tokens,
        cache_write_input_tokens=a.cache_write_input_tokens + b.cache_write_input_tokens,
        cache_write_5m_tokens=a.cache_write_5m_tokens + b.cache_write_5m_tokens,
        cache_write_1h_tokens=a.cache_write_1h_tokens + b.cache_write_1h_tokens,
    )


def registered(model: str | None, candidates: Sequence[Candidate]) -> Candidate | None:
    """The registry row of a served model: the longest ``model_id`` that prefixes its name
    (``claude-sonnet-5-5-20261001`` is ``claude-sonnet-5-5``); ``None`` when there is none."""
    if not model:
        return None
    known = [c for c in candidates if c.tiers and model.startswith(c.model_id)]
    return max(known, key=lambda c: (len(c.model_id), str(c.model_config_id)), default=None)


def for_tier(tier: str | None, candidates: Sequence[Candidate]) -> Candidate | None:
    """The priced model a tier is expected to run, for an estimate made before the session has
    said which model serves it: the tier's first by priority, then id."""
    at_tier = [c for c in candidates if tier in c.tiers and c.enabled and c.pricing is not None]
    return min(at_tier, key=lambda c: (c.priority, str(c.model_config_id)), default=None)


def imputed_cost(usage: Usage, candidate: Candidate | None) -> Decimal | None:
    """``usage`` at the model's list price; ``None`` (unknown, never zero) without a price."""
    if candidate is None or candidate.pricing is None:
        return None
    return cost_usd(usage, candidate.pricing)


def hold_for(prompt: Usage) -> Usage:
    """What the call in flight is expected to use: its prompt as it started, re-sent, plus the
    output ceiling."""
    return Usage(
        input_tokens=prompt.input_tokens,
        output_tokens=HOLD_OUTPUT_TOKENS,
        cache_read_input_tokens=prompt.cache_read_input_tokens,
        cache_write_input_tokens=prompt.cache_write_input_tokens,
        cache_write_5m_tokens=prompt.cache_write_5m_tokens,
        cache_write_1h_tokens=prompt.cache_write_1h_tokens,
    )


async def load_candidates(
    sessions: async_sessionmaker[AsyncSession], organization_id: UUID
) -> list[Candidate]:
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=organization_id),
    ):
        return await registry.candidates_for(session, organization_id)


async def admit(
    sessions: async_sessionmaker[AsyncSession],
    ctx: CallContext,
    guards: Guards,
    *,
    tokens: int,
    amount_usd: Decimal,
) -> budget.Reservation:
    """Admit one session model call the way the gateway admits one of its own: count it, reserve
    its estimate on the budget chain, check the role's tokens; one transaction, so a refusal
    leaves nothing behind. Raises the gateway's refusals."""
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
    ):
        if guards.call is not None and ctx.run_id is not None:
            await guards.call(session, ctx)
        chain = await budget.ensure_chain(
            session,
            org_id=ctx.organization_id,
            project_id=ctx.project_id,
            task_id=ctx.task_id,
            run_id=ctx.run_id,
            agent_execution_id=ctx.agent_execution_id,
        )
        reservation = await budget.reserve(
            session,
            chain,
            amount_usd=amount_usd,
            tokens=tokens,
            is_retry=ctx.attempt_no >= 2,
            ttl=HOLD_TTL,
        )
        if guards.reserve is not None and ctx.run_id is not None:
            await guards.reserve(session, ctx)
    return reservation


async def settle(
    sessions: async_sessionmaker[AsyncSession],
    ctx: CallContext,
    reservation: budget.Reservation,
    *,
    cost: Decimal | None,
    tokens: int,
    reported: bool = True,
    usage_ids: tuple[UUID, ...] = (),
) -> None:
    """Settle a session call's reservation with what it used, and publish the budget warnings
    it crossed, as the gateway does. ``cost`` ``None`` is unknown: the tokens count, no amount
    is added, and the settlement says why."""
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
    ):
        crossed = await budget.settle(
            session,
            reservation,
            actual_usd=cost if cost is not None else ZERO,
            actual_tokens=tokens,
            usage_source="provider" if reported else "unknown",
            model_usage_ids=usage_ids,
            note=UNPRICED_NOTE if cost is None and tokens else None,
        )
        if ctx.project_id is None:
            return
        for event in crossed:
            await events.emit(
                session,
                organization_id=ctx.organization_id,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                type=event.type,
                data={
                    "scope_type": event.scope_type,
                    "scope_id": str(event.scope_id),
                    "scope": event.scope_type,
                    "budget_id": str(event.budget_id),
                    "pct": event.pct,
                    "spent_usd": str(event.spent_usd),
                    "limit_usd": str(event.limit_usd) if event.limit_usd else None,
                },
            )


async def release(
    sessions: async_sessionmaker[AsyncSession],
    ctx: CallContext,
    reservation: budget.Reservation,
    *,
    note: str,
) -> None:
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
    ):
        await budget.release(session, reservation, note=note)


@dataclass(frozen=True, slots=True)
class Spent:
    """What a session's calls came to: the imputed cost (``None``: unknown) and its basis."""

    cost_usd: Decimal | None
    basis: str  # IMPUTED or UNKNOWN
    calls: int


@dataclass
class Tally:
    """The arithmetic of a session's spend, apart from the database: what has been charged, what
    a new total adds, and what the calls came to. Each amount is charged once."""

    charged: Usage = NO_USAGE
    cost: Decimal = ZERO
    priced: bool = False  # some usage was priced
    unpriced: bool = False  # some usage could not be priced
    calls: int = 0

    def charge(self, total: Usage, candidate: Candidate | None) -> tuple[Decimal | None, int]:
        """The cost and counted tokens ``total`` adds to what was charged; it is charged now."""
        delta = since(total, self.charged)
        tokens = counted_tokens(delta)
        self.charged = plus(self.charged, delta)
        if not tokens:
            return ZERO, 0
        cost = imputed_cost(delta, candidate)
        if cost is None:
            self.unpriced = True
        else:
            self.priced = True
            self.cost += cost
        return cost, tokens

    def spent(self) -> Spent:
        """Unknown as soon as any part could not be priced: a partial sum would understate."""
        if self.unpriced:
            return Spent(None, UNKNOWN, self.calls)
        return Spent(self.cost, IMPUTED, self.calls)


@dataclass
class SessionMeter:
    """One attempt's session, call by call: :meth:`open` admits the first call, :meth:`next_call`
    each later one, :meth:`close` settles what is left."""

    sessions: async_sessionmaker[AsyncSession]
    ctx: CallContext
    guards: Guards = RUN_GUARDS
    tier: str | None = None
    tally: Tally = field(default_factory=Tally)
    hold: budget.Reservation | None = None
    candidates: list[Candidate] = field(default_factory=list)

    async def open(self, *, est_input_tokens: int) -> None:
        """Admit the session's first model call, before the session is started."""
        self.candidates = await load_candidates(self.sessions, self.ctx.organization_id)
        prompt = Usage(input_tokens=est_input_tokens, output_tokens=0)
        await self._admit(prompt, for_tier(self.tier, self.candidates))

    async def next_call(self, total: Usage, prompt: Usage | None, model: str | None) -> None:
        """A new model call was seen. Admit it first (the gateway's refusals propagate and the
        previous hold stays open for :meth:`close`), then settle the previous call's hold with
        what the session has used since the last settlement."""
        previous = self.hold
        candidate = registered(model, self.candidates) or for_tier(self.tier, self.candidates)
        await self._admit(prompt or NO_USAGE, candidate)
        if previous is not None:
            await self._settle(previous, total, model)

    async def close(self, total: Usage, model: str | None) -> Spent:
        """Settle the open hold with the rest of what the session used."""
        hold, self.hold = self.hold, None
        if hold is not None:
            await self._settle(hold, total, model)
        return self.tally.spent()

    async def _admit(self, prompt: Usage, candidate: Candidate | None) -> None:
        expected = hold_for(prompt)
        self.hold = await admit(
            self.sessions,
            self.ctx,
            self.guards,
            tokens=counted_tokens(expected),
            amount_usd=imputed_cost(expected, candidate) or ZERO,
        )
        self.tally.calls += 1

    async def _settle(self, hold: budget.Reservation, total: Usage, model: str | None) -> None:
        cost, tokens = self.tally.charge(total, registered(model, self.candidates))
        await settle(self.sessions, self.ctx, hold, cost=cost, tokens=tokens)
