"""Gate results and test runs through the API (13 §2.20), from gates that really ran as local
development processes with scripted agents. No real model is called."""

from __future__ import annotations

import hashlib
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
from tests.integration.test_checkpoints import BUGGY_APP, plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import FILES, TESTS, gates_on
from tests.integration.test_run_views import base, member, owner


async def test_gate_and_test_results_follow_a_failing_then_fixed_checkpoint(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    empty = await owner(w).get(f"{base(w)}/gates")
    assert (empty.status_code, empty.json()) == (200, {"items": [], "next_cursor": None})

    await plan_with_final(w, task_gates=["compile"])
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
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "debugging"

    viewer = await member(w, users, "viewer@quality.test", "viewer")
    listed = await viewer.get(f"{base(w)}/gates")  # the latest run by default
    assert listed.status_code == 200, listed.text
    final = {g["gate_type"]: g for g in listed.json()["items"] if g["scope"] == "final"}
    failing = final["unit_tests"]
    assert (failing["status"], failing["blocking"], failing["attempt"]) == ("fail", True, 1)
    assert failing["blockers_count"] >= 1
    assert "test_create_and_list" in failing["summary"]
    assert failing["run_id"] == str(w.run_id)
    assert "result" not in failing  # evidence only in the detail
    assert final["compile"]["status"] == "pass"

    detail = await viewer.get(f"{base(w)}/gates/{failing['id']}")
    assert detail.status_code == 200, detail.text
    result = detail.json()["result"]
    assert (result["schema_version"], result["gate_type"], result["status"]) == (
        2, "unit_tests", "fail",
    )  # fmt: skip
    assert result["evidence"]["exit_code"] == detail.json()["evidence_exit_code"] != 0
    assert len(detail.json()["evidence_exec_ids"]) >= 1
    assert (await viewer.get(f"{base(w)}/gates/{uuid4()}")).status_code == 404

    runs = await viewer.get(f"{base(w)}/tests", params={"status": "failed"})
    assert runs.status_code == 200, runs.text
    [failed_run] = runs.json()["items"]
    assert failed_run["id"] == failing["test_run_id"]
    assert (failed_run["suite_kind"], failed_run["framework"]) == ("unit", "pytest")
    assert failed_run["tests_failed"] >= 1
    assert failed_run["tests_total"] > failed_run["tests_failed"]
    assert failed_run["command"][0] != ""
    one = await viewer.get(f"{base(w)}/tests/{failed_run['id']}")
    assert one.json() == failed_run
    assert (await viewer.get(f"{base(w)}/tests", params={"suite_kind": "api"})).json() == {
        "items": [],
        "next_cursor": None,
    }

    results = f"{base(w)}/tests/{failed_run['id']}/results"
    everything = (await viewer.get(results)).json()["items"]
    assert len(everything) == failed_run["tests_total"]
    broken = (await viewer.get(results, params={"status": "failed"})).json()["items"]
    assert [r["status"] for r in broken] == ["failed"] * failed_run["tests_failed"]
    assert any("test_create_and_list" in r["test_id"] for r in broken)
    assert all(r["failure_message"] for r in broken)
    first_page = (await viewer.get(results, params={"limit": 1})).json()
    assert first_page["next_cursor"] is not None
    rest = (await viewer.get(results, params={"cursor": first_page["next_cursor"]})).json()
    assert [r["id"] for r in (*first_page["items"], *rest["items"])] == [
        r["id"] for r in everything
    ]
    assert (await viewer.get(f"{base(w)}/tests/{uuid4()}/results")).status_code == 404
    bad = await viewer.get(results, params={"cursor": "not-a-cursor"})
    assert bad.status_code == 422

    # The debugging task fixes the code; the checkpoint runs again and passes.
    await w.tick()
    w.provider.turns = [
        [
            (
                "fs.apply_patch",
                {
                    "path": "app/main.py",
                    "expected_sha256": hashlib.sha256(BUGGY_APP.encode()).hexdigest(),
                    "edits": [
                        {
                            "search": '@app.post("/items")',
                            "replace": '@app.post("/items", status_code=201)',
                        }
                    ],
                },
            )
        ],
        [
            (
                "task.report",
                {"status": "completed", "summary": "201.", "changed_files": ["app/main.py"]},
            )
        ],
    ]
    assert await w.execute("debug-final-1") is Outcome.REPORTED
    await w.tick()
    assert (await run_final_gates(w, w.executor.gates))["status"] == "passed"

    latest = (await viewer.get(f"{base(w)}/gates", params={"run_id": str(w.run_id)})).json()
    types = [g["gate_type"] for g in latest["items"]]
    assert len(types) == len(set(types))  # one result per gate type
    now = next(g for g in latest["items"] if g["gate_type"] == "unit_tests")
    assert (now["scope"], now["status"], now["attempt"]) == ("final", "pass", 2)
    assert now["blockers_count"] == 0

    history = f"{base(w)}/gates"
    page = (await viewer.get(history, params={"history": "true", "limit": 2})).json()
    assert len(page["items"]) == 2
    assert page["next_cursor"] is not None
    older = (
        await viewer.get(history, params={"history": "true", "cursor": page["next_cursor"]})
    ).json()
    every = [*page["items"], *older["items"]]
    assert len({g["id"] for g in every}) == len(every)
    unit = [
        (g["attempt"], g["status"])
        for g in every
        if g["gate_type"] == "unit_tests" and g["scope"] == "final"
    ]
    assert unit == [(2, "pass"), (1, "fail")]  # newest first
    # The debugging task ran the same gate on its own work before the checkpoint did.
    assert any(g["scope"] == "task" and g["gate_type"] == "unit_tests" for g in every)
    passed = (await viewer.get(f"{base(w)}/tests", params={"status": "passed"})).json()["items"]
    assert passed[0]["id"] == now["test_run_id"]

    # Another organization's user sees nothing of this project.
    stranger = await users.register("stranger@quality.test", "Elsewhere")
    for path in ("/gates", "/tests", f"/gates/{failing['id']}", f"/tests/{failed_run['id']}"):
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404
