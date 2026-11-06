"""Project memory written from task reports and fed back into later attempts (14 §4, §5, §9, §12):
execution summaries, ADR-lite decisions with repeats and conflicts, role notes with secret
screening, and the L2/L3/L6 context of a dependent task. Scripted agents; no real model."""

from __future__ import annotations

import json
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.context import writers
from aifp.context.writers import TaskFacts
from aifp.core.db import tenant_transaction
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

NOTE = "tests run with `pytest -q` from the repo root (see tests/test_items.py)"


def report(summary: str, files: list[str], **extra: Any) -> tuple[str, dict[str, Any]]:
    return (
        "task.report",
        {"status": "completed", "summary": summary, "changed_files": files, **extra},
    )


def request_text(req: LLMRequest) -> str:
    blocks = [*req.system, *req.messages[0].content]
    return "\n".join(b.text or "" for b in blocks)


async def current(w: World, kind: str) -> dict[str, str]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT scope_key, content FROM project_memory WHERE kind = :k AND is_current "
        "ORDER BY scope_key",
        {"k": kind},
    )
    return {r[0]: r[1] for r in rows}


async def test_reports_become_memory_that_later_attempts_see(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("items", owned_paths=["app/items/**"]),
        task("orders", owned_paths=["app/orders/**"], depends_on=["items"]),
    )
    storage = {"title": "Storage", "choice": "in-memory list", "rationale": "no database yet"}
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items/api.py", "content": "ITEMS = []\n"})],
        [
            report(
                "Items API.",
                ["app/items/api.py"],
                decisions=[storage],
                learnings=[NOTE, "JWT_SECRET=abc123 makes the auth tests pass"],
                follow_ups=["paginate /items"],
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    await w.tick()  # items completes; orders is dispatched
    first_orders_call = len(w.provider.requests)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/orders/api.py", "content": "ORDERS = []\n"})],
        [
            report(
                "Orders API.",
                ["app/orders/api.py"],
                decisions=[
                    storage,  # a repeat: not stored again
                    {"title": "storage", "choice": "SQLite", "rationale": "orders need joins"},
                ],
                learnings=[NOTE],  # a repeat moves to the end; still one note
            )
        ],
    ]
    assert await w.execute("orders") is Outcome.REPORTED

    # What the dependent task saw on its first call (14 §4, §12).
    seen = request_text(w.provider.requests[first_orders_call])
    assert "### items: items" in seen  # L6: the dependency's execution summary
    assert "Files changed: app/items/api.py" in seen
    assert "D-0001 Storage (accepted)" in seen  # L3: the decision index, not the body
    assert NOTE in seen  # L2: this role's notes
    assert "JWT_SECRET" not in seen

    decisions = {k: json.loads(v) for k, v in (await current(w, "decision")).items()}
    assert list(decisions) == ["D-0001", "D-0002"]
    assert (decisions["D-0001"]["status"], decisions["D-0001"]["accepted_by"]) == (
        "accepted",
        "orchestrator",
    )
    assert (decisions["D-0002"]["status"], decisions["D-0002"]["conflicts_with"]) == (
        "proposed",
        "D-0001",
    )
    assert await current(w, "agent_note") == {"backend_dev": f"- {NOTE}"}
    summaries = await current(w, "execution_summary")
    items_id, orders_id = (await w.task("items")).id, (await w.task("orders")).id
    assert "Decisions: D-0001" in summaries[f"task:{items_id}"]
    assert "Follow-ups: paginate /items" in summaries[f"task:{items_id}"]
    assert "Decisions: D-0001, D-0002" in summaries[f"task:{orders_id}"]


async def test_architect_supersedes_and_notes_are_capped(world: World) -> None:  # noqa: F811
    w = world
    facts = TaskFacts(
        task_id=(await _any_task(w)),
        task_key="design",
        title="Design",
        role="architect",
        run_no=1,
        merged_commit=None,
    )
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await writers.lock(s, w.project)
        first = await writers.record_decisions(
            s,
            organization_id=w.org,
            project_id=w.project,
            facts=facts,
            decisions=[{"title": "API style", "choice": "REST", "rationale": "simple"}],
        )
        second = await writers.record_decisions(
            s,
            organization_id=w.org,
            project_id=w.project,
            facts=facts,
            decisions=[{"title": "API style", "choice": "GraphQL", "rationale": "clients"}],
        )
        kept = await writers.record_learnings(
            s,
            organization_id=w.org,
            project_id=w.project,
            facts=facts,
            learnings=[f"note {i} (see app/n{i}.py)" for i in range(55)],
        )
    assert (first, second, kept) == (["D-0001"], ["D-0002"], 55)
    decisions = {k: json.loads(v) for k, v in (await current(w, "decision")).items()}
    assert (decisions["D-0001"]["status"], decisions["D-0001"]["superseded_by"]) == (
        "superseded",
        "D-0002",
    )
    assert (decisions["D-0002"]["status"], decisions["D-0002"]["supersedes"]) == (
        "accepted",
        "D-0001",
    )
    notes = (await current(w, "agent_note"))["architect"].splitlines()
    assert len(notes) == writers.MAX_NOTES
    assert (notes[0], notes[-1]) == ("- note 5 (see app/n5.py)", "- note 54 (see app/n54.py)")


async def _any_task(w: World) -> Any:
    await plan(w, task("design"))
    return (await w.task("design")).id
