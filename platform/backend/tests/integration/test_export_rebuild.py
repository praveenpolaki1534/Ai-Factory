"""The export-rebuild check (FR-DEL-02, E9.1, P9 slice 6): a succeeded source ZIP is unpacked into
an empty directory and built and started in a new sandbox; the gates are recorded with their
evidence under the checkpoint ``export_rebuild`` and summarised on the export; a ZIP whose code
does not build is reported ``failed`` with the gate that failed. Scripted agents, local gates."""

from __future__ import annotations

import io
import zipfile
from typing import Any
from uuid import UUID

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.exports.service import REBUILD_JOB
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.rebuild import CHECKPOINT, export_rebuild
from tests.integration.conftest import OBJECT_ROOT, owner_sql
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
from tests.integration.test_exports import build
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, owner


async def check(w: World, export_id: str) -> dict[str, Any]:
    """Run the queued rebuild check the way the worker would, then read the export."""
    [queued] = await owner_sql(
        w.owner_url,
        "SELECT payload FROM jobs WHERE job_type = :t AND status = 'queued' "
        "AND payload->>'export_id' = :e",
        {"t": REBUILD_JOB, "e": export_id},
    )
    job = Job(1, w.org, "gates", REBUILD_JOB, dict(queued.payload), 1, 2, 0)
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"gates": w.executor.gates, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    await export_rebuild(job, ctx)
    got = await owner(w).get(f"{base(w)}/exports/{export_id}")
    result: dict[str, Any] = got.json()
    return result


async def test_a_source_zip_builds_and_starts_on_its_own(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    exports = f"{base(w)}/exports"
    created = await owner(w).post(exports, json={})
    assert created.status_code == 202, created.text
    export_id = created.json()["id"]
    assert created.json()["rebuild"] is None  # nothing to check before the ZIP exists
    await build(w, export_id)
    assert (await owner(w).get(f"{exports}/{export_id}")).json()["rebuild"] == {
        "status": "queued", "gates": [], "reason": None, "checked_at": None
    }  # fmt: skip

    done = await check(w, export_id)
    rebuild = done["rebuild"]
    assert rebuild["status"] == "passed", rebuild
    statuses = {g["gate_type"]: g["status"] for g in rebuild["gates"]}
    assert statuses["compile"] == "pass"
    assert statuses["backend_start"] == "pass"
    assert statuses.get("frontend_start", "not_run") == "not_run"  # no frontend in this app
    assert rebuild["checked_at"] is not None
    recorded = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, cardinality(evidence_exec_ids) AS execs, commit_sha "
        "FROM quality_gate_results WHERE checkpoint_name = :c ORDER BY created_at",
        {"c": CHECKPOINT},
    )
    passed = {r.gate_type: r for r in recorded if r.status == "pass"}
    assert {"compile", "backend_start"} <= set(passed)
    assert all(r.execs >= 1 and r.commit_sha == state["commit"] for r in passed.values())
    [event] = await owner_sql(
        w.owner_url,
        "SELECT payload FROM run_events WHERE type = 'export.rebuild_checked'",
    )
    assert event.payload["status"] == "passed"

    # A ZIP whose code does not build: the check fails and names the gate.
    broken = await owner(w).post(exports, json={"options": {"include_tests": False}})
    assert broken.status_code == 202, broken.text
    broken_id = broken.json()["id"]
    await build(w, broken_id)
    [row] = await owner_sql(
        w.owner_url, "SELECT object_key FROM export_jobs WHERE id = :id", {"id": UUID(broken_id)}
    )
    stored = OBJECT_ROOT / row.object_key
    with zipfile.ZipFile(stored) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files["app/main.py"] = b"def broken(:\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    stored.write_bytes(buffer.getvalue())
    failed = (await check(w, broken_id))["rebuild"]
    assert failed["status"] == "failed", failed
    assert {g["gate_type"]: g["status"] for g in failed["gates"]}["compile"] == "fail"
