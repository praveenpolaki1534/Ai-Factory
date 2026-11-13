"""The code index (14 §7, §8) against real git and PostgreSQL: full and incremental updates, the
next run taking the index over, and agents looking symbols up through the runtime and the
ToolGateway, with their own uncommitted changes overlaid. No real model is called."""

from __future__ import annotations

import json
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.indexing import index
from aifp.indexing.jobs import INDEX_JOB, index_codebase
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.workspace.service import WorkspaceService, run_branch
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

ORDERS = '''"""Orders."""


class OrderService:
    """Places orders."""

    def create(self, order: dict) -> dict:
        """Create an order and reserve stock."""
        return order
'''
API = "export function fetchOrders(): Promise<Order[]> {\n  return get('/orders');\n}\n"
ITEMS = '"""Items."""\n\n\ndef list_items() -> list[str]:\n    return []\n'
LEGACY = "def old_helper() -> None:\n    pass\n"


def ws_of(w: World) -> WorkspaceService:
    return w.executor.workspace


async def commit(w: World, run_no: int, files: dict[str, str | None]) -> str:
    """Write (or, for None, delete) files on the run branch and commit them; returns the head."""
    ws = ws_of(w)
    await ws.ensure_run_branch(w.org, w.project, run_no)
    tree = ws.run_worktree(w.org, w.project, run_no)
    for path, content in files.items():
        target = tree / path
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")
    # --force: the platform's excludes leave node_modules/ out of ordinary commits, and these
    # tests need a vendored file in the tree, as a repository that committed one would have.
    await ws.git(tree, "add", "--all", "--force")
    await ws.git(tree, "commit", "--quiet", "-m", "test commit", author="test")
    head = await ws.rev_parse(tree, "HEAD")
    assert head is not None
    return head


async def indexed(w: World) -> dict[str, Any]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT id, ref_name, head_commit_sha, status, stats, languages, last_full_build_at "
        "FROM codebase_indexes WHERE project_id = :p",
        {"p": w.project},
    )
    assert len(rows) == 1  # one rolling index per project
    files = await owner_sql(
        w.owner_url,
        "SELECT path, indexed, is_vendored, parse_status FROM code_files WHERE index_id = :i "
        "ORDER BY path",
        {"i": rows[0][0]},
    )
    symbols = await owner_sql(
        w.owner_url,
        "SELECT qualified_name FROM code_symbols WHERE index_id = :i",
        {"i": rows[0][0]},
    )
    return {
        "row": rows[0],
        "files": {r[0]: (r[1], r[2], r[3]) for r in files},
        "symbols": {r[0] for r in symbols},
    }


async def test_index_updates_incrementally_and_rolls_over_to_the_next_run(world: World) -> None:  # noqa: F811
    w = world
    ws = ws_of(w)
    first = await commit(
        w,
        7,
        {
            "app/orders.py": ORDERS,
            "web/src/api.ts": API,
            ".env": "SECRET=1\n",
            "node_modules/lib/index.js": "function hidden() {}\n",
            "README.md": "# Shop\n",
        },
    )
    full = await index.update(w.sessions, ws, w.org, w.project, run_branch(7))
    assert (full.mode, full.head, full.files) == ("full", first, 4)  # .env is never read
    state = await indexed(w)
    index_id, ref, head, status, stats, languages, built = state["row"]
    assert (ref, head, status) == ("aif/run/7", first, "ready")
    assert built is not None
    assert state["files"] == {
        "README.md": (True, False, "skipped"),
        "app/orders.py": (True, False, "parsed"),
        "node_modules/lib/index.js": (False, True, "skipped"),
        "web/src/api.ts": (True, False, "parsed"),
    }
    assert {
        "app.orders",
        "app.orders.OrderService",
        "app.orders.OrderService.create",
        "web.src.api.fetchOrders",
    } <= state["symbols"]
    assert not any(s.startswith("node_modules") for s in state["symbols"])
    assert (stats["files"], stats["indexed_files"], stats["parse_errors"]) == (4, 3, 0)
    assert languages == {"python": 1, "typescript": 1, "markdown": 1}

    # Nothing moved: nothing to do.
    again = await index.update(w.sessions, ws, w.org, w.project, run_branch(7))
    assert (again.mode, again.index_id) == ("unchanged", index_id)

    # One file changes, one goes, one arrives: only those are re-read.
    second = await commit(
        w,
        7,
        {
            "app/orders.py": ORDERS + "\n\ndef cancel(order_id: str) -> None:\n    pass\n",
            "web/src/api.ts": None,
            "app/items.py": ITEMS,
        },
    )
    step = await index.update(w.sessions, ws, w.org, w.project, run_branch(7))
    assert (step.mode, step.index_id, step.head, step.files, step.deleted) == (
        "incremental",
        index_id,
        second,
        2,
        1,
    )
    state = await indexed(w)
    assert state["row"][6] == built  # not a full build
    assert "web/src/api.ts" not in state["files"]
    assert {"app.orders.cancel", "app.items.list_items"} <= state["symbols"]
    assert "web.src.api.fetchOrders" not in state["symbols"]

    # The next run takes the index over from the previous run's head instead of rebuilding.
    await ws.fast_forward_main(w.org, w.project, 7)
    third = await ws.ensure_run_branch(w.org, w.project, 8)
    assert third == second
    rolled = await index.update(w.sessions, ws, w.org, w.project, run_branch(8))
    assert (rolled.mode, rolled.index_id, rolled.files) == ("incremental", index_id, 0)
    state = await indexed(w)
    assert state["row"][1:3] == ("aif/run/8", second)
    assert state["row"][6] == built


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def tool_results(w: World) -> dict[tuple[str, str], dict[str, Any]]:
    """Each call's result by (tool, input). Results are stored as calls finish, so a turn's
    parallel reads are not in call order."""
    rows = await owner_sql(
        w.owner_url,
        "SELECT c.tool_name, c.content, r.content FROM agent_messages c "
        "JOIN agent_messages r ON r.tool_call_id = c.tool_call_id AND r.type = 'tool_result' "
        "WHERE c.type = 'tool_call'",
    )
    return {(r[0], json.dumps(_json(r[1])["input"], sort_keys=True)): _json(r[2]) for r in rows}


def result(results: dict[tuple[str, str], dict[str, Any]], tool: str, **data: Any) -> Any:
    return results[(tool, json.dumps(data, sort_keys=True))]


def names(result: dict[str, Any]) -> list[str]:
    return [s["qualified_name"] for s in result["symbols"]]


async def test_agents_find_symbols_in_the_index_and_their_own_changes(world: World) -> None:  # noqa: F811
    w = world
    ws = ws_of(w)
    run_no = (
        await owner_sql(
            w.owner_url, "SELECT run_no FROM execution_runs WHERE id = :r", {"r": w.run_id}
        )
    )[0][0]
    ref = run_branch(run_no)
    base = await commit(w, run_no, {"app/items.py": ITEMS, "app/legacy.py": LEGACY})
    assert (await index.update(w.sessions, ws, w.org, w.project, ref)).head == base

    await plan(w, task("orders"))
    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/orders.py", "content": ORDERS}),
            ("fs.delete", {"path": "app/legacy.py"}),
        ],
        [
            ("code.search_symbols", {"query": "OrderService"}),
            ("code.search_symbols", {"query": "list", "kinds": ["function"]}),
            ("code.search_symbols", {"query": "old_helper"}),
            ("code.search_symbols", {"query": "reserve stock"}),
            ("code.search_symbols", {"query": "x", "path": ".env"}),
        ],
        [
            ("code.get_symbol", {"qualified_name": "app.items.list_items"}),
            ("code.get_symbol", {"qualified_name": "app.orders.OrderService"}),
            ("code.get_symbol", {"qualified_name": "app.items.list_item"}),
        ],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Added the orders service.",
                    "changed_files": ["app/orders.py", "app/legacy.py"],
                },
            )
        ],
    ]
    assert await w.execute("orders") is Outcome.REPORTED
    results = await tool_results(w)
    search, get = "code.search_symbols", "code.get_symbol"
    by_class = result(results, search, query="OrderService")
    by_part = result(results, search, query="list", kinds=["function"])
    deleted = result(results, search, query="old_helper")
    by_words = result(results, search, query="reserve stock")
    secret = result(results, search, query="x", path=".env")

    # The agent's own new file is searchable at once, before anything is committed.
    assert names(by_class)[0] == "app.orders.OrderService"
    assert by_class["symbols"][0]["changed"] is True
    assert by_class["symbols"][0]["doc"] == "Places orders."
    assert (by_class["indexed_commit"], by_class["changed_files"]) == (base, 2)
    # Indexed symbols still come from the index; kinds narrow the result.
    assert names(by_part) == ["app.items.list_items"]
    assert "changed" not in by_part["symbols"][0]
    # A file the agent deleted is hidden even though the index still has it.
    assert deleted["symbols"] == []
    assert deleted["total"] == 0
    # Words match docstrings.
    assert names(by_words) == ["app.orders.OrderService.create"]
    assert secret["error"] == "path_denied"

    items = result(results, get, qualified_name="app.items.list_items")
    service = result(results, get, qualified_name="app.orders.OrderService")
    missing = result(results, get, qualified_name="app.items.list_item")
    assert items["found"] is True
    assert items["symbol"]["signature"] == "def list_items() -> list[str]"
    assert items["source"]["content"] == "def list_items() -> list[str]:\n    return []\n"
    assert (items["source"]["start_line"], items["source"]["end_line"]) == (4, 5)
    assert len(items["source"]["sha256"]) == 64
    assert service["members"] == [
        {
            "kind": "method",
            "name": "create",
            "signature": "def create(self, order: dict) -> dict",
            "start_line": 7,
            "end_line": 9,
        }
    ]
    assert service["symbol"]["docstring"] == "Places orders."
    assert missing["found"] is False
    assert [s["qualified_name"] for s in missing["similar"]] == ["app.items.list_items"]

    # The merge queued an index update; the job brings the index to the new run-branch head.
    jobs = await owner_sql(
        w.owner_url,
        "SELECT id, payload, dedupe_key, queue FROM jobs WHERE job_type = :t AND status = 'queued'",
        {"t": INDEX_JOB},
    )
    assert len(jobs) == 1
    job_id, payload, dedupe, queue_name = jobs[0]
    assert (payload, dedupe, queue_name) == (
        {"project_id": str(w.project), "ref": ref},
        f"{w.project}:{ref}",
        "indexing",
    )
    job = Job(job_id, w.org, queue_name, INDEX_JOB, payload, 1, 5, 0)
    await index_codebase(job, JobContext(app_sessions=w.sessions, services={"workspace": ws}))
    state = await owner_sql(
        w.owner_url,
        "SELECT f.path FROM code_files f JOIN codebase_indexes i ON i.id = f.index_id "
        "WHERE i.project_id = :p ORDER BY f.path",
        {"p": w.project},
    )
    paths = {r[0] for r in state}
    assert {"app/items.py", "app/orders.py"} <= paths
    assert "app/legacy.py" not in paths
    head = await ws.rev_parse(ws.repo_dir(w.org, w.project), ref)
    rows = await owner_sql(
        w.owner_url,
        "SELECT head_commit_sha FROM codebase_indexes WHERE project_id = :p",
        {"p": w.project},
    )
    assert rows[0][0] == head


API_PY = (
    "from app.orders import OrderService\nimport fastapi\n\n\n"
    "def make() -> OrderService:\n    return OrderService()\n"
)
TEST_ORDERS = (
    "from app.orders import OrderService\n\n\n"
    "def test_create() -> None:\n    assert OrderService()\n"
)
APP_TSX = "import { fetchOrders } from './api';\nimport React from 'react';\n"


async def edges(w: World) -> dict[tuple[str, str, str], tuple[str | None, str, bool]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT e.kind, s.path, d.path, e.dst_ref, "
        "coalesce((e.metadata ->> 'external')::boolean, false) FROM code_edges e "
        "JOIN code_files s ON s.id = e.src_file_id LEFT JOIN code_files d ON d.id = e.dst_file_id "
        "JOIN codebase_indexes i ON i.id = e.index_id WHERE i.project_id = :p",
        {"p": w.project},
    )
    return {(r[0], r[1], r[3]): (r[2], r[3], r[4]) for r in rows}


async def test_edges_survive_changes_and_resolve_again(world: World) -> None:  # noqa: F811
    w = world
    ws = ws_of(w)
    ref = run_branch(9)
    await commit(
        w,
        9,
        {
            "app/orders.py": ORDERS,
            "app/api.py": API_PY,
            "tests/test_orders.py": TEST_ORDERS,
            "web/src/api.ts": API,
            "web/src/App.tsx": APP_TSX,
        },
    )
    await index.update(w.sessions, ws, w.org, w.project, ref)
    found = await edges(w)
    assert found[("imports", "app/api.py", "py:app.orders")] == (
        "app/orders.py",
        "py:app.orders",
        False,
    )
    assert found[("imports", "app/api.py", "py:fastapi")][1:] == ("py:fastapi", True)
    assert found[("imports", "web/src/App.tsx", "path:web/src/api.ts")][0] == "web/src/api.ts"
    assert found[("imports", "web/src/App.tsx", "npm:react")] == (None, "npm:react", True)
    assert found[("tests", "tests/test_orders.py", "app/orders.py")][0] == "app/orders.py"
    stats = (
        await owner_sql(
            w.owner_url,
            "SELECT stats FROM codebase_indexes WHERE project_id = :p",
            {"p": w.project},
        )
    )[0][0]
    assert stats["edges"] == len(found)

    # A changed file keeps its row, so imports into it stay resolved.
    await commit(w, 9, {"app/orders.py": ORDERS + "\n\nLIMIT = 3\n"})
    await index.update(w.sessions, ws, w.org, w.project, ref)
    assert (await edges(w))[("imports", "app/api.py", "py:app.orders")][0] == "app/orders.py"

    # A deleted file leaves its importers' edges unresolved...
    await commit(w, 9, {"app/orders.py": None})
    await index.update(w.sessions, ws, w.org, w.project, ref)
    found = await edges(w)
    assert found[("imports", "app/api.py", "py:app.orders")] == (None, "py:app.orders", False)
    assert ("tests", "tests/test_orders.py", "app/orders.py") not in found

    # ...and they resolve again when it comes back.
    await commit(w, 9, {"app/orders.py": ORDERS})
    await index.update(w.sessions, ws, w.org, w.project, ref)
    found = await edges(w)
    assert found[("imports", "app/api.py", "py:app.orders")][0] == "app/orders.py"
    assert found[("tests", "tests/test_orders.py", "app/orders.py")][0] == "app/orders.py"


ITEMS_API = (
    "from app.items import list_items\n\n\ndef items() -> list[str]:\n    return list_items()\n"
)
TEST_ITEMS = (
    "from app.items import list_items\n\n\n"
    "def test_items() -> None:\n    assert list_items() == []\n"
)
REPORT = (
    "import requests\n\nfrom app.items import list_items\n\n\n"
    "def build() -> int:\n    return len(list_items())\n"
)
TEST_REPORT = (
    "from app.report import build\n\n\ndef test_build() -> None:\n    assert build() == 0\n"
)


async def test_agents_see_related_files_with_their_own_changes(world: World) -> None:  # noqa: F811
    w = world
    ws = ws_of(w)
    run_no = (
        await owner_sql(
            w.owner_url, "SELECT run_no FROM execution_runs WHERE id = :r", {"r": w.run_id}
        )
    )[0][0]
    ref = run_branch(run_no)
    await commit(
        w,
        run_no,
        {"app/items.py": ITEMS, "app/api.py": ITEMS_API, "tests/test_items.py": TEST_ITEMS},
    )
    await index.update(w.sessions, ws, w.org, w.project, ref)

    await plan(w, task("report", owned_paths=["app/**", "tests/**"]))
    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/report.py", "content": REPORT}),
            ("fs.write_new", {"path": "tests/test_report.py", "content": TEST_REPORT}),
        ],
        [
            ("code.related", {"path": "app/items.py"}),
            ("code.related", {"qualified_name": "app.items.list_items"}),
            ("code.related", {"path": "app/report.py", "depth": 2}),
            ("code.related", {"path": "tests/test_report.py"}),
            ("code.related", {"path": "app/nope.py"}),
            ("code.related", {"depth": 1}),
        ],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Added the report.",
                    "changed_files": ["app/report.py", "tests/test_report.py"],
                },
            )
        ],
    ]
    assert await w.execute("report") is Outcome.REPORTED
    results = await tool_results(w)
    related = "code.related"

    items = result(results, related, path="app/items.py")
    assert [(i["path"], i.get("test", False)) for i in items["imported_by"]] == [
        ("app/api.py", False),
        ("app/report.py", False),  # the agent's new, uncommitted file
        ("tests/test_items.py", True),
    ]
    assert items["tests"] == [{"path": "tests/test_items.py", "via": "import"}]
    assert (items["imports"], items["external"]) == ([], [])

    symbol = result(results, related, qualified_name="app.items.list_items")
    assert symbol["target"] == {
        "path": "app/items.py",
        "symbol": "app.items.list_items",
        "kind": "function",
    }
    assert all(i["uses_symbol"] for i in symbol["imported_by"])

    report = result(results, related, path="app/report.py", depth=2)
    assert report["imports"] == [{"path": "app/items.py", "names": ["list_items"], "line": 3}]
    assert report["external"] == ["requests"]
    assert report["tests"] == [{"path": "tests/test_report.py", "via": "import"}]
    assert {n["path"] for n in report["neighbours"]} == {"app/api.py", "tests/test_items.py"}

    tests_of = result(results, related, path="tests/test_report.py")
    assert tests_of["tests_of"] == [{"path": "app/report.py", "via": "import"}]

    assert result(results, related, path="app/nope.py")["found"] is False
    assert result(results, related, depth=1)["error"] == "invalid_input"
