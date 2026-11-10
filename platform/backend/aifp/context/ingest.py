"""``ingest_document`` job (03 §8.1 step 3, E4.1): extract an uploaded document into chunks.

Payload ``{"document_id", "project_id"}``; the organization comes from the job. Enqueued per
upload by :mod:`aifp.documents.service`.

1. Load the document in a tenant transaction. Missing, deleted or already ``ingested``: done.
2. **Duplicates:** a document the upload marked ``duplicate_of_id`` is ``ingested`` without
   chunks; its original carries them (exact-duplicate detection, 14 §6.1).
3. **Formats without an extractor yet** (PDF, DOCX, XLSX, images, archives): the document stays
   ``uploaded`` with ``metadata.ingestion = {status: "skipped", reason: "needs_extractor"}``.
4. ``extracting``: read the bytes (at most :data:`MAX_TEXT_BYTES`), decode, and segment
   (:mod:`aifp.documents.extract`) in a thread.
5. One transaction replaces the document's chunks (ordinal, kind, heading path, content, token
   estimate, sha256, source location) and sets ``ingested`` with the character and token
   counts. Re-running is idempotent.
6. Events (13 §4): ``document.status_changed`` per transition and ``document.ingested``.
7. A ``classify_document`` job is queued for the document's kind (14 §6.1 step 2).

Failures the bytes cause (too large, undecodable) set ``failed`` with a problem in ``error``;
an unreadable object store is retried. The SC-38 injection scan and quarantine come next in P4;
until then ``injection_verdict`` is null and nothing reads chunks into agent context.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context.classify import CLASSIFY_JOB
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, ObjectStoreError
from aifp.documents.extract import Chunk, can_extract, extract
from aifp.documents.models import ProjectDocument
from aifp.events.service import emit
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.tokens import DEFAULT_HEURISTIC

log = get_logger(__name__)

INGEST_JOB = "ingest_document"
MAX_TEXT_BYTES = 5 * 1024 * 1024
READ_STEP = 1024 * 1024


class _UnusableError(Exception):
    """The document's bytes cannot be ingested; ``code`` goes into ``project_documents.error``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


async def _set_status(
    session: AsyncSession,
    document: ProjectDocument,
    to: str,
    error: dict[str, Any] | None = None,
) -> None:
    previous = document.status
    document.status = to
    document.error = error
    if previous == to:
        return
    await emit(
        session,
        organization_id=document.organization_id,
        project_id=document.project_id,
        type="document.status_changed",
        data={"document_id": str(document.id), "from": previous, "to": to, "error": error},
    )


async def _read(store: ObjectStore, key: str) -> bytes:
    data, total = await store.read_range(key, 0, READ_STEP)
    if total > MAX_TEXT_BYTES:
        raise _UnusableError(
            "too_large", f"text documents over {MAX_TEXT_BYTES // (1024 * 1024)} MiB are not read"
        )
    parts = [data]
    read = len(data)
    while read < total:
        more, _ = await store.read_range(key, read, READ_STEP)
        if not more:
            break
        parts.append(more)
        read += len(more)
    return b"".join(parts)


def _segment(media_type: str, extension: str | None, data: bytes) -> tuple[list[Chunk], int]:
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _UnusableError("not_text", "the document is not valid UTF-8 text") from exc
    return extract(media_type, extension, content), len(content)


async def _store_chunks(
    session: AsyncSession, document: ProjectDocument, chunks: list[Chunk]
) -> int:
    await session.execute(
        text("DELETE FROM document_chunks WHERE document_id = :d"), {"d": document.id}
    )
    rows = []
    tokens = 0
    for ordinal, chunk in enumerate(chunks):
        count = DEFAULT_HEURISTIC.text_tokens(len(chunk.content))
        tokens += count
        rows.append(
            {
                "id": uuid7(),
                "o": document.organization_id,
                "p": document.project_id,
                "d": document.id,
                "ordinal": ordinal,
                "kind": chunk.kind,
                "path": list(chunk.heading_path),
                "content": chunk.content,
                "tokens": count,
                "sha": hashlib.sha256(chunk.content.encode("utf-8")).digest(),
                "metadata": json.dumps(chunk.metadata),
            }
        )
    if rows:
        await session.execute(
            text(
                "INSERT INTO document_chunks (id, organization_id, project_id, document_id, "
                "ordinal, kind, heading_path, content, content_tokens, content_sha256, metadata) "
                "VALUES (:id, :o, :p, :d, :ordinal, :kind, :path, :content, :tokens, :sha, "
                "CAST(:metadata AS jsonb))"
            ),
            rows,
        )
    return tokens


async def ingest(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    org_id: UUID,
    document_id: UUID,
) -> str:
    """Ingest one document; returns its resulting status (or ``skipped``/``missing``)."""
    now = datetime.now(UTC)
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        document = await session.get(ProjectDocument, document_id)
        if document is None or document.deleted_at is not None:
            return "missing"
        if document.status == "ingested":
            return "ingested"
        media_type, extension, key = document.media_type, document.extension, document.object_key
        if document.duplicate_of_id is not None:
            document.metadata_ = {
                **(document.metadata_ or {}),
                "ingestion": {
                    "status": "duplicate",
                    "duplicate_of": str(document.duplicate_of_id),
                    "at": now.isoformat(),
                },
            }
            document.ingested_at = now
            await _set_status(session, document, "ingested")
            await _ingested_event(session, document, 0, 0)
            return "ingested"
        if not can_extract(media_type):
            document.metadata_ = {
                **(document.metadata_ or {}),
                "ingestion": {
                    "status": "skipped",
                    "reason": "needs_extractor",
                    "at": now.isoformat(),
                },
            }
            return "skipped"
        await _set_status(session, document, "extracting")

    problem: dict[str, Any] | None = None
    chunks: list[Chunk] = []
    chars = 0
    try:
        data = await _read(store, key)
        chunks, chars = await asyncio.to_thread(_segment, media_type, extension, data)
    except _UnusableError as exc:
        problem = {"code": exc.code, "detail": exc.detail}
    except ObjectStoreError as exc:
        raise RuntimeError("document bytes are not readable yet") from exc  # retried

    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        document = await session.get(ProjectDocument, document_id)
        if document is None or document.deleted_at is not None:
            return "missing"
        if problem is not None:
            await _set_status(session, document, "failed", problem)
            return "failed"
        tokens = await _store_chunks(session, document, chunks)
        document.char_count = chars
        document.token_count = tokens
        document.ingested_at = now
        document.metadata_ = {
            **(document.metadata_ or {}),
            "ingestion": {"status": "ingested", "chunks": len(chunks), "at": now.isoformat()},
        }
        await _set_status(session, document, "ingested")
        await _ingested_event(session, document, len(chunks), tokens)
        await queue.enqueue(
            session,
            job_type=CLASSIFY_JOB,
            queue="ingestion",
            organization_id=org_id,
            dedupe_key=str(document_id),
            payload={"document_id": str(document_id)},
        )
    return "ingested"


async def _ingested_event(
    session: AsyncSession, document: ProjectDocument, chunks: int, tokens: int
) -> None:
    await emit(
        session,
        organization_id=document.organization_id,
        project_id=document.project_id,
        type="document.ingested",
        data={
            "document_id": str(document.id),
            "chunks": chunks,
            "token_count": tokens,
            "page_count": document.page_count,
            "injection_verdict": None,  # the SC-38 scan is not built yet
        },
    )


async def ingest_document(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "ingest_document jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        document_id = UUID(str(job.payload["document_id"]))
    except (KeyError, ValueError) as exc:
        msg = "payload field 'document_id' is missing or not a UUID"
        raise PermanentJobError(msg) from exc
    store: ObjectStore | None = ctx.services.get("object_store")
    if store is None:
        msg = "this worker has no object store"
        raise PermanentJobError(msg)
    status = await ingest(ctx.app_sessions, store, job.organization_id, document_id)
    log.info("ingest.done", job_id=job.id, document_id=str(document_id), status=status)


HANDLERS: dict[str, Handler] = {INGEST_JOB: ingest_document}
