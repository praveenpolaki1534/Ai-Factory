"""Versions through the API (13 §2.16): the checkpoint a validated run made is listed, read and
compared. Scripted agents and local gates; no real model is called."""

from __future__ import annotations

from uuid import uuid4

from aifp.agents.runtime import Outcome
from tests.integration.conftest import Users
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def test_a_checkpoint_is_listed_read_and_compared(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    users.app.state.workspace = w.executor.workspace  # the local development topology
    versions = f"{base(w)}/versions"
    assert (await owner(w).get(versions)).json() == {"items": []}

    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    viewer = await member(w, users, "viewer@versions.test", "viewer")
    listed = await viewer.get(versions)
    assert listed.status_code == 200, listed.text
    [version] = listed.json()["items"]
    assert (version["id"], version["commit_sha"]) == (state["version_id"], state["commit"])
    assert (version["version_no"], version["run_no"], version["is_current"]) == (1, 1, True)
    assert version["kind"] in {"integration", "run_final"}
    assert version["git_ref"].startswith("aif/cp/")
    assert version["gate_summary"]  # the gates this checkpoint passed
    one = await viewer.get(f"{versions}/{version['id']}")
    assert one.json() == version
    assert (await viewer.get(f"{versions}/{uuid4()}")).status_code == 404

    # Everything the checkpoint contains, compared with nothing: totals and files, no hunks.
    whole = await viewer.get(f"{versions}/compare", params={"from": "empty", "to": "v1"})
    assert whole.status_code == 200, whole.text
    compared = whole.json()
    assert compared["from"]["ref"] == "empty"
    assert compared["to"] == {"ref": "v1", "commit_sha": state["commit"]}
    files = {f["path"]: f for f in compared["files"]}
    assert files["app/main.py"]["status"] == "added"
    assert files["app/main.py"]["additions"] > 0
    assert files["app/main.py"]["deletions"] == 0
    stats = compared["stats"]
    assert stats["files_changed"] == len(files)
    assert stats["insertions"] >= files["app/main.py"]["additions"]
    assert stats["deletions"] == 0
    assert "hunks" not in files["app/main.py"]

    # A version id is accepted where a ref is; the checkpoint equals the main branch.
    same = await viewer.get(f"{versions}/compare", params={"from": version["id"], "to": "head"})
    assert same.status_code == 200, same.text
    assert same.json()["from"]["ref"] == "v1"
    assert (same.json()["files"], same.json()["stats"]["files_changed"]) == ([], 0)
    for params in (
        {"from": "v9", "to": "head"},
        {"from": str(uuid4()), "to": "head"},
        {"from": "v1", "to": "empty"},  # `empty` is only what to compare with
    ):
        missing = await viewer.get(f"{versions}/compare", params=params)
        assert missing.status_code == 404, params
    assert (await viewer.get(f"{versions}/compare", params={"to": "v1"})).status_code == 422

    stranger = await users.register("stranger@versions.test", "Elsewhere")
    for path in ("", f"/{version['id']}", "/compare?from=empty&to=v1"):
        assert (await stranger.get(f"{versions}{path}")).status_code == 404
