"""``ingest_document`` job (03 §8.1 step 3, E4.1): extract an uploaded document into chunks.

Payload ``{"document_id", "project_id"}``; the organization comes from the job. Enqueued per
upload by :mod:`aifp.documents.service`.

1. Load the document in a tenant transaction. Missing, deleted or already ``ingested``: done.
2. **Duplicates:** a document the upload marked ``duplicate_of_id`` is ``ingested`` without
   chunks; its original carries them (exact-duplicate detection, 14 §6.1).
3. **Formats without an extractor** (images, archives, legacy Office files): the document
   stays ``uploaded`` with ``metadata.ingestion = {status: "skipped", reason:
   "needs_extractor"}``.
4. ``extracting``: text documents are read (at most :data:`MAX_TEXT_BYTES`), decoded and
   segmented (:mod:`aifp.documents.extract`) in a thread. PDF, DOCX and XLSX go to a separate,
   time-limited process (:mod:`aifp.documents.binary`); the page count is recorded.
5. **Scan** (09 SC-38), per chunk and in the same thread: credentials are replaced by
   ``«redacted:<rule>»`` (the stored content is the redacted text), then the injection rules
   run. A ``critical`` chunk is **quarantined**: stored and shown to maintainers, never given
   to an agent until released. ``warning`` chunks are kept with their findings. Code chunks
   are scanned as code, where a critical match is most likely an example and becomes a warning.
6. One transaction replaces the document's chunks (ordinal, kind, heading path, content, token
   estimate, sha256, source location, verdict, findings, redactions) and sets ``ingested``
   with the counts and the document's ``injection_scan`` summary. Re-running is idempotent.
7. Events (13 §4): ``document.status_changed`` per transition and ``document.ingested`` with
   the document's ``injection_verdict`` (its worst chunk).
8. A ``classify_document`` job is queued for the document's kind (14 §6.1 step 2), and, for
   documents with OpenAPI operations or schema entities, an
   ``extract_structured_requirements`` job (14 §6.1 step 3).

Failures the bytes cause (too large, undecodable) set ``failed`` with a problem in ``error``;
an unreadable object store is retried.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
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
from aifp.documents import binary
from aifp.documents.binary import BinaryExtractError
from aifp.documents.extract import Chunk, can_extract, extract
from aifp.documents.models import ProjectDocument
from aifp.events.service import emit
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.security.injection_scan import ScanResult, patterns_sha256, redact, scan_text

log = get_logger(__name__)

INGEST_JOB = "ingest_document"
# Handled by aifp.requirements.structured (a sibling layer, so only its job type is known here).
STRUCTURED_REQUIREMENTS_JOB = "extract_structured_requirements"
STRUCTURED_KINDS = frozenset({"api_operation", "schema_entity"})
MAX_TEXT_BYTES = 5 * 1024 * 1024
MAX_BINARY_BYTES = 50 * 1024 * 1024  # the upload limit for documents (09 SC-24)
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


async def _read(store: ObjectStore, key: str, limit: int = MAX_TEXT_BYTES) -> bytes:
    data, total = await store.read_range(key, 0, READ_STEP)
    if total > limit:
        raise _UnusableError(
            "too_large", f"documents of this type over {limit // (1024 * 1024)} MiB are not read"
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


@dataclass(frozen=True, slots=True)
class _Scanned:
    chunk: Chunk
    content: str  # after redaction
    redactions: int
    scan: ScanResult


def _segment(media_type: str, extension: str | None, data: bytes) -> tuple[list[_Scanned], int]:
    """Extract, redact and scan (CPU work, run in a thread)."""
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _UnusableError("not_text", "the document is not valid UTF-8 text") from exc
    return _scan(extract(media_type, extension, content)), len(content)


def _scan(chunks: list[Chunk]) -> list[_Scanned]:
    scanned = []
    for chunk in chunks:
        clean, redactions, _ = redact(chunk.content)
        scan = scan_text(clean, source_kind="document", all_code=chunk.kind == "code")
        scanned.append(_Scanned(chunk, clean, redactions, scan))
    return scanned


def _summary(chunks: list[_Scanned], at: datetime) -> dict[str, Any]:
    verdicts = [c.scan.verdict for c in chunks]
    worst = (
        "critical" if "critical" in verdicts else ("warning" if "warning" in verdicts else "clean")
    )
    return {
        "verdict": worst,
        "critical_chunks": verdicts.count("critical"),
        "warning_chunks": verdicts.count("warning"),
        "redactions": sum(c.redactions for c in chunks),
        "patterns_sha256": patterns_sha256(),
        "scanned_at": at.isoformat(),
    }


async def _store_chunks(
    session: AsyncSession, document: ProjectDocument, chunks: list[_Scanned]
) -> tuple[int, int]:
    """Replace the document's chunks; returns (tokens, quarantined chunks)."""
    # Releases survive a reprocess for chunks whose (redacted) content is unchanged.
    released = {
        bytes(r[0]): (r[1], r[2], r[3])
        for r in await session.execute(
            text(
                "SELECT content_sha256, released_by, released_at, release_note "
                "FROM document_chunks WHERE document_id = :d AND released_at IS NOT NULL"
            ),
            {"d": document.id},
        )
    }
    await session.execute(
        text("DELETE FROM document_chunks WHERE document_id = :d"), {"d": document.id}
    )
    rows = []
    tokens = 0
    for ordinal, item in enumerate(chunks):
        chunk = item.chunk
        count = DEFAULT_HEURISTIC.text_tokens(len(item.content))
        tokens += count
        sha = hashlib.sha256(item.content.encode("utf-8")).digest()
        release = released.get(sha) if item.scan.verdict == "critical" else None
        rows.append(
            {
                "id": uuid7(),
                "o": document.organization_id,
                "p": document.project_id,
                "d": document.id,
                "ordinal": ordinal,
                "kind": chunk.kind,
                "path": list(chunk.heading_path),
                "page": chunk.page,
                "content": item.content,
                "tokens": count,
                "sha": sha,
                "metadata": json.dumps(chunk.metadata),
                "verdict": item.scan.verdict,
                "findings": json.dumps([f.as_json() for f in item.scan.findings]),
                "redactions": item.redactions,
                "quarantined": item.scan.verdict == "critical" and release is None,
                "released_by": release[0] if release else None,
                "released_at": release[1] if release else None,
                "release_note": release[2] if release else None,
            }
        )
    if rows:
        await session.execute(
            text(
                "INSERT INTO document_chunks (id, organization_id, project_id, document_id, "
                "ordinal, kind, heading_path, page_from, page_to, content, content_tokens, "
                "content_sha256, metadata, "
                "scan_verdict, scan_findings, redactions_count, quarantined, released_by, "
                "released_at, release_note) "
                "VALUES (:id, :o, :p, :d, :ordinal, :kind, :path, :page, :page, :content, "
                ":tokens, :sha, "
                "CAST(:metadata AS jsonb), :verdict, CAST(:findings AS jsonb), :redactions, "
                ":quarantined, :released_by, :released_at, :release_note)"
            ),
            rows,
        )
    return tokens, sum(1 for r in rows if r["quarantined"])


async def ingest(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    org_id: UUID,
    document_id: UUID,
    *,
    parser: binary.ParserRunner | None = None,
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
        project_id = document.project_id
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
            await _ingested_event(session, document, 0, 0, None)
            return "ingested"
        if not can_extract(media_type) and not binary.can_extract(media_type):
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
    chunks: list[_Scanned] = []
    chars = 0
    pages: int | None = None
    truncated: str | None = None
    try:
        if binary.can_extract(media_type):
            data = await _read(store, key, MAX_BINARY_BYTES)
            # The worker's parser sandbox when it has one (09 SC-26), else a child process.
            extracted = await binary.extract_isolated(
                media_type, data, runner=parser, org_id=org_id, project_id=project_id
            )
            chunks = await asyncio.to_thread(_scan, extracted.chunks)
            chars, pages, truncated = (
                extracted.char_count,
                extracted.page_count,
                extracted.truncated,
            )
        else:
            data = await _read(store, key)
            chunks, chars = await asyncio.to_thread(_segment, media_type, extension, data)
    except (_UnusableError, BinaryExtractError) as exc:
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
        tokens, quarantined = await _store_chunks(session, document, chunks)
        summary = _summary(chunks, now)
        document.char_count = chars
        document.page_count = pages
        document.token_count = tokens
        document.ingested_at = now
        document.injection_scan = summary
        document.quarantined_chunks = quarantined  # critical chunks nobody released
        document.metadata_ = {
            **(document.metadata_ or {}),
            "ingestion": {
                "status": "ingested",
                "chunks": len(chunks),
                "at": now.isoformat(),
                **({"truncated": truncated} if truncated else {}),
                # A PDF without a text layer (a scan) has pages but nothing to read.
                **({"note": "no_text"} if not chunks else {}),
            },
        }
        await _set_status(session, document, "ingested")
        await _ingested_event(session, document, len(chunks), tokens, summary["verdict"])
        await queue.enqueue(
            session,
            job_type=CLASSIFY_JOB,
            queue="ingestion",
            organization_id=org_id,
            dedupe_key=str(document_id),
            payload={"document_id": str(document_id)},
        )
        if any(c.chunk.kind in STRUCTURED_KINDS for c in chunks):
            # OpenAPI operations and schema entities become requirements without a model.
            await queue.enqueue(
                session,
                job_type=STRUCTURED_REQUIREMENTS_JOB,
                queue="ingestion",
                organization_id=org_id,
                dedupe_key=str(document_id),
                payload={"document_id": str(document_id)},
            )
    return "ingested"


async def _ingested_event(
    session: AsyncSession, document: ProjectDocument, chunks: int, tokens: int, verdict: str | None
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
            "injection_verdict": verdict,  # None for a duplicate: its original was scanned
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
    status = await ingest(
        ctx.app_sessions, store, job.organization_id, document_id,
        parser=ctx.services.get("document_parser"),
    )  # fmt: skip
    log.info("ingest.done", job_id=job.id, document_id=str(document_id), status=status)


HANDLERS: dict[str, Handler] = {INGEST_JOB: ingest_document}
