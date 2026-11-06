"""``context.*`` tools end to end (14 §3): a scripted agent reads project memory through the real
runtime and ToolGateway, inside its tenant. No real model is called."""

from __future__ import annotations

import json
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.tools.context_tools import NO_SPEC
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

SPEC = (
    "Scope: a small items service.\n\n"
    "## REQ-0001 Health\nGET /health returns ok.\n\n"
    "## REQ-0002 Items\nCRUD on /items.\nAcceptance: create answers 201.\n"
)


async def remember(w: World, kind: MemoryKind, content: str, scope_key: str = "") -> None:
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await memory.put(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind=kind,
            content=content,
            scope_key=scope_key,
        )


async def tool_results(w: World) -> dict[str, Any]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT tool_name, content FROM agent_messages WHERE type = 'tool_result' ORDER BY seq",
    )
    return {r[0]: json.loads(r[1]) if isinstance(r[1], str) else r[1] for r in rows}


async def test_agent_reads_project_memory(world: World) -> None:  # noqa: F811
    w = world
    await remember(w, MemoryKind.UNIFIED_SPEC, SPEC)
    await remember(
        w, MemoryKind.ARCHITECTURE_SUMMARY, "# Architecture: Layered\nRouters call services."
    )
    await remember(w, MemoryKind.MODULE_SUMMARY, "Items router and service.", "app/items")
    await remember(w, MemoryKind.MODULE_SUMMARY, "The application package.", "app")
    await remember(w, MemoryKind.DECISION, "Storage: an in-memory list.", "D-0001")
    await remember(w, MemoryKind.DECISION, "Framework: FastAPI.", "D-0002")
    await plan(w, task("items"))
    w.provider.turns = [
        [
            ("context.get_spec", {"requirement_keys": ["REQ-0002", "REQ-0009"]}),
            ("context.get_architecture", {"module": "app/items/router.py"}),
            ("context.get_decisions", {"query": "fastapi"}),
        ],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Read the context.", "changed_files": []},
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    results = await tool_results(w)

    spec = results["context.get_spec"]
    assert spec["parts"] == ["## REQ-0002 Items\nCRUD on /items.\nAcceptance: create answers 201."]
    assert spec["missing"] == ["REQ-0009"]
    architecture = results["context.get_architecture"]
    assert (architecture["module"], architecture["summary"]) == (
        "app/items",  # the closest summarised parent of the file
        "Items router and service.",
    )
    assert results["context.get_decisions"] == {
        "total": 1,
        "decisions": [{"id": "D-0002", "content": "Framework: FastAPI."}],
    }


async def test_context_tools_without_memory_say_so(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    w.provider.turns = [
        [("context.get_spec", {}), ("context.get_architecture", {})],
        [("context.get_spec", {"requirement_keys": ["not-a-key"]})],  # schema error, retried
        [
            (
                "task.report",
                {"status": "completed", "summary": "Nothing recorded yet.", "changed_files": []},
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    rows = await owner_sql(
        w.owner_url,
        "SELECT tool_name, is_error, content FROM agent_messages WHERE type = 'tool_result' "
        "ORDER BY seq",
    )
    parsed = [(r[0], r[1], json.loads(r[2]) if isinstance(r[2], str) else r[2]) for r in rows]
    assert parsed[0][1:] == (False, {"available": False, "message": NO_SPEC})
    assert parsed[1][1:] == (False, {"architecture": None, "modules": []})
    assert (parsed[2][0], parsed[2][1], parsed[2][2]["error"]) == (
        "context.get_spec",
        True,
        "invalid_input",
    )
