"""/api/v1/projects/{project_id}/documents (13 §2.7).

Since P4: ``/chunks`` (with scan verdicts), ``/chunks/{chunk_id}/release`` (maintainers release
a quarantined chunk, 09 SC-38) and ``/reprocess``.
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SettingsDep
from aifp.api.uploads import receive_multipart
from aifp.api.v1.schemas import Page, RequestModel, ResponseModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, problem
from aifp.core.objectstore import ObjectStore, content_disposition
from aifp.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.documents import chunks as chunk_service
from aifp.documents import service
from aifp.documents.models import ProjectDocument
from aifp.documents.sniff import ArchiveLimits
from aifp.iam.models import User
from aifp.iam.policy import ProjectPermission
from aifp.projects import service as projects

router = APIRouter(prefix="/projects/{project_id}/documents", tags=["documents"])

MIB = 1024 * 1024
MAX_REQUEST_BYTES = 500 * MIB  # 13 §1.10: per request, 20 files, 500 MiB total
MAX_FILES = 20

DocKind = Literal[
    "prd",
    "srs",
    "brd",
    "tech_spec",
    "api_spec",
    "db_schema",
    "design",
    "screenshot",
    "diagram",
    "reference",
    "source_archive",
    "other",
]


class UserBrief(BaseModel):
    id: UUID
    display_name: str


class DocumentOut(ResponseModel):
    id: UUID
    filename: str
    media_type: str
    doc_kind: str
    size_bytes: int
    status: str
    page_count: int | None
    token_count: int | None
    language: str | None
    metadata: dict[str, Any]
    injection_scan: dict[str, Any] | None
    duplicate_of_id: UUID | None
    supersedes_id: UUID | None
    error: dict[str, Any] | None
    uploaded_by: UserBrief | None
    created_at: Timestamp
    ingested_at: Timestamp | None


class RejectedUpload(BaseModel):
    """A file of a multi-file upload that was not stored (13 §2.7: the request still succeeds)."""

    id: None = None
    filename: str
    size_bytes: int
    status: Literal["rejected"] = "rejected"
    error: dict[str, Any]


class UploadResult(BaseModel):
    items: list[DocumentOut | RejectedUpload]


class DocumentPatch(RequestModel):
    doc_kind: DocKind | None = None
    supersedes_id: UUID | None = None


async def _users(db: Any, ids: set[UUID]) -> dict[UUID, UserBrief]:
    if not ids:
        return {}
    from sqlalchemy import select

    rows = await db.scalars(select(User).where(User.id.in_(ids)))
    return {u.id: UserBrief(id=u.id, display_name=u.display_name) for u in rows}


def _out(document: ProjectDocument, users: dict[UUID, UserBrief]) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        filename=document.filename,
        media_type=document.media_type,
        doc_kind=document.doc_kind,
        size_bytes=document.size_bytes,
        status=document.status,
        page_count=document.page_count,
        token_count=document.token_count,
        language=document.language,
        metadata=document.metadata_,
        injection_scan=document.injection_scan,
        duplicate_of_id=document.duplicate_of_id,
        supersedes_id=document.supersedes_id,
        error=document.error,
        uploaded_by=users.get(document.uploaded_by) if document.uploaded_by else None,
        created_at=document.created_at,
        ingested_at=document.ingested_at,
    )


def _limits(request: Request) -> service.UploadLimits:
    settings = request.app.state.settings
    return service.UploadLimits(
        archive=ArchiveLimits(
            max_entries=settings.archive_max_entries,
            max_uncompressed=settings.archive_max_uncompressed_mb * MIB,
            max_ratio=settings.archive_max_ratio,
            max_compressed=settings.archive_max_mb * MIB,
        ),
        document_max_bytes=settings.upload_max_mb * MIB,
        project_quota_bytes=settings.project_documents_quota_gb * 1024 * MIB,
        org_quota_bytes=settings.org_storage_quota_gb * 1024 * MIB,
    )


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadResult,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["files"],
                        "properties": {
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            },
                            "doc_kind": {"type": "array", "items": {"type": "string"}},
                        },
                    }
                }
            },
        }
    },
)
async def upload_documents(
    project_id: UUID,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> UploadResult:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        projects.require(access, ProjectPermission.MANAGE_SOURCES)

    store: ObjectStore = request.app.state.object_store
    limiter: TokenBucketLimiter = request.app.state.upload_limiter
    limits = _limits(request)
    max_file = max(limits.archive.max_compressed, limits.document_max_bytes)
    items: list[DocumentOut | RejectedUpload] = []
    with tempfile.TemporaryDirectory(prefix="aifp-upload-") as tmp:
        form = await receive_multipart(
            request,
            Path(tmp),
            max_files=MAX_FILES,
            max_file_bytes=max_file,
            max_total_bytes=MAX_REQUEST_BYTES,
        )
        hints = form.fields.get("doc_kind", [])
        bad = service.validate_hints(hints)
        if bad:
            raise problem(ProblemCode.VALIDATION_FAILED, 422, errors=bad)

        for index, received in enumerate(form.files):
            hint = hints[index] if index < len(hints) and hints[index] else None
            received = replace(received, doc_kind_hint=hint)
            decision = limiter.hit(str(project_id))
            if not decision.allowed:
                items.append(
                    RejectedUpload(
                        filename=received.raw_filename or "upload",
                        size_bytes=received.size_bytes,
                        error=problem(
                            ProblemCode.RATE_LIMITED,
                            429,
                            "Upload rate limit reached for this project",
                            context={"retry_after_s": decision.retry_after_s},
                        ).problem.to_dict(),
                    )
                )
                continue
            # One transaction per file: each stored file's event is published as it commits.
            async with tenant_transaction(db, user_id=principal.user_id):
                access = await projects.load_access(
                    db, user_id=principal.user_id, project_id=project_id
                )
                outcome = await service.store_upload(
                    db,
                    access=access,
                    user_id=principal.user_id,
                    received=received,
                    store=store,
                    limits=limits,
                    meta=meta,
                )
                if outcome.document is not None:
                    users = await _users(db, {principal.user_id})
                    items.append(_out(outcome.document, users))
            if outcome.problem is not None:
                body = replace(outcome.problem, instance=request.url.path).to_dict()
                items.append(
                    RejectedUpload(
                        filename=outcome.filename, size_bytes=outcome.size_bytes, error=body
                    )
                )
    return UploadResult(items=items)


@router.get("", response_model=Page[DocumentOut])
async def list_documents(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    doc_kind: Annotated[list[DocKind] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> Page[DocumentOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        page = await service.list_documents(
            db,
            access,
            statuses=[s for s in status_filter or [] if s in service.STATUSES],
            doc_kinds=list(doc_kind or []),
            q=q or None,
            limit=limit,
            cursor=cursor,
        )
        users = await _users(db, {d.uploaded_by for d in page.items if d.uploaded_by})
        return Page(items=[_out(d, users) for d in page.items], next_cursor=page.next_cursor)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    project_id: UUID, document_id: UUID, db: DbDep, principal: PrincipalDep
) -> DocumentOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        document = await service.get_document(db, access, document_id)
        users = await _users(db, {document.uploaded_by} if document.uploaded_by else set())
        return _out(document, users)


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    project_id: UUID,
    document_id: UUID,
    body: DocumentPatch,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> DocumentOut:
    changes = body.model_dump(exclude_unset=True)
    if changes.get("doc_kind") is None:
        changes.pop("doc_kind", None)
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        document = await service.update_document(
            db,
            access,
            document_id=document_id,
            user_id=principal.user_id,
            changes=changes,
            meta=meta,
        )
        users = await _users(db, {document.uploaded_by} if document.uploaded_by else set())
        return _out(document, users)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    project_id: UUID, document_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        await service.delete_document(
            db, access, document_id=document_id, user_id=principal.user_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ChunkOut(ResponseModel):
    id: UUID
    ordinal: int
    kind: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None
    content: str
    content_tokens: int
    metadata: dict[str, Any]
    scan_verdict: Literal["clean", "warning", "critical"]
    scan_findings: list[dict[str, Any]]
    redactions_count: int
    quarantined: bool
    released_by: UUID | None
    released_at: Timestamp | None
    release_note: str | None


class ReleaseIn(RequestModel):
    note: str = Field(min_length=3, max_length=1000)


class ReprocessOut(ResponseModel):
    document_id: UUID
    status: str


@router.get("/{document_id}/chunks", response_model=Page[ChunkOut])
async def list_chunks(
    project_id: UUID,
    document_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    quarantined: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(pattern=r"^[0-9]{1,9}$")] = None,
) -> Page[ChunkOut]:
    """Chunks in reading order. ``cursor`` is the last ordinal of the previous page."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        items, last = await chunk_service.list_chunks(
            db,
            access,
            document_id,
            after=int(cursor) if cursor is not None else None,
            limit=limit,
            quarantined=quarantined,
        )
        return Page(
            items=[ChunkOut.model_validate(c) for c in items],
            next_cursor=str(last) if last is not None else None,
        )


@router.post("/{document_id}/chunks/{chunk_id}/release", response_model=ChunkOut)
async def release_chunk(
    project_id: UUID,
    document_id: UUID,
    chunk_id: UUID,
    body: ReleaseIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ChunkOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        chunk = await chunk_service.release_chunk(
            db,
            access,
            document_id=document_id,
            chunk_id=chunk_id,
            user_id=principal.user_id,
            note=body.note,
            meta=meta,
        )
        return ChunkOut.model_validate(chunk)


@router.post(
    "/{document_id}/reprocess", response_model=ReprocessOut, status_code=status.HTTP_202_ACCEPTED
)
async def reprocess_document(
    project_id: UUID, document_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> ReprocessOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        state = await chunk_service.reprocess(
            db, access, document_id=document_id, user_id=principal.user_id, meta=meta
        )
        return ReprocessOut(document_id=document_id, status=state)


@router.get("/{document_id}/download", response_model=None)
async def download_document(
    project_id: UUID,
    document_id: UUID,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        document = await service.get_document(db, access, document_id)
        await service.record_download(db, access, document, principal.user_id, meta)
    store: ObjectStore = request.app.state.object_store
    url = await store.presigned_download_url(
        document.object_key,
        filename=document.filename,
        content_type=document.media_type,
        ttl_s=min(settings.signed_url_ttl_s, 300),  # 13 §2.7: 5 minutes
    )
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if url is not None:
        return RedirectResponse(url, status_code=status.HTTP_302_FOUND, headers=headers)
    path = store.local_path(document.object_key)
    if path is None or not path.is_file():
        raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "The stored original is unavailable")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={**headers, "Content-Disposition": content_disposition(document.filename)},
    )
