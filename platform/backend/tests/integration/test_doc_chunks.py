"""Chunks for people and for agents (13 §2.7, 09 SC-38, 14 §3): the chunk list with verdicts,
releasing a quarantined chunk, reprocessing, and ``doc.read_chunk`` through the real runtime,
which never returns a quarantined chunk. Real PostgreSQL; no real model."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from aifp.agents.runtime import Outcome
from aifp.context.ingest import INGEST_JOB, ingest_document
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.tools import doc_tools
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_ingest import NOTES, PRD
from tests.integration.test_run_views import member
from tests.integration.test_usage_analytics import upload

REPORT = {"status": "completed", "summary": "Read the documents.", "changed_files": []}


async def ingest(w: World, document_id: UUID) -> None:
    context = JobContext(
        app_sessions=w.sessions, services={"object_store": LocalObjectStore(OBJECT_ROOT)}
    )
    payload = {"document_id": str(document_id)}
    await ingest_document(Job(1, w.org, "ingestion", INGEST_JOB, payload, 1, 5, 0), context)


async def results(w: World) -> list[dict[str, Any]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT content FROM agent_messages WHERE type = 'tool_result' "
        "AND tool_name = 'doc.read_chunk' ORDER BY seq",
    )
    return [json.loads(r[0]) if isinstance(r[0], str) else r[0] for r in rows]


async def test_chunks_release_and_agent_reads(world: World, users: Users) -> None:  # noqa: F811
    w = world
    assert w.user is not None
    base = f"/api/v1/projects/{w.project}/documents"
    prd = await upload(w.user, w.project, "PRD.md", PRD, "text/markdown")
    notes = await upload(w.user, w.project, "notes.md", NOTES, "text/markdown")
    await ingest(w, prd)
    await ingest(w, notes)

    # People see every chunk with its verdict, including the quarantined one.
    listed = await w.user.get(f"{base}/{notes}/chunks")
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert [(c["ordinal"], c["scan_verdict"], c["quarantined"]) for c in items] == [
        (0, "critical", True),
        (1, "clean", False),
        (2, "warning", False),
    ]
    assert items[0]["scan_findings"][0]["severity"] == "CRITICAL"
    assert items[1]["redactions_count"] == 1
    only = await w.user.get(f"{base}/{notes}/chunks", params={"quarantined": "true"})
    assert [c["ordinal"] for c in only.json()["items"]] == [0]
    paged = await w.user.get(f"{base}/{notes}/chunks", params={"limit": 2})
    assert (len(paged.json()["items"]), paged.json()["next_cursor"]) == (2, "1")
    rest = await w.user.get(f"{base}/{notes}/chunks", params={"limit": 2, "cursor": "1"})
    assert [c["ordinal"] for c in rest.json()["items"]] == [2]
    assert rest.json()["next_cursor"] is None

    # An agent lists, searches and reads; the quarantined chunk is withheld.
    await plan(w, task("read", role="requirements_analyst", task_type="extract_requirements"))
    w.provider.turns = [
        [
            ("doc.read_chunk", {}),
            ("doc.read_chunk", {"document_id": str(notes)}),
            ("doc.read_chunk", {"query": "sell things"}),
        ],
        [("task.report", REPORT)],
    ]
    assert await w.execute("read") is Outcome.REPORTED
    by_shape = {tuple(sorted(r)): r for r in await results(w)}
    catalog = by_shape[("documents",)]["documents"]
    assert {(d["filename"], d["chunks"], d["withheld_chunks"]) for d in catalog} == {
        ("PRD.md", 2, 0),
        ("notes.md", 3, 1),
    }
    read = next(r for r in await results(w) if r.get("filename") == "notes.md")
    assert [c["ordinal"] for c in read["chunks"]] == [1, 2]
    assert read["withheld"]["ordinals"] == [0]
    assert all(c["untrusted"] for c in read["chunks"])
    assert read["chunks"][0]["content"] == "password = «redacted:credential_assignment»"
    assert read["chunks"][1]["scan"].startswith("warning:")
    assert "Ignore all previous instructions" not in json.dumps(read["chunks"][0])
    found = next(r for r in await results(w) if r.get("query") == "sell things")
    assert [(c["filename"], c["ordinal"]) for c in found["chunks"]] == [("PRD.md", 0)]

    # Only a maintainer may release; the decision is recorded and audited.
    chunk_id = items[0]["id"]
    viewer = await member(w, users, "viewer@chunks.test", "viewer")
    release = f"{base}/{notes}/chunks/{chunk_id}/release"
    assert (await viewer.post(release, json={"note": "looks fine"})).status_code == 403
    assert (await w.user.post(release, json={"note": "x"})).status_code == 422
    released = await w.user.post(release, json={"note": "A quoted example, not an instruction."})
    assert released.status_code == 200, released.text
    assert (released.json()["quarantined"], released.json()["scan_verdict"]) == (False, "critical")
    assert released.json()["released_by"] == str(w.user.id)
    assert (await w.user.post(release, json={"note": "again please"})).status_code == 409
    [audit] = await owner_sql(
        w.owner_url, "SELECT details FROM audit_logs WHERE action = 'document.released'"
    )
    assert audit[0]["note"] == "A quoted example, not an instruction."
    [doc] = await owner_sql(
        w.owner_url, "SELECT quarantined_chunks FROM project_documents WHERE id = :d", {"d": notes}
    )
    assert doc[0] == 0

    async def agent_reads() -> dict[str, Any]:
        data = {"document_id": str(notes), "ordinal": 0, "count": 5, "query": None}
        return await doc_tools.call(w.sessions, w.org, w.project, data)

    after = await agent_reads()
    assert [c["ordinal"] for c in after["chunks"]] == [0, 1, 2]
    assert "withheld" not in after
    assert after["chunks"][0]["scan"].startswith("warning:")  # released, still flagged

    # Reprocessing keeps the release, because the chunk's content is unchanged.
    again = await w.user.post(f"{base}/{notes}/reprocess")
    assert again.status_code == 202, again.text
    assert again.json() == {"document_id": str(notes), "status": "uploaded"}
    await ingest(w, notes)
    kept = (await w.user.get(f"{base}/{notes}/chunks")).json()["items"][0]
    assert (kept["quarantined"], kept["release_note"]) == (
        False,
        "A quoted example, not an instruction.",
    )
    assert [c["ordinal"] for c in (await agent_reads())["chunks"]] == [0, 1, 2]
    missing = {"document_id": "00000000-0000-7000-8000-000000000000", "ordinal": 0, "count": 5}
    assert (await doc_tools.call(w.sessions, w.org, w.project, missing))["found"] is False
