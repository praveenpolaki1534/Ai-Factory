"""Checkpoints, final validation and self-correction (08 §A15.4, §A16, §B5, §B6), end to end with
scripted agents and gates running as local development processes. No real model is called."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.gates.runner import GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import service
from aifp.orchestrator.checkpoints import gate_run
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_gates_runtime import APP, FILES, TESTS, gates_on, turns

FINAL_GATES = ["compile", "unit_tests", "backend_start"]
BUGGY_APP = APP.replace(", status_code=201)", ")")  # create answers 200, the tests expect 201


async def plan_with_final(w: World, *, task_gates: list[str]) -> None:
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=task_gates)],
        "checkpoints": [{"name": "final", "after": ["service"], "gates": FINAL_GATES}],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()


async def run_row(w: World) -> ExecutionRun:
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        return await service.get_run(s, w.project, w.run_id)


async def run_final_gates(w: World, runner: GateRunner) -> dict[str, Any]:
    state = (await run_row(w)).summary["checkpoints"]["final"]
    assert state["status"] == "running"
    job = Job(
        1,
        w.org,
        "gates",
        "gate_run",
        {"run_id": str(w.run_id), "checkpoint": "final", "cycle": state["cycle"]},
        1,
        5,
        0,
    )
    ctx = JobContext(
        app_sessions=w.sessions, services={"gates": runner, "workspace": w.executor.workspace}
    )
    await gate_run(job, ctx)
    result: dict[str, Any] = (await run_row(w)).summary["checkpoints"]["final"]
    return result


async def test_final_checkpoint_passes_tags_and_completes(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    run = await run_row(w)
    assert run.status == "running"  # all tasks done; waiting for the final gates (08 §B6)
    jobs = await owner_sql(w.owner_url, "SELECT dedupe_key FROM jobs WHERE job_type = 'gate_run'")
    assert [j[0] for j in jobs] == [f"{w.run_id}:final:0"]

    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    assert state["gates"] == {"compile": "pass", "unit_tests": "pass", "backend_start": "pass"}
    head = state["commit"]
    workspace_ = w.executor.workspace
    repo = workspace_.repo_dir(w.org, w.project)
    assert await workspace_.rev_parse(repo, "refs/tags/aif/cp/1/final") == head
    assert await workspace_.rev_parse(repo, "main") == head
    [version] = await owner_sql(
        w.owner_url, "SELECT kind, git_ref, commit_sha, version_no FROM project_versions"
    )
    assert tuple(version) == ("run_final", "aif/cp/1/final", head, 1)

    await w.tick()
    run = await run_row(w)
    assert run.status == "completed"
    assert run.checkpoint_end_id == UUID(state["version_id"])
    [project] = await owner_sql(
        w.owner_url,
        "SELECT status, current_version_id FROM projects WHERE id = :p",
        {"p": w.project},
    )
    assert project[0] == "completed"
    assert str(project[1]) == state["version_id"]


async def test_failing_final_gate_is_fixed_by_a_debugging_task(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])  # the task itself never runs the tests
    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": BUGGY_APP}),
            ("fs.write_new", {"path": "tests/test_main.py", "content": TESTS.format(code=201)}),
        ],
        [("task.report", {"status": "completed", "summary": "Service.", "changed_files": FILES})],
    ]
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert (state["status"], state["cycle"], state["debug_task"]) == (
        "debugging", 1, "debug-final-1",
    )  # fmt: skip
    debug = await w.task("debug-final-1")
    assert (debug.role, debug.task_type, debug.inserted_cause) == (
        "debugging", "debug_failure", "debug",
    )  # fmt: skip
    assert debug.owned_paths == ["app/**", "tests/**"]
    assert "test_create_and_list" in debug.spec["goal"]

    await w.tick()  # dispatches the debugging task
    w.provider.turns = [
        [
            (
                "fs.apply_patch",
                {
                    "path": "app/main.py",
                    "expected_sha256": hashlib.sha256(BUGGY_APP.encode()).hexdigest(),
                    "edits": [
                        {
                            "search": '@app.post("/items")',
                            "replace": '@app.post("/items", status_code=201)',
                        }
                    ],
                },
            )
        ],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Return 201 on create.",
                    "changed_files": ["app/main.py"],
                },
            )
        ],
    ]
    assert await w.execute("debug-final-1") is Outcome.REPORTED
    assert (await w.task("debug-final-1")).status == "completed"

    await w.tick()  # the debugging task finished: the final checkpoint runs again
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()
    assert (await run_row(w)).status == "completed"
    history = await owner_sql(
        w.owner_url,
        "SELECT attempt, status FROM quality_gate_results "
        "WHERE scope = 'final' AND gate_type = 'unit_tests' ORDER BY created_at",
    )
    assert [tuple(h) for h in history] == [(1, "fail"), (2, "pass")]


async def test_gates_that_cannot_run_fail_the_run(world: World) -> None:  # noqa: F811
    w = world
    await plan_with_final(w, task_gates=[])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, GateRunner(w.sessions, None))  # no sandbox backend
    assert state["status"] == "failed"
    assert "not run" in state["reason"]
    await w.tick()
    run = await run_row(w)
    assert (run.status, run.failure_reason) == ("failed", "mandatory_gate_failed")
    tags = await owner_sql(w.owner_url, "SELECT count(*) FROM project_versions")
    assert tags[0][0] == 0  # never claimed a pass
