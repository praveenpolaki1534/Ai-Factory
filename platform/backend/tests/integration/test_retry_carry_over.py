"""A retry keeps the previous attempt's work (08 §A15.2): an attempt whose gates failed has its
commit merged into the next attempt's worktree at the newer run-branch head, and the agent is
told so. A real debugger reported "the fixes from the previous attempt were no longer in the
workspace" and redid them. Scripted agents and gates; no real model is called."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.gates.runner import GateOutcome
from aifp.llm.types import LLMRequest
from tests.integration.conftest import owner_sql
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


@dataclass
class Gates:
    """The task's gates: each call takes the next status; ``commits`` are the commits checked."""

    statuses: list[str]
    commits: list[str] = field(default_factory=list)

    async def run(self, **kw: Any) -> list[GateOutcome]:
        self.commits.append(kw["commit_sha"])
        status = self.statuses.pop(0)
        blockers = [{"summary": "test_items: total is wrong"}] if status == "fail" else []
        return [GateOutcome("unit_tests", status, blockers=blockers)]  # type: ignore[arg-type]


def everything(req: LLMRequest) -> str:
    return "\n".join(
        block.text or "" for m in req.messages for block in m.content if block.type == "text"
    )


def report(*files: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "task.report",
            {"status": "completed", "summary": "Items.", "changed_files": list(files)},
        )
    ]


async def retry_now(w: World, key: str) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET retry_at = now() - interval '1 second' WHERE task_key = :k",
        {"k": key},
    )
    await w.tick()


async def test_a_retry_starts_from_the_failed_attempts_work_on_the_newer_run_branch(
    world: World,  # noqa: F811
) -> None:
    w = world
    gates = Gates(["fail", "pass", "pass"])
    w.executor.gates = gates  # type: ignore[assignment]
    await plan(
        w,
        task("items", gates=["unit_tests"]),
        task("lib", owned_paths=["lib/**"], gates=["unit_tests"]),
    )
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "TOTAL = 1\n"})],
        report("app/items.py"),
    ]
    assert await w.execute("items") is Outcome.FAILED
    first = await w.task("items")
    assert (first.status, first.merged_commit) == ("retrying", None)
    [[commit]] = await owner_sql(
        w.owner_url, "SELECT attempt_commit FROM agent_executions WHERE attempt_no = 1"
    )
    assert commit is not None

    # Another task lands meanwhile: the retry starts at the newer run-branch head.
    w.provider.turns = [
        [("fs.write_new", {"path": "lib/money.py", "content": "CENTS = 100\n"})],
        report("lib/money.py"),
    ]
    assert await w.execute("lib") is Outcome.REPORTED

    await retry_now(w, "items")
    seen: list[str] = []

    def fix(req: LLMRequest) -> list[tuple[str, dict[str, Any]]]:
        seen.append(everything(req))
        # The earlier work is in the worktree: the fix edits it instead of writing it again.
        return [("fs.write_new", {"path": "app/total.py", "content": "from app.items import *\n"})]

    w.provider.turns = [fix, report("app/items.py", "app/total.py")]
    assert await w.execute("items") is Outcome.REPORTED
    items = await w.task("items")
    assert items.status == "completed"
    assert "are already in your worktree" in seen[0]
    assert "app/items.py" in seen[0]
    assert "total is wrong" in seen[0]  # and what still failed

    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert (tree / "app" / "items.py").read_text() == "TOTAL = 1\n"
    assert (tree / "app" / "total.py").exists()
    assert (tree / "lib" / "money.py").exists()
    lib = await w.task("lib")
    assert items.base_commit == lib.merged_commit  # based on the newer head, not attempt 1's


async def test_a_retry_whose_earlier_work_conflicts_starts_fresh_and_is_told(
    world: World,  # noqa: F811
) -> None:
    w = world
    w.executor.gates = Gates(["fail", "pass"])  # type: ignore[assignment]
    await plan(w, task("items", gates=["unit_tests"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "TOTAL = 1\n"})],
        report("app/items.py"),
    ]
    assert await w.execute("items") is Outcome.FAILED
    # The same file, changed differently on the run branch since (a person's fix, a resolution).
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    (tree / "app").mkdir(exist_ok=True)
    (tree / "app" / "items.py").write_text("TOTAL = 2\n")
    await w.executor.workspace.git(tree, "add", "--all")
    await w.executor.workspace.git(tree, "commit", "--quiet", "-m", "Elsewhere")

    await retry_now(w, "items")
    seen: list[str] = []

    def look(req: LLMRequest) -> list[tuple[str, dict[str, Any]]]:
        seen.append(everything(req))
        return [("fs.write_new", {"path": "app/count.py", "content": "COUNT = 0\n"})]

    w.provider.turns = [look, report("app/count.py")]
    assert await w.execute("items") is Outcome.REPORTED
    assert "could not be carried over" in seen[0]
    assert (tree / "app" / "items.py").read_text() == "TOTAL = 2\n"  # the run branch's
    assert (tree / "app" / "count.py").exists()
