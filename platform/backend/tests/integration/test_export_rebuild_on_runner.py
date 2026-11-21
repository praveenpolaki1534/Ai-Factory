"""The export-rebuild check on the sandbox-runner (FR-DEL-02; P10 slice 16).

The check unpacked the ZIP into the system's temporary directory, and the runner mounts only the
workspace: its client refused the directory ("outside the workspace root"), so on a deployment
with the runner the check could not run. It now unpacks inside the project's workspace and
removes the directory afterwards.

A project is built with local gates and exported; the check then runs its gates in a real runner
on Docker: the ZIP builds and starts in a container, the results carry their evidence, and
neither the directory nor a container stays.

Skipped without Docker, the sandbox and PostgreSQL images or the runner's virtualenv.
"""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.exports.service import REBUILD_JOB
from aifp.gates.runner import GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.rebuild import CHECKPOINT, export_rebuild
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService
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
from tests.integration.test_gates_on_runner import (
    SECRET,
    _project_containers,
    _ready,
    _runner_process,
)
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, owner

pytestmark = pytest.mark.docker


async def test_the_rebuild_check_runs_on_the_runner(world: World) -> None:  # noqa: F811
    if _ready() is None:
        pytest.skip("needs Docker, the sandbox and PostgreSQL images, and the runner's virtualenv")
    w = world
    gates_on(w)  # the build itself with local gates
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    assert (await run_final_gates(w, w.executor.gates))["status"] == "passed"
    await w.tick()
    created = await owner(w).post(f"{base(w)}/exports", json={})
    assert created.status_code == 202, created.text
    export_id = created.json()["id"]
    await build(w, export_id)

    root = w.executor.workspace.root
    with _runner_process(root, None) as url:
        client = RunnerSandbox(url, key_id="worker", secret=SECRET, workspace_root=root)
        gates = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=90)
        [queued] = await owner_sql(
            w.owner_url,
            "SELECT payload FROM jobs WHERE job_type = :t AND status = 'queued' "
            "AND payload->>'export_id' = :e",
            {"t": REBUILD_JOB, "e": export_id},
        )
        job = Job(1, w.org, "gates", REBUILD_JOB, dict(queued.payload), 1, 2, 0)
        ctx = JobContext(
            app_sessions=w.sessions,
            services={"gates": gates, "object_store": LocalObjectStore(OBJECT_ROOT),
                      "workspace": w.executor.workspace},
        )  # fmt: skip
        try:
            await export_rebuild(job, ctx)
        finally:
            await client.aclose()

    rebuild: dict[str, Any] = (await owner(w).get(f"{base(w)}/exports/{export_id}")).json()[
        "rebuild"
    ]
    assert rebuild["status"] == "passed", rebuild
    statuses = {g["gate_type"]: g["status"] for g in rebuild["gates"]}
    assert (statuses["compile"], statuses["backend_start"]) == ("pass", "pass")
    recorded = await owner_sql(
        w.owner_url,
        "SELECT r.gate_type, cardinality(r.evidence_exec_ids) AS execs, e.labels "
        "FROM quality_gate_results r JOIN sandbox_execs x ON x.id = r.evidence_exec_ids[1] "
        "JOIN sandbox_environments e ON e.id = x.sandbox_id "
        "WHERE r.checkpoint_name = :c AND r.status = 'pass'",
        {"c": CHECKPOINT},
    )
    assert {r.gate_type for r in recorded} >= {"compile", "backend_start"}
    assert all(r.execs >= 1 for r in recorded)
    # Ran in a runner sandbox (its id noted on the record), and nothing stays behind.
    assert all(r.labels.get("runner_sandboxes") for r in recorded), [r.labels for r in recorded]
    scratch = root / str(w.org) / str(w.project) / "_rebuild"
    assert not scratch.exists() or not list(scratch.iterdir())
    assert _project_containers(w.project) == []
