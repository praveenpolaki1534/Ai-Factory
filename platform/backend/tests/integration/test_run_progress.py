"""What a run is doing, through the API (aifp.orchestrator.progress): a failing final check that
the platform fixes by itself, and its debugging task, which is never retried by hand. Scripted
agents and gates running as local development processes; no real model is called."""

from __future__ import annotations

from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import BUGGY_APP, plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import FILES, TESTS, gates_on
from tests.integration.test_run_views import base, owner


async def test_a_fix_round_is_shown_and_its_debugging_task_is_not_retried_by_hand(
    world: World,  # noqa: F811
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])
    progress_url = f"{base(w)}/runs/{w.run_id}/progress"

    building = (await owner(w).get(progress_url)).json()
    assert (building["stage"], building["status"]) == ("building", "running")
    assert building["tasks"] == {"done": 0, "running": 1, "left": 0, "stopped": 0, "total": 1}
    assert building["time_left"] is None  # no finished task to estimate from

    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": BUGGY_APP}),
            ("fs.write_new", {"path": "tests/test_main.py", "content": TESTS.format(code=201)}),
        ],
        [("task.report", {"status": "completed", "summary": "Service.", "changed_files": FILES})],
    ]
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    checking = (await owner(w).get(progress_url)).json()
    assert (checking["stage"], checking["headline"]) == ("checking", "Final check: validating")

    state = await run_final_gates(w, w.executor.gates)
    assert (state["status"], state["debug_task"]) == ("debugging", "debug-final-1")
    fixing = (await owner(w).get(progress_url)).json()
    assert fixing["stage"] == "fixing"
    assert fixing["headline"].startswith("Final check, fix round 1 of 5: unit tests failing")
    assert fixing["checkpoint"]["name"] == "final"
    assert (fixing["checkpoint"]["round"], fixing["checkpoint"]["max_rounds"]) == (1, 5)
    assert fixing["managed_tasks"] == ["debug-final-1"]
    assert "runs again" in fixing["detail"]

    # A debugging task that ran out of attempts is still the platform's: its check runs again.
    debug = await w.task("debug-final-1")
    await owner_sql(
        w.owner_url, "UPDATE execution_tasks SET status = 'failed' WHERE id = :t", {"t": debug.id}
    )
    refused = await owner(w).post(f"{base(w)}/tasks/{debug.id}/retry", json={})
    assert refused.status_code == 409, refused.text
    problem = refused.json()
    assert problem["code"] == "invalid_state_transition"
    assert "The platform manages this fix" in problem["detail"]
    assert (await w.task("debug-final-1")).status == "failed"  # nothing reopened

    other = await owner(w).get(f"{base(w)}/runs/{w.project}/progress")
    assert other.status_code == 404  # not a run of this project
