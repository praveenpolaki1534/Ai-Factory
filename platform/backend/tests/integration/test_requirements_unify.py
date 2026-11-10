"""Unifying requirements from several documents (14 §6.1 steps 5, 7, 8): a duplicate is merged
with its sources, a conflict is resolved by document precedence, and one without a winner waits
for a person. Real PostgreSQL and ingestion; no model."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context.ingest import INGEST_JOB, ingest_document
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.requirements import service
from aifp.requirements.unify import UNIFY_JOB, unify_requirements
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)
from tests.integration.test_usage_analytics import upload


async def test_duplicates_merge_and_conflicts_follow_precedence(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner = db_urls[1]
    user, project = await org_with_project(users, "unify@spec.test")
    context = JobContext(
        app_sessions=app_sessions, services={"object_store": LocalObjectStore(OBJECT_ROOT)}
    )
    chunks: dict[str, UUID] = {}
    for name, kind in (("prd.md", "prd"), ("notes.md", "reference")):
        document = await upload(user, project, name, f"# {name}\n\nText.\n".encode(), "text/plain")
        payload = {"document_id": str(document)}
        await ingest_document(
            Job(1, user.org_id, "ingestion", INGEST_JOB, payload, 1, 5, 0), context
        )
        await owner_sql(
            owner,
            "UPDATE project_documents SET doc_kind = :k WHERE id = :d",
            {"k": kind, "d": document},
        )
        [row] = await owner_sql(
            owner,
            "SELECT id FROM document_chunks WHERE document_id = :d ORDER BY ordinal LIMIT 1",
            {"d": document},
        )
        chunks[kind] = row[0]

    async def add(title: str, source: str, parent: UUID | None = None) -> Any:
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
            return await service.create(
                s,
                organization_id=user.org_id,
                project_id=project,
                kind="acceptance_criterion" if parent else "functional",
                title=title,
                description="",
                parent_id=parent,
                source_refs=[{"chunk_id": str(chunks[source]), "quote": title[:40]}],
            )

    twelve = await add("Passwords have a minimum length of 12 characters", "prd")
    eight = await add("Passwords have a minimum length of 8 characters", "reference")
    export = await add("Users can export their orders as CSV files", "prd")
    again = await add("Users can export orders as CSV files.", "reference")
    criterion = await add("The file has a header row", "reference", parent=again.id)
    thirty = await add("Sessions expire after 30 minutes of inactivity", "reference")
    sixty = await add("Sessions expire after 60 minutes of inactivity", "reference")

    job = Job(3, user.org_id, "ingestion", UNIFY_JOB, {"project_id": str(project)}, 1, 5, 0)
    await unify_requirements(job, context)

    base = f"/api/v1/projects/{project}"

    async def rows() -> dict[str, dict[str, Any]]:
        items = (await user.get(f"{base}/requirements")).json()["items"]
        return {r["req_key"]: r for r in items}

    async def links(requirement_id: UUID) -> list[tuple[str, str, str | None]]:
        detail = (await user.get(f"{base}/requirements/{requirement_id}")).json()
        return [
            (link["relation"], link["target_kind"], link["target_id"])
            for link in detail["links"]
            if link["relation"] != "derived_from"
        ]

    found = await rows()
    assert {k: r["req_status"] for k, r in found.items()} == {
        twelve.req_key: "draft",  # the PRD outranks the notes
        eight.req_key: "superseded",
        export.req_key: "draft",
        again.req_key: "duplicate",
        criterion.req_key: "duplicate",  # follows its parent
        thirty.req_key: "conflicting",  # same precedence: a person decides
        sixty.req_key: "conflicting",
    }
    assert await links(again.id) == [("duplicates", "requirement", str(export.id))]
    assert await links(twelve.id) == [("supersedes", "requirement", str(eight.id))]
    assert await links(thirty.id) == [("conflicts_with", "requirement", str(sixty.id))]
    assert await links(sixty.id) == [("conflicts_with", "requirement", str(thirty.id))]
    # The kept requirement took over the duplicate's source.
    kept = (await user.get(f"{base}/requirements/{export.id}")).json()
    derived = {link["target_id"] for link in kept["links"] if link["relation"] == "derived_from"}
    assert derived == {str(chunks["prd"]), str(chunks["reference"])}
    assert len(kept["source_refs"]) == 2
    group = found[thirty.req_key]["conflict_group_id"]
    assert group is not None
    assert found[sixty.req_key]["conflict_group_id"] == group
    assert found[thirty.req_key]["impl_status"] == "needs_human_input"
    assert found[eight.req_key]["conflict_group_id"] == found[twelve.req_key]["conflict_group_id"]
    spec = (await user.get(f"{base}/spec")).json()
    assert len(spec["conflicts"]) == 1
    [event] = await owner_sql(
        owner, "SELECT payload FROM run_events WHERE type = 'requirements.unified'"
    )
    assert (event[0]["duplicates"], event[0]["superseded"], event[0]["conflict_groups"]) == (
        1,
        1,
        1,
    )

    # A second pass changes nothing: the open conflict is still reported, no row is touched.
    versions = {k: r["version"] for k, r in found.items()}
    response = await user.post(f"{base}/requirements/unify")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "compared": 4,
        "duplicates": 0,
        "superseded": 0,
        "conflict_groups": 1,
        "borderline": 0,
    }
    assert {k: r["version"] for k, r in (await rows()).items()} == versions

    # The person keeps one; the conflict is closed and stays closed.
    kept_one = await user.patch(
        f"{base}/requirements/{thirty.id}",
        json={"conflict_resolution": {"keep_id": str(thirty.id)}},
    )
    assert kept_one.status_code == 200, kept_one.text
    assert (await user.post(f"{base}/requirements/unify")).json()["conflict_groups"] == 0
    final = await rows()
    assert (final[thirty.req_key]["req_status"], final[sixty.req_key]["req_status"]) == (
        "confirmed",
        "rejected",
    )
