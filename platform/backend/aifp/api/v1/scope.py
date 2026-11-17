"""Product scope routes: propose the whole product from the PRD, review it, approve features.

- ``GET  /projects/{id}/scope``: the latest proposal with its features and, per release, the
  selected features with rough tasks and cost (``project:view``).
- ``POST /projects/{id}/scope/propose``: start a new proposal; the scope analyst runs in a
  worker (``project:manage_sources``). An open proposal is returned instead of a second one.
- ``POST /projects/{id}/scope/{scope_id}/approve``: the person's choices (selected, priority,
  release per feature); selected features become confirmed requirements.

A build of release ``n`` is started with ``POST /projects/{id}/execute`` and
``options.release = n`` (:mod:`aifp.api.v1.runs`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import Field

from aifp.agents import scope as analyst
from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel, ResponseModel
from aifp.core.db import tenant_transaction
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require
from aifp.requirements import scope as service

router = APIRouter(tags=["scope"])


class ScopeItemOut(ResponseModel):
    id: UUID
    position: int
    module_key: str
    title: str
    story: str
    description: str
    roles: list[str]
    acceptance: list[str]
    tier: Literal["prd", "standard", "extra"]
    priority: str
    size: Literal["S", "M", "L"]
    rationale: str
    sources: int
    selected: bool
    release_no: int
    requirement_id: UUID | None


class ScopeOut(ResponseModel):
    id: UUID | None
    version: int | None
    status: str | None
    domain: str | None
    summary: str | None
    roles: list[dict[str, Any]]
    modules: list[dict[str, Any]]
    error: str | None
    cost_usd: str | None
    approved_at: datetime | None
    created_at: datetime | None
    items: list[ScopeItemOut]
    releases: dict[str, dict[str, Any]]


class ChoiceIn(RequestModel):
    id: UUID
    selected: bool
    priority: Literal["must", "should", "could", "wont"] | None = None
    release_no: int | None = Field(default=None, ge=1, le=service.MAX_RELEASE)


class ApproveIn(RequestModel):
    items: list[ChoiceIn] = Field(max_length=500)


_EMPTY = ScopeOut(
    id=None,
    version=None,
    status=None,
    domain=None,
    summary=None,
    roles=[],
    modules=[],
    error=None,
    cost_usd=None,
    approved_at=None,
    created_at=None,
    items=[],
    releases={},
)


def _out(scope: service.Scope | None) -> ScopeOut:
    if scope is None:
        return _EMPTY
    return ScopeOut(
        id=scope.id,
        version=scope.version,
        status=scope.status,
        domain=scope.domain,
        summary=scope.summary,
        roles=scope.roles,
        modules=scope.modules,
        error=scope.error,
        cost_usd=scope.cost_usd,
        approved_at=scope.approved_at,
        created_at=scope.created_at,
        items=[
            ScopeItemOut(
                id=i.id,
                position=i.position,
                module_key=i.module_key,
                title=i.title,
                story=i.story,
                description=i.description,
                roles=i.roles,
                acceptance=i.acceptance,
                tier=i.tier,  # type: ignore[arg-type]
                priority=i.priority,
                size=i.size,  # type: ignore[arg-type]
                rationale=i.rationale,
                sources=len(i.source_refs),
                selected=i.selected,
                release_no=i.release_no,
                requirement_id=i.requirement_id,
            )
            for i in scope.items
        ],
        releases=service.totals(scope.items),
    )


@router.get("/projects/{project_id}/scope", response_model=ScopeOut)
async def get_scope(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return _out(await service.latest(db, project_id))


@router.post(
    "/projects/{project_id}/scope/propose",
    response_model=ScopeOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def propose_scope(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        scope = await service.start(db, access, user_id=principal.user_id)
        if scope.status == "proposing":
            await analyst.request(
                db, organization_id=access.project.organization_id, scope_id=scope.id
            )
        return _out(scope)


@router.post("/projects/{project_id}/scope/{scope_id}/approve", response_model=ScopeOut)
async def approve_scope(
    project_id: UUID, scope_id: UUID, body: ApproveIn, db: DbDep, principal: PrincipalDep
) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        choices = [service.Choice(c.id, c.selected, c.priority, c.release_no) for c in body.items]
        return _out(await service.approve(db, access, scope_id, choices, user_id=principal.user_id))


__all__ = ["router"]
