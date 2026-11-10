"""Document uploads and management (13 §2.7, 03 §8.1, 09 SC-21/SC-24).

One accepted file = one transaction: sniff -> duplicate check -> quotas -> store original ->
insert row -> ``document.uploaded`` event -> ``ingest_document`` job. Committing per file makes
events reach SSE subscribers as each file finishes. If the database step fails after the object
was stored, the object is deleted (originals are never orphaned on purpose).

Ingestion (extraction, chunking, scanning) arrives in P4; until then the job stays queued and the
document stays ``uploaded``.
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import FieldError, Problem, ProblemCode, conflict, not_found
from aifp.core.ids import uuid7
from aifp.core.objectstore import ObjectStore, project_key
from aifp.core.pagination import decode_cursor, encode_cursor, invalid_cursor
from aifp.documents.models import ProjectDocument
from aifp.documents.sniff import (
    ArchiveLimits,
    Category,
    Rejection,
    RejectReason,
    Sniffed,
    identify,
    sanitize_filename,
)
from aifp.events.service import emit
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.iam.service import now_utc
from aifp.jobs import queue
from aifp.projects.models import Project
from aifp.projects.service import ProjectAccess, require

GIB = 1024**3

DOC_KINDS = frozenset(
    {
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
    }
)
STATUSES = frozenset(
    {"uploaded", "validating", "extracting", "indexing", "ingested", "failed", "rejected"}
)

_REJECTION_CODES = {
    RejectReason.UNSUPPORTED_TYPE: (ProblemCode.UNSUPPORTED_MEDIA_TYPE, 415),
    RejectReason.EXTENSION_MISMATCH: (ProblemCode.UNSUPPORTED_MEDIA_TYPE, 415),
    RejectReason.TOO_LARGE: (ProblemCode.PAYLOAD_TOO_LARGE, 413),
    RejectReason.IMAGE_TOO_LARGE: (ProblemCode.PAYLOAD_TOO_LARGE, 413),
}


@dataclass(frozen=True, slots=True)
class ReceivedFile:
    """A multipart file part already streamed to a temporary file by the HTTP layer."""

    path: Path
    raw_filename: str | None
    declared_media_type: str | None
    size_bytes: int
    sha256: bytes
    doc_kind_hint: str | None = None
    too_large: bool = False


@dataclass(frozen=True, slots=True)
class UploadLimits:
    archive: ArchiveLimits = field(default_factory=ArchiveLimits)
    document_max_bytes: int = 50 * 1024 * 1024
    project_quota_bytes: int = 2 * GIB
    org_quota_bytes: int = 5 * GIB


@dataclass(frozen=True, slots=True)
class UploadOutcome:
    filename: str
    size_bytes: int
    document: ProjectDocument | None = None
    problem: Problem | None = None


def _rejected(
    filename: str, size: int, code: ProblemCode, status: int, detail: str, **context: Any
) -> UploadOutcome:
    return UploadOutcome(
        filename=filename,
        size_bytes=size,
        problem=Problem(
            code=code,
            status=status,
            detail=detail,
            context={"filename": filename, **context} if context or filename else None,
        ),
    )


async def store_upload(
    session: AsyncSession,
    *,
    access: ProjectAccess,
    user_id: UUID,
    received: ReceivedFile,
    store: ObjectStore,
    limits: UploadLimits,
    meta: RequestMeta,
) -> UploadOutcome:
    """Validate and store one file inside the caller's tenant transaction."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    filename = sanitize_filename(received.raw_filename)

    if received.too_large:
        outcome = _rejected(
            filename,
            received.size_bytes,
            ProblemCode.PAYLOAD_TOO_LARGE,
            413,
            "The file exceeds the maximum upload size",
        )
        await _audit_rejection(session, access, user_id, meta, outcome, "too_large")
        return outcome

    sniffed = await asyncio.to_thread(identify, received.path, filename, limits.archive)
    if isinstance(sniffed, Rejection):
        code, status = _REJECTION_CODES.get(sniffed.reason, (ProblemCode.UPLOAD_REJECTED, 422))
        outcome = _rejected(
            filename,
            received.size_bytes,
            code,
            status,
            sniffed.message,
            reason=sniffed.reason.value,
        )
        await _audit_rejection(session, access, user_id, meta, outcome, sniffed.reason.value)
        return outcome

    duplicate = await session.scalar(
        select(ProjectDocument.id).where(
            ProjectDocument.project_id == project.id,
            ProjectDocument.sha256 == received.sha256,
            ProjectDocument.deleted_at.is_(None),
        )
    )
    if duplicate is not None:
        outcome = _rejected(
            filename,
            received.size_bytes,
            ProblemCode.DUPLICATE_DOCUMENT,
            409,
            "A byte-identical document already exists in this project",
            duplicate_of_id=str(duplicate),
        )
        await _audit_rejection(session, access, user_id, meta, outcome, "duplicate")
        return outcome

    quota_problem = await _quota_problem(session, project, received.size_bytes, limits)
    if quota_problem is not None:
        outcome = _rejected(
            filename, received.size_bytes, ProblemCode.QUOTA_EXCEEDED, 429, quota_problem
        )
        await _audit_rejection(session, access, user_id, meta, outcome, "quota")
        return outcome

    document_id = uuid7()
    key = project_key(
        project.organization_id, project.id, "documents", str(document_id), "original"
    )
    await store.put_file(key, received.path, content_type=sniffed.media_type)
    try:
        document = await _insert(
            session,
            access=access,
            user_id=user_id,
            document_id=document_id,
            key=key,
            filename=filename,
            received=received,
            sniffed=sniffed,
            meta=meta,
        )
    except BaseException:
        await store.delete(key)  # no orphaned originals when the row cannot be written
        raise
    return UploadOutcome(filename=filename, size_bytes=received.size_bytes, document=document)


async def _insert(
    session: AsyncSession,
    *,
    access: ProjectAccess,
    user_id: UUID,
    document_id: UUID,
    key: str,
    filename: str,
    received: ReceivedFile,
    sniffed: Sniffed,
    meta: RequestMeta,
) -> ProjectDocument:
    project = access.project
    doc_kind = received.doc_kind_hint or (
        "source_archive" if sniffed.category is Category.ARCHIVE else "other"
    )
    document = ProjectDocument(
        id=document_id,
        organization_id=project.organization_id,
        project_id=project.id,
        filename=filename,
        extension=sniffed.extension,
        declared_media_type=(received.declared_media_type or None),
        media_type=sniffed.media_type,
        doc_kind=doc_kind,
        size_bytes=received.size_bytes,
        sha256=received.sha256,
        object_key=key,
        status="uploaded",
        metadata_={"category": sniffed.category.value, **sniffed.metadata},
        uploaded_by=user_id,
    )
    session.add(document)
    await session.flush()
    await emit(
        session,
        organization_id=project.organization_id,
        project_id=project.id,
        type="document.uploaded",
        data={
            "document_id": str(document_id),
            "filename": filename,
            "size_bytes": received.size_bytes,
        },
    )
    await queue.enqueue(
        session,
        job_type="ingest_document",
        queue="ingestion",
        organization_id=project.organization_id,
        dedupe_key=str(document_id),
        payload={"document_id": str(document_id), "project_id": str(project.id)},
    )
    project.last_activity_at = now_utc()
    await audit.record(
        session,
        action="document.upload",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="document",
        target_id=document_id,
        details={
            "filename": filename,
            "media_type": sniffed.media_type,
            "size_bytes": received.size_bytes,
        },
    )
    await session.refresh(document)
    return document


async def _quota_problem(
    session: AsyncSession, project: Project, size: int, limits: UploadLimits
) -> str | None:
    project_total = await session.scalar(
        select(func.coalesce(func.sum(ProjectDocument.size_bytes), 0)).where(
            ProjectDocument.project_id == project.id, ProjectDocument.deleted_at.is_(None)
        )
    )
    if int(project_total or 0) + size > limits.project_quota_bytes:
        return "The project's document storage quota would be exceeded"
    org_total = await session.scalar(
        select(func.coalesce(func.sum(ProjectDocument.size_bytes), 0)).where(
            ProjectDocument.organization_id == project.organization_id,
            ProjectDocument.deleted_at.is_(None),
        )
    )
    if int(org_total or 0) + size > limits.org_quota_bytes:
        return "The organization's storage quota would be exceeded"
    return None


async def _audit_rejection(
    session: AsyncSession,
    access: ProjectAccess,
    user_id: UUID,
    meta: RequestMeta,
    outcome: UploadOutcome,
    reason: str,
) -> None:
    await audit.record(
        session,
        action="document.upload",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document",
        outcome="failure",
        details={"filename": outcome.filename, "reason": reason, "size_bytes": outcome.size_bytes},
    )


# --- reads and edits ---------------------------------------------------------------------------


async def get_document(
    session: AsyncSession, access: ProjectAccess, document_id: UUID
) -> ProjectDocument:
    require(access, ProjectPermission.VIEW)
    document = await session.get(ProjectDocument, document_id)
    if (
        document is None
        or document.project_id != access.project.id
        or document.deleted_at is not None
    ):
        raise not_found()
    return document


@dataclass(frozen=True, slots=True)
class DocumentPage:
    items: list[ProjectDocument]
    next_cursor: str | None


async def list_documents(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    statuses: list[str],
    doc_kinds: list[str],
    q: str | None,
    limit: int,
    cursor: str | None,
) -> DocumentPage:
    require(access, ProjectPermission.VIEW)
    query = select(ProjectDocument).where(
        ProjectDocument.project_id == access.project.id, ProjectDocument.deleted_at.is_(None)
    )
    if statuses:
        query = query.where(ProjectDocument.status.in_(statuses))
    if doc_kinds:
        query = query.where(ProjectDocument.doc_kind.in_(doc_kinds))
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(ProjectDocument.filename.ilike(f"%{escaped}%", escape="\\"))
    if cursor:
        try:
            last_id = UUID(str(decode_cursor(cursor)["id"]))
        except (KeyError, ValueError) as exc:
            raise invalid_cursor() from exc
        query = query.where(ProjectDocument.id < last_id)  # UUIDv7: id order = creation order
    rows = list(
        (await session.scalars(query.order_by(ProjectDocument.id.desc()).limit(limit + 1))).all()
    )
    next_cursor = encode_cursor({"id": str(rows[limit - 1].id)}) if len(rows) > limit else None
    return DocumentPage(items=rows[:limit], next_cursor=next_cursor)


async def update_document(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    document_id: UUID,
    user_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> ProjectDocument:
    require(access, ProjectPermission.MANAGE_SOURCES)
    document = await get_document(session, access, document_id)
    if "supersedes_id" in changes and changes["supersedes_id"] is not None:
        target = changes["supersedes_id"]
        if target == document_id:
            raise conflict("A document cannot supersede itself")
        await get_document(session, access, target)  # must be a live document of this project
    for key, value in changes.items():
        setattr(document, key, value)
    await session.flush()
    await audit.record(
        session,
        action="document.update",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document",
        target_id=document_id,
        details={"fields": sorted(changes)},
    )
    await session.refresh(document)
    return document


async def delete_document(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    document_id: UUID,
    user_id: UUID,
    meta: RequestMeta,
) -> None:
    require(access, ProjectPermission.MANAGE_SOURCES)
    document = await get_document(session, access, document_id)
    document.deleted_at = now_utc()  # the original stays until the 30-day purge (05 §11)
    await session.flush()
    await audit.record(
        session,
        action="document.delete",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document",
        target_id=document_id,
        details={"filename": document.filename},
    )


async def record_download(
    session: AsyncSession,
    access: ProjectAccess,
    document: ProjectDocument,
    user_id: UUID,
    meta: RequestMeta,
) -> None:
    await audit.record(
        session,
        action="document.download",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document",
        target_id=document.id,
    )


def validate_hints(hints: list[str]) -> tuple[FieldError, ...]:
    return tuple(
        FieldError(loc=("body", "doc_kind", index), msg=f"Unknown doc_kind {hint!r}", type="enum")
        for index, hint in enumerate(hints)
        if hint and hint not in DOC_KINDS
    )


async def store_prompt(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    prompt: str,
    store: ObjectStore,
    user_id: UUID | None = None,
) -> UUID:
    """Keep a run's prompt as a project document (13 §2.9), so every requirement traces to a
    stored input: ``prompt-<n>.md``, ``doc_kind = prd``, ``metadata.origin = prompt``. The same
    prompt is stored once; ingestion is the caller's next step."""
    data = prompt.strip().encode("utf-8")
    digest = hashlib.sha256(data).digest()
    existing = await session.scalar(
        select(ProjectDocument.id).where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.sha256 == digest,
            ProjectDocument.deleted_at.is_(None),
        )
    )
    if existing is not None:
        return UUID(str(existing))
    count = await session.scalar(
        select(func.count())
        .select_from(ProjectDocument)
        .where(
            ProjectDocument.project_id == project_id,
            ProjectDocument.metadata_["origin"].astext == "prompt",
        )
    )
    document_id = uuid7()
    key = project_key(organization_id, project_id, "documents", str(document_id), "original")
    with tempfile.TemporaryDirectory(prefix="aifp-prompt-") as folder:
        path = Path(folder) / "prompt.md"
        await asyncio.to_thread(path.write_bytes, data)
        await store.put_file(key, path, content_type="text/markdown")
    filename = f"prompt-{int(count or 0) + 1}.md"
    try:
        session.add(
            ProjectDocument(
                id=document_id,
                organization_id=organization_id,
                project_id=project_id,
                filename=filename,
                extension="md",
                declared_media_type="text/markdown",
                media_type="text/markdown",
                doc_kind="prd",
                size_bytes=len(data),
                sha256=digest,
                object_key=key,
                status="uploaded",
                metadata_={"category": Category.DOCUMENT.value, "origin": "prompt"},
                uploaded_by=user_id,
            )
        )
        await session.flush()
    except BaseException:
        await store.delete(key)
        raise
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="document.uploaded",
        data={"document_id": str(document_id), "filename": filename, "size_bytes": len(data)},
    )
    return document_id
