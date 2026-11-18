"""The change conversation (``GET /projects/{id}/changes``): each ``feature`` run as the request
a person wrote, its progress, what it spent and what came of it."""

from __future__ import annotations

import json

from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    ITEMS,
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)


async def test_a_change_shows_its_request_progress_and_outcome(world: World) -> None:  # noqa: F811
    w = world
    assert w.user is not None
    base = f"/api/v1/projects/{w.project}/changes"
    assert (await w.user.get(base)).json() == {"items": []}  # a build run is not a change

    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET kind = 'feature', params = CAST(:p AS jsonb) WHERE id = :r",
        {"p": json.dumps({"prompt": "Add a list of items to the catalog"}), "r": w.run_id},
    )
    await plan(w, task("items"), task("later", owned_paths=["web/**"], depends_on=["items"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Items are listed in the catalog.",
                    "changed_files": ["app/items.py"],
                },
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED

    [change] = (await w.user.get(base)).json()["items"]
    assert (change["run_no"], change["request"]) == (1, "Add a list of items to the catalog")
    assert (change["tasks_total"], change["tasks_done"], change["tasks_failed"]) == (2, 1, 0)
    assert change["summaries"] == ["Items are listed in the catalog."]
    assert change["changed_files"] == ["app/items.py"]
    assert float(change["spent_usd"]) >= 0  # the token ledger of the run
    assert (change["approval_id"], change["questions_open"]) == (None, 0)
    assert change["status"] in {"running", "queued"}
