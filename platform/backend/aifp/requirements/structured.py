"""Requirements from structured documents, without a model (14 §6.1 step 3).

OpenAPI and SQL schema files already state what must exist, so their chunks become requirements
deterministically:

- an ``api_operation`` chunk → a functional requirement ``GET /items: List items``, linked to
  the endpoint (``target_kind = endpoint``, ``GET /items``);
- a ``schema_entity`` chunk → a functional requirement ``Data model: Item``.

Each requirement cites its chunk (``source_refs`` and a ``derived_from`` link). The job is
idempotent: an endpoint or entity that already has a requirement only gains a link to the new
chunk, so reprocessing a document or uploading a second file with the same endpoint adds no
duplicate. Quarantined chunks are never used (09 SC-38). Prose documents need the requirements
analyst (a model) and are not handled here.

``extract_structured_requirements`` (queue ``ingestion``) runs after a document is ingested.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.requirements import service, unify

log = get_logger(__name__)

STRUCTURED_JOB = "extract_structured_requirements"
MAX_PER_DOCUMENT = 500


async def request(session: AsyncSession, *, organization_id: UUID, document_id: UUID) -> bool:
    return await queue.enqueue(
        session,
        job_type=STRUCTURED_JOB,
        queue="ingestion",
        organization_id=organization_id,
        dedupe_key=str(document_id),
        payload={"document_id": str(document_id)},
    )


def _title(kind: str, content: str, metadata: dict[str, Any]) -> tuple[str, str | None]:
    """The requirement's title and, for operations, its endpoint reference."""
    if kind == "api_operation":
        endpoint = f"{metadata.get('method', '')} {metadata.get('path', '')}".strip()
        first = content.split("\n", 1)[0].strip()
        return (first if first.startswith(endpoint) else endpoint)[:300], endpoint
    return f"Data model: {metadata.get('entity') or 'entity'}"[:300], None


async def _existing(
    session: AsyncSession, project_id: UUID, title: str, endpoint: str | None
) -> UUID | None:
    if endpoint is not None:
        found = await session.scalar(
            text(
                "SELECT requirement_id FROM requirement_links WHERE project_id = :p "
                "AND target_kind = 'endpoint' AND target_ref = :ref ORDER BY created_at LIMIT 1"
            ),
            {"p": project_id, "ref": endpoint},
        )
    else:
        found = await session.scalar(
            text(
                "SELECT id FROM project_requirements WHERE project_id = :p AND title = :t "
                "AND created_by = 'system' ORDER BY created_at LIMIT 1"
            ),
            {"p": project_id, "t": title},
        )
    return UUID(str(found)) if found is not None else None


async def extract(
    sessions: async_sessionmaker[AsyncSession], org_id: UUID, document_id: UUID
) -> tuple[int, int]:
    """Create requirements from one document's structured chunks: (created, linked)."""
    created = linked = 0
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        document = (
            await session.execute(
                text(
                    "SELECT project_id, filename FROM project_documents WHERE id = :d "
                    "AND deleted_at IS NULL AND status = 'ingested'"
                ),
                {"d": document_id},
            )
        ).one_or_none()
        if document is None:
            return 0, 0
        project_id: UUID = document[0]
        chunks = (
            await session.execute(
                text(
                    "SELECT id, kind, content, metadata FROM document_chunks "
                    "WHERE document_id = :d AND NOT quarantined "
                    "AND kind IN ('api_operation', 'schema_entity') ORDER BY ordinal LIMIT :n"
                ),
                {"d": document_id, "n": MAX_PER_DOCUMENT},
            )
        ).all()
        for chunk_id, kind, content, metadata in chunks:
            title, endpoint = _title(kind, content, dict(metadata or {}))
            existing = await _existing(session, project_id, title, endpoint)
            if existing is not None:
                await service.add_link(
                    session,
                    organization_id=org_id,
                    project_id=project_id,
                    requirement_id=existing,
                    relation="derived_from",
                    target_kind="document_chunk",
                    target_id=chunk_id,
                    created_by="system",
                )
                linked += 1
                continue
            requirement = await service.create(
                session,
                organization_id=org_id,
                project_id=project_id,
                kind="functional",
                title=title,
                description=content[:20_000],
                created_by="system",
                source_refs=[
                    {
                        "document_id": str(document_id),
                        "chunk_id": str(chunk_id),
                        "quote": content.split("\n", 1)[0][:200],
                    }
                ],
            )
            if endpoint is not None:
                await service.add_link(
                    session,
                    organization_id=org_id,
                    project_id=project_id,
                    requirement_id=requirement.id,
                    relation="implemented_by",
                    target_kind="endpoint",
                    target_ref=endpoint,
                    created_by="system",
                )
            created += 1
    return created, linked


async def extract_structured_requirements(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "extract_structured_requirements jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        document_id = UUID(str(job.payload["document_id"]))
    except (KeyError, ValueError) as exc:
        msg = "payload field 'document_id' is missing or not a UUID"
        raise PermanentJobError(msg) from exc
    created, linked = await extract(ctx.app_sessions, job.organization_id, document_id)
    if created:
        await unify.request_for_document(ctx.app_sessions, job.organization_id, document_id)
    log.info(
        "requirements.structured",
        job_id=job.id,
        document_id=str(document_id),
        created=created,
        linked=linked,
    )


HANDLERS: dict[str, Handler] = {STRUCTURED_JOB: extract_structured_requirements}
