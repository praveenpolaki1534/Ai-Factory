"""Exports (13 §2.23, 09 SC-44).

- ``POST /exports`` (``project:export``): queue a ``source_zip``, ``docs_zip`` or
  ``test_reports`` of a checkpoint (``version_id``; the project's current checkpoint when
  null) → ``202``. An identical export that is still queued or running is returned instead of a
  second one (``200``).
  With ``override`` (``project:override_export_finding``, audited) a maintainer overrides the
  findings of an export the secret scan blocked, with a justification: the new export is of the
  same checkpoint and options, and holds the reviewed files while their content is unchanged.
  ``409`` when an issued credential blocked it (no override), or it was not blocked.
- ``GET /exports``, ``GET /exports/{id}`` (``project:view``): status, size, SHA-256 and the
  secret-scan summary with paths and rule names, never values.
- ``GET /exports/{id}/download``: ``302`` to a signed URL, or the bytes from a local store, as an
  attachment; audit-logged. ``409 export_not_ready`` unless succeeded, ``410`` after
  ``download_expires_at``.
- ``GET /export``: the latest succeeded ``source_zip``, or ``404``.

``options.include_delivery`` (default on) adds a ``delivery/`` folder
(:mod:`aifp.exports.delivery`):
the phase demo and the production readiness report of the exported version.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SettingsDep
from aifp.api.idempotency import IdempotencyKeyHeader, replayed
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, problem
from aifp.core.objectstore import ObjectStore, content_disposition
from aifp.exports import rules, service
from aifp.iam import idempotency
from aifp.projects.service import load_access

router = APIRouter(tags=["exports"])

ExportKind = Literal[
    "source_zip", "docs_zip", "test_reports", "migration_report", "project_config", "git_push"
]
ExportStatus = Literal["queued", "running", "succeeded", "failed", "expired"]


class ExportOptions(RequestModel):
    include_ai_factory_context: bool = True
    include_reports: bool = True
    include_tests: bool = True
    include_delivery: bool = Field(
        default=True,
        description="A delivery/ folder with the proof: the phase demo videos and step "
        "screenshots of the run that produced the version, and its production readiness report "
        "(READINESS.md and the raw JSON). Clips past the export's size limits are left out and "
        "named in delivery/README.md",
    )


class ExportOverrideIn(RequestModel):
    export_id: UUID = Field(description="The export the secret scan blocked")
    justification: str = Field(
        min_length=10,
        max_length=500,
        description="Why the findings are not credentials (examples, development defaults, "
        "test data); recorded in the audit log and the export's SECURITY_REPORT.md",
    )


class ExportIn(RequestModel):
    kind: ExportKind = "source_zip"
    version_id: UUID | None = None
    options: ExportOptions = Field(default_factory=ExportOptions)
    override: ExportOverrideIn | None = Field(
        default=None,
        description="A maintainer's override of a blocked export's findings (09 SC-44): the "
        "export is then of that export's checkpoint and options",
    )


class RebuildGateOut(BaseModel):
    gate_type: str
    status: Literal["pass", "warn", "fail", "not_run", "error"]
    reason: str | None = None


class RebuildOut(BaseModel):
    """The export-rebuild check of a source ZIP (FR-DEL-02): did a clean sandbox build and start
    the project from the ZIP alone. Null for other kinds and before the export succeeds."""

    status: Literal["queued", "running", "passed", "failed", "not_run"]
    gates: list[RebuildGateOut] = Field(default_factory=list)
    reason: str | None = None
    checked_at: datetime | None = None


class ExportOut(BaseModel):
    id: UUID
    kind: ExportKind
    status: ExportStatus
    version_id: UUID
    version_no: int
    commit_sha: str
    options: dict[str, Any]
    size_bytes: int | None
    sha256: str | None
    secret_scan: dict[str, Any] | None
    excluded_paths: list[str]
    error: dict[str, Any] | None
    download_expires_at: datetime | None
    requested_by: UUID | None
    created_at: datetime
    completed_at: datetime | None
    rebuild: RebuildOut | None = None


class ExportListOut(BaseModel):
    items: list[ExportOut]


def _expired(row: service.ExportRow) -> bool:
    return row.download_expires_at is not None and row.download_expires_at <= datetime.now(UTC)


def _out(row: service.ExportRow) -> ExportOut:
    scan = row.secret_scan or {}
    excluded = scan.get("excluded_paths")
    return ExportOut(
        id=row.id,
        kind=row.kind,  # type: ignore[arg-type]
        # A finished export whose link ran out reads as expired; the row keeps its history.
        status="expired" if row.status == "succeeded" and _expired(row) else row.status,  # type: ignore[arg-type]
        version_id=row.version_id,
        version_no=row.version_no,
        commit_sha=row.commit_sha,
        options=row.options,
        size_bytes=row.size_bytes,
        sha256=row.sha256.hex() if row.sha256 is not None else None,
        secret_scan=row.secret_scan,
        excluded_paths=[str(p) for p in excluded] if isinstance(excluded, list) else [],
        error=row.error,
        download_expires_at=row.download_expires_at,
        requested_by=row.requested_by,
        created_at=row.created_at,
        completed_at=row.completed_at,
        rebuild=RebuildOut.model_validate(row.rebuild) if row.rebuild else None,
    )


@router.post(
    "/projects/{project_id}/exports",
    response_model=ExportOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_export(
    project_id: UUID,
    body: ExportIn,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> ExportOut | JSONResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        # A repeated request (the api died before answering) gets the first one's answer.
        held = await idempotency.claim(
            db,
            user_id=principal.user_id,
            organization_id=access.project.organization_id,
            key=idempotency_key,
            method_path=f"POST /api/v1/projects/{project_id}/exports",
            body=body.model_dump_json().encode(),
        )
        if isinstance(held, idempotency.Stored):
            location = f"/api/v1/projects/{project_id}/exports/{held.body['id']}"
            return replayed(held, {"Location": location})
        row, created = await service.create_export(
            db,
            access,
            user_id=principal.user_id,
            kind=body.kind,
            version_id=body.version_id,
            options=rules.Options(**body.options.model_dump()),
            meta=meta,
            override=(
                service.OverrideRequest(body.override.export_id, body.override.justification)
                if body.override is not None
                else None
            ),
        )
        out = _out(row)
        code = status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK
        await idempotency.store(db, held, status=code, body=out.model_dump(mode="json"))
    response.status_code = code
    response.headers["Location"] = f"/api/v1/projects/{project_id}/exports/{row.id}"
    return out


@router.get("/projects/{project_id}/exports", response_model=ExportListOut)
async def list_exports(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    kind: ExportKind | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ExportListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        rows = await service.list_exports(db, access, kind=kind, limit=limit)
    return ExportListOut(items=[_out(r) for r in rows])


@router.get("/projects/{project_id}/export", response_model=ExportOut)
async def latest_export(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ExportOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        return _out(await service.latest_succeeded(db, access))


@router.get("/projects/{project_id}/exports/{export_id}", response_model=ExportOut)
async def get_export(
    project_id: UUID, export_id: UUID, db: DbDep, principal: PrincipalDep
) -> ExportOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        return _out(await service.get_export(db, access, export_id))


@router.get("/projects/{project_id}/exports/{export_id}/download", response_model=None)
async def download_export(
    project_id: UUID,
    export_id: UUID,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        row = await service.get_export(db, access, export_id)
        if row.status != "succeeded" or row.object_key is None:
            raise conflict("The export is not ready", ProblemCode.EXPORT_NOT_READY)
        if _expired(row):
            raise problem(ProblemCode.GONE, 410, "The download link expired; export again")
        await service.record_download(db, access, row, principal.user_id, meta)
        suffix = {"docs_zip": "-docs", "test_reports": "-test-reports"}.get(row.kind, "")
        filename = f"{access.project.slug}-v{row.version_no}{suffix}.zip"
    store: ObjectStore = request.app.state.object_store
    url = await store.presigned_download_url(
        row.object_key,
        filename=filename,
        content_type="application/zip",
        ttl_s=min(settings.signed_url_ttl_s, 300),
    )
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if url is not None:
        return RedirectResponse(url, status_code=status.HTTP_302_FOUND, headers=headers)
    path = store.local_path(row.object_key)
    if path is None or not path.is_file():
        raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "The stored export is unavailable")
    return FileResponse(
        path,
        media_type="application/zip",
        headers={**headers, "Content-Disposition": content_disposition(filename)},
    )
