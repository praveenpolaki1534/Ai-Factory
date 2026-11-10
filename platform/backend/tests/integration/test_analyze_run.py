"""The ``analyze`` run end to end (13 §2.9): the prompt becomes a stored document, documents
are ingested, requirements extracted and unified, and the run ends with its outcome. Real
PostgreSQL and ingestion; a scripted model."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.analysis import run_analyze
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.service import ANALYZE_JOB
from aifp.orchestrator.tick import tick
from tests.integration.conftest import OBJECT_ROOT, ApiUser, Users, owner_sql
from tests.integration.test_analyst import ANSWER, MODELS
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    gateway,
    org_with_project,
    system_sessions,
    verify_all,
)
from tests.integration.test_registry import seed
from tests.integration.test_usage_analytics import JsonAnswer, upload

SPEC = json.dumps(
    {
        "openapi": "3.1.0",
        "info": {"title": "Shop API"},
        "paths": {"/items": {"get": {"summary": "List items"}}},
    }
).encode()
PROMPT = "Build a shop.\n\nUsers can sign in with email and password.\n\nPages load fast."


async def test_analyze_run_builds_the_specification(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_url: str,
) -> None:
    await seed(system_url)
    await verify_all(db_urls[1])
    owner = db_urls[1]
    user, project = await org_with_project(users, "analyze@spec.test")
    model = JsonAnswer(answer=ANSWER)
    context = JobContext(
        app_sessions=app_sessions,
        services={
            "llm_gateway": gateway(app_sessions, dict.fromkeys(MODELS, model)),
            "object_store": LocalObjectStore(OBJECT_ROOT),
        },
    )
    base = f"/api/v1/projects/{project}"

    async def step(who: ApiUser, run_id: UUID) -> str:
        async with (
            app_sessions() as s,
            tenant_transaction(s, user_id=None, org_id=who.org_id),
        ):
            return (await tick(s, run_id)).status

    async def job(who: ApiUser, run_id: UUID) -> None:
        payload: dict[str, Any] = {"run_id": str(run_id)}
        await run_analyze(Job(7, who.org_id, "agents", ANALYZE_JOB, payload, 1, 5, 0), context)

    # Nothing to analyse is refused before a run exists.
    empty = await user.post(f"{base}/analyze", json={})
    assert empty.status_code == 422, empty.text
    assert empty.json()["errors"][0]["type"] == "missing_input"
    repo = await user.post(f"{base}/analyze", json={"prompt": "x", "include_repository": True})
    assert repo.status_code == 422

    spec = await upload(user, project, "openapi.json", SPEC, "application/json")  # not ingested
    started = await user.post(
        f"{base}/analyze", json={"prompt": PROMPT}, headers={"Idempotency-Key": "analyze-1"}
    )
    assert started.status_code == 202, started.text
    run = started.json()
    assert (run["kind"], run["status"]) == ("analyze", "queued")
    run_id = UUID(run["id"])
    again = await user.post(
        f"{base}/analyze", json={"prompt": PROMPT}, headers={"Idempotency-Key": "analyze-1"}
    )
    assert again.json()["id"] == run["id"]

    assert await step(user, run_id) == "running"
    queued = await owner_sql(
        owner, "SELECT payload, queue FROM jobs WHERE job_type = :t", {"t": ANALYZE_JOB}
    )
    assert [(q[0], q[1]) for q in queued] == [({"run_id": str(run_id)}, "agents")]
    assert (await user.get(base)).json()["status"] == "analyzing"

    await job(user, run_id)
    assert await step(user, run_id) == "completed"
    done = (await user.get(f"{base}/runs/{run_id}")).json()
    analysis = done["summary"]["analysis"]
    assert (analysis["status"], analysis["documents"], analysis["analysed"]) == (
        "completed",
        2,
        2,
    )
    assert analysis["failures"] == []
    assert analysis["problems"] == []
    # One requirement from the OpenAPI operation, three (and a criterion) from the prompt.
    assert (analysis["created"], analysis["requirements"], analysis["ambiguities"]) == (4, 5, 2)
    assert model.calls == 1  # the OpenAPI file has no prose for the model

    # The prompt is a stored, ingested PRD; the upload was ingested by the run.
    documents = await owner_sql(
        owner,
        "SELECT id, filename, doc_kind, status, metadata ->> 'origin' FROM project_documents "
        "WHERE project_id = :p ORDER BY filename",
        {"p": project},
    )
    assert [tuple(d[1:]) for d in documents] == [
        ("openapi.json", "other", "ingested", None),
        ("prompt-1.md", "prd", "ingested", "prompt"),
    ]
    assert documents[0][0] == spec
    assert analysis["prompt_document_id"] == str(documents[1][0])
    listed = (await user.get(f"{base}/requirements")).json()["items"]
    titles = {r["title"] for r in listed}
    assert {"GET /items: List items", "Users can sign in with email and password"} <= titles
    signin = next(r for r in listed if r["title"].startswith("Users can sign in"))
    assert signin["source_refs"][0]["document_id"] == str(documents[1][0])
    events = await owner_sql(
        owner, "SELECT type FROM run_events WHERE run_id = :r ORDER BY id", {"r": run_id}
    )
    assert "run.analysis_ready" in [e[0] for e in events]

    # The job is idempotent once the outcome is recorded.
    await job(user, run_id)
    assert model.calls == 1

    # The same prompt again reuses its document and adds no requirement.
    second = await user.post(f"{base}/analyze", json={"prompt": PROMPT})
    second_id = UUID(second.json()["id"])
    await step(user, second_id)
    await job(user, second_id)
    assert await step(user, second_id) == "completed"
    repeat = (await user.get(f"{base}/runs/{second_id}")).json()["summary"]["analysis"]
    assert (repeat["created"], repeat["requirements"]) == (0, 5)
    count = await owner_sql(
        owner, "SELECT count(*) FROM project_documents WHERE project_id = :p", {"p": project}
    )
    assert count[0][0] == 2

    # A run whose only document cannot be analysed fails with the reason.
    other, other_project = await org_with_project(users, "analyze-fail@spec.test")
    model.answer = {"oops": True}
    failing = await other.post(
        f"/api/v1/projects/{other_project}/analyze", json={"prompt": "Build a blog with posts."}
    )
    failing_id = UUID(failing.json()["id"])
    await step(other, failing_id)
    await job(other, failing_id)
    assert await step(other, failing_id) == "failed"
    failed = (await other.get(f"/api/v1/projects/{other_project}/runs/{failing_id}")).json()
    assert failed["failure_reason"] == "internal_error"
    assert failed["summary"]["analysis"]["failures"][0]["error"] == "invalid_output"
    assert "invalid_output" in failed["summary"]["analysis"]["problems"][0]
    # Another tenant cannot start an analysis here.
    assert (await other.post(f"{base}/analyze", json={"prompt": "x"})).status_code == 404
