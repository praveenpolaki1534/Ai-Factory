"""The knowledge base API and job (17 §4, FR-EXT-05): built once per commit by the worker,
served as nine Markdown documents, and written into project memory without replacing what
another writer owns. The starter kit (React + FastAPI) is imported as the application."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import text

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.knowledge import documents
from aifp.knowledge.service import KNOWLEDGE_JOB, VERSION, is_ours, knowledge_build
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_planner import World, world  # noqa: F401 - fixture
from tests.integration.test_source_analysis import zipped

KIT = Path(__file__).resolve().parents[3] / "kits" / "fastapi-react"


async def test_the_knowledge_base_is_built_once_per_commit_and_served(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
) -> None:
    w = world
    w.users.app.state.workspace = workspace
    store = LocalObjectStore(OBJECT_ROOT)
    w.users.app.state.object_store = store
    ctx = JobContext(
        app_sessions=w.sessions, services={"workspace": workspace, "object_store": store}
    )
    url = f"{w.base}/knowledge"

    nothing = (await w.user.get(url)).json()
    assert nothing["status"] == "unavailable"
    assert (await w.user.get(f"{url}/DESIGN_SYSTEM.md")).status_code == 409

    # A ZIP of a working copy: its installed packages are left out at import.
    data = zipped(KIT, "hrms-main", {"frontend/node_modules/left/index.js": "x", ".DS_Store": ""})
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("hrms.zip", data, "application/zip")}
    )
    assert accepted.status_code in {201, 202}, accepted.text
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, w.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    [(details,)] = await owner_sql(
        w.owner_url,
        "SELECT payload FROM run_events WHERE project_id = :p AND type = 'project.source_imported'",
        {"p": w.project},
    )
    assert details["left_out"] == {"node_modules/": 1, ".DS_Store": 1}

    pending = (await w.user.get(url)).json()
    assert pending["status"] == "pending"
    commit = pending["commit_sha"]
    jobs = await w.owner_sql_jobs(KNOWLEDGE_JOB)
    assert jobs == [f"knowledge:{w.project}:{commit}:v{VERSION}"]
    # Asking again does not queue a second build.
    await w.user.get(url)
    assert len(await w.owner_sql_jobs(KNOWLEDGE_JOB)) == 1

    job = {"project_id": str(w.project), "commit": commit}
    await knowledge_build(Job(1, w.user.org_id, "default", KNOWLEDGE_JOB, job, 1, 2, 0), ctx)

    ready = (await w.user.get(url)).json()
    assert ready["status"] == "ready", ready
    assert ready["commit_sha"] == commit
    assert [d["name"] for d in ready["documents"]] == list(documents.NAMES)
    assert all(d["bytes"] > 200 for d in ready["documents"])
    summary = ready["summary"]
    assert summary["kind"] == "full-stack web application"
    assert {"React ^18.3.1", "FastAPI >=0.110"} <= set(summary["stack"])
    assert summary["components"] > 30
    assert summary["tokens"] > 100

    design = await w.user.get(f"{url}/DESIGN_SYSTEM.md")
    assert design.status_code == 200
    assert design.headers["content-type"].startswith("text/markdown")
    assert "`--color-primary`" in design.text
    assert (await w.user.get(f"{url}/SECRETS.md")).status_code == 404

    # The summaries became project memory, owned by the knowledge base.
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.user.org_id):
        entries = {
            e.kind: e
            for e in await memory.current_of_kinds(
                s,
                w.project,
                (
                    MemoryKind.PROJECT_SUMMARY,
                    MemoryKind.ARCHITECTURE_SUMMARY,
                    MemoryKind.CONVENTION,
                ),
            )
        }
    assert set(entries) == {"project_summary", "architecture_summary", "convention"}
    assert all(is_ours(e.source_refs) for e in entries.values())
    assert {e.owner_role for e in entries.values()} == {"orchestrator"}
    assert "Button — frontend/src/components/Button.tsx" in entries["architecture_summary"].content


async def test_memory_another_writer_owns_is_never_replaced(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
) -> None:
    w = world
    store = LocalObjectStore(OBJECT_ROOT)
    ctx = JobContext(
        app_sessions=w.sessions, services={"workspace": workspace, "object_store": store}
    )
    w.users.app.state.workspace = workspace
    data = zipped(KIT, "hrms-main")
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("hrms.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, w.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.user.org_id):
        await memory.put(
            s,
            organization_id=w.user.org_id,
            project_id=w.project,
            kind=MemoryKind.ARCHITECTURE_SUMMARY,
            content="# The architect's own summary",
            owner_role="architect",
        )
        commit = await s.scalar(
            text(
                "SELECT v.commit_sha FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": w.project},
        )
    job = {"project_id": str(w.project), "commit": str(commit)}
    await knowledge_build(Job(1, w.user.org_id, "default", KNOWLEDGE_JOB, job, 1, 2, 0), ctx)
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.user.org_id):
        architecture = await memory.current(s, w.project, MemoryKind.ARCHITECTURE_SUMMARY)
        project = await memory.current(s, w.project, MemoryKind.PROJECT_SUMMARY)
    assert architecture is not None
    assert architecture.owner_role == "architect"
    assert architecture.content == "# The architect's own summary"
    assert project is not None
    assert is_ours(project.source_refs)
    # A second build of the same commit reads the stored one and writes nothing new.
    await knowledge_build(Job(2, w.user.org_id, "default", KNOWLEDGE_JOB, job, 1, 2, 0), ctx)
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.user.org_id):
        again = await memory.current(s, w.project, MemoryKind.PROJECT_SUMMARY)
    assert again is not None
    assert again.version == project.version


async def test_a_build_that_ran_out_is_reported_not_queued_on_every_poll(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
) -> None:
    """Found in the live walkthrough: a build that always failed was queued again on each poll
    of the page, and the page said it was being built forever."""
    w = world
    w.users.app.state.workspace = workspace
    store = LocalObjectStore(OBJECT_ROOT)
    w.users.app.state.object_store = store
    ctx = JobContext(
        app_sessions=w.sessions, services={"workspace": workspace, "object_store": store}
    )
    url = f"{w.base}/knowledge"
    data = zipped(KIT, "hrms-main", {})
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("hrms.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, w.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    assert (await w.user.get(url)).json()["status"] == "pending"

    # Its deliveries ran out (what the worker records for a job that failed on each).
    error = {"type": "FileNotFoundError", "message": "the path is too long"}
    await owner_sql(
        w.owner_url,
        "UPDATE jobs SET status = 'dead', attempts = 2, finished_at = now(), "
        "last_error = CAST(:e AS jsonb) WHERE job_type = :t",
        {"e": json.dumps(error), "t": KNOWLEDGE_JOB},
    )
    failed = (await w.user.get(url)).json()
    assert failed["status"] == "failed", failed
    assert failed["reason"] == (
        "The last build stopped: it failed on each of 2 deliveries "
        "(FileNotFoundError: the path is too long)."
    )
    assert failed["retry_at"] is not None
    document = await w.user.get(f"{url}/DESIGN_SYSTEM.md")
    assert document.status_code == 409
    assert "The last build stopped" in document.json()["detail"]
    assert len(await w.owner_sql_jobs(KNOWLEDGE_JOB)) == 1  # asking did not queue another

    # Once the failure is old enough, asking queues a new build.
    await owner_sql(
        w.owner_url,
        "UPDATE jobs SET finished_at = now() - interval '11 minutes' WHERE job_type = :t",
        {"t": KNOWLEDGE_JOB},
    )
    assert (await w.user.get(url)).json()["status"] == "pending"
    assert len(await w.owner_sql_jobs(KNOWLEDGE_JOB)) == 2
