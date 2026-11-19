"""Debug-task grants (08 §B5) against real git and PostgreSQL: the files a failing gate names,
what they import (from git), their naming tests, and what imports them (from the code index),
bounded by the plan's owned paths."""

from __future__ import annotations

from aifp.core.db import tenant_transaction
from aifp.gates.runner import GateOutcome
from aifp.indexing import index
from aifp.orchestrator.grants import debug_grants
from aifp.workspace.service import run_branch
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_code_index import commit, ws_of

ITEMS = "from app.db import connect\n\n\ndef list_items() -> list[str]:\n    return []\n"
FAILED = [
    GateOutcome(
        "unit_tests",
        "fail",
        blockers=[{"summary": "boom", "excerpt": 'File "/workspace/app/items.py", line 5'}],
    )
]


async def test_grants_follow_the_evidence_and_the_import_graph(world: World) -> None:  # noqa: F811
    w = world
    ws = ws_of(w)
    head = await commit(
        w,
        5,
        {
            "app/items.py": ITEMS,
            "app/db.py": "def connect() -> None:\n    pass\n",
            "app/api.py": "from app.items import list_items\n",
            "app/unrelated.py": "X = 1\n",
            "tests/test_items.py": "from app.items import list_items\n",
            "web/client.py": "from app.items import list_items\n",  # outside the owned paths
        },
    )
    owned = ["app/**", "tests/**"]

    async def grant() -> tuple[list[str], list[str]]:
        async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
            return await debug_grants(
                s,
                ws,
                org_id=w.org,
                project_id=w.project,
                run_no=5,
                head=head,
                failed=FAILED,
                owned=owned,
            )

    # Without an index: the file named, what it imports (from git) and its naming test.
    assert await grant() == (["app/items.py", "app/db.py", "tests/test_items.py"], ["app/items.py"])

    # With the index: also what imports it, within the owned paths.
    await index.update(w.sessions, ws, w.org, w.project, run_branch(5))
    grants, named = await grant()
    assert named == ["app/items.py"]
    assert grants == ["app/items.py", "tests/test_items.py", "app/db.py", "app/api.py"]

    # No file named: the plan's owned paths, as before.
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        assert await debug_grants(
            s,
            ws,
            org_id=w.org,
            project_id=w.project,
            run_no=5,
            head=head,
            failed=[GateOutcome("backend_start", "fail", blockers=[{"summary": "exit 1"}])],
            owned=owned,
        ) == (owned, [])

    # A failing end-to-end test names only its test file, which imports nothing of the app: the
    # screen or endpoint at fault can be anywhere, so the plan's owned paths follow the suspects.
    e2e = GateOutcome(
        "e2e_tests",
        "fail",
        blockers=[{"file": "tests/test_items.py", "summary": "REQ-0001 at step 'AC-0001.1'"}],
    )
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        grants, named = await debug_grants(
            s,
            ws,
            org_id=w.org,
            project_id=w.project,
            run_no=5,
            head=head,
            failed=[e2e],
            owned=owned,
        )
    assert named == ["tests/test_items.py"]
    assert grants[0] == "tests/test_items.py"
    assert grants[-2:] == owned
