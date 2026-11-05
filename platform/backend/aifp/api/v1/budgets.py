"""/api/v1/projects/{project_id}/budget and /orgs/{org_id}/budget (13 §2.21, 07 §7).

A budget row is created with the 07 §7.1 defaults the first time it is read or used: project
USD 25 with ``pause_for_approval``; organization monthly, no limit, ``stop``. Money is a decimal
string with six places. Usage and cost reports (``/usage``, ``/cost``) arrive with the analytics
slice (E2.10).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Response
from pydantic import BaseModel, Field

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.etag import etag_for, require_if_match
from aifp.api.v1.registry import Money, MoneyOut
from aifp.api.v1.schemas import RequestModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.llm import budget

router = APIRouter(tags=["budgets"])

Policy = Literal["stop", "pause_for_approval", "downgrade_tier"]


class BudgetOut(BaseModel):
    id: UUID
    scope: Literal["organization", "project", "run", "task"]
    period: Literal["monthly", "lifetime"]
    period_start: date | None
    limit_usd: MoneyOut | None
    limit_tokens: int | None
    policy: Policy
    warn_threshold_pct: int
    spent_usd: MoneyOut
    reserved_usd: MoneyOut
    remaining_usd: MoneyOut | None
    spent_tokens: int
    reserved_tokens: int
    last_warned_pct: int | None
    exhausted_at: Timestamp | None
    updated_at: Timestamp


class ProjectBudgetIn(RequestModel):
    limit_usd: Money | None = None
    limit_tokens: int | None = Field(default=None, ge=0)
    policy: Policy | None = None
    warn_threshold_pct: int | None = Field(default=None, ge=1, le=100)


class OrgBudgetIn(RequestModel):
    limit_usd: Money | None = None
    policy: Policy | None = None
    warn_threshold_pct: int | None = Field(default=None, ge=1, le=100)


def _out(snapshot: budget.BudgetSnapshot) -> BudgetOut:
    row = snapshot.row
    remaining = row.remaining_usd
    return BudgetOut(
        id=row.id,
        scope=row.scope_type,  # type: ignore[arg-type]
        period=snapshot.period,  # type: ignore[arg-type]
        period_start=snapshot.period_start,
        limit_usd=row.limit_usd,
        limit_tokens=row.limit_tokens,
        policy=row.policy,
        warn_threshold_pct=row.warn_threshold_pct,
        spent_usd=row.spent_usd,
        reserved_usd=row.reserved_usd,
        remaining_usd=max(remaining, Decimal(0)) if remaining is not None else None,
        spent_tokens=row.spent_tokens,
        reserved_tokens=row.reserved_tokens,
        last_warned_pct=row.last_warned_pct,
        exhausted_at=row.exhausted_at,
        updated_at=snapshot.updated_at,
    )


def _changes(body: ProjectBudgetIn | OrgBudgetIn) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key in body.model_fields_set:
        value = getattr(body, key)
        if value is None and key in {"policy", "warn_threshold_pct"}:
            continue  # not nullable; limits may be cleared with null
        changes[key] = value
    return changes


@router.get("/projects/{project_id}/budget", response_model=BudgetOut)
async def get_project_budget(
    project_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> BudgetOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        snapshot = await budget.project_budget(db, user_id=principal.user_id, project_id=project_id)
        response.headers["ETag"] = etag_for(snapshot.row.id, snapshot.updated_at)
        return _out(snapshot)


@router.put("/projects/{project_id}/budget", response_model=BudgetOut)
async def put_project_budget(
    project_id: UUID,
    body: ProjectBudgetIn,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> BudgetOut:
    def check(snapshot: budget.BudgetSnapshot) -> None:
        require_if_match(if_match, etag_for(snapshot.row.id, snapshot.updated_at))

    async with tenant_transaction(db, user_id=principal.user_id):
        snapshot = await budget.update_project_budget(
            db,
            user_id=principal.user_id,
            project_id=project_id,
            changes=_changes(body),
            meta=meta,
            precondition=check,
        )
        response.headers["ETag"] = etag_for(snapshot.row.id, snapshot.updated_at)
        return _out(snapshot)


@router.get("/orgs/{org_id}/budget", response_model=BudgetOut)
async def get_org_budget(org_id: UUID, db: DbDep, principal: PrincipalDep) -> BudgetOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        return _out(await budget.org_budget(db, user_id=principal.user_id, org_id=org_id))


@router.put("/orgs/{org_id}/budget", response_model=BudgetOut)
async def put_org_budget(
    org_id: UUID, body: OrgBudgetIn, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> BudgetOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        snapshot = await budget.update_org_budget(
            db, user_id=principal.user_id, org_id=org_id, changes=_changes(body), meta=meta
        )
        return _out(snapshot)
