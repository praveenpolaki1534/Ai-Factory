"""A retry keeps the previous attempt's work (08 §A15.2): an attempt whose gates failed has its
commit merged into the next attempt's worktree at the newer run-branch head, and the agent is
told so. A real debugger reported "the fixes from the previous attempt were no longer in the
workspace" and redid them. Scripted agents and gates; no real model is called."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.gates.runner import GateOutcome, GateRunner
from aifp.llm.types import LLMError, LLMRequest
from aifp.orchestrator import tasktime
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
        busy = "sandbox unavailable: the sandbox host is at capacity"
        reason = busy if status == "error" else None
        return [GateOutcome("unit_tests", status, blockers=blockers, reason=reason)]  # type: ignore[arg-type]

    async def run_settled(self, **kw: Any) -> list[GateOutcome]:
        """GateRunner.run_settled's retries of gates with infrastructure trouble, without
        the waits."""
        kw.pop("waits", None)
        return await GateRunner.run_settled(self, waits=(0.0, 0.0), **kw)  # type: ignore[arg-type]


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


async def test_a_task_whose_gates_hit_infrastructure_errors_keeps_retrying_then_completes(
    world: World,  # noqa: F811
) -> None:
    """P8 resilience: ten builds on one laptop made a starter kit's gates hit infrastructure
    errors over and over; after five quick retries the task failed (infra_exhausted) and the
    build with it. Now each gate is tried again within the attempt, an attempt whose gates
    still could not run is given back with a growing wait, and only an hour of it fails."""
    w = world
    # Seven attempts whose three gate runs each hit infrastructure trouble, then one that passes.
    gates = Gates(["error"] * 21 + ["pass"])
    w.executor.gates = gates  # type: ignore[assignment]
    await plan(w, task("items", gates=["unit_tests"]))
    for n in range(1, 8):
        w.provider.turns = [
            [("fs.write_new", {"path": f"app/items_{n}.py", "content": "TOTAL = 1\n"})],
            # The earlier attempts' work is carried over, and reported with this one's.
            report(*(f"app/items_{i}.py" for i in range(1, n + 1))),
        ]
        await w.execute("items")
        items = await w.task("items")
        assert (items.status, items.attempt_count, items.infra_retry_count) == (
            "retrying",
            0,
            n,
        ), items.last_error
        assert items.last_error is not None
        assert items.last_error["error_class"] == "sandbox_unavailable"
        assert "the sandbox host is at capacity" in items.last_error["message"]
        assert items.last_error["infra_retries"] == n
        assert items.retry_at is not None
        await retry_now(w, "items")
    assert len(gates.statuses) == 1  # every attempt tried its gates three times
    # The infrastructure attempts are not charged to the task's total time either.
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        assert await tasktime.used_s(s, items.id) == 0

    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "TOTAL = 1\n"})],
        report("app/items.py", *(f"app/items_{i}.py" for i in range(1, 8))),
    ]
    assert await w.execute("items") is Outcome.REPORTED
    items = await w.task("items")
    assert (items.status, items.attempt_count) == ("completed", 1)


async def test_an_hour_of_infrastructure_trouble_in_a_row_fails_the_task_with_why(
    world: World,  # noqa: F811
) -> None:
    w = world
    w.executor.gates = Gates(["error"] * 3)  # type: ignore[assignment]
    await plan(w, task("items", gates=["unit_tests"]))
    since = "2026-01-01T00:00:00+00:00"
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET last_error = CAST(:e AS jsonb) WHERE task_key = 'items'",
        {"e": json.dumps({"infra_since": since, "infra_retries": 11, "message": "earlier"})},
    )
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "TOTAL = 1\n"})],
        report("app/items.py"),
    ]
    await w.execute("items")
    items = await w.task("items")
    assert (items.status, items.attempt_count) == ("failed", 0)
    assert items.last_error is not None
    assert items.last_error["error_class"] == "infra_exhausted"
    assert items.last_error["infra_retries"] == 12
    assert "infrastructure trouble for" in items.last_error["message"]
    assert "the sandbox host is at capacity" in items.last_error["message"]


async def test_work_done_before_a_provider_blip_is_kept_for_the_retry(
    world: World,  # noqa: F811
) -> None:
    """P8: a short DNS blip ("Can't reach the API server (ENOTFOUND)") ended four attempts as
    provider trouble; their agents' work was thrown away. It is infrastructure: the attempt is
    not counted, and what the agent wrote is committed so the retry starts from it."""
    w = world
    w.executor.gates = Gates(["pass"])  # type: ignore[assignment]
    await plan(w, task("items", gates=["unit_tests"]))

    def blip(_req: LLMRequest) -> list[tuple[str, dict[str, Any]]]:
        raise LLMError("Can't reach the API server: check your internet or DNS (ENOTFOUND)")

    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "TOTAL = 1\n"})],
        *[blip] * 60,  # every route and retry the gateway tries
    ]
    outcome = await w.execute("items")
    items = await w.task("items")
    assert outcome is Outcome.INFRA, items.last_error
    assert (items.status, items.attempt_count, items.infra_retry_count) == ("retrying", 0, 1)
    [[commit]] = await owner_sql(w.owner_url, "SELECT attempt_commit FROM agent_executions")
    assert commit is not None

    await retry_now(w, "items")
    seen: list[str] = []

    def look(req: LLMRequest) -> list[tuple[str, dict[str, Any]]]:
        seen.append(everything(req))
        return [("fs.write_new", {"path": "app/total.py", "content": "TOTAL = 2\n"})]

    w.provider.turns = [look, report("app/items.py", "app/total.py")]
    assert await w.execute("items") is Outcome.REPORTED
    assert "are already in your worktree" in seen[0]
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert (tree / "app" / "items.py").read_text() == "TOTAL = 1\n"
