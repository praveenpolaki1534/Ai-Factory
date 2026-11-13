"""Sources and repository import (13 §2.8).

- ``POST /repository/upload`` (``project:manage_sources``): one ZIP as multipart ``file`` →
  ``202`` with the source, ``importing``. A worker unpacks it into the project's repository as
  the ``aif/baseline`` checkpoint. ``409`` when the project already has sources, runs or a
  checkpoint; ``413`` beyond the archive limit; ``422 upload_rejected`` for anything that is not
  a safe ZIP (09 SC-25).
- ``GET /sources``, ``GET /sources/{source_id}`` (``project:view``): the import's status, its
  commit and its baseline version, or why it failed. ``secret_scan`` reports credentials found
  in the imported files (paths and rule names only); they do not stop the import.

Not served yet: ``POST /repository`` (Git import), which needs a sandbox with the
``git-import`` egress profile (08 §C8).
"""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SettingsDep
from aifp.api.uploads import receive_multipart
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, not_found, problem
from aifp.core.objectstore import ObjectStore
from aifp.documents.sniff import MIB, ArchiveLimits
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require
from aifp.sources import service

router = APIRouter(tags=["sources"])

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
