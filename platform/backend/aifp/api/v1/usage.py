"""/api/v1/projects/{project_id}/usage, /cost and /orgs/{org_id}/usage (13 §2.21, 07 §11).

Project reports read the usage ledger live; organization reports read the minute rollups
(``token_usage``). Money is a six-place decimal string. Days are UTC; ``to`` is inclusive and
a range covers at most 366 days (default: the last 30).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from aifp.analytics import dashboard, usage
from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.registry import MoneyOut
from aifp.core.db import tenant_transaction
from aifp.gates import stats as gate_stats

router = APIRouter(tags=["usage"])

FromQuery = Annotated[date | None, Query(alias="from")]
ToQuery = Annotated[date | None, Query(alias="to")]


class UsageTotalsOut(BaseModel):
    calls: int
    failed_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_write_input_tokens: int
    cost_usd: MoneyOut
    failed_cost_usd: MoneyOut
    cache_hit_ratio: float | None


class UsageGroupOut(UsageTotalsOut):
    key: str | None
    label: str | None


class UsageReportOut(BaseModel):
    group_by: str
    from_date: date = Field(serialization_alias="from")
    to_date: date = Field(serialization_alias="to")
    groups: list[UsageGroupOut]
    totals: UsageTotalsOut


class CostBudgetOut(BaseModel):
    limit_usd: MoneyOut | None
    remaining_usd: MoneyOut | None
    policy: str
    warn_threshold_pct: int
    last_warned_pct: int | None


class CostTokensOut(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_write: int


class CostCacheOut(BaseModel):
    hit_ratio: float | None
    estimated_savings_usd: MoneyOut


class FailedRequestsOut(BaseModel):
    calls: int
    cost_usd: MoneyOut


class RoleCostOut(BaseModel):
    agent_role: str
    cost_usd: MoneyOut
    tokens: int


class ModelCostOut(BaseModel):
    model: str
    model_config_id: UUID | None  # null: usage of a model the registry does not know
    tier: str
    cost_usd: MoneyOut
    tokens: int


class TrendPointOut(BaseModel):
    day: date
    cost_usd: MoneyOut


class ProjectCostOut(BaseModel):
    spent_usd: MoneyOut
    reserved_usd: MoneyOut
    budget: CostBudgetOut
    estimate: None = Field(
        default=None, description="Plan-time estimates arrive with runs (07 §11.4, P3/P4)."
    )
    tokens: CostTokensOut
    cache: CostCacheOut
    failed_requests: FailedRequestsOut
    by_agent_role: list[RoleCostOut]
    by_model: list[ModelCostOut]
    per_unit: None = Field(
        default=None, description="Cost per task/requirement arrives with runs (07 §11.2, P3)."
    )
    trend: list[TrendPointOut]


def _totals(totals: usage.Totals) -> UsageTotalsOut:
    return UsageTotalsOut(
        calls=totals.calls,
        failed_calls=totals.failed_calls,
        input_tokens=totals.input_tokens,
        output_tokens=totals.output_tokens,
        cache_read_input_tokens=totals.cache_read_input_tokens,
        cache_write_input_tokens=totals.cache_write_input_tokens,
        cost_usd=totals.cost_usd,
        failed_cost_usd=totals.failed_cost_usd,
        cache_hit_ratio=totals.cache_hit_ratio,
    )


def _report(report: usage.UsageReport) -> UsageReportOut:
    return UsageReportOut(
        group_by=report.group_by,
        from_date=report.start,
        to_date=report.end,
        groups=[
            UsageGroupOut(key=g.key, label=g.label, **_totals(g.totals).model_dump())
            for g in report.groups
        ],
        totals=_totals(report.totals),
    )


@router.get(
    "/projects/{project_id}/usage",
    response_model=UsageReportOut,
    response_model_by_alias=True,
)
async def get_project_usage(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    group_by: Literal["model", "agent_role", "task", "tier", "day"] = "model",
    start: FromQuery = None,
    end: ToQuery = None,
    run_id: UUID | None = None,
) -> UsageReportOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        report = await usage.project_usage(
            db,
            user_id=principal.user_id,
            project_id=project_id,
            group_by=group_by,
            start=start,
            end=end,
            run_id=run_id,
        )
        return _report(report)


@router.get("/projects/{project_id}/cost", response_model=ProjectCostOut)
async def get_project_cost(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ProjectCostOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        summary = await usage.project_cost(db, user_id=principal.user_id, project_id=project_id)
    row = summary.budget.row
    totals = summary.totals
    remaining = row.remaining_usd
    return ProjectCostOut(
        spent_usd=row.spent_usd,
        reserved_usd=row.reserved_usd,
        budget=CostBudgetOut(
            limit_usd=row.limit_usd,
            remaining_usd=max(remaining, Decimal(0)) if remaining is not None else None,
            policy=row.policy,
            warn_threshold_pct=row.warn_threshold_pct,
            last_warned_pct=row.last_warned_pct,
        ),
        tokens=CostTokensOut(
            input=totals.input_tokens,
            output=totals.output_tokens,
            cache_read=totals.cache_read_input_tokens,
            cache_write=totals.cache_write_input_tokens,
        ),
        cache=CostCacheOut(
            hit_ratio=totals.cache_hit_ratio, estimated_savings_usd=summary.savings_usd
        ),
        failed_requests=FailedRequestsOut(
            calls=totals.failed_calls, cost_usd=totals.failed_cost_usd
        ),
        by_agent_role=[
            RoleCostOut(
                agent_role=g.key or "",
                cost_usd=g.totals.cost_usd,
                tokens=g.totals.total_input_tokens + g.totals.output_tokens,
            )
            for g in summary.by_agent_role
        ],
        by_model=[
            ModelCostOut(
                model=m.model,
                model_config_id=m.model_config_id,
                tier=m.tier,
                cost_usd=m.cost_usd,
                tokens=m.tokens,
            )
            for m in summary.by_model
        ],
        trend=[TrendPointOut(day=day, cost_usd=cost) for day, cost in summary.trend],
    )


@router.get("/orgs/{org_id}/usage", response_model=UsageReportOut, response_model_by_alias=True)
async def get_org_usage(
    org_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    group_by: Literal["model", "agent_role", "tier", "day", "project"] = "project",
    start: FromQuery = None,
    end: ToQuery = None,
) -> UsageReportOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        report = await usage.org_usage(
            db, user_id=principal.user_id, org_id=org_id, group_by=group_by, start=start, end=end
        )
        return _report(report)


# --- organization dashboard (13 §2.4) -----------------------------------------------------------


class DashboardProjects(BaseModel):
    total: int
    active: int
    completed: int
    failed: int
    paused: int


class DashboardAgents(BaseModel):
    running: int


class DashboardExecutions(BaseModel):
    failed: int
    window: str


class DashboardTokens(BaseModel):
    input: int
    output: int
    cache_read: int
    window: str


class DashboardCost(BaseModel):
    window_usd: MoneyOut
    month_to_date_usd: MoneyOut
    org_budget_limit_usd: MoneyOut | None


class DashboardRate(BaseModel):
    value: float | None
    definition: str
    window: str
    sample: int


class DashboardProjectRef(BaseModel):
    id: UUID
    name: str


class DashboardActivity(BaseModel):
    id: int
    type: str
    project: DashboardProjectRef
    summary: str
    created_at: datetime


class DashboardProject(BaseModel):
    id: UUID
    name: str
    mode: str
    status: str
    last_activity_at: datetime


class OrgDashboardOut(BaseModel):
    projects: DashboardProjects
    agents: DashboardAgents
    executions: DashboardExecutions
    tokens: DashboardTokens | None
    cost: DashboardCost | None
    success_rate: DashboardRate
    build_success_rate: DashboardRate
    test_pass_rate: DashboardRate
    recent_activity: list[DashboardActivity]
    recent_projects: list[DashboardProject]


@router.get("/orgs/{org_id}/dashboard", response_model=OrgDashboardOut)
async def get_org_dashboard(
    org_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    window: Literal["7d", "30d", "90d"] = "30d",
) -> OrgDashboardOut:
    """KPIs over the projects the caller can see. ``tokens`` and ``cost`` are null without
    ``org:view_costs``; a rate with no data behind it has ``value: null``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        d = await dashboard.org_dashboard(
            db, user_id=principal.user_id, org_id=org_id, window=window
        )
    return OrgDashboardOut(
        projects=DashboardProjects(**d.projects),
        agents=DashboardAgents(running=d.agents_running),
        executions=DashboardExecutions(failed=d.executions_failed, window=d.window),
        tokens=DashboardTokens(**d.tokens, window=d.window) if d.tokens is not None else None,
        cost=DashboardCost(**d.cost) if d.cost is not None else None,  # type: ignore[arg-type]
        success_rate=DashboardRate(**asdict(d.success_rate)),
        build_success_rate=DashboardRate(**asdict(d.build_success_rate)),
        test_pass_rate=DashboardRate(**asdict(d.test_pass_rate)),
        recent_activity=[DashboardActivity(**a) for a in d.recent_activity],
        recent_projects=[DashboardProject(**p) for p in d.recent_projects],
    )


class GateStatOut(BaseModel):
    gate_type: str
    ran: int = Field(description="Results that passed, warned, failed or errored (not_run apart)")
    passed: int
    warned: int
    failed: int
    errored: int
    not_run: int
    pass_rate: float | None = Field(description="(passed + warned) / ran; null when none ran")
    first_try_ran: int
    first_try_pass_rate: float | None = Field(
        description="The same at attempt 1: a task's first attempt, a checkpoint before any "
        "debugging cycle"
    )


class GateDayOut(BaseModel):
    day: date
    ran: int
    passed: int
    pass_rate: float | None


class GateStatsOut(BaseModel):
    window: Literal["7d", "30d", "90d"]
    projects: int
    ran: int
    pass_rate: float | None
    first_try_pass_rate: float | None
    gates: list[GateStatOut]
    daily: list[GateDayOut]
    false_passes: int = Field(
        description="SM-07: recorded passes the false-pass audit finds without their evidence"
    )


@router.get("/orgs/{org_id}/gate-stats", response_model=GateStatsOut)
async def get_gate_stats(
    org_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    window: Literal["7d", "30d", "90d"] = "30d",
    project_id: UUID | None = None,
) -> GateStatsOut:
    """Gate pass rates over the projects the caller can see (E8.5), or one of them: per gate
    type, first time and in all, by day, and the false-pass count (SM-07)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await gate_stats.org_gate_stats(
            db, user_id=principal.user_id, org_id=org_id, window=window, project_id=project_id
        )
    return GateStatsOut(
        window=window,
        projects=found.projects,
        ran=found.ran,
        pass_rate=found.pass_rate,
        first_try_pass_rate=found.first_try_pass_rate,
        gates=[GateStatOut(**asdict(g)) for g in found.gates],
        daily=[GateDayOut(**asdict(d)) for d in found.daily],
        false_passes=found.false_passes,
    )
