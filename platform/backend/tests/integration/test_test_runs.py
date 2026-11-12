"""``POST /tests/run`` (13 §2.20): a ``test`` run runs the chosen suites on the current code and
changes nothing. Scripted agents and local gates; no real model is called."""

from __future__ import annotations

from uuid import UUID

from aifp.agents.runtime import Outcome
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import plan_with_final, run_final_gates, run_row
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def test_a_test_run_runs_the_suites_and_changes_nothing(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    start = f"{base(w)}/tests/run"
    key = {"Idempotency-Key": "tests-run-0001"}
    early = await owner(w).post(start, json={"suites": ["unit"]}, headers=key)
    assert early.status_code == 409, early.text  # the build run is still active

    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    assert (await run_final_gates(w, w.executor.gates))["status"] == "passed"
    await w.tick()
    assert (await run_row(w)).status == "completed"
    before = await owner_sql(
        w.owner_url,
        "SELECT (SELECT count(*) FROM project_versions), (SELECT count(*) FROM test_runs), "
        "(SELECT count(*) FROM execution_tasks), (SELECT status FROM projects WHERE id = :p)",
        {"p": w.project},
    )
    main = (await owner(w).get(f"{base(w)}/versions")).json()["items"][0]["commit_sha"]

    viewer = await member(w, users, "viewer@tests.test", "viewer")
    assert (await viewer.post(start, json={"suites": ["unit"]})).status_code == 403
    refused: list[list[str]] = [[], ["e2e"], ["frontend"], ["x"]]
    for suites in refused:
        assert (await owner(w).post(start, json={"suites": suites})).status_code == 422, suites
    assert (await owner(w).post(start, json={"suites": ["unit"], "ref": "v1"})).status_code == 422

    created = await owner(w).post(start, json={"suites": ["unit", "unit"]}, headers=key)
    assert created.status_code == 202, created.text
    run = created.json()
    assert (run["kind"], run["status"], run["phase"]) == ("test", "queued", "testing")
    assert run["plan_version"] == 1
    again = await owner(w).post(start, json={"suites": ["unit"]}, headers=key)
    assert (again.status_code, again.json()["id"]) == (202, run["id"])  # the same request
    busy = await owner(w).post(start, json={"suites": ["unit"]})
    assert (busy.status_code, busy.json()["code"]) == (409, "run_already_active")

    # The tick goes straight to the gate job: there is no planner and no task.
    w.run_id = UUID(run["id"])
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert (state["status"], state["gates"]) == ("passed", {"unit_tests": "pass"})
    await w.tick()
    done = (await owner(w).get(f"{base(w)}/runs/{run['id']}")).json()
    assert (done["status"], done["failure_reason"]) == ("completed", None)
    after = await owner_sql(
        w.owner_url,
        "SELECT (SELECT count(*) FROM project_versions), (SELECT count(*) FROM test_runs), "
        "(SELECT count(*) FROM execution_tasks), (SELECT status FROM projects WHERE id = :p)",
        {"p": w.project},
    )
    # One more recorded test run; no checkpoint, no task, and the project is what it was.
    assert after[0][0] == before[0][0]
    assert after[0][1] == before[0][1] + 1
    assert (after[0][2], after[0][3]) == (before[0][2], before[0][3])
    versions = (await owner(w).get(f"{base(w)}/versions")).json()["items"]
    assert [v["commit_sha"] for v in versions] == [main]
    tests = (await owner(w).get(f"{base(w)}/tests")).json()["items"]
    assert tests[0]["status"] == "passed"

    # A suite that cannot run fails the run and says why; nothing is debugged or changed.
    second = await owner(w).post(start, json={"suites": ["api"]})
    assert second.status_code == 202, second.text
    w.run_id = UUID(second.json()["id"])
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "failed"
    assert state["reason"].startswith("api_tests:")
    await w.tick()
    failed = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (failed["status"], failed["failure_reason"]) == ("failed", "mandatory_gate_failed")
    last = await owner_sql(
        w.owner_url,
        "SELECT (SELECT count(*) FROM execution_tasks), (SELECT status FROM projects "
        "WHERE id = :p), (SELECT count(*) FROM project_versions)",
        {"p": w.project},
    )
    assert tuple(last[0]) == (before[0][2], before[0][3], before[0][0])
