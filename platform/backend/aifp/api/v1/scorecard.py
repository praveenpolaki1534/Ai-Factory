"""The production readiness scorecard of a project's current checkpoint (``project:view_code``).

- ``GET /projects/{id}/scorecard``: ``ready`` with the scorecard of the checkpoint's commit;
  ``pending`` while the worker computes it (the request queued it); ``unavailable`` before the
  project has a checkpoint. Ten areas of deterministic checks (``aifp.scorecard.assess``), each
  with the files and lines that decided it, never a file's content. ``readiness`` is the state
  of the automatic loop that raises a delivery to ``target`` (:mod:`aifp.orchestrator.readiness`).
- ``POST /projects/{id}/readiness``: start that loop for the current version now
  (``project:start_run``), for a project delivered before the loop existed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import ObjectStore
from aifp.iam.policy import ProjectPermission
from aifp.exports import release_report
from aifp.orchestrator import readiness, release
from aifp.projects.service import load_access, require
from aifp.scorecard import service

router = APIRouter(tags=["scorecard"])


class EvidenceOut(BaseModel):
    file: str
    line: int | None = None


class CheckOut(BaseModel):
    id: str
    label: str
    weight: int
    status: Literal["pass", "warn", "fail"]
    detail: str
    fix: str = Field(description="How to fix it; empty when the check passed")
    evidence: list[EvidenceOut]


class AreaOut(BaseModel):
    key: str
    label: str
    score: float = Field(ge=0, le=10)
    checks: list[CheckOut]


class RoundOut(BaseModel):
    round: int = Field(description="0: the delivered version; n: after the n-th fix round")
    run_no: int | None = None
    version_no: int | None = None
    score: float
    scored_at: datetime | None = None


class ReadinessOut(BaseModel):
    """The automatic loop that raises a delivered version to the target (04 §10.8)."""

    status: Literal[
        "queued",
        "scoring",
        "fixing",
        "met",
        "exhausted",
        "stalled",
        "failed",
        "budget",
        "busy",
        "off",
    ]
    reason: str | None = None
    target: float
    max_rounds: int
    round: int = Field(default=0, description="Fix rounds started so far")
    fix_run_no: int | None = Field(default=None, description="The fix run going on, if any")
    rounds: list[RoundOut] = Field(default_factory=list)
    updated_at: datetime | None = None


class ScorecardOut(BaseModel):
    status: Literal["ready", "pending", "unavailable"]
    reason: str | None = None
    commit_sha: str | None = None
    version_no: int | None = None
    computed_at: datetime | None = None
    overall: float | None = Field(default=None, ge=0, le=10)
    counts: dict[str, int] = Field(default_factory=dict)
    areas: list[AreaOut] = Field(default_factory=list)
    target: float = Field(
        default=readiness.DEFAULT_TARGET, description="The score a delivery is raised to"
    )
    readiness: ReadinessOut | None = None


def _readiness(state: dict[str, Any] | None) -> ReadinessOut | None:
    if state is None:
        return None
    try:
        return ReadinessOut.model_validate(
            {
                **state,
                "rounds": [r for r in state.get("rounds") or [] if isinstance(r, dict)],
            }
        )
    except ValidationError:
        return None  # a state written by another version of the loop: not shown


@router.post(
    "/projects/{project_id}/readiness",
    response_model=ReadinessOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_readiness(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ReadinessOut:
    """Score the current version and fix it up to the target, round by round, without asking
    (``project:start_run``). Refused while a run is going on."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        await readiness.start(db, access, user_id=principal.user_id)
        settings = readiness.settings_of(access.project.settings)
    return ReadinessOut(status="queued", target=settings.target, max_rounds=settings.max_rounds)


@router.get("/projects/{project_id}/scorecard", response_model=ScorecardOut)
async def get_scorecard(
    project_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> ScorecardOut:
    store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        org_id = access.project.organization_id
        target = readiness.settings_of(access.project.settings).target
        loop = _readiness(await readiness.load_state(store, org_id, project_id))
        row = (
            await db.execute(
                text(
                    "SELECT v.commit_sha, v.version_no FROM projects p JOIN project_versions v "
                    "ON v.id = p.current_version_id WHERE p.id = :p"
                ),
                {"p": project_id},
            )
        ).one_or_none()
        if row is None:
            return ScorecardOut(
                status="unavailable",
                reason="The scorecard is computed from a validated checkpoint; the project has "
                "none yet",
                target=target,
                readiness=loop,
            )
        commit = str(row.commit_sha).strip()
        card = await service.stored(store, org_id, project_id, commit)
        if card is None:
            await service.request(db, org_id, project_id, commit)
            return ScorecardOut(
                status="pending",
                commit_sha=commit,
                version_no=row.version_no,
                target=target,
                readiness=loop,
            )
    return ScorecardOut(
        status="ready",
        commit_sha=commit,
        version_no=row.version_no,
        computed_at=card.get("computed_at"),
        overall=card.get("overall"),
        counts=card.get("counts") or {},
        areas=card.get("areas") or [],
        target=target,
        readiness=loop,
    )


class ReleaseReportOut(BaseModel):
    """The release report of the project's current version (``delivery/RELEASE_REPORT.md`` of
    its export): the verdict the evidence supports and everything it was computed from."""

    status: Literal["available", "unavailable"]
    reason: str | None = None
    commit_sha: str | None = None
    version_no: int | None = None
    verdict: str | None = None
    markdown: str | None = None
    report: dict[str, Any] | None = None


@router.get("/projects/{project_id}/release-report", response_model=ReleaseReportOut)
async def get_release_report(
    project_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> ReleaseReportOut:
    """The report recorded when the current version's final checkpoint ran
    (``project:view_code``). Unavailable, with the reason, for a project without a validated
    version and for a version validated before reports were recorded."""
    store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        org_id = access.project.organization_id
        row = (
            await db.execute(
                text(
                    "SELECT v.commit_sha, v.version_no FROM projects p JOIN project_versions v "
                    "ON v.id = p.current_version_id WHERE p.id = :p"
                ),
                {"p": project_id},
            )
        ).one_or_none()
    if row is None:
        return ReleaseReportOut(
            status="unavailable",
            reason="The release report is written at a final checkpoint; the project has no "
            "validated version yet",
        )
    commit = str(row.commit_sha).strip()
    report = await release.stored(store, org_id, project_id, commit)
    if report is None:
        return ReleaseReportOut(
            status="unavailable",
            reason="No release report was recorded for this version",
            commit_sha=commit,
            version_no=row.version_no,
        )
    verdict = report.get("verdict")
    return ReleaseReportOut(
        status="available",
        commit_sha=commit,
        version_no=row.version_no,
        verdict=str(verdict.get("label")) if isinstance(verdict, dict) else None,
        markdown=release_report.markdown(report),
        report=report,
    )
