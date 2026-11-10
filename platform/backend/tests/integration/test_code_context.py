"""Code context in an attempt's first message (14 §8, 07 §5.6) against real git and PostgreSQL:
the owned file raw, the files around it as outlines, its tests, and the manifest. No real model is
called."""

from __future__ import annotations

import json
import re
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.indexing import index
from aifp.llm.types import LLMRequest
from aifp.workspace.service import run_branch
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
from tests.integration.test_code_index import commit, ws_of

DB = '"""Storage."""\n\n\ndef connect() -> str:\n    """Open a connection."""\n    return "db"\n'
ORDERS = (
    '"""Orders."""\nfrom app.db import connect\n\n\n'
    "class OrderService:\n"
    '    """Places orders."""\n\n'
    "    def create(self, order: dict) -> dict:\n"
    '        """Create an order."""\n'
    "        return order\n"
)
API = (
    "from app.orders import OrderService\n\n\n"
    "def make() -> OrderService:\n    return OrderService()\n"
)
TESTS = (
    "from app.orders import OrderService\n\n\n"
    "def test_create() -> None:\n    assert OrderService()\n"
)
REPORT = {"status": "completed", "summary": "Read the context.", "changed_files": []}


def first_message(req: LLMRequest) -> str:
    return "\n".join(b.text or "" for b in req.messages[0].content)


def blocks(text: str) -> dict[str, tuple[str, str]]:
    """``key -> (repr, content)`` of each <context> block."""
    pattern = re.compile(
        r'<context key="(?P<key>[^"]+)"[^>]* repr="(?P<repr>\w+)">\n(?P<body>.*?)\n</context>',
        re.DOTALL,
    )
    return {m["key"]: (m["repr"], m["body"]) for m in pattern.finditer(text)}


async def test_the_first_message_carries_the_task_code(world: World) -> None:  # noqa: F811
    w = world
    run_no = (
        await owner_sql(
            w.owner_url, "SELECT run_no FROM execution_runs WHERE id = :r", {"r": w.run_id}
        )
    )[0][0]
    await commit(
        w,
        run_no,
        {
            "app/db.py": DB,
            "app/orders.py": ORDERS,
            "app/api.py": API,
            "tests/test_orders.py": TESTS,
            "docs/notes.md": "# Notes\nNothing about orders.\n",
            ".env": "SECRET=1\n",
        },
    )
    await index.update(w.sessions, ws_of(w), w.org, w.project, run_branch(run_no))
    await plan(
        w,
        task(
            "cancel",
            owned_paths=["app/orders.py"],
            spec="Add a cancel method to `OrderService`; see .env for nothing.",
        ),
    )
    w.provider.turns = [[("task.report", REPORT)]]
    assert await w.execute("cancel") is Outcome.REPORTED

    sent = blocks(first_message(w.provider.requests[0]))
    # The owned file, in full with its sha256 for fs.apply_patch.
    repr_, body = sent["file:app/orders.py"]
    assert repr_ == "raw"
    assert body.startswith("File: app/orders.py (10 lines, sha256 ")
    assert body.endswith(ORDERS)
    # What it imports and what imports it: outlines, not full text.
    assert sent["file:app/db.py"] == (
        "excerpt",
        "File: app/db.py (6 lines). Outline; read the file with fs.read.\n"
        "L4-6 def connect() -> str — Open a connection.",
    )
    assert sent["file:app/api.py"][0] == "excerpt"
    # Its test, in full.
    assert sent["file:tests/test_orders.py"] == ("raw", sent["file:tests/test_orders.py"][1])
    assert TESTS.rstrip("\n") in sent["file:tests/test_orders.py"][1]
    # Unrelated files and secrets stay out.
    assert "file:docs/notes.md" not in sent
    assert "file:.env" not in sent

    rows = await owner_sql(
        w.owner_url,
        "SELECT context_manifest FROM agent_executions WHERE task_id = "
        "(SELECT id FROM execution_tasks WHERE run_id = :r AND task_key = 'cancel')",
        {"r": w.run_id},
    )
    manifest: dict[str, Any] = (
        rows[0][0] if isinstance(rows[0][0], dict) else json.loads(rows[0][0])
    )
    files = {
        i["key"]: (i["layer"], i["repr"]) for i in manifest["items"] if i["key"].startswith("file:")
    }
    assert files == {
        "file:app/orders.py": ("L5", "raw"),
        "file:tests/test_orders.py": ("L5", "raw"),
        "file:app/db.py": ("L4", "excerpt"),
        "file:app/api.py": ("L4", "excerpt"),
    }


API_SRC = '"""Items API."""\n\n\ndef list_items() -> list[str]:\n    return []\n'


async def test_a_task_sees_what_its_upstream_task_changed(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("api", owned_paths=["app/api.py"]),
        task("web", owned_paths=["web/**"], depends_on=["api"], spec="Build the page."),
    )
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API_SRC})],
        [
            (
                "task.report",
                {"status": "completed", "summary": "API.", "changed_files": ["app/api.py"]},
            )
        ],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()  # api lands; web is dispatched
    first_web_call = len(w.provider.requests)
    w.provider.turns = [[("task.report", REPORT)]]
    assert await w.execute("web") is Outcome.REPORTED

    sent = blocks(first_message(w.provider.requests[first_web_call]))
    # The upstream task's file is the web task's contract, though nothing in its spec names it.
    repr_, body = sent["file:app/api.py"]
    assert repr_ == "raw"
    assert body.endswith(API_SRC)
