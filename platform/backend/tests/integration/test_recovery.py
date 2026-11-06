"""Recovery from a lost worker (08 §A14, 14 §12.2): the interrupted attempt's work is kept as a
``[wip]`` commit and continued with a digest; repeated losses become an infrastructure retry; a
stalled worker that wakes up after being replaced applies nothing. A worker lost while landing an
attempt (merge, artifacts, memory, outcome) is finished from its receipt without the model, and
jobs whose deliveries ran out retry or fail the work they carried.

A lost worker is simulated the way it looks to the platform: the attempt's model call never
returns and the job's coroutine is cancelled, so the execution row stays ``running`` and the
worktree keeps its uncommitted writes. No real model is called.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.llm.types import LLMRequest, LLMResponse
from aifp.orchestrator import service
from aifp.orchestrator.plan import validate
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    ITEMS,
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

REPORT = (
    "task.report",
    {"status": "completed", "summary": "Items module.", "changed_files": ["app/items.py"]},
)


class Stall:
    """Lets ``answered`` model calls through, then holds the next one until released."""

    def __init__(self, w: World, answered: int) -> None:
        self.w, self.answered = w, answered
        self.start = w.provider.calls
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.original = w.provider.call

    async def call(self, req: LLMRequest) -> LLMResponse:
        if not self.entered.is_set() and self.w.provider.calls - self.start >= self.answered:
            self.entered.set()
            await self.release.wait()  # one-shot: later calls pass straight through
        return await self.original(req)

    def __enter__(self) -> Stall:
        self.w.provider.call = self.call  # type: ignore[method-assign]
        return self

    def __exit__(self, *_: object) -> None:
        del self.w.provider.call  # back to the class method


async def lose_worker(w: World, key: str, *, answered: int) -> None:
    with Stall(w, answered) as stall:
        job = asyncio.create_task(w.execute(key))
        await asyncio.wait_for(stall.entered.wait(), 60)
        job.cancel()  # the worker process is gone
        with contextlib.suppress(asyncio.CancelledError):
            await job


async def executions(w: World) -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT execution_no, attempt_no, attempt_kind, status, error_class, "
        "wip_commit IS NOT NULL, id, continues_agent_execution_id "
        "FROM agent_executions ORDER BY execution_no",
    )
    return [tuple(r) for r in rows]


def request_text(req: LLMRequest) -> str:
    return "\n".join(b.text or "" for b in (*req.system, *req.messages[0].content))


async def test_a_lost_worker_is_continued_from_its_wip(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})]]
    await lose_worker(w, "items", answered=1)  # wrote the file, then the worker died
    item = await w.task("items")
    tree = w.executor.workspace.worktrees_dir(w.org, w.project) / f"{item.id}-a1"
    assert (tree / "app" / "items.py").is_file()  # uncommitted, still in the worktree
    assert [e[3] for e in await executions(w)] == ["running"]

    first_call = len(w.provider.requests)
    w.provider.turns = [[REPORT]]
    assert await w.execute("items") is Outcome.REPORTED
    lost, cont = await executions(w)
    assert lost[:6] == (1, 1, "initial", "interrupted", "worker_lost", True)
    assert cont[:5] == (2, 1, "continuation", "reported", None)
    assert cont[7] == lost[6]

    seen = request_text(w.provider.requests[first_call])
    assert "This is a continuation, not a retry." in seen
    assert "Files changed so far: app/items.py" in seen
    assert "- fs.write_new app/items.py" in seen
    assert "+ITEMS: list[str] = []" in seen  # the diff so far

    await w.tick()
    item = await w.task("items")
    assert (item.status, item.attempt_count) == ("completed", 1)  # a continuation, not a retry
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, merged, _ = await w.executor.workspace.git(repo, "show", "aif/run/1:app/items.py")
    assert merged == ITEMS
    _, subjects, _ = await w.executor.workspace.git(repo, "log", "--format=%s", "aif/run/1")
    assert "[wip] [backend_dev] items" in subjects.splitlines()
    events = await owner_sql(
        w.owner_url, "SELECT count(*) FROM run_events WHERE type = 'agent.interrupted'"
    )
    assert events[0][0] == 1


async def test_the_third_loss_of_an_attempt_is_an_infra_retry(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    for _ in range(3):
        await lose_worker(w, "items", answered=0)
    assert await w.execute("items") is None
    item = await w.task("items")
    assert (item.status, item.infra_retry_count) == ("retrying", 1)
    assert [(e[2], e[3]) for e in await executions(w)] == [
        ("initial", "interrupted"),
        ("continuation", "interrupted"),
        ("continuation", "interrupted"),
    ]


async def test_a_stalled_worker_replaced_by_a_continuation_applies_nothing(
    world: World,  # noqa: F811
) -> None:
    w = world
    await plan(w, task("items"))
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})]]
    with Stall(w, answered=1) as stall:
        stalled = asyncio.create_task(w.execute("items"))  # alive, but its lease has run out
        await asyncio.wait_for(stall.entered.wait(), 60)
        w.provider.turns = [[REPORT]]
        assert await w.execute("items") is Outcome.REPORTED  # the job came back: continuation
        await w.tick()
        assert (await w.task("items")).status == "completed"
        stall.release.set()  # the old worker wakes up; its model answers with plain text
        assert await asyncio.wait_for(stalled, 60) is None  # fenced at its next turn
    statuses = [(e[2], e[3]) for e in await executions(w)]
    assert statuses == [("initial", "interrupted"), ("continuation", "reported")]
    item = await w.task("items")
    assert (item.status, item.attempt_count) == ("completed", 1)


# --- the landing step (08 §A14 "worker dies during merge") -------------------------------------


@contextlib.contextmanager
def stuck(target: Any, name: str) -> Iterator[asyncio.Event]:
    """``target.name`` never returns, like a worker that died there; signals when entered."""
    entered = asyncio.Event()

    async def hang(*_: Any, **__: Any) -> Any:
        entered.set()
        await asyncio.Event().wait()

    setattr(target, name, hang)
    try:
        yield entered
    finally:
        delattr(target, name)  # back to the class method


async def die_in(w: World, key: str, target: Any, name: str) -> None:
    with stuck(target, name) as entered:
        job = asyncio.create_task(w.execute(key))
        await asyncio.wait_for(entered.wait(), 60)
        job.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await job


async def run_head(w: World) -> str:
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    head = await w.executor.workspace.rev_parse(repo, "aif/run/1")
    assert head is not None
    return head


async def count(w: World, sql: str) -> int:
    return int((await owner_sql(w.owner_url, sql))[0][0])


async def test_a_worker_lost_after_its_merge_lands_without_the_model(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})], [REPORT]]
    await die_in(w, "items", w.executor, "_remember")  # merged and recorded, then the worker died
    item = await w.task("items")
    assert (item.status, item.merged_commit) == ("running", await run_head(w))  # two-step write
    assert [e[3] for e in await executions(w)] == ["running"]

    calls = w.provider.calls
    assert await w.execute("items") is Outcome.REPORTED  # the job came back
    assert w.provider.calls == calls  # the landing finished from the receipt: no model call
    done = await w.task("items")
    assert (done.status, done.merged_commit) == ("completed", item.merged_commit)
    assert [(e[2], e[3]) for e in await executions(w)] == [("initial", "reported")]
    assert await run_head(w) == item.merged_commit  # merged once
    assert await count(w, "SELECT count(*) FROM task_artifacts WHERE type = 'task_report'") == 1
    summary = "SELECT count(*) FROM project_memory WHERE kind = 'execution_summary' AND is_current"
    assert await count(w, summary) == 1
    assert not (w.executor.workspace.worktrees_dir(w.org, w.project) / f"{item.id}-a1").exists()


async def test_a_worker_lost_before_its_merge_merges_on_recovery(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})], [REPORT]]
    await die_in(w, "items", w.executor.workspace, "merge_attempt")
    item = await w.task("items")
    assert (item.status, item.merged_commit) == ("running", None)
    assert await run_head(w) == item.base_commit  # nothing merged
    receipt = await owner_sql(
        w.owner_url, "SELECT output->>'status', attempt_commit IS NOT NULL FROM agent_executions"
    )
    assert tuple(receipt[0]) == ("completed", True)

    calls = w.provider.calls
    assert await w.execute("items") is Outcome.REPORTED
    assert w.provider.calls == calls
    done = await w.task("items")
    assert (done.status, done.merged_commit) == ("completed", await run_head(w))
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, merged, _ = await w.executor.workspace.git(repo, "show", "aif/run/1:app/items.py")
    assert merged == ITEMS


async def test_a_worker_lost_after_completing_only_closes_its_execution(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})], [REPORT]]
    await die_in(w, "items", w.executor, "_finish_execution")  # outcome applied, row left open
    item = await w.task("items")
    assert (item.status, item.current_agent_execution_id is not None) == ("completed", True)
    assert [e[3] for e in await executions(w)] == ["running"]
    assert await w.execute("items") is None  # the job came back to a completed task
    assert [e[3] for e in await executions(w)] == ["reported"]
    assert (await w.task("items")).current_agent_execution_id is None
    assert not (w.executor.workspace.worktrees_dir(w.org, w.project) / f"{item.id}-a1").exists()


# --- jobs whose deliveries ran out ----------------------------------------------------------------


async def kill_job(w: World, job_type: str, key: str, error: dict[str, Any]) -> None:
    """The queue gave up on the job: every delivery was lost or failed."""
    rows = await owner_sql(
        w.owner_url,
        "UPDATE jobs SET status = 'dead', attempts = max_attempts, finished_at = now(), "
        "locked_by = NULL, last_error = CAST(:e AS jsonb) "
        "WHERE job_type = :t AND dedupe_key = :k RETURNING id",
        {"t": job_type, "k": key, "e": json.dumps(error)},
    )
    assert rows, f"no {job_type} job {key}"


LOST = {"code": "lease_expired", "worker": "w1"}
BROKEN = {"code": "handler_error", "type": "RuntimeError", "message": "boom", "trace": "..."}


async def test_dead_task_jobs_retry_or_fail_their_tasks(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w, task("items", owned_paths=["app/items.py"]), task("other", owned_paths=["app/other/**"])
    )
    await lose_worker(w, "items", answered=0)  # its execution is left running
    items, other = await w.task("items"), await w.task("other")
    await kill_job(w, "task_execute", f"{items.id}:1:0", LOST)
    await kill_job(w, "task_execute", f"{other.id}:1:0", BROKEN)
    await w.tick()

    items, other = await w.task("items"), await w.task("other")
    assert (items.status, items.attempt_count, items.infra_retry_count) == ("retrying", 0, 1)
    assert items.last_error is not None
    assert items.last_error["message"] == (
        "The task's job stopped: its worker was lost on each of 5 deliveries."
    )
    assert items.current_agent_execution_id is None
    assert [(e[3], e[4]) for e in await executions(w)] == [("interrupted", "worker_lost")]
    assert (other.status, other.blocked_reason) == ("failed", None)
    assert other.last_error is not None
    assert other.last_error["error_class"] == "infra_exhausted"
    assert other.last_error["job"] == {
        "code": "handler_error",
        "type": "RuntimeError",
        "message": "boom",
    }
    interrupted = "SELECT count(*) FROM run_events WHERE type = 'agent.interrupted'"
    assert await count(w, interrupted) == 1  # closed by the recovery

    # The failure brings the run to triage; a triage job that dies ends its round.
    run = await owner_sql(
        w.owner_url, "SELECT summary->'triage'->'pending'->>'round' FROM execution_runs"
    )
    assert run[0][0] == "1"
    await kill_job(w, "run_triage", f"triage:{w.run_id}:1", BROKEN)
    await w.tick()
    last = await owner_sql(w.owner_url, "SELECT summary->'triage'->'last' FROM execution_runs")
    assert last[0][0]["decision"] == "job_dead"


async def test_a_dead_planner_job_fails_the_run_once(world: World) -> None:  # noqa: F811
    w = world  # the fixture's build run has no plan yet: its planner job is queued
    await kill_job(w, "run_plan", f"plan:{w.run_id}", BROKEN)
    await w.tick()
    run = await owner_sql(w.owner_url, "SELECT status, failure_reason, error FROM execution_runs")
    status, reason, error = run[0]
    assert (status, reason) == ("failed", "planning_failed")
    assert error["problems"] == [
        "The planner job stopped: it failed on each of 5 deliveries (RuntimeError: boom)."
    ]
    assert await count(w, "SELECT count(*) FROM jobs WHERE job_type = 'run_plan'") == 1


async def test_a_dead_gate_job_fails_its_checkpoint(world: World) -> None:  # noqa: F811
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("items")],
        "checkpoints": [{"name": "final", "after": ["items"], "gates": ["compile"]}],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = [[("fs.write_new", {"path": "app/items.py", "content": ITEMS})], [REPORT]]
    assert await w.execute("items") is Outcome.REPORTED
    await w.tick()  # every task is done: the final checkpoint's gates are queued
    await kill_job(w, "gate_run", f"{w.run_id}:final:0", LOST)
    await w.tick()
    rows = await owner_sql(
        w.owner_url,
        "SELECT status, failure_reason, summary->'checkpoints'->'final' FROM execution_runs",
    )
    status, reason, final = rows[0]
    assert (status, reason) == ("failed", "mandatory_gate_failed")
    assert (final["status"], final["reason"]) == (
        "failed", "the gate job stopped: its worker was lost on each of 5 deliveries",
    )  # fmt: skip
