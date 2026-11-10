"""``ingest_document`` end to end (03 §8.1, E4.1): uploads become chunks with structure, the
status and events follow, duplicates carry no chunks, formats without an extractor wait, and
another tenant sees nothing. Real PostgreSQL and the local object store."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context.ingest import INGEST_JOB, ingest_document
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)
from tests.integration.test_documents import PDF
from tests.integration.test_usage_analytics import upload

PRD = b"""# Shop PRD

## Goals

Sell things online.

## API

| Method | Path |
|---|---|
| GET | /items |
"""
SPEC = (
    b'{"openapi": "3.1.0", "info": {"title": "Shop API"}, "paths": {"/items": {"get": '
    b'{"operationId": "listItems", "summary": "List items"}}}}'
)


def job(org: UUID, document_id: UUID) -> Job:
    payload = {"document_id": str(document_id)}
    return Job(1, org, "ingestion", INGEST_JOB, payload, 1, 5, 0)


async def document(owner: str, document_id: UUID) -> Any:
    [row] = await owner_sql(
        owner,
        "SELECT status, char_count, token_count, metadata -> 'ingestion', error, ingested_at "
        "FROM project_documents WHERE id = :d",
        {"d": document_id},
    )
    return row


async def chunks(owner: str, document_id: UUID) -> list[Any]:
    return await owner_sql(
        owner,
        "SELECT kind, heading_path, split_part(content, E'\\n', 1), metadata, content_tokens "
        "FROM document_chunks WHERE document_id = :d ORDER BY ordinal",
        {"d": document_id},
    )


async def test_uploads_are_ingested_into_chunks(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner = db_urls[1]
    user, project = await org_with_project(users, "ingest@docs.test")
    context = JobContext(
        app_sessions=app_sessions, services={"object_store": LocalObjectStore(OBJECT_ROOT)}
    )
    prd = await upload(user, project, "PRD.md", PRD, "text/markdown")
    spec = await upload(user, project, "openapi.json", SPEC, "application/json")
    copy = await upload(user, project, "PRD-copy.md", PRD, "text/markdown")
    pdf = await upload(user, project, "spec.pdf", PDF, "application/pdf")
    queued = await owner_sql(
        owner,
        "SELECT count(*) FROM jobs WHERE job_type = :t AND status = 'queued'",
        {"t": INGEST_JOB},
    )
    assert queued[0][0] == 4  # one per upload

    for doc in (prd, spec, copy, pdf):
        await ingest_document(job(user.org_id, doc), context)

    status, chars, tokens, ingestion, error, ingested_at = await document(owner, prd)
    assert (status, chars, error) == ("ingested", len(PRD.decode()), None)
    assert ingestion["chunks"] == 2
    assert ingested_at is not None
    found = await chunks(owner, prd)
    assert [(r[0], r[1], r[2], r[3]["lines"]) for r in found] == [
        ("text", ["Shop PRD", "Goals"], "Sell things online.", [5, 5]),
        ("table", ["Shop PRD", "API"], "| Method | Path |", [9, 11]),
    ]
    assert tokens == sum(r[4] for r in found) > 0

    [operation] = await chunks(owner, spec)
    assert (operation[0], operation[2]) == ("api_operation", "GET /items: List items")
    assert operation[3] == {"method": "GET", "path": "/items", "operation_id": "listItems"}

    # An exact duplicate is ingested without chunks; its original carries them.
    status, _, _, ingestion, _, _ = await document(owner, copy)
    assert (status, ingestion["status"], ingestion["duplicate_of"]) == (
        "ingested",
        "duplicate",
        str(prd),
    )
    assert await chunks(owner, copy) == []

    # No extractor for PDF yet: it waits as uploaded.
    status, _, _, ingestion, _, _ = await document(owner, pdf)
    assert (status, ingestion) == (
        "uploaded",
        {"status": "skipped", "reason": "needs_extractor", "at": ingestion["at"]},
    )

    events = await owner_sql(
        owner,
        "SELECT type, payload FROM run_events WHERE type LIKE 'document.%' "
        "AND payload ->> 'document_id' = :d ORDER BY id",
        {"d": str(prd)},
    )
    assert [(e[0], e[1].get("from"), e[1].get("to")) for e in events] == [
        ("document.uploaded", None, None),
        ("document.status_changed", "uploaded", "extracting"),
        ("document.status_changed", "extracting", "ingested"),
        ("document.ingested", None, None),
    ]
    assert events[3][1] == {
        "document_id": str(prd),
        "chunks": 2,
        "token_count": tokens,
        "page_count": None,
        "injection_verdict": None,
    }
    classify = await owner_sql(
        owner,
        "SELECT payload ->> 'document_id' FROM jobs WHERE job_type = 'classify_document' "
        "ORDER BY id",
    )
    assert {c[0] for c in classify} == {str(prd), str(spec)}  # not the duplicate or the PDF

    # Running the job again changes nothing.
    await ingest_document(job(user.org_id, prd), context)
    assert len(await chunks(owner, prd)) == 2

    # Another tenant's job cannot touch the document (RLS): it is simply not found.
    other, _ = await org_with_project(users, "other@docs.test")
    await owner_sql(
        owner, "UPDATE project_documents SET status = 'uploaded' WHERE id = :d", {"d": spec}
    )
    await ingest_document(job(other.org_id, spec), context)
    assert (await document(owner, spec))[0] == "uploaded"
