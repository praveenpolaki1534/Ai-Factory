"""Exports through the API and the worker job (13 §2.23, 09 SC-44): a validated checkpoint
becomes a scanned ZIP. Scripted agents and local gates; no real model is called."""

from __future__ import annotations

import hashlib
import io
import zipfile
from uuid import UUID, uuid4

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.exports.service import EXPORT_JOB, export_build
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def build(w: World, export_id: str) -> None:
    """Run the queued export job the way the worker would."""
    job = Job(
        1,
        w.org,
        "export",
        EXPORT_JOB,
        {"export_id": export_id, "project_id": str(w.project)},
        1,
        3,
        0,
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"workspace": w.executor.workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    await export_build(job, ctx)


async def test_a_checkpoint_is_exported_as_a_scanned_zip(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    exports = f"{base(w)}/exports"
    early = await owner(w).post(exports, json={})
    assert early.status_code == 409, early.text  # no validated checkpoint yet
    assert (await owner(w).get(f"{base(w)}/export")).status_code == 404

    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    viewer = await member(w, users, "viewer@exports.test", "viewer")
    assert (await viewer.post(exports, json={})).status_code == 403
    assert (await owner(w).post(exports, json={"kind": "docs_zip"})).status_code == 422
    unknown = await owner(w).post(exports, json={"version_id": str(uuid4())})
    assert unknown.status_code == 422

    created = await owner(w).post(exports, json={})
    assert created.status_code == 202, created.text
    job = created.json()
    assert (job["kind"], job["status"], job["version_id"]) == (
        "source_zip", "queued", state["version_id"],
    )  # fmt: skip
    assert job["commit_sha"] == state["commit"]
    assert created.headers["location"].endswith(f"/exports/{job['id']}")
    again = await owner(w).post(exports, json={})
    assert (again.status_code, again.json()["id"]) == (200, job["id"])  # one job in progress
    queued = await owner_sql(
        w.owner_url, "SELECT queue, dedupe_key FROM jobs WHERE job_type = 'export_build'"
    )
    assert [tuple(q) for q in queued] == [("export", job["id"])]
    not_ready = await viewer.get(f"{exports}/{job['id']}/download")
    assert (not_ready.status_code, not_ready.json()["code"]) == (409, "export_not_ready")

    await build(w, job["id"])
    done = (await viewer.get(f"{exports}/{job['id']}")).json()
    assert done["status"] == "succeeded"
    assert done["size_bytes"] > 0
    assert done["download_expires_at"] is not None
    scan = done["secret_scan"]
    assert (scan["blocked"], scan["findings_count"], scan["findings"]) == (False, 0, [])
    assert scan["files_exported"] >= 3
    listed = (await viewer.get(exports)).json()["items"]
    assert [e["id"] for e in listed] == [job["id"]]
    assert (await viewer.get(f"{base(w)}/export")).json()["id"] == job["id"]

    download = await viewer.get(f"{exports}/{job['id']}/download")
    assert download.status_code == 200, download.text
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert hashlib.sha256(download.content).hexdigest() == done["sha256"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        report = archive.read("SECURITY_REPORT.md").decode()
        description = archive.read(".ai-factory/DESCRIPTION.md").decode()
    assert {"app/main.py", "tests/test_main.py", "SECURITY_REPORT.md"} <= names
    assert ".ai-factory/plans/1-plan.md" in names
    assert description.startswith("# ")
    assert f"commit `{state['commit']}`" in report
    assert not any(n.startswith((".git/", "__pycache__/")) or "/__pycache__/" in n for n in names)
    audits = await owner_sql(
        w.owner_url,
        "SELECT action FROM audit_logs WHERE action LIKE 'export.%' ORDER BY id",
    )
    assert [a[0] for a in audits] == ["export.create", "export.download"]
    events = await owner_sql(
        w.owner_url,
        "SELECT payload->>'to' FROM run_events WHERE type = 'export.status_changed' ORDER BY id",
    )
    assert [e[0] for e in events] == ["queued", "running", "succeeded"]

    # Without the tests and the context files, as the options ask.
    lean = await owner(w).post(
        exports,
        json={"options": {"include_tests": False, "include_ai_factory_context": False}},
    )
    assert lean.status_code == 202, lean.text
    await build(w, lean.json()["id"])
    lean_zip = await viewer.get(f"{exports}/{lean.json()['id']}/download")
    with zipfile.ZipFile(io.BytesIO(lean_zip.content)) as archive:
        lean_names = set(archive.namelist())
    assert "app/main.py" in lean_names
    assert not any(n.startswith(("tests/", ".ai-factory/")) for n in lean_names)
    excluded = (await viewer.get(f"{exports}/{lean.json()['id']}")).json()["excluded_paths"]
    assert "tests/test_main.py" in excluded

    # After the link's lifetime the export reads as expired and the download is gone.
    await owner_sql(
        w.owner_url,
        "UPDATE export_jobs SET download_expires_at = now() - interval '1 minute' WHERE id = :id",
        {"id": UUID(job["id"])},
    )
    assert (await viewer.get(f"{exports}/{job['id']}")).json()["status"] == "expired"
    assert (await viewer.get(f"{exports}/{job['id']}/download")).status_code == 410

    stranger = await users.register("stranger@exports.test", "Elsewhere")
    for path in ("/exports", f"/exports/{job['id']}", f"/exports/{job['id']}/download", "/export"):
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404
