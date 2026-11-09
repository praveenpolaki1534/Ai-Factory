"""History management across executions (07 §5.6, §5.7) against real git and PostgreSQL: a full
history continues from a checkpoint, repeated checkpoints fail the attempt, and a provider's
"context too large" rebuilds the first message once. No real model is called."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents.history import Fit, HistoryManager
from aifp.agents.runtime import Outcome
from aifp.llm.types import ContextTooLarge, LLMRequest, Message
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

ITEMS = "def list_items() -> list[str]:\n    return []\n"
REPORT = {"status": "completed", "summary": "Added items.", "changed_files": ["app/items.py"]}


async def executions(w: World) -> list[tuple[Any, ...]]:
    return await owner_sql(
        w.owner_url,
        "SELECT id, status, error_class, attempt_kind, continues_agent_execution_id, wip_commit "
        "FROM agent_executions ORDER BY execution_no",
    )


def first_text(req: LLMRequest) -> str:
    return "\n".join(b.text or "" for b in req.messages[0].content)


async def test_a_full_history_continues_from_a_checkpoint(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    fits = 0
    original = HistoryManager.fit

    def fit(self: HistoryManager, messages: list[Message], **kwargs: Any) -> Fit:
        nonlocal fits
        fits += 1
        return Fit.FULL if fits == 2 else original(self, messages, **kwargs)

    monkeypatch.setattr(HistoryManager, "fit", fit)
    await plan(w, task("items", owned_paths=["app/items.py"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
        [("task.report", REPORT)],  # answered by the continuation
    ]
    assert await w.execute("items") is Outcome.REPORTED

    rows = await executions(w)
    assert [(r[1], r[2], r[3]) for r in rows] == [
        ("interrupted", "context_full", "initial"),
        ("reported", None, "continuation"),
    ]
    assert rows[1][4] == rows[0][0]  # the continuation continues the checkpointed execution
    assert rows[0][5] is not None  # the work so far was kept as a [wip] commit
    resumed = first_text(w.provider.requests[1])
    assert "filled its context window and was checkpointed" in resumed
    assert "Files changed so far: app/items.py" in resumed
    await w.tick()
    assert (await w.task("items")).status == "completed"
    events = await owner_sql(
        w.owner_url,
        "SELECT payload ->> 'reason' FROM run_events WHERE type = 'agent.interrupted'",
    )
    assert events == [("context_full",)]


async def test_repeated_checkpoints_fail_the_attempt(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    monkeypatch.setattr(HistoryManager, "fit", lambda self, messages, **kwargs: Fit.FULL)
    await plan(w, task("items", owned_paths=["app/items.py"]))
    assert await w.execute("items") is Outcome.FAILED
    rows = await executions(w)
    assert [(r[1], r[2]) for r in rows] == [("interrupted", "context_full")] * 3
    assert [r[3] for r in rows] == ["initial", "continuation", "continuation"]
    items = await w.task("items")
    assert items.last_error is not None
    assert items.last_error["error_class"] == "context_overflow"
    assert w.provider.calls == 0  # nothing was sent: every history was already full


async def test_context_too_large_rebuilds_the_first_message_once(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("items", owned_paths=["app/items.py"]),
        task("more", owned_paths=["app/more.py"]),
    )

    def too_large(req: LLMRequest) -> Any:
        raise ContextTooLarge("prompt is too long")

    w.provider.turns = [
        too_large,
        [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
        [("task.report", REPORT)],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    budgets = await owner_sql(
        w.owner_url, "SELECT context_manifest -> 'budget' ->> 'c_total' FROM agent_executions"
    )
    first = w.provider.requests[0]
    assert len(first.messages) == 1
    assert int(budgets[0][0]) < 96_000  # rebuilt at 70% of the task type's budget

    w.provider.turns = [too_large, too_large]  # still too large after the rebuild
    assert await w.execute("more") is Outcome.FAILED
    rows = await owner_sql(
        w.owner_url,
        "SELECT e.error_class FROM agent_executions e JOIN execution_tasks t ON t.id = e.task_id "
        "WHERE t.task_key = 'more'",
    )
    assert rows == [("context_overflow",)]
