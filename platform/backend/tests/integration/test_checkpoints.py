"""Checkpoints, final validation and self-correction (08 §A15.4, §A16, §B5, §B6), end to end with
scripted agents and gates running as local development processes. No real model is called."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.runtime import Outcome
from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.gates.runner import GateOutcome, GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext, Worker, WorkerConfig
from aifp.knowledge.service import VERSION as KNOWLEDGE_VERSION
from aifp.orchestrator import service
from aifp.orchestrator.checkpoints import gate_run
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate
from aifp.sandbox.service import SandboxRef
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


async def show(w: World, spec: str) -> str:
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, out, _ = await w.executor.workspace.git(repo, "show", spec)
    return out


def snapshot(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def known_issue(w: World) -> dict[str, Any]:
    [row] = await owner_sql(
        w.owner_url,
        "SELECT content FROM project_memory WHERE kind = 'known_issue' AND is_current "
        "AND scope_key = 'checkpoint:final'",
    )
    value: dict[str, Any] = json.loads(row[0])
    return value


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
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        summary = await memory.put(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind=MemoryKind.PROJECT_SUMMARY,
            content="Shop sells things.",
        )

    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    assert state["gates"] == {"compile": "pass", "unit_tests": "pass", "backend_start": "pass"}
    head = state["commit"]
    workspace_ = w.executor.workspace
    repo = workspace_.repo_dir(w.org, w.project)
    assert await workspace_.rev_parse(repo, "refs/tags/aif/cp/1/final") == head
    assert await workspace_.rev_parse(repo, "main") == head
    [version] = await owner_sql(
        w.owner_url,
        "SELECT kind, git_ref, commit_sha, version_no, memory_snapshot FROM project_versions",
    )
    assert tuple(version[:4]) == ("run_final", "aif/cp/1/final", head, 1)
    memory_map = snapshot(version[4])  # 14 §11: the memory versions in effect at the commit
    service_id = (await w.task("service")).id
    assert set(memory_map) == {"project_summary:", f"execution_summary:task:{service_id}"}
    assert memory_map["project_summary:"] == str(summary.id)

    # The validated, tagged commit carries the `.ai-factory/` projection (14 §10, E3.12).
    assert await show(w, f"{head}:.ai-factory/DESCRIPTION.md") == "# Shop\n\nShop sells things.\n"
    # Two commits of the platform precede the gates: the projection, then the documents
    # generated from the code (docs/API.md, docs/DATA_MODEL.md, docs/RELEASE_NOTES.md).
    _, subjects, _ = await workspace_.git(repo, "log", "-2", "--format=%s", head)
    assert subjects.splitlines()[:2] == [
        "docs(ai-factory): update generated documentation",
        "chore(ai-factory): update project context",
    ]
    assert "service" in await show(w, f"{head}:docs/RELEASE_NOTES.md")
    assert "- [x] Task 1: service\n" in await show(w, f"{head}:.ai-factory/plans/1-plan.md")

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
    # A built project's new version queues no knowledge base (only extend projects do).
    assert not await owner_sql(w.owner_url, "SELECT 1 FROM jobs WHERE job_type = 'knowledge_build'")


async def test_an_extend_projects_new_version_queues_its_knowledge_base(world: World) -> None:  # noqa: F811
    """17 §4 (E3): the next feature starts from the version a run delivers, so its knowledge
    base is queued, with what changed since the last one."""
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    await owner_sql(
        w.owner_url, "UPDATE projects SET mode = 'extend' WHERE id = :p", {"p": w.project}
    )
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    jobs = await owner_sql(
        w.owner_url, "SELECT dedupe_key FROM jobs WHERE job_type = 'knowledge_build'"
    )
    assert [j[0] for j in jobs] == [f"knowledge:{w.project}:{state['commit']}:v{KNOWLEDGE_VERSION}"]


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
    assert debug.owned_paths == ["tests/test_main.py", "app/main.py"]  # 08 §B5 grants
    assert debug.spec["suspected_paths"] == ["tests/test_main.py"]
    assert "test_create_and_list" in debug.spec["goal"]
    assert (await known_issue(w))["status"] == "open"  # 14 §5

    await w.tick()  # dispatches the debugging task
    first_debug_call = len(w.provider.requests)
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
    # The debugging agent saw what was built and what is broken (14 §4 L6, §12).
    request = w.provider.requests[first_debug_call]
    seen = "\n".join(b.text or "" for b in (*request.system, *request.messages[0].content))
    assert "### service: service" in seen
    assert "checkpoint final failed: unit_tests" in seen

    await w.tick()  # the debugging task finished: the final checkpoint runs again
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    issue = await known_issue(w)
    assert (issue["status"], issue["resolved_commit"]) == ("resolved", state["commit"])
    plan_md = await show(w, f"{state['commit']}:.ai-factory/plans/1-plan.md")
    assert plan_md.endswith(
        "### Phase 2: Fixes from checkpoint validation\n"
        "- [x] Task 2: Fix the failing unit_tests gate at final\n"
    )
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


async def run_checkpoint(w: World, runner: GateRunner, name: str) -> dict[str, Any]:
    state = (await run_row(w)).summary["checkpoints"][name]
    assert state["status"] == "running"
    payload = {"run_id": str(w.run_id), "checkpoint": name, "cycle": state["cycle"]}
    job = Job(1, w.org, "gates", "gate_run", payload, 1, 5, 0)
    ctx = JobContext(
        app_sessions=w.sessions, services={"gates": runner, "workspace": w.executor.workspace}
    )
    await gate_run(job, ctx)
    result: dict[str, Any] = (await run_row(w)).summary["checkpoints"][name]
    return result


async def test_a_sprint_checkpoint_that_fails_does_not_stop_the_build(world: World) -> None:  # noqa: F811
    """Only the final checkpoint decides the run: a sprint's checkpoint that stays failing is
    recorded and the build goes on to the final one, which checks everything again. Continuing
    a failed run gives its failed checkpoints fresh debugging cycles."""
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "sprint-1", "after": ["service"], "gates": ["unit_tests"]},
            {"name": "final", "after": ["service"], "gates": FINAL_GATES},
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    # The final checkpoint waits while a sprint's is still validating: one worktree at a time.
    assert (await run_row(w)).summary["checkpoints"].get("final", {}).get("status") in {
        None,
        "pending",
    }
    sprint = await run_checkpoint(w, GateRunner(w.sessions, None), "sprint-1")  # cannot run
    assert sprint["status"] == "failed"
    await w.tick()
    run = await run_row(w)
    assert run.status == "running"  # the build goes on: the final checkpoint decides
    assert run.summary["checkpoints"]["final"]["status"] == "running"

    final = await run_checkpoint(w, GateRunner(w.sessions, None), "final")
    assert final["status"] == "failed"
    await w.tick()
    run = await run_row(w)
    assert (run.status, run.failure_reason) == ("failed", "mandatory_gate_failed")
    # A run stopped in the middle of a cycle leaves a checkpoint debugging (its task cancelled).
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET summary = jsonb_set(summary, '{checkpoints,sprint-1}', "
        "CAST(:c AS jsonb)) WHERE id = :r",
        {
            "c": '{"status": "debugging", "cycle": 1, "debug_task": "debug-sprint-1-1"}',
            "r": w.run_id,
        },
    )
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        continued = await service.continue_run(
            s, await service.get_run(s, w.project, w.run_id, lock=True)
        )
        states = continued.summary["checkpoints"]
    # Fresh cycles from here, numbered on (each cycle's debugging task has its own key).
    assert states["final"] == {"status": "pending", "cycle": 0, "cycle_base": 0}
    assert states["sprint-1"] == {"status": "pending", "cycle": 1, "cycle_base": 1}


class StoriesFail:
    """A gate runner whose stories in a browser fail (and, when asked, a unit test too)."""

    def __init__(self, *, units_fail: bool = False) -> None:
        self.units_fail = units_fail

    async def run(self, **kwargs: Any) -> list[GateOutcome]:
        story = [{"id": "e2e-1", "summary": "REQ-0015 board"}]
        stories = GateOutcome("e2e_tests", "fail", metrics={"failed": 1}, blockers=story)
        unit = [{"id": "u-1", "summary": "test_x"}] if self.units_fail else []
        units = GateOutcome("unit_tests", "fail" if unit else "pass", blockers=unit)
        return [units, stories]

    async def run_settled(self, **kwargs: Any) -> list[GateOutcome]:
        kwargs.pop("waits", None)
        return await self.run(**kwargs)


async def test_stories_still_failing_after_their_cycles_are_warnings_not_a_stuck_build(
    world: World,  # noqa: F811
) -> None:
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "final", "after": ["service"], "gates": ["unit_tests", "e2e_tests"]}
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    two_cycles = '{"final": {"status": "running", "cycle": 2}}'
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET summary = jsonb_set(summary, '{checkpoints}', "
        "CAST(:c AS jsonb)) WHERE id = :r",
        {"c": two_cycles, "r": w.run_id},
    )
    # A unit test failing too keeps the checkpoint failing: only the stories are lenient.
    strict = await run_checkpoint(w, StoriesFail(units_fail=True), "final")  # type: ignore[arg-type]
    assert strict["status"] != "passed"
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET summary = jsonb_set(summary, '{checkpoints}', "
        "CAST(:c AS jsonb)) WHERE id = :r",
        {"c": two_cycles, "r": w.run_id},
    )
    lenient = await run_checkpoint(w, StoriesFail(), "final")  # type: ignore[arg-type]
    assert lenient["status"] == "passed", lenient
    assert lenient["gates"]["e2e_tests"] == "warn"
    # After a continue the cycles count from there: the stories get their debugging first.
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET summary = jsonb_set(summary, '{checkpoints}', "
        "CAST(:c AS jsonb)) WHERE id = :r",
        {"c": '{"final": {"status": "running", "cycle": 4, "cycle_base": 4}}', "r": w.run_id},
    )
    continued = await run_checkpoint(w, StoriesFail(), "final")  # type: ignore[arg-type]
    assert continued["status"] != "passed"


class AllPass:
    """A gate runner whose every gate passes."""

    async def run(self, **kwargs: Any) -> list[GateOutcome]:
        return [GateOutcome(gate, "pass") for gate in kwargs["gates"]]

    async def run_settled(self, **kwargs: Any) -> list[GateOutcome]:
        kwargs.pop("waits", None)
        return await self.run(**kwargs)


async def test_a_failed_sprint_checkpoint_is_superseded_when_the_final_one_passes(
    world: World,  # noqa: F811
) -> None:
    """A real build ended with all its checkpoints passed but sprint-1's, still red in the run
    summary though the final checkpoint, which decides the run, passed on code including it."""
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "sprint-1", "after": ["service"], "gates": ["unit_tests"]},
            {"name": "final", "after": ["service"], "gates": FINAL_GATES},
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    sprint = await run_checkpoint(w, GateRunner(w.sessions, None), "sprint-1")  # cannot run
    assert sprint["status"] == "failed"
    await w.tick()
    final = await run_checkpoint(w, AllPass(), "final")  # type: ignore[arg-type]
    assert final["status"] == "passed"
    run = await run_row(w)
    assert run.summary["checkpoints"]["sprint-1"]["status"] == "superseded"
    assert run.summary["checkpoints"]["sprint-1"]["by"] == "final"
    assert run.summary["checkpoints"]["sprint-1"]["reason"].startswith("mandatory gates not run")
    [row] = await owner_sql(
        w.owner_url,
        "SELECT content FROM project_memory WHERE kind = 'known_issue' AND is_current "
        "AND scope_key = 'checkpoint:sprint-1'",
    )
    assert json.loads(row[0])["status"] == "resolved"
    await w.tick()
    assert (await run_row(w)).status == "completed"  # decided by the final checkpoint, as before


class BusyHost:
    """A gate runner on a sandbox host that is at capacity for the first ``busy`` runs of the
    gates, then lets every gate pass."""

    def __init__(self, busy: int) -> None:
        self.busy = busy
        self.runs = 0

    async def run(self, **kwargs: Any) -> list[GateOutcome]:
        self.runs += 1
        if self.runs <= self.busy:
            reason = "sandbox unavailable: the sandbox host is at capacity"
            return [GateOutcome(g, "error", reason=reason) for g in kwargs["gates"]]
        return [GateOutcome(g, "pass") for g in kwargs["gates"]]

    async def run_settled(self, **kwargs: Any) -> list[GateOutcome]:
        kwargs.pop("waits", None)
        return await GateRunner.run_settled(self, waits=(0.0,), **kwargs)  # type: ignore[arg-type]


async def test_a_checkpoint_whose_gates_hit_infrastructure_errors_comes_back_until_it_runs(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    """P8 resilience: the gate jobs of ten builds on one laptop died "on each of 5 deliveries"
    of a busy sandbox host within minutes, and their checkpoints failed. Now the job comes back
    later, its deliveries not counted, and the checkpoint passes once the host has room."""
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [{"name": "final", "after": ["service"], "gates": ["unit_tests"]}],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    host = BusyHost(busy=14)  # seven deliveries of two tries each
    worker = Worker(
        handlers={"gate_run": gate_run},
        system_sessions=system_sessions,
        context=JobContext(
            app_sessions=w.sessions,
            services={"gates": host, "workspace": w.executor.workspace},
        ),
        config=WorkerConfig(concurrency=1, lease_s=60, heartbeat_s=10),
    )
    for delivery in range(1, 8):  # more than the job's five deliveries
        await owner_sql(w.owner_url, "UPDATE jobs SET run_after = now()")
        assert await worker.run_once() == 1
        [(status, attempts, error)] = await owner_sql(
            w.owner_url, "SELECT status, attempts, last_error FROM jobs WHERE job_type = 'gate_run'"
        )
        assert (status, attempts) == ("queued", 0)
        assert error["code"] == "infra_retry"
        assert error["infra_retries"] == delivery
        assert "the sandbox host is at capacity" in error["message"]
        await w.tick()
        assert (await run_row(w)).summary["checkpoints"]["final"]["status"] == "running"
    assert host.runs == 14  # each delivery tried its gates once more before coming back

    await owner_sql(w.owner_url, "UPDATE jobs SET run_after = now()")
    assert await worker.run_once() == 1
    final = (await run_row(w)).summary["checkpoints"]["final"]
    assert final["status"] == "passed"
    await w.tick()
    assert (await run_row(w)).status == "completed"


async def test_a_runs_checkpoints_validate_its_worktree_one_at_a_time(
    world: World,  # noqa: F811
) -> None:
    """P8: six sprint checkpoints due together validated the run's one worktree at once; they
    shared its sandboxes and files, and each one's end destroyed the others' sandboxes ("404 no
    such sandbox" on every delivery). One checkpoint's gates run at a time, in the plan's
    order."""
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "sprint-1", "after": ["service"], "gates": ["unit_tests"]},
            {"name": "sprint-2", "after": ["service"], "gates": ["unit_tests"]},
            {"name": "final", "after": ["service"], "gates": ["unit_tests"]},
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED

    async def queued() -> list[str]:
        rows = await owner_sql(
            w.owner_url, "SELECT dedupe_key FROM jobs WHERE job_type = 'gate_run' ORDER BY id"
        )
        return [str(r[0]).split(":", 1)[1] for r in rows]

    await w.tick()
    states = (await run_row(w)).summary["checkpoints"]
    assert (states["sprint-1"]["status"], states["sprint-2"]["status"]) == ("running", "pending")
    assert await queued() == ["sprint-1:0"]
    await w.tick()
    assert await queued() == ["sprint-1:0"]  # still one at a time
    assert (await run_checkpoint(w, AllPass(), "sprint-1"))["status"] == "passed"  # type: ignore[arg-type]
    await w.tick()
    assert await queued() == ["sprint-1:0", "sprint-2:0"]
    assert (await run_checkpoint(w, AllPass(), "sprint-2"))["status"] == "passed"  # type: ignore[arg-type]
    await w.tick()
    assert await queued() == ["sprint-1:0", "sprint-2:0", "final:0"]
    assert (await run_checkpoint(w, AllPass(), "final"))["status"] == "passed"  # type: ignore[arg-type]
    await w.tick()
    assert (await run_row(w)).status == "completed"


async def test_a_gate_that_passed_on_the_commit_is_not_run_again_at_the_next_checkpoint(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P8: one build ran 37 checkpoint unit test runs, most of them on a commit whose tests
    had already passed at an earlier checkpoint or delivery. A pass on the same commit stands,
    stored again for the later checkpoint with the same evidence."""
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "sprint-1", "after": ["service"], "gates": ["unit_tests"]},
            {"name": "sprint-2", "after": ["service"], "gates": ["unit_tests", "backend_start"]},
            {"name": "final", "after": ["service"], "gates": ["unit_tests", "backend_start"]},
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    ran: list[str] = []

    async def one(self: GateRunner, gate: str, *_: Any, **__: Any) -> GateOutcome:
        ran.append(gate)
        return GateOutcome(gate, "pass", exec_ids=[uuid4()], exit_code=0)

    class Sandboxes:
        client = SimpleNamespace(egress=False)

        async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
            return SandboxRef(uuid4(), w.org, w.project, w.run_id, None, workdir)

        async def close(self, ref: SandboxRef) -> None:
            return None

    monkeypatch.setattr(GateRunner, "_one", one)
    runner = GateRunner(w.sessions, Sandboxes())  # type: ignore[arg-type]
    assert (await run_checkpoint(w, runner, "sprint-1"))["status"] == "passed"
    await w.tick()
    assert (await run_checkpoint(w, runner, "sprint-2"))["status"] == "passed"
    assert ran == ["unit_tests", "backend_start"]  # sprint-2's unit tests were not run again
    rows = await owner_sql(
        w.owner_url,
        "SELECT checkpoint_name, gate_type, result->'metrics'->>'reused_from', commit_sha "
        "FROM quality_gate_results ORDER BY created_at",
    )
    assert [(r[0], r[1], r[2] is not None) for r in rows] == [
        ("sprint-1", "unit_tests", False),
        ("sprint-2", "unit_tests", True),
        ("sprint-2", "backend_start", False),
    ]
    assert len({r[3] for r in rows}) == 1  # all on the same commit
    await w.tick()
    assert (await run_checkpoint(w, runner, "final"))["status"] == "passed"
    assert ran == ["unit_tests", "backend_start"]  # the final checkpoint reused both
    # The fake gates cited commands that were never recorded: not evidence for the audit.
    await owner_sql(w.owner_url, "DELETE FROM quality_gate_results")
