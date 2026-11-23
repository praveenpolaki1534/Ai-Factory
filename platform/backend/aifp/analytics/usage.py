"""Usage and cost read models (13 §2.21, 07 §11.2).

- **Project** reports read ``model_usage`` directly. It is indexed by ``(project_id, created_at)``
  and is the only source with task ids, so figures are live.
- **Organization** reports read the ``token_usage`` rollups, which lag ``model_usage`` by up to a
  minute (07 §11.1).

Figures come from the ledger only; nothing here prices tokens except the cache-savings estimate
(07 §11.2), which uses each model's base list rates:
``sum(cache_read) * (p_in - p_read) - sum(write_5m) * (p_w5 - p_in)
- sum(write_1h) * (p_w1h - p_in)``, per million tokens.
A missing cache price falls back like the cost engine (read = input, write = 2 x input), and a
model without input prices (or self-hosted) contributes no savings.

Days are UTC. ``to`` is inclusive. A range is at most 366 days.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import FieldError, ProblemCode, ProblemError, problem
from aifp.iam.policy import OrgPermission, ProjectPermission
from aifp.iam.service import require_org
from aifp.llm import budget
from aifp.llm.models import ModelConfiguration
from aifp.llm.pricing import MONEY, MTOK
from aifp.llm.registry import pricing_of
from aifp.projects.service import load_access, require

ProjectGroup = Literal["model", "agent_role", "task", "tier", "day"]
OrgGroup = Literal["model", "agent_role", "tier", "day", "project"]
MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 30
ZERO = Decimal(0)

# SQL expressions per grouping. Constants only: never built from input.
_PROJECT_KEYS: dict[str, str] = {
    "model": "u.model_config_id::text",
    "agent_role": "COALESCE(u.metadata->>'agent_role', '')",
    "task": "u.task_id::text",
    "tier": "u.tier",
    "day": "((u.created_at AT TIME ZONE 'UTC')::date)::text",
}
_ORG_KEYS: dict[str, str] = {
    "model": "t.model_config_id::text",
    "agent_role": "t.agent_role",
    "tier": "t.tier",
    "day": "t.day::text",
    "project": "t.project_id::text",
}
_PROJECT_SUMS = """
    count(*) AS calls,
    count(*) FILTER (WHERE u.status <> 'success') AS failed_calls,
    COALESCE(sum(u.input_tokens), 0) AS input_tokens,
    COALESCE(sum(u.output_tokens), 0) AS output_tokens,
    COALESCE(sum(u.cache_read_input_tokens), 0) AS cache_read_input_tokens,
    COALESCE(sum(u.cache_write_input_tokens), 0) AS cache_write_input_tokens,
    COALESCE(sum(u.cost_usd), 0) AS cost_usd,
    COALESCE(sum(u.cost_usd) FILTER (WHERE u.status <> 'success'), 0) AS failed_cost_usd
"""
_ORG_SUMS = """
    COALESCE(sum(t.calls), 0) AS calls,
    COALESCE(sum(t.failed_calls), 0) AS failed_calls,
    COALESCE(sum(t.input_tokens), 0) AS input_tokens,
    COALESCE(sum(t.output_tokens), 0) AS output_tokens,
    COALESCE(sum(t.cache_read_input_tokens), 0) AS cache_read_input_tokens,
    COALESCE(sum(t.cache_write_input_tokens), 0) AS cache_write_input_tokens,
    COALESCE(sum(t.cost_usd), 0) AS cost_usd,
    COALESCE(sum(t.failed_cost_usd), 0) AS failed_cost_usd
"""
_PROJECT_WHERE = (
    "u.project_id = :project AND u.created_at >= :start AND u.created_at < :end "
    "AND (CAST(:run AS uuid) IS NULL OR u.run_id = CAST(:run AS uuid))"
)


@dataclass(frozen=True, slots=True)
class Totals:
    calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    cost_usd: Decimal = ZERO
    failed_cost_usd: Decimal = ZERO

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cache_read_input_tokens + self.cache_write_input_tokens

    @property
    def cache_hit_ratio(self) -> float | None:
        total = self.total_input_tokens
        return round(self.cache_read_input_tokens / total, 4) if total else None

    @staticmethod
    def of(row: Any) -> Totals:
        return Totals(
            calls=int(row.calls),
            failed_calls=int(row.failed_calls),
            input_tokens=int(row.input_tokens),
            output_tokens=int(row.output_tokens),
            cache_read_input_tokens=int(row.cache_read_input_tokens),
            cache_write_input_tokens=int(row.cache_write_input_tokens),
            cost_usd=Decimal(row.cost_usd),
            failed_cost_usd=Decimal(row.failed_cost_usd),
        )


@dataclass(frozen=True, slots=True)
class UsageGroup:
    key: str | None
    label: str | None
    totals: Totals


@dataclass(frozen=True, slots=True)
class UsageReport:
    group_by: str
    start: date
    end: date
    groups: tuple[UsageGroup, ...]
    totals: Totals


UNREGISTERED_MODEL = "unregistered"  # usage of a model with no registry row (a session's)


@dataclass(frozen=True, slots=True)
class ModelCost:
    model_config_id: UUID | None  # None: served by a model the registry does not know
    model: str
    tier: str
    cost_usd: Decimal
    tokens: int


@dataclass(frozen=True, slots=True)
class CostSummary:
    budget: budget.BudgetSnapshot
    totals: Totals
    savings_usd: Decimal
    by_agent_role: tuple[UsageGroup, ...]
    by_model: tuple[ModelCost, ...]
    trend: tuple[tuple[date, Decimal], ...]


def date_range(
    start: date | None, end: date | None, *, today: date | None = None
) -> tuple[date, date]:
    """Inclusive UTC days; defaults to the last 30 days. Raises 422 for a bad range."""
    today = today or datetime.now(UTC).date()
    end = end or today
    start = start or end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if start > end:
        raise _range_error("from", "'from' must not be after 'to'")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise _range_error("from", f"a range covers at most {MAX_RANGE_DAYS} days")
    return start, end


def _range_error(name: str, message: str) -> ProblemError:
    return problem(
        ProblemCode.VALIDATION_FAILED,
        422,
        errors=(FieldError(loc=("query", name), msg=message, type="invalid_range"),),
    )


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(start, time.min, tzinfo=UTC),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC),
    )


async def _model_labels(session: AsyncSession, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(ModelConfiguration.id, ModelConfiguration.model_id).where(
            ModelConfiguration.id.in_([UUID(i) for i in ids])
        )
    )
    return {str(row.id): row.model_id for row in rows}


async def project_usage(
    session: AsyncSession,
    *,
    user_id: UUID,
    project_id: UUID,
    group_by: ProjectGroup,
    start: date | None = None,
    end: date | None = None,
    run_id: UUID | None = None,
) -> UsageReport:
    access = await load_access(session, user_id=user_id, project_id=project_id)
    require(access, ProjectPermission.VIEW_COSTS)
    first, last = date_range(start, end)
    lo, hi = _bounds(first, last)
    params = {"project": project_id, "start": lo, "end": hi, "run": run_id}
    key = _PROJECT_KEYS[group_by]
    rows = list(
        await session.execute(
            text(
                f"SELECT {key} AS key, {_PROJECT_SUMS} FROM model_usage u "  # noqa: S608
                f"WHERE {_PROJECT_WHERE} GROUP BY 1 ORDER BY cost_usd DESC, key"
            ),
            params,
        )
    )
    total = (
        await session.execute(
            text(f"SELECT {_PROJECT_SUMS} FROM model_usage u WHERE {_PROJECT_WHERE}"),  # noqa: S608
            params,
        )
    ).one()
    labels = (
        await _model_labels(session, {r.key for r in rows if r.key}) if group_by == "model" else {}
    )
    groups = tuple(UsageGroup(r.key, labels.get(r.key), Totals.of(r)) for r in rows)
    return UsageReport(group_by, first, last, groups, Totals.of(total))


async def org_usage(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    group_by: OrgGroup,
    start: date | None = None,
    end: date | None = None,
) -> UsageReport:
    await require_org(session, user_id, org_id, OrgPermission.VIEW_COSTS)
    first, last = date_range(start, end)
    params = {"org": org_id, "start": first, "end": last}
    where = "t.organization_id = :org AND t.day >= :start AND t.day <= :end"
    key = _ORG_KEYS[group_by]
    rows = list(
        await session.execute(
            text(
                f"SELECT {key} AS key, {_ORG_SUMS} FROM token_usage t "  # noqa: S608
                f"WHERE {where} GROUP BY 1 ORDER BY cost_usd DESC, key"
            ),
            params,
        )
    )
    total = (
        await session.execute(
            text(f"SELECT {_ORG_SUMS} FROM token_usage t WHERE {where}"),  # noqa: S608
            params,
        )
    ).one()
    labels: dict[str, str] = {}
    if group_by == "model":
        labels = await _model_labels(session, {r.key for r in rows if r.key})
    elif group_by == "project":
        ids = [UUID(r.key) for r in rows if r.key]
        if ids:
            names = await session.execute(
                text("SELECT id::text AS id, name FROM projects WHERE id = ANY(:ids)"), {"ids": ids}
            )
            labels = {row.id: row.name for row in names}
    groups = tuple(UsageGroup(r.key, labels.get(r.key), Totals.of(r)) for r in rows)
    return UsageReport(group_by, first, last, groups, Totals.of(total))


def cache_savings(
    config: ModelConfiguration, cache_read: int, write_5m: int, write_1h: int
) -> Decimal:
    pricing = pricing_of(config)
    if pricing is None or pricing.kind == "self_hosted":
        return ZERO
    rates = pricing.base
    saved = (
        Decimal(cache_read) * (rates.input - rates.cache_read)
        - Decimal(write_5m) * (rates.cache_write_5m - rates.input)
        - Decimal(write_1h) * (rates.cache_write_1h - rates.input)
    )
    return (saved / MTOK).quantize(MONEY)


async def project_cost(
    session: AsyncSession, *, user_id: UUID, project_id: UUID, trend_days: int = 30
) -> CostSummary:
    access = await load_access(session, user_id=user_id, project_id=project_id)
    require(access, ProjectPermission.VIEW_COSTS)
    snapshot = await budget.project_budget(session, user_id=user_id, project_id=project_id)
    lifetime = {"project": project_id}
    totals = Totals.of(
        (
            await session.execute(
                text(f"SELECT {_PROJECT_SUMS} FROM model_usage u WHERE u.project_id = :project"),  # noqa: S608
                lifetime,
            )
        ).one()
    )
    per_model = list(
        await session.execute(
            text(
                "SELECT u.model_config_id, max(u.tier) AS tier, "
                "COALESCE(sum(u.cost_usd), 0) AS cost, "
                "COALESCE(sum(u.input_tokens + u.output_tokens + u.cache_read_input_tokens "
                "+ u.cache_write_input_tokens), 0) AS tokens, "
                "COALESCE(sum(u.cache_read_input_tokens), 0) AS cache_read, "
                "COALESCE(sum(u.cache_write_5m_input_tokens), 0) AS write_5m, "
                "COALESCE(sum(u.cache_write_1h_input_tokens), 0) AS write_1h "
                "FROM model_usage u WHERE u.project_id = :project "
                "GROUP BY u.model_config_id ORDER BY cost DESC, u.model_config_id"
            ),
            lifetime,
        )
    )
    configs = (
        {
            c.id: c
            for c in await session.scalars(
                select(ModelConfiguration).where(
                    ModelConfiguration.id.in_(
                        [r.model_config_id for r in per_model if r.model_config_id is not None]
                    )
                )
            )
        }
        if per_model
        else {}
    )
    savings = ZERO
    by_model: list[ModelCost] = []
    for row in per_model:
        config = configs.get(row.model_config_id)
        if config is not None:
            savings += cache_savings(
                config, int(row.cache_read), int(row.write_5m), int(row.write_1h)
            )
        by_model.append(
            ModelCost(
                model_config_id=row.model_config_id,
                model=config.model_id
                if config is not None
                else str(row.model_config_id or UNREGISTERED_MODEL),
                tier=row.tier,
                cost_usd=Decimal(row.cost),
                tokens=int(row.tokens),
            )
        )
    roles = list(
        await session.execute(
            text(
                f"SELECT {_PROJECT_KEYS['agent_role']} AS key, {_PROJECT_SUMS} FROM model_usage u "  # noqa: S608
                "WHERE u.project_id = :project GROUP BY 1 ORDER BY cost_usd DESC, key"
            ),
            lifetime,
        )
    )
    last = datetime.now(UTC).date()
    first = last - timedelta(days=trend_days - 1)
    lo, hi = _bounds(first, last)
    days = {
        row.day: Decimal(row.cost)
        for row in await session.execute(
            text(
                "SELECT (u.created_at AT TIME ZONE 'UTC')::date AS day, "
                "COALESCE(sum(u.cost_usd), 0) AS cost "
                "FROM model_usage u WHERE u.project_id = :project AND u.created_at >= :start "
                "AND u.created_at < :end GROUP BY 1"
            ),
            {"project": project_id, "start": lo, "end": hi},
        )
    }
    trend = tuple(
        (first + timedelta(days=n), days.get(first + timedelta(days=n), ZERO))
        for n in range((last - first).days + 1)
    )
    return CostSummary(
        budget=snapshot,
        totals=totals,
        savings_usd=savings,
        by_agent_role=tuple(UsageGroup(r.key, None, Totals.of(r)) for r in roles),
        by_model=tuple(by_model),
        trend=trend,
    )
