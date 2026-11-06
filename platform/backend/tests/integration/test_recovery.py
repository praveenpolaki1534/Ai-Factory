"""Recovery from a lost worker (08 §A14, 14 §12.2): the interrupted attempt's work is kept as a
``[wip]`` commit and continued with a digest; repeated losses become an infrastructure retry; a
stalled worker that wakes up after being replaced applies nothing.

A lost worker is simulated the way it looks to the platform: the attempt's model call never
returns and the job's coroutine is cancelled, so the execution row stays ``running`` and the
worktree keeps its uncommitted writes. No real model is called.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.llm.types import LLMRequest, LLMResponse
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
