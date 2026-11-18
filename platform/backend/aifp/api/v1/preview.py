"""Live preview (13 §2.18, 08 Part D).

- ``GET /preview`` (``project:view_preview``): the project's preview: its sandbox and one
  entry per service. ``{sandbox: null, sessions: []}`` when none was ever started.
- ``POST /preview/start`` (``project:control_preview``) → ``202``: preview the project's current
  checkpoint. A preview that is already starting or running is returned as it is. ``409`` when
  the project has no checkpoint, or the organization already runs three previews.
- ``POST /preview/stop`` → ``202``; ``POST /preview/restart`` (``{service}`` or all) → ``202``,
  ``409 preview_not_running`` when there is nothing to restart.

A worker starts and stops the services; these routes record the request and answer with the
state as it is now. A service entry's ``id`` is ``<preview id>--<service>``, the form of its
host name on the preview domain.

Not served yet: ``POST /preview/{preview_id}/url``. The exchange URL needs the preview gateway
(09 SC-35), so ``url`` is ``null`` and the application cannot be opened from a browser yet.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.iam.policy import ProjectPermission
from aifp.preview import service
from aifp.projects.service import load_access, require

router = APIRouter(tags=["preview"])

PreviewStatus = Literal["starting", "ready", "error", "stopped", "expired"]


class PreviewSandboxOut(BaseModel):
    id: UUID | None  # null until a worker has provisioned it
    status: str
    image: str | None


class SignInOut(BaseModel):
    """The account the app seeds from its own example settings (``.env.example``): placeholder
    values of the repository, shown so a person can sign in to the preview."""

    email: str
    password: str


class PreviewSessionOut(BaseModel):
    id: str
    service_name: str
    status: str
    container_port: int
    url: str | None
    error: str | None  # why the service did not start, with the end of its output
    sign_in: SignInOut | None = None


class PreviewOut(BaseModel):
    preview_id: str | None
    status: PreviewStatus | None
    commit_sha: str | None
    stop_reason: str | None
    error: str | None
    expires_at: datetime | None
    created_at: datetime | None
    sandbox: PreviewSandboxOut | None
    sessions: list[PreviewSessionOut]


class StartIn(RequestModel):
    # head: the project's checkpoint. run: what the active build has merged so far, with an
    # overlay of the work still in progress (falls back to the checkpoint without one).
    ref: Literal["head", "run"] = "head"
    services: None = None  # every service the stack declares; a subset is not supported yet


class RestartIn(RequestModel):
    service: Literal["backend", "frontend"] | None = None


_NONE = PreviewOut(
    preview_id=None,
    status=None,
    commit_sha=None,
    stop_reason=None,
    error=None,
    expires_at=None,
    created_at=None,
    sandbox=None,
    sessions=[],
)


def _sign_in(value: object) -> SignInOut | None:
    if isinstance(value, dict) and isinstance(value.get("email"), str):
        return SignInOut(email=value["email"], password=str(value.get("password") or ""))
    return None


async def _out(db: DbDep, row: service.PreviewRow | None) -> PreviewOut:
    if row is None:
        return _NONE
    sandbox: PreviewSandboxOut
    found: Any = None
    if row.sandbox_id is not None:
        found = (
            await db.execute(
                text("SELECT status, image FROM sandbox_environments WHERE id = :id"),
                {"id": row.sandbox_id},
            )
        ).one_or_none()
    if found is not None:
        sandbox = PreviewSandboxOut(id=row.sandbox_id, status=found.status, image=found.image)
    else:
        waiting = "provisioning" if row.status == "starting" else row.status
        sandbox = PreviewSandboxOut(id=None, status=waiting, image=None)
    over = row.status in {"stopped", "expired"}
    return PreviewOut(
        preview_id=row.public_id,
        status=row.status,  # type: ignore[arg-type]
        commit_sha=row.commit_sha,
        stop_reason=row.stop_reason,
        error=str(row.error.get("message")) if row.error else None,
        expires_at=row.expires_at,
        created_at=row.created_at,
        sandbox=sandbox,
        sessions=[
            PreviewSessionOut(
                id=f"{row.public_id}--{s.get('name')}",
                service_name=str(s.get("name")),
                status="stopped" if over else str(s.get("status")),
                container_port=int(s.get("port") or 0),
                url=None,
                error=str(s["error"]) if s.get("error") else None,
                sign_in=_sign_in(s.get("sign_in")),
            )
            for s in row.services
        ],
    )


@router.get("/projects/{project_id}/preview", response_model=PreviewOut)
async def get_preview(project_id: UUID, db: DbDep, principal: PrincipalDep) -> PreviewOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_PREVIEW)
        return await _out(db, await service.current(db, project_id))


@router.post(
    "/projects/{project_id}/preview/start",
    response_model=PreviewOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_preview(
    project_id: UUID, db: DbDep, principal: PrincipalDep, body: StartIn | None = None
) -> PreviewOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        ref = body.ref if body is not None else "head"
        row, _ = await service.request_start(db, access, user_id=principal.user_id, ref=ref)
        return await _out(db, row)


@router.post(
    "/projects/{project_id}/preview/stop",
    response_model=PreviewOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def stop_preview(project_id: UUID, db: DbDep, principal: PrincipalDep) -> PreviewOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        return await _out(db, await service.request_stop(db, access))


@router.post(
    "/projects/{project_id}/preview/restart",
    response_model=PreviewOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def restart_preview(
    project_id: UUID, db: DbDep, principal: PrincipalDep, body: RestartIn | None = None
) -> PreviewOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        wanted = body.service if body is not None else None
        return await _out(db, await service.request_restart(db, access, service=wanted))


__all__ = ["require", "router"]
