"""Budget manager: reserve before a model call, settle after it (07 §7; SQL in 05 §5.4).

**Chain.** organization (monthly) → project (lifetime) → [run] → task (lifetime). Missing rows
are created on first use with the 07 §7.1 defaults: organization no limit / ``stop``; project
USD 25 (or ``organizations.settings.default_project_budget_usd``) / ``pause_for_approval``;
task ``projects.settings.max_tokens_per_task`` (07 §7.2) when the project sets it, else a
ceiling scaled by the task's size and type (:mod:`aifp.llm.ceilings`: 3.6M counted tokens for a
medium implementation task, sized so that a task within its loop guards never meets it), fixed
when the task's row is created / ``stop``. Retries (attempts after the first) may use
:data:`TASK_RETRY_BUDGET_PCT` of it. A run has a budget only when it was started with
``budget_usd`` (:func:`create_run_budget`, 13 §2.9); it inherits the project's policy.

**Who spends from it.** Every model call of the gateway, and every model turn of a Claude
session (:mod:`aifp.agents.session_spend`), whose cost is imputed at list price: one
reservation and one settlement per call either way, so nothing is counted twice.

**Reserve.** Lock the chain rows in a fixed order (``scope_level``, ``id``) so concurrent callers
never deadlock. Every row with a limit must have room (``limit - spent - reserved``) for the
amount and tokens. For attempts >= 2 the task row must also keep retries within
``max_retry_budget_pct`` of its limit (07 §7.5; ``scope="retry"``). On a violation
:class:`BudgetDenied` carries the policy of the innermost exhausted scope. Otherwise
``reserved_*`` grow on every row and a ``reservation`` cost record expires in 15 minutes
(24 h for batch; a caller whose call can last longer names its own ``ttl``: a Claude session's
call includes the tools the CLI runs before it reports back).

**Settle.** Move the reservation to ``spent_*`` with the actual amounts, record the settlement, mark
the ``model_usage`` rows settled, and report threshold crossings (80/90/100%) once per crossing.
Actual cost can exceed the reservation only by an estimate error on input; output is bounded by
``max_tokens``. So concurrent callers overspend by at most one in-flight reservation (P2 exit 3).

**Release.** A reservation that was never used is released. The reaper (:func:`release_expired`,
worker, every minute) closes expired ones left by crashed calls (a worker that died between
recording a call and settling it, E8.4): when the call's ``model_usage`` rows were recorded, the
reservation is **settled** with exactly their cost and tokens (the money was spent, so the budgets
count it, and the warnings it crosses are emitted); when none were, it is released. A reservation
is closed once (``ux_cost_records__one_close``), so a stalled call that settles after the reaper
fails instead of counting the same spend twice. Usage rows that are not settled stay
``pending``; :func:`release_expired` marks rows of a released reservation ``settlement_missing``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import FieldError, ProblemCode, forbidden, problem
from aifp.core.ids import uuid7
from aifp.events import service as events
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission, OrgRole, ProjectPermission
from aifp.iam.service import require_org
from aifp.llm import ceilings
from aifp.llm.ledger import CACHE_READ_DIVISOR
from aifp.llm.router import BudgetPolicy, BudgetView
from aifp.llm.types import BudgetDenied
from aifp.projects.service import load_access, require

DEFAULT_PROJECT_LIMIT_USD = Decimal(25)
# Tokens one task may count across its attempts when its project sets none and the task is not
# known to the orchestrator (a call made with a task id of its own): a medium implementation
# task's ceiling. A flat 400k once failed large tasks of enterprise builds (a PRD read chunk by
# chunk, a module of many screens) whose cost was small and whose work was unfinished; no limit
# at all left uncounted re-attempts unbounded. The ceiling is sized between the two.
DEFAULT_TASK_LIMIT_TOKENS: int = ceilings.BASE_TOKENS
# The share of a task's budget its automatic retries may use (07 §7.5): two of the three
# attempts the ceiling is sized for.
TASK_RETRY_BUDGET_PCT = ceilings.RETRY_SHARE_PCT
RESERVATION_TTL = timedelta(minutes=15)
BATCH_RESERVATION_TTL = timedelta(hours=24)
WARN_LEVELS = (80, 90, 100)
ZERO = Decimal(0)

_COLUMNS = (
    "id, scope_type, scope_id, scope_level, project_id, limit_usd, limit_tokens, reserved_usd, "
    "spent_usd, reserved_tokens, spent_tokens, policy, warn_threshold_pct, last_warned_pct, "
    "retry_spent_usd, retry_spent_tokens, max_retry_budget_pct, exhausted_at"
)


@dataclass(frozen=True, slots=True)
class BudgetRow:
    id: UUID
    scope_type: str
    scope_id: UUID
    scope_level: int
    project_id: UUID | None
    limit_usd: Decimal | None
    limit_tokens: int | None
    reserved_usd: Decimal
    spent_usd: Decimal
    reserved_tokens: int
    spent_tokens: int
    policy: BudgetPolicy
    warn_threshold_pct: int
    last_warned_pct: int | None
    retry_spent_usd: Decimal
    retry_spent_tokens: int
    max_retry_budget_pct: int
    exhausted_at: datetime | None

    @property
    def remaining_usd(self) -> Decimal | None:
        if self.limit_usd is None:
            return None
        return self.limit_usd - self.spent_usd - self.reserved_usd

    @property
    def remaining_tokens(self) -> int | None:
        if self.limit_tokens is None:
            return None
        return self.limit_tokens - self.spent_tokens - self.reserved_tokens

    @property
    def used_up(self) -> bool:
        """Spend reached a limit: no reservation fits any more (07 §7.6)."""
        return (self.limit_usd is not None and self.spent_usd >= self.limit_usd) or (
            self.limit_tokens is not None and self.spent_tokens >= self.limit_tokens
        )


def _row(raw: Any) -> BudgetRow:
    return BudgetRow(**dict(raw._mapping))


@dataclass(frozen=True, slots=True)
class BudgetChain:
    organization_id: UUID
    project_id: UUID | None
    budget_ids: tuple[UUID, ...]  # outermost (organization) first
    run_id: UUID | None = None
    task_id: UUID | None = None
    agent_execution_id: UUID | None = None

    @property
    def innermost_id(self) -> UUID:
        return self.budget_ids[-1]


@dataclass(frozen=True, slots=True)
class Reservation:
    id: UUID
    chain: BudgetChain
    amount_usd: Decimal
    tokens: int
    is_retry: bool
    is_batch: bool


@dataclass(frozen=True, slots=True)
class BudgetEvent:
    """A threshold crossing to publish (``budget.warning`` / ``budget.exhausted``)."""

    type: str
    budget_id: UUID
    scope_type: str
    scope_id: UUID
    pct: int
    spent_usd: Decimal
    limit_usd: Decimal | None


# --- chain --------------------------------------------------------------------------------------


async def _ensure(
    session: AsyncSession,
    *,
    org_id: UUID,
    project_id: UUID | None,
    scope_type: str,
    scope_id: UUID,
    parent_id: UUID | None,
    period: str,
    period_start: date | None,
    limit_usd: Decimal | None,
    limit_tokens: int | None,
    policy: str,
) -> UUID:
    await session.execute(
        text(
            "INSERT INTO budgets (id, organization_id, project_id, scope_type, scope_id, "
            "parent_budget_id, period, period_start, limit_usd, limit_tokens, policy, "
            "max_retry_budget_pct) VALUES "
            "(:id, :org, :project, :scope_type, :scope_id, :parent, :period, :period_start, "
            ":limit_usd, :limit_tokens, :policy, :retry_pct) "
            "ON CONFLICT (scope_type, scope_id, period, COALESCE(period_start, '1970-01-01')) "
            "DO NOTHING"
        ),
        {
            "id": uuid7(),
            "org": org_id,
            "project": project_id,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "parent": parent_id,
            "period": period,
            "period_start": period_start,
            "limit_usd": limit_usd,
            "limit_tokens": limit_tokens,
            "policy": policy,
            "retry_pct": TASK_RETRY_BUDGET_PCT if scope_type == "task" else 30,
        },
    )
    budget_id = await session.scalar(
        text(
            "SELECT id FROM budgets WHERE scope_type = :scope_type AND scope_id = :scope_id "
            "AND period = :period AND period_start IS NOT DISTINCT FROM :period_start"
        ),
        {
            "scope_type": scope_type,
            "scope_id": scope_id,
            "period": period,
            "period_start": period_start,
        },
    )
    assert isinstance(budget_id, UUID)
    if parent_id is not None:  # a lifetime row keeps pointing at the current monthly parent
        await session.execute(
            text(
                "UPDATE budgets SET parent_budget_id = :parent WHERE id = :id "
                "AND parent_budget_id IS DISTINCT FROM :parent"
            ),
            {"id": budget_id, "parent": parent_id},
        )
    return budget_id


async def default_project_limit(session: AsyncSession, org_id: UUID) -> Decimal:
    raw = await session.scalar(
        text("SELECT settings->>'default_project_budget_usd' FROM organizations WHERE id = :id"),
        {"id": org_id},
    )
    try:
        return Decimal(str(raw)) if raw is not None else DEFAULT_PROJECT_LIMIT_USD
    except ArithmeticError:
        return DEFAULT_PROJECT_LIMIT_USD


async def task_limit_tokens(
    session: AsyncSession, project_id: UUID, task_id: UUID | None = None
) -> int:
    """A new task budget's token limit: the project's ``max_tokens_per_task`` (07 §7.2), else
    the ceiling for the task's type and the planner's size (:mod:`aifp.llm.ceilings`)."""
    raw = await session.scalar(
        text(
            "SELECT CASE WHEN jsonb_typeof(settings->'max_tokens_per_task') = 'number' "
            "THEN (settings->>'max_tokens_per_task')::numeric::bigint END "
            "FROM projects WHERE id = :p"
        ),
        {"p": project_id},
    )
    if raw is not None and raw > 0:
        return int(raw)
    if task_id is None:
        return DEFAULT_TASK_LIMIT_TOKENS
    task = (
        await session.execute(
            text(
                "SELECT task_type, estimate->>'complexity' AS complexity FROM execution_tasks "
                "WHERE id = :t"
            ),
            {"t": task_id},
        )
    ).one_or_none()
    if task is None:
        return DEFAULT_TASK_LIMIT_TOKENS
    return ceilings.task_ceiling_tokens(task.task_type, task.complexity)


async def ensure_chain(
    session: AsyncSession,
    *,
    org_id: UUID,
    project_id: UUID | None = None,
    task_id: UUID | None = None,
    run_id: UUID | None = None,
    agent_execution_id: UUID | None = None,
    project_limit_usd: Decimal | None = None,
    today: date | None = None,
) -> BudgetChain:
    """The budget rows for a call, created with defaults when missing (tenant context needed)."""
    month = (today or datetime.now(UTC).date()).replace(day=1)
    ids = [
        await _ensure(
            session,
            org_id=org_id,
            project_id=None,
            scope_type="organization",
            scope_id=org_id,
            parent_id=None,
            period="monthly",
            period_start=month,
            limit_usd=None,
            limit_tokens=None,
            policy="stop",
        )
    ]
    if project_id is not None:
        limit = (
            project_limit_usd
            if project_limit_usd is not None
            else await default_project_limit(session, org_id)
        )
        ids.append(
            await _ensure(
                session,
                org_id=org_id,
                project_id=project_id,
                scope_type="project",
                scope_id=project_id,
                parent_id=ids[-1],
                period="lifetime",
                period_start=None,
                limit_usd=limit,
                limit_tokens=None,
                policy="pause_for_approval",
            )
        )
        if run_id is not None:
            run_budget = await session.scalar(
                text("SELECT id FROM budgets WHERE scope_type = 'run' AND scope_id = :r"),
                {"r": run_id},
            )
            if run_budget is not None:
                ids.append(run_budget)
        if task_id is not None:
            ids.append(
                await _ensure(
                    session,
                    org_id=org_id,
                    project_id=project_id,
                    scope_type="task",
                    scope_id=task_id,
                    parent_id=ids[-1],
                    period="lifetime",
                    period_start=None,
                    limit_usd=None,
                    limit_tokens=await task_limit_tokens(session, project_id, task_id),
                    policy="stop",
                )
            )
    return BudgetChain(org_id, project_id, tuple(ids), run_id, task_id, agent_execution_id)


class RunBudgetError(ValueError):
    """A run budget above what the project has left (13 §2.9: ``budget_usd`` ≤ remaining)."""


async def create_run_budget(
    session: AsyncSession,
    *,
    org_id: UUID,
    project_id: UUID,
    run_id: UUID,
    limit_usd: Decimal,
) -> UUID:
    """A run-level cap under the project budget, with the project's policy (07 §7.1)."""
    chain = await ensure_chain(session, org_id=org_id, project_id=project_id)
    [project] = await load_rows(session, (chain.budget_ids[1],), lock=True)
    remaining = project.remaining_usd
    if remaining is not None and limit_usd > remaining:
        msg = f"budget_usd is more than the project has left (USD {max(remaining, ZERO):.2f})"
        raise RunBudgetError(msg)
    return await _ensure(
        session,
        org_id=org_id,
        project_id=project_id,
        scope_type="run",
        scope_id=run_id,
        parent_id=project.id,
        period="lifetime",
        period_start=None,
        limit_usd=limit_usd,
        limit_tokens=None,
        policy=project.policy,
    )


async def load_rows(
    session: AsyncSession, budget_ids: tuple[UUID, ...], *, lock: bool = False
) -> list[BudgetRow]:
    sql = f"SELECT {_COLUMNS} FROM budgets WHERE id = ANY(:ids) ORDER BY scope_level, id"  # noqa: S608
    if lock:
        sql += " FOR UPDATE"
    rows = await session.execute(text(sql), {"ids": list(budget_ids)})
    return [_row(r) for r in rows]


async def run_rows(
    session: AsyncSession,
    *,
    org_id: UUID,
    project_id: UUID,
    run_id: UUID | None = None,
    today: date | None = None,
) -> list[BudgetRow]:
    """The organization (this month), project and run budgets that exist, outermost first.

    Read-only: unlike :func:`ensure_chain` nothing is created, so the orchestrator can check a
    run's budgets on every tick (a missing row has spent nothing)."""
    month = (today or datetime.now(UTC).date()).replace(day=1)
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM budgets WHERE "  # noqa: S608 - fixed column list
            "(scope_type = 'organization' AND scope_id = :org AND period = 'monthly' "
            " AND period_start = :month) "
            "OR (scope_type = 'project' AND scope_id = :project) "
            "OR (scope_type = 'run' AND scope_id = CAST(:run AS uuid)) "
            "ORDER BY scope_level, id"
        ),
        {"org": org_id, "project": project_id, "run": run_id, "month": month},
    )
    return [_row(r) for r in rows]


def view_of(rows: list[BudgetRow]) -> BudgetView:
    """What the router may spend: the tightest remaining amount and that scope's policy."""
    limited = [r for r in rows if r.remaining_usd is not None]
    if not limited:
        innermost = rows[-1] if rows else None
        return BudgetView(None, innermost.policy if innermost else "stop", None)
    binding = min(limited, key=lambda r: (r.remaining_usd, -r.scope_level))
    remaining = binding.remaining_usd
    assert remaining is not None
    return BudgetView(max(remaining, ZERO), binding.policy, binding.scope_type)


# --- reserve / settle / release -----------------------------------------------------------------


def _check(rows: list[BudgetRow], *, amount_usd: Decimal, tokens: int, is_retry: bool) -> None:
    exhausted: list[BudgetRow] = []
    for row in rows:
        no_money = row.remaining_usd is not None and amount_usd > row.remaining_usd
        no_tokens = row.remaining_tokens is not None and tokens > row.remaining_tokens
        if no_money or no_tokens:
            exhausted.append(row)
        if is_retry and row.scope_type == "task":
            share = Decimal(row.max_retry_budget_pct) / 100
            over_tokens = row.limit_tokens is not None and (
                row.retry_spent_tokens + tokens > share * row.limit_tokens
            )
            over_usd = row.limit_usd is not None and (
                row.retry_spent_usd + amount_usd > share * row.limit_usd
            )
            if over_tokens or over_usd:
                raise BudgetDenied(
                    "The task's retry budget is exhausted",
                    policy="stop",
                    scope="retry",
                    budget_id=row.id,
                )
    if exhausted:
        innermost = max(exhausted, key=lambda r: r.scope_level)
        raise BudgetDenied(
            f"The {innermost.scope_type} budget has no room for this call",
            policy=innermost.policy,
            scope=innermost.scope_type,
            budget_id=innermost.id,
        )


async def reserve(
    session: AsyncSession,
    chain: BudgetChain,
    *,
    amount_usd: Decimal,
    tokens: int,
    is_retry: bool = False,
    is_batch: bool = False,
    ttl: timedelta | None = None,
) -> Reservation:
    rows = await load_rows(session, chain.budget_ids, lock=True)
    _check(rows, amount_usd=amount_usd, tokens=tokens, is_retry=is_retry)
    await session.execute(
        text(
            "UPDATE budgets SET reserved_usd = reserved_usd + :usd, "
            "reserved_tokens = reserved_tokens + :tokens WHERE id = ANY(:ids)"
        ),
        {"usd": amount_usd, "tokens": tokens, "ids": list(chain.budget_ids)},
    )
    reservation_id = uuid7()
    ttl = ttl or (BATCH_RESERVATION_TTL if is_batch else RESERVATION_TTL)
    await _record(
        session,
        chain,
        record_id=reservation_id,
        kind="reservation",
        amount_usd=amount_usd,
        tokens=tokens,
        is_retry=is_retry,
        is_batch=is_batch,
        expires_at=datetime.now(UTC) + ttl,
    )
    return Reservation(reservation_id, chain, amount_usd, tokens, is_retry, is_batch)


async def _record(
    session: AsyncSession,
    chain: BudgetChain,
    *,
    record_id: UUID,
    kind: str,
    amount_usd: Decimal,
    tokens: int,
    is_retry: bool,
    is_batch: bool,
    expires_at: datetime | None = None,
    reservation_id: UUID | None = None,
    usage_source: str | None = None,
    model_usage_id: UUID | None = None,
    note: str | None = None,
) -> None:
    await session.execute(
        text(
            "INSERT INTO cost_records (id, organization_id, project_id, run_id, task_id, "
            "agent_execution_id, model_usage_id, budget_id, kind, reservation_id, amount_usd, "
            "tokens, is_retry, is_batch, expires_at, usage_source, note) VALUES (:id, :org, "
            ":project, :run, :task, :exec, :usage, :budget, :kind, :reservation, :amount, "
            ":tokens, :is_retry, :is_batch, :expires_at, :usage_source, :note)"
        ),
        {
            "id": record_id,
            "org": chain.organization_id,
            "project": chain.project_id,
            "run": chain.run_id,
            "task": chain.task_id,
            "exec": chain.agent_execution_id,
            "usage": model_usage_id,
            "budget": chain.innermost_id,
            "kind": kind,
            "reservation": reservation_id,
            "amount": amount_usd,
            "tokens": tokens,
            "is_retry": is_retry,
            "is_batch": is_batch,
            "expires_at": expires_at,
            "usage_source": usage_source,
            "note": note,
        },
    )


def _crossing(row: BudgetRow) -> int | None:
    """The highest warning level crossed since the last warning, if any."""
    ratios: list[Decimal] = []
    if row.limit_usd:
        ratios.append(row.spent_usd / row.limit_usd)
    if row.limit_tokens:
        ratios.append(Decimal(row.spent_tokens) / row.limit_tokens)
    if not ratios:
        return None
    pct = int(max(ratios) * 100)
    crossed = [
        level
        for level in WARN_LEVELS
        if level >= row.warn_threshold_pct and pct >= level > (row.last_warned_pct or 0)
    ]
    return max(crossed) if crossed else None


async def settle(
    session: AsyncSession,
    reservation: Reservation,
    *,
    actual_usd: Decimal,
    actual_tokens: int,
    usage_source: str,
    model_usage_ids: tuple[UUID, ...] = (),
    note: str | None = None,
) -> list[BudgetEvent]:
    ids = list(reservation.chain.budget_ids)
    await load_rows(session, reservation.chain.budget_ids, lock=True)
    await session.execute(
        text(
            "UPDATE budgets SET "
            "reserved_usd = GREATEST(reserved_usd - :reserved_usd, 0), "
            "reserved_tokens = GREATEST(reserved_tokens - :reserved_tokens, 0), "
            "spent_usd = spent_usd + :usd, spent_tokens = spent_tokens + :tokens, "
            "retry_spent_usd = retry_spent_usd + CASE WHEN :is_retry AND scope_type = 'task' "
            "  THEN :usd ELSE 0 END, "
            "retry_spent_tokens = retry_spent_tokens + CASE WHEN :is_retry AND scope_type = 'task' "
            "  THEN :tokens ELSE 0 END, "
            "exhausted_at = CASE WHEN exhausted_at IS NULL AND limit_usd IS NOT NULL "
            "  AND spent_usd + :usd >= limit_usd THEN now() ELSE exhausted_at END "
            "WHERE id = ANY(:ids)"
        ),
        {
            "reserved_usd": reservation.amount_usd,
            "reserved_tokens": reservation.tokens,
            "usd": actual_usd,
            "tokens": actual_tokens,
            "is_retry": reservation.is_retry,
            "ids": ids,
        },
    )
    await _record(
        session,
        reservation.chain,
        record_id=uuid7(),
        kind="settlement",
        amount_usd=actual_usd,
        tokens=actual_tokens,
        is_retry=reservation.is_retry,
        is_batch=reservation.is_batch,
        reservation_id=reservation.id,
        usage_source=usage_source,
        model_usage_id=model_usage_ids[-1] if model_usage_ids else None,
        note=note,
    )
    if model_usage_ids:
        await session.execute(
            text("UPDATE model_usage SET settlement_status = 'settled' WHERE id = ANY(:ids)"),
            {"ids": list(model_usage_ids)},
        )
    events: list[BudgetEvent] = []
    for row in await load_rows(session, reservation.chain.budget_ids):
        level = _crossing(row)
        if level is None:
            continue
        await session.execute(
            text("UPDATE budgets SET last_warned_pct = :pct WHERE id = :id"),
            {"pct": level, "id": row.id},
        )
        events.append(
            BudgetEvent(
                type="budget.exhausted" if level >= 100 else "budget.warning",
                budget_id=row.id,
                scope_type=row.scope_type,
                scope_id=row.scope_id,
                pct=level,
                spent_usd=row.spent_usd,
                limit_usd=row.limit_usd,
            )
        )
    return events


async def release(session: AsyncSession, reservation: Reservation, *, note: str) -> None:
    await load_rows(session, reservation.chain.budget_ids, lock=True)
    await session.execute(
        text(
            "UPDATE budgets SET reserved_usd = GREATEST(reserved_usd - :usd, 0), "
            "reserved_tokens = GREATEST(reserved_tokens - :tokens, 0) WHERE id = ANY(:ids)"
        ),
        {
            "usd": reservation.amount_usd,
            "tokens": reservation.tokens,
            "ids": list(reservation.chain.budget_ids),
        },
    )
    await _record(
        session,
        reservation.chain,
        record_id=uuid7(),
        kind="release",
        amount_usd=reservation.amount_usd,
        tokens=reservation.tokens,
        is_retry=reservation.is_retry,
        is_batch=reservation.is_batch,
        reservation_id=reservation.id,
        note=note[:500],
    )


_EXPIRED = text(
    "SELECT r.id, r.organization_id, r.project_id, r.run_id, r.task_id, r.agent_execution_id, "
    "r.budget_id, r.amount_usd, r.tokens, r.is_retry, r.is_batch FROM cost_records r "
    "WHERE r.kind = 'reservation' AND r.expires_at < now() "
    "AND NOT EXISTS (SELECT 1 FROM cost_records c WHERE c.reservation_id = r.id) "
    "ORDER BY r.expires_at FOR UPDATE OF r SKIP LOCKED LIMIT :limit"
)
_ANCESTORS = text(
    "WITH RECURSIVE chain AS (SELECT id, parent_budget_id, scope_level FROM budgets WHERE id = :id "
    "UNION ALL SELECT b.id, b.parent_budget_id, b.scope_level FROM budgets b "
    "JOIN chain c ON b.id = c.parent_budget_id) SELECT id FROM chain ORDER BY scope_level, id"
)


_RECORDED = text(
    "SELECT id, cost_usd, input_tokens, cache_write_input_tokens, cache_read_input_tokens, "
    "output_tokens, usage_source FROM model_usage WHERE organization_id = :org "
    "AND settlement_status = 'pending' AND metadata->>'reservation_id' = :reservation "
    "ORDER BY created_at, id FOR UPDATE"
)


async def release_expired(session: AsyncSession, *, limit: int = 500) -> int:
    """Reaper (as ``aifp_system``): close expired, unclosed reservations (05 §5.4): settled with
    the call's recorded usage when it has any, released otherwise. Returns how many."""
    released = 0
    for raw in list(await session.execute(_EXPIRED, {"limit": limit})):
        chain_ids = tuple(
            row.id for row in await session.execute(_ANCESTORS, {"id": raw.budget_id})
        )
        chain = BudgetChain(
            raw.organization_id,
            raw.project_id,
            chain_ids,
            raw.run_id,
            raw.task_id,
            raw.agent_execution_id,
        )
        reservation = Reservation(
            raw.id, chain, raw.amount_usd, int(raw.tokens), raw.is_retry, raw.is_batch
        )
        recorded = list(
            await session.execute(
                _RECORDED, {"org": raw.organization_id, "reservation": str(raw.id)}
            )
        )
        if recorded:
            await _settle_recorded(session, reservation, recorded)
            released += 1
            continue
        await release(session, reservation, note="expired: the call never settled")
        await session.execute(
            text(
                "UPDATE model_usage SET settlement_status = 'settlement_missing' "
                "WHERE organization_id = :org AND settlement_status = 'pending' "
                "AND metadata->>'reservation_id' = :reservation"
            ),
            {"org": raw.organization_id, "reservation": str(raw.id)},
        )
        released += 1
    return released


async def _settle_recorded(
    session: AsyncSession, reservation: Reservation, recorded: list[Any]
) -> None:
    """Settle a crashed call with what it recorded: the same sums the gateway would have used
    (cache reads count a tenth of their tokens, as :attr:`ledger.UsageRow.budget_tokens`)."""
    usd = sum((Decimal(r.cost_usd or 0) for r in recorded), ZERO)  # unknown cost adds none
    tokens = sum(
        r.input_tokens
        + r.cache_write_input_tokens
        + r.cache_read_input_tokens // CACHE_READ_DIVISOR
        + r.output_tokens
        for r in recorded
    )
    reported = any(r.usage_source == "provider" for r in recorded)
    crossed = await settle(
        session,
        reservation,
        actual_usd=usd,
        actual_tokens=tokens,
        usage_source="provider" if reported else "unknown",
        model_usage_ids=tuple(r.id for r in recorded),
        note="settled by the reaper: the call recorded its usage but never settled",
    )
    chain = reservation.chain
    if chain.project_id is None:
        return
    for event in crossed:
        await events.emit(
            session,
            organization_id=chain.organization_id,
            project_id=chain.project_id,
            run_id=chain.run_id,
            task_id=chain.task_id,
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


# --- admin views (13 §2.21) ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BudgetSnapshot:
    row: BudgetRow
    period: str
    period_start: date | None
    updated_at: datetime


async def _snapshot(session: AsyncSession, budget_id: UUID) -> BudgetSnapshot:
    [row] = await load_rows(session, (budget_id,))
    extra = (
        await session.execute(
            text("SELECT period, period_start, updated_at FROM budgets WHERE id = :id"),
            {"id": budget_id},
        )
    ).one()
    return BudgetSnapshot(row, extra.period, extra.period_start, extra.updated_at)


async def project_budget(
    session: AsyncSession, *, user_id: UUID, project_id: UUID
) -> BudgetSnapshot:
    access = await load_access(session, user_id=user_id, project_id=project_id)
    chain = await ensure_chain(
        session, org_id=access.project.organization_id, project_id=project_id
    )
    return await _snapshot(session, chain.budget_ids[1])


async def org_budget(session: AsyncSession, *, user_id: UUID, org_id: UUID) -> BudgetSnapshot:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    chain = await ensure_chain(session, org_id=org_id)
    return await _snapshot(session, chain.budget_ids[0])


async def _update(
    session: AsyncSession,
    snapshot: BudgetSnapshot,
    *,
    changes: dict[str, Any],
    user_id: UUID,
    org_id: UUID,
    meta: RequestMeta,
) -> BudgetSnapshot:
    row = snapshot.row
    limit = changes.get("limit_usd", row.limit_usd)
    if limit is not None and limit < row.spent_usd:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            errors=(
                FieldError(
                    loc=("body", "limit_usd"),
                    msg=f"The limit cannot be below what is already spent ({row.spent_usd})",
                    type="below_spent",
                ),
            ),
        )
    values = dict(changes)
    if "limit_usd" in changes or "limit_tokens" in changes:
        # A new limit restarts warnings from the level it is now at, and lifts exhaustion.
        updated = replace(
            row, limit_usd=limit, limit_tokens=changes.get("limit_tokens", row.limit_tokens)
        )
        values["last_warned_pct"] = _level(updated)
        if limit is None or row.spent_usd < limit:
            values["exhausted_at"] = None
    assignments = ", ".join(f"{column} = :{column}" for column in values)
    await session.execute(
        text(f"UPDATE budgets SET {assignments} WHERE id = :id"),  # noqa: S608 - fixed columns
        {**values, "id": row.id},
    )
    await audit.record(
        session,
        action="budget.update",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        project_id=snapshot.row.project_id,
        target_type="budget",
        target_id=row.id,
        details={k: str(v) if isinstance(v, Decimal) else v for k, v in changes.items()},
    )
    return await _snapshot(session, row.id)


async def raise_limit(
    session: AsyncSession,
    budget_id: UUID,
    *,
    increase_usd: Decimal,
    user_id: UUID | None,
    org_id: UUID,
    meta: RequestMeta | None,
) -> BudgetRow:
    """Raise a budget's USD limit by ``increase_usd`` (a ``budget_overrun`` approval, 07 §7.6).

    Like a ``PUT``: exhaustion is lifted when spend is now under the limit, warnings re-arm from
    the level the spend is at, and the change is audited as ``budget.update``. The caller has
    checked the approver's permission."""
    [row] = await load_rows(session, (budget_id,), lock=True)
    if row.limit_usd is None or not increase_usd:
        return row
    limit = row.limit_usd + increase_usd
    await session.execute(
        text(
            "UPDATE budgets SET limit_usd = :limit, last_warned_pct = :level, "
            "exhausted_at = CASE WHEN spent_usd < :limit THEN NULL ELSE exhausted_at END "
            "WHERE id = :id"
        ),
        {"limit": limit, "level": _level(replace(row, limit_usd=limit)), "id": row.id},
    )
    if meta is not None:
        await audit.record(
            session,
            action="budget.update",
            meta=meta,
            actor_id=user_id,
            organization_id=org_id,
            project_id=row.project_id,
            target_type="budget",
            target_id=row.id,
            details={
                "limit_usd": str(limit),
                "previous_limit_usd": str(row.limit_usd),
                "via": "budget_overrun",
            },
        )
    [fresh] = await load_rows(session, (budget_id,))
    return fresh


def _level(row: BudgetRow) -> int | None:
    """The highest warning level the row is already at (so it is not re-announced)."""
    reached = [level for level in WARN_LEVELS if _ratio_pct(row) >= level]
    return max(reached) if reached else None


def _ratio_pct(row: BudgetRow) -> int:
    ratios = [Decimal(0)]
    if row.limit_usd:
        ratios.append(row.spent_usd / row.limit_usd)
    if row.limit_tokens:
        ratios.append(Decimal(row.spent_tokens) / row.limit_tokens)
    return int(max(ratios) * 100)


async def update_project_budget(
    session: AsyncSession,
    *,
    user_id: UUID,
    project_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
    precondition: Callable[[BudgetSnapshot], None] | None = None,
) -> BudgetSnapshot:
    access = await load_access(session, user_id=user_id, project_id=project_id)
    require(access, ProjectPermission.MANAGE_BUDGET)
    snapshot = await project_budget(session, user_id=user_id, project_id=project_id)
    if precondition is not None:
        precondition(snapshot)
    return await _update(
        session,
        snapshot,
        changes=changes,
        user_id=user_id,
        org_id=access.project.organization_id,
        meta=meta,
    )


async def update_org_budget(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> BudgetSnapshot:
    _, role = await require_org(session, user_id, org_id, OrgPermission.MANAGE_BUDGETS)
    if role is not OrgRole.OWNER:  # 13 §2.21: the organization budget is owner-only
        raise forbidden()
    snapshot = await org_budget(session, user_id=user_id, org_id=org_id)
    return await _update(
        session, snapshot, changes=changes, user_id=user_id, org_id=org_id, meta=meta
    )
