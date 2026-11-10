"""Requirements from OpenAPI and SQL chunks without a model (14 §6.1 step 3), and the ``/spec``
and ``/traceability`` read models (13 §2.14). Real PostgreSQL."""

from __future__ import annotations

import json
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context.ingest import INGEST_JOB, ingest_document
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.requirements import service
from aifp.requirements.structured import STRUCTURED_JOB, extract_structured_requirements
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)
from tests.integration.test_usage_analytics import upload

SPEC = json.dumps(
    {
        "openapi": "3.1.0",
        "info": {"title": "Shop API"},
        "paths": {
            "/items": {
                "get": {"operationId": "listItems", "summary": "List items"},
                "post": {"operationId": "createItem", "summary": "Create an item"},
            }
        },
        "components": {"schemas": {"Item": {"type": "object"}}},
    }
).encode()
SPEC_V2 = json.dumps(
    {
        "openapi": "3.1.0",
        "info": {"title": "Shop API v2"},
        "paths": {
            "/items": {"get": {"summary": "List all items"}},
            "/orders": {"post": {"summary": "Place an order"}},
        },
    }
).encode()
DDL = b"CREATE TABLE orders (\n  id int primary key\n);\n"


async def test_structured_documents_become_requirements(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner = db_urls[1]
    user, project = await org_with_project(users, "structured@spec.test")
    context = JobContext(
        app_sessions=app_sessions, services={"object_store": LocalObjectStore(OBJECT_ROOT)}
    )

    async def ingest(document_id: UUID) -> None:
        payload = {"document_id": str(document_id)}
        await ingest_document(
            Job(1, user.org_id, "ingestion", INGEST_JOB, payload, 1, 5, 0), context
        )

    async def extract(document_id: UUID) -> None:
        payload = {"document_id": str(document_id)}
        job = Job(2, user.org_id, "ingestion", STRUCTURED_JOB, payload, 1, 5, 0)
        await extract_structured_requirements(job, context)

    spec = await upload(user, project, "openapi.json", SPEC, "application/json")
    ddl = await upload(user, project, "schema.sql", DDL, "text/plain")
    await ingest(spec)
    await ingest(ddl)
    queued = await owner_sql(
        owner,
        "SELECT payload ->> 'document_id' FROM jobs WHERE job_type = :t ORDER BY id",
        {"t": STRUCTURED_JOB},
    )
    assert [q[0] for q in queued] == [str(spec), str(ddl)]  # ingestion queued the extraction
    await extract(spec)
    await extract(ddl)

    base = f"/api/v1/projects/{project}"
    listed = (await user.get(f"{base}/requirements")).json()["items"]
    assert [(r["req_key"], r["title"], r["created_by"], r["req_status"]) for r in listed] == [
        ("REQ-0001", "GET /items: List items", "system", "draft"),
        ("REQ-0002", "POST /items: Create an item", "system", "draft"),
        ("REQ-0003", "Data model: Item", "system", "draft"),
        ("REQ-0004", "Data model: orders", "system", "draft"),
    ]
    detail = (await user.get(f"{base}/requirements/{listed[0]['id']}")).json()
    assert [
        (link["relation"], link["target_kind"], link["target_ref"]) for link in detail["links"]
    ] == [
        ("derived_from", "document_chunk", None),
        ("implemented_by", "endpoint", "GET /items"),
    ]
    assert detail["source_refs"][0]["document_id"] == str(spec)

    # Running again, or reprocessing, adds nothing.
    await extract(spec)
    assert len((await user.get(f"{base}/requirements")).json()["items"]) == 4

    # A second file with the same endpoint links to the existing requirement; a new endpoint
    # becomes a new one.
    v2 = await upload(user, project, "openapi-v2.json", SPEC_V2, "application/json")
    await ingest(v2)
    await extract(v2)
    after = (await user.get(f"{base}/requirements")).json()["items"]
    assert [r["title"] for r in after][-1] == "POST /orders: Place an order"
    assert len(after) == 5
    sources = (await user.get(f"{base}/requirements/{listed[0]['id']}")).json()["links"]
    assert sum(1 for link in sources if link["relation"] == "derived_from") == 2

    # A quarantined chunk is never used.
    await owner_sql(owner, "DELETE FROM project_requirements WHERE req_key = 'REQ-0005'")
    await owner_sql(
        owner,
        "UPDATE document_chunks SET quarantined = true, scan_verdict = 'critical' "
        "WHERE document_id = :d AND metadata ->> 'path' = '/orders'",
        {"d": v2},
    )
    await extract(v2)
    assert len((await user.get(f"{base}/requirements")).json()["items"]) == 4

    # The specification and the traceability matrix.
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await service.add_link(
            s,
            organization_id=user.org_id,
            project_id=project,
            requirement_id=UUID(listed[0]["id"]),
            relation="implemented_by",
            target_kind="file",
            target_ref="app/items.py",
        )
        await service.add_link(
            s,
            organization_id=user.org_id,
            project_id=project,
            requirement_id=UUID(listed[0]["id"]),
            relation="verified_by",
            target_kind="test",
            target_ref="tests/test_items.py::test_list",
        )
    document = (await user.get(f"{base}/spec")).json()
    assert document["requirements_count"] == 4
    assert document["markdown"].startswith("# ")
    assert "## Functional requirements" in document["markdown"]
    assert "- **REQ-0001** (should) GET /items: List items" in document["markdown"]
    assert {s["filename"] for s in document["sources"]} == {
        "openapi.json",
        "openapi-v2.json",
        "schema.sql",
    }
    assert (document["conflicts"], document["ambiguities"]) == ([], [])
    version = document["version"]
    await user.patch(f"{base}/requirements/{listed[1]['id']}", json={"priority": "must"})
    assert (await user.get(f"{base}/spec")).json()["version"] == version + 1

    matrix = (await user.get(f"{base}/traceability")).json()
    assert matrix["totals"] == {
        "requirements": 4,
        "with_implementation": 1,
        "with_verification": 1,
        "implemented": 0,  # impl_status comes from gate evidence, not from links
    }
    first = matrix["rows"][0]
    assert (first["req_key"], first["files"], first["tests"], first["endpoints"]) == (
        "REQ-0001",
        ["app/items.py"],
        ["tests/test_items.py::test_list"],
        ["GET /items"],
    )
    assert len(first["sources"]) == 2
    exported = await user.get(f"{base}/traceability", params={"format": "csv"})
    assert exported.headers["content-type"].startswith("text/csv")
    rows = exported.text.splitlines()
    assert rows[0].startswith("req_key,kind,title,")
    assert rows[1].startswith("REQ-0001,functional,GET /items: List items,should,draft,")
    assert len(rows) == 5
    other, _ = await org_with_project(users, "other@structured.test")
    assert (await other.get(f"{base}/spec")).status_code == 404
