"""Document chunks for people (13 §2.7, 09 SC-38): list, release from quarantine, reprocess.

- **List:** a document's chunks in reading order, with their scan verdict and findings.
  Quarantined chunks are shown to project members (that is how a maintainer judges them);
  agents never get them (:mod:`aifp.tools.doc_tools`).
- **Release** (``project:release_quarantine``, maintainers): a quarantined chunk becomes
  readable by agents. The decision is recorded on the chunk (who, when, why), audited as
  ``document.released`` and announced as a ``document.chunk_released`` event. Its scan verdict
  stays ``critical``: the content did not change, a person vouched for it.
- **Reprocess** (``project:manage_sources``): re-run ingestion, after a parser upgrade or a
  failure. Releases survive it for chunks whose content is unchanged
  (:mod:`aifp.context.ingest` re-applies them by content hash).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import conflict, not_found
from aifp.documents.service import get_document
from aifp.events.service import emit
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.iam.service import now_utc
from aifp.jobs import queue
from aifp.projects.service import ProjectAccess, require

INGEST_JOB = "ingest_document"
REPROCESSABLE = frozenset({"uploaded", "ingested", "failed"})
_COLUMNS = (
    "id, ordinal, kind, heading_path, page_from, page_to, content, content_tokens, metadata, "
    "scan_verdict, scan_findings, redactions_count, quarantined, released_by, released_at, "
    "release_note"
)


@dataclass(frozen=True, slots=True)
class ChunkRow:
    id: UUID
    ordinal: int
    kind: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None
    content: str
    content_tokens: int
    metadata: dict[str, Any]
    scan_verdict: str
    scan_findings: list[dict[str, Any]]
    redactions_count: int
    quarantined: bool
    released_by: UUID | None
    released_at: datetime | None
    release_note: str | None


def _row(row: Any) -> ChunkRow:
    return ChunkRow(*row)


async def list_chunks(
    session: AsyncSession,
    access: ProjectAccess,
    document_id: UUID,
    *,
    after: int | None = None,
    limit: int = 50,
    quarantined: bool | None = None,
) -> tuple[list[ChunkRow], int | None]:
    """A page of chunks and the ordinal to continue after (None at the end)."""
    document = await get_document(session, access, document_id)  # checks project:view
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM document_chunks WHERE document_id = :d "  # noqa: S608
                "AND ordinal > :after "
                "AND (CAST(:q AS boolean) IS NULL OR quarantined = CAST(:q AS boolean)) "
                "ORDER BY ordinal LIMIT :limit"
            ),
            {
                "d": document.id,
                "after": -1 if after is None else after,
                "q": quarantined,
                "limit": limit + 1,
            },
        )
    ).all()
    items = [_row(r) for r in rows[:limit]]
    return items, (items[-1].ordinal if len(rows) > limit and items else None)


async def release_chunk(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    document_id: UUID,
    chunk_id: UUID,
    user_id: UUID,
    note: str,
    meta: RequestMeta,
) -> ChunkRow:
    require(access, ProjectPermission.RELEASE_QUARANTINE)
    document = await get_document(session, access, document_id)
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM document_chunks "  # noqa: S608
                "WHERE id = :c AND document_id = :d FOR UPDATE"
            ),
            {"c": chunk_id, "d": document.id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    chunk = _row(row)
    if not chunk.quarantined:
        raise conflict("This chunk is not quarantined")
    now = now_utc()
    await session.execute(
        text(
            "UPDATE document_chunks SET quarantined = false, released_by = :u, released_at = :t, "
            "release_note = :n WHERE id = :c"
        ),
        {"u": user_id, "t": now, "n": note, "c": chunk_id},
    )
    document.quarantined_chunks = max(0, (document.quarantined_chunks or 0) - 1)
    await session.flush()
    await audit.record(
        session,
        action="document.released",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document_chunk",
        target_id=chunk_id,
        details={
            "document_id": str(document.id),
            "ordinal": chunk.ordinal,
            "note": note,
            "findings": [f.get("description") for f in chunk.scan_findings[:5]],
        },
    )
    await emit(
        session,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        type="document.chunk_released",
        data={
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "ordinal": chunk.ordinal,
            "quarantined_chunks": document.quarantined_chunks,
        },
    )
    return ChunkRow(
        **{
            **{f: getattr(chunk, f) for f in ChunkRow.__slots__},
            "quarantined": False,
            "released_by": user_id,
            "released_at": now,
            "release_note": note,
        }
    )


async def reprocess(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    document_id: UUID,
    user_id: UUID,
    meta: RequestMeta,
) -> str:
    """Queue ingestion again; returns the document's status (``uploaded``)."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    document = await get_document(session, access, document_id)
    if document.status not in REPROCESSABLE:
        raise conflict(f"The document is {document.status}; wait for it to finish")
    previous = document.status
    document.status = "uploaded"
    document.error = None
    await session.flush()
    if previous != "uploaded":
        await emit(
            session,
            organization_id=access.project.organization_id,
            project_id=access.project.id,
            type="document.status_changed",
            data={
                "document_id": str(document.id),
                "from": previous,
                "to": "uploaded",
                "error": None,
            },
        )
    await queue.enqueue(
        session,
        job_type=INGEST_JOB,
        queue="ingestion",
        organization_id=access.project.organization_id,
        dedupe_key=str(document.id),
        payload={"document_id": str(document.id), "project_id": str(access.project.id)},
    )
    await audit.record(
        session,
        action="document.reprocess",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="document",
        target_id=document.id,
        details={"filename": document.filename, "from": previous},
    )
    return document.status
