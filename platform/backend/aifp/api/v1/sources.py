"""Sources and repository import (13 §2.8).

- ``POST /repository/upload`` (``project:manage_sources``): one ZIP as multipart ``file`` →
  ``202`` with the source, ``importing``. A worker unpacks it into the project's repository as
  the ``aif/baseline`` checkpoint. ``409`` when the project already has sources, runs or a
  checkpoint; ``413`` beyond the archive limit; ``422 upload_rejected`` for anything that is not
  a safe ZIP (09 SC-25).
- ``GET /sources``, ``GET /sources/{source_id}`` (``project:view``): the import's status, its
  commit and its baseline version, or why it failed. ``secret_scan`` reports credentials found
  in the imported files (paths and rule names only); they do not stop the import.

- ``POST /repository`` (``project:manage_sources``, P5): ``{url, ref?, auth?}`` → ``202`` with the
  source, ``importing``. The URL is checked (09 SC-29: https, no credentials, an allowed host
  name); ``422 git_url_rejected`` otherwise. A token (``auth.kind = token_transient``) is used
  for this clone only: sealed for the worker into the import job and deleted from it once used,
  never stored on the source (SC-31). Served only when the worker clones through the
  sandbox-runner with its egress proxy (``AIFP_SANDBOX_BACKEND=runner``,
  ``AIFP_SANDBOX_EGRESS=true``): the clone never runs on a worker host (SC-30).
"""

from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text

from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SettingsDep
from aifp.api.idempotency import IdempotencyKeyHeader, replayed
from aifp.api.uploads import receive_multipart
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, not_found, problem
from aifp.core.objectstore import ObjectStore
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.documents.sniff import MIB, ArchiveLimits
from aifp.iam import idempotency
from aifp.iam.policy import OrgPermission, ProjectPermission
from aifp.iam.service import require_org
from aifp.projects.service import load_access, require
from aifp.sources import branches, git, push, service

router = APIRouter(tags=["sources"])
git_router = APIRouter(tags=["sources"])

SourceKind = Literal["git", "zip", "upload", "generated"]
SourceStatus = Literal["pending", "importing", "imported", "failed", "rejected"]


class SourceOut(BaseModel):
    id: UUID
    kind: SourceKind
    provider: str | None
    repo_url: str | None
    requested_ref: str | None
    resolved_commit_sha: str | None
    auth_kind: str
    size_bytes: int | None
    file_count: int | None
    status: SourceStatus
    error: dict[str, Any] | None
    baseline_version_id: UUID | None
    # Credentials found in the imported files: paths and rule names, never values.
    secret_scan: dict[str, Any] | None
    imported_at: datetime | None
    created_by: UUID | None
    created_at: datetime


class SourceListOut(BaseModel):
    items: list[SourceOut]


def _out(row: service.SourceRow) -> SourceOut:
    return SourceOut(**{name: getattr(row, name) for name in SourceOut.model_fields})


@router.post(
    "/projects/{project_id}/repository/upload",
    response_model=SourceOut,
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_repository(
    project_id: UUID,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> SourceOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.MANAGE_SOURCES)
    limits = ArchiveLimits(
        max_entries=settings.archive_max_entries,
        max_uncompressed=settings.archive_max_uncompressed_mb * MIB,
        max_ratio=settings.archive_max_ratio,
        max_compressed=settings.archive_max_mb * MIB,
    )
    store: ObjectStore = request.app.state.object_store
    with tempfile.TemporaryDirectory(prefix="aifp-source-") as tmp:
        form = await receive_multipart(
            request,
            Path(tmp),
            file_field="file",
            max_files=1,
            max_file_bytes=limits.max_compressed,
            max_total_bytes=limits.max_compressed + MIB,
        )
        if len(form.files) != 1:
            raise problem(ProblemCode.VALIDATION_FAILED, 422, "Send one ZIP as the 'file' part")
        async with tenant_transaction(db, user_id=principal.user_id):
            access = await load_access(db, user_id=principal.user_id, project_id=project_id)
            source = await service.create_upload(
                db,
                access,
                user_id=principal.user_id,
                received=form.files[0],
                store=store,
                limits=limits,
                meta=meta,
            )
    response.headers["Location"] = f"/api/v1/projects/{project_id}/sources/{source.id}"
    return _out(source)


class GitAuthIn(RequestModel):
    kind: Literal["token_transient"] = "token_transient"
    token: SecretStr = Field(min_length=1, max_length=1000)
    # Bitbucket app passwords need the account name; GitHub and GitLab tokens take any.
    username: str | None = Field(default=None, min_length=1, max_length=200)


class GitImportIn(RequestModel):
    url: str = Field(min_length=1, max_length=2000)
    ref: str | None = Field(default=None, max_length=200)
    auth: GitAuthIn | None = None


class BranchesIn(RequestModel):
    """A repository whose branches to list before importing it; ``token`` is used for this
    request only (09 SC-31) and never stored."""

    url: str = Field(min_length=1, max_length=2000)
    token: SecretStr | None = Field(default=None, max_length=4096)


class BranchesOut(BaseModel):
    provider: str
    default_branch: str | None
    branches: list[str]
    truncated: bool = Field(description="True when the host has more than were listed")


@git_router.post("/orgs/{org_id}/git/branches", response_model=BranchesOut)
async def list_branches(
    org_id: UUID,
    body: BranchesIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
) -> BranchesOut:
    """The branches of a GitHub, GitLab or Bitbucket repository, the default first, for the
    import form (17 §4, E6). Anyone who may create projects in the organization may ask."""
    async with tenant_transaction(db, user_id=principal.user_id):
        await require_org(db, principal.user_id, org_id, OrgPermission.CREATE_PROJECT)
    limiter: TokenBucketLimiter = request.app.state.branch_limiter
    decision = limiter.hit(str(principal.user_id))
    if not decision.allowed:
        raise problem(
            ProblemCode.RATE_LIMITED,
            429,
            f"Too many branch lists; try again in {decision.retry_after_s} s",
        )
    try:
        repo = git.validate_url(body.url, settings.git_allowed_hosts)
    except git.GitUrlRejectedError as exc:
        raise problem(ProblemCode.GIT_URL_REJECTED, 422, str(exc)) from exc
    token = body.token.get_secret_value() if body.token is not None else None
    try:
        found = await branches.list_branches(
            repo, token or None, transport=getattr(request.app.state, "git_api_transport", None)
        )
    except branches.BranchesUnavailableError as exc:
        raise problem(ProblemCode.GIT_URL_REJECTED, 422, str(exc)) from exc
    finally:
        token = None
    return BranchesOut(
        provider=repo.provider,
        default_branch=found.default,
        branches=found.names,
        truncated=found.truncated,
    )


@git_router.post(
    "/projects/{project_id}/repository",
    response_model=SourceOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def import_repository(
    project_id: UUID,
    body: GitImportIn,
    request: Request,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> SourceOut | JSONResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        # A repeated request (13 §1.7) gets the first one's answer. The token never enters the
        # stored request hash: only whether one was given.
        held = await idempotency.claim(
            db,
            user_id=principal.user_id,
            organization_id=access.project.organization_id,
            key=idempotency_key,
            method_path=f"POST /api/v1/projects/{project_id}/repository",
            body=_git_request(body),
        )
        if isinstance(held, idempotency.Stored):
            location = f"/api/v1/projects/{project_id}/sources/{held.body['id']}"
            return replayed(held, {"Location": location})
        created = await service.create_git_import(
            db,
            access,
            user_id=principal.user_id,
            url=body.url,
            ref=body.ref,
            username=body.auth.username if body.auth else None,
            token=body.auth.token.get_secret_value() if body.auth else None,
            sealer=request.app.state.sealer,
            allowed_hosts=settings.git_allowed_hosts,
            meta=meta,
        )
        out = _out(created)
        await idempotency.store(db, held, status=202, body=out.model_dump(mode="json"))
    response.headers["Location"] = f"/api/v1/projects/{project_id}/sources/{created.id}"
    return out


def _git_request(body: GitImportIn) -> bytes:
    request = {
        "url": body.url,
        "ref": body.ref,
        "username": body.auth.username if body.auth else None,
        "token": body.auth is not None,
    }
    return json.dumps(request, sort_keys=True).encode()


@router.get("/projects/{project_id}/sources", response_model=SourceListOut)
async def list_sources(project_id: UUID, db: DbDep, principal: PrincipalDep) -> SourceListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return SourceListOut(
            items=[_out(row) for row in await service.list_sources(db, project_id)]
        )


@router.get("/projects/{project_id}/sources/{source_id}", response_model=SourceOut)
async def get_source(
    project_id: UUID, source_id: UUID, db: DbDep, principal: PrincipalDep
) -> SourceOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        row = await service.get_source(db, project_id, source_id)
    if row is None:
        raise not_found()
    return _out(row)


# --- Pushing a delivered feature back to the source repository (17 §5.4, E4) ------------------


class PushIn(RequestModel):
    """A new branch of the repository the application was imported from. ``token`` must be able
    to write to it; it is used for this push only and never stored (09 SC-31)."""

    branch: str | None = Field(
        default=None, min_length=1, max_length=200, description="Default ai-factory/feature-<n>"
    )
    username: str | None = Field(default=None, max_length=200)
    token: SecretStr = Field(min_length=1, max_length=4096)
    include_context: bool = Field(
        default=False, description="Push .ai-factory/ (the knowledge base, plans) as well"
    )
    onto: Literal["imported", "latest"] = Field(
        default="imported",
        description="The commit the branch starts from: the one the application was imported "
        "from, or the latest of its branch, with the change merged three-way (E10)",
    )


class PushOut(BaseModel):
    status: Literal["none", "queued", "pushing", "pushed", "failed"]
    branch: str | None = None
    repository: str | None = None
    commit: str | None = None
    compare_url: str | None = Field(
        default=None, description="Where the provider opens a pull or merge request"
    )
    error: str | None = None
    include_context: bool = False
    onto: Literal["imported", "latest"] = "imported"
    requested_at: datetime | None = None
    finished_at: datetime | None = None


def _push_out(push: dict[str, Any] | None) -> PushOut:
    data = push or {}
    known = {k: data[k] for k in PushOut.model_fields if data.get(k) is not None}
    return PushOut.model_validate({**known, "status": data.get("status") or "none"})


@router.post(
    "/projects/{project_id}/runs/{run_id}/push",
    response_model=PushOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def push_run(
    project_id: UUID,
    run_id: UUID,
    body: PushIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> PushOut:
    """Push a completed feature run's result to a new branch of the source repository
    (``project:approve_deployment``): an action outside the platform, so only on request."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        queued = await push.request_push(
            db,
            access,
            run_id=run_id,
            branch=body.branch,
            username=body.username,
            token=body.token.get_secret_value(),
            include_context=body.include_context,
            onto=body.onto,
            sealer=request.app.state.sealer,
            allowed_hosts=settings.git_allowed_hosts,
            user_id=principal.user_id,
            meta=meta,
        )
    return _push_out(queued)


@router.get("/projects/{project_id}/runs/{run_id}/push", response_model=PushOut)
async def get_push(project_id: UUID, run_id: UUID, db: DbDep, principal: PrincipalDep) -> PushOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    "SELECT summary->'push' AS push FROM execution_runs "
                    "WHERE id = :r AND project_id = :p"
                ),
                {"r": run_id, "p": project_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    return _push_out(row.push)
