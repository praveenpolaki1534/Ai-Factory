"""Sandboxes, commands and their output through the API (13 §2.19), read from what the gates of
a scripted task recorded. No real model is called."""

from __future__ import annotations

from uuid import uuid4

from aifp.agents.runtime import Outcome
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_gates_runtime import SERVICE, gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def test_commands_and_their_output_are_readable(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert (await owner(w).get(f"{base(w)}/execs")).json() == {"items": [], "next_cursor": None}
    assert (await owner(w).get(f"{base(w)}/logs")).json() == {"items": [], "truncated": False}

    await plan(w, SERVICE)  # gates: compile, unit_tests, backend_start
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    task = await w.task("service")
    viewer = await member(w, users, "viewer@logs.test", "viewer")

    # --- the sandbox the gates ran in
    sandboxes = (await viewer.get(f"{base(w)}/sandboxes")).json()["items"]
    assert sandboxes, "the gates ran somewhere"
    sandbox = sandboxes[0]
    assert sandbox["task_id"] == str(task.id)
    assert sandbox["kind"] in {"task", "gate"}
    assert (await viewer.get(f"{base(w)}/sandboxes/{sandbox['id']}")).json() == sandbox
    assert (await viewer.get(f"{base(w)}/sandboxes", params={"kind": "preview"})).json()[
        "items"
    ] == []
    assert (await viewer.get(f"{base(w)}/sandboxes/{uuid4()}")).status_code == 404

    # --- one record per command, newest first, with filters and pages
    listed = (await viewer.get(f"{base(w)}/execs")).json()
    execs = listed["items"]
    assert {e["gate_type"] for e in execs} == {"compile", "unit_tests", "backend_start"}
    assert all(e["origin"] == "gate" and e["task_id"] == str(task.id) for e in execs)
    assert [e["started_at"] for e in execs] == sorted(
        (e["started_at"] for e in execs), reverse=True
    )
    unit = (await viewer.get(f"{base(w)}/execs", params={"gate_type": "unit_tests"})).json()
    [tests] = unit["items"]
    assert (tests["status"], tests["exit_code"]) == ("exited", 0)
    assert tests["argv"][:3] == ["python", "-m", "pytest"]
    first = (await viewer.get(f"{base(w)}/execs", params={"limit": 1})).json()
    assert first["next_cursor"] is not None
    rest = (
        await viewer.get(f"{base(w)}/execs", params={"limit": 50, "cursor": first["next_cursor"]})
    ).json()
    assert [e["id"] for e in first["items"] + rest["items"]] == [e["id"] for e in execs]
    for alias in (
        f"/runs/{w.run_id}/execs",
        f"/tasks/{task.id}/execs",
        f"/sandboxes/{sandbox['id']}/execs",
    ):
        found = (await viewer.get(f"{base(w)}{alias}")).json()["items"]
        assert found, alias
        assert {e["id"] for e in found} <= {e["id"] for e in execs}
    assert (await viewer.get(f"{base(w)}/tasks/{uuid4()}/execs")).json()["items"] == []

    # --- the record, and the gate result that cites it as evidence
    detail = (await viewer.get(f"{base(w)}/execs/{tests['id']}")).json()
    assert detail["timeout_s"] > 0
    [gate] = await owner_sql(
        w.owner_url,
        "SELECT id FROM quality_gate_results WHERE gate_type = 'unit_tests' AND task_id = :t",
        {"t": task.id},
    )
    assert detail["gate_result_ids"] == [str(gate[0])]
    assert (await viewer.get(f"{base(w)}/execs/{uuid4()}")).status_code == 404

    # --- the output: as text for one command, as lines for the log view
    log = await viewer.get(f"{base(w)}/execs/{tests['id']}/log")
    assert log.status_code == 200, log.text
    assert log.headers["content-type"].startswith("text/plain")
    assert "passed" in log.text  # pytest's summary line
    assert log.headers["x-log-complete"] in {"true", "false"}
    lines = (await viewer.get(f"{base(w)}/logs")).json()
    assert lines["truncated"] is False
    mine = [line for line in lines["items"] if line["exec_id"] == tests["id"]]
    assert [line["text"] for line in mine] == log.text.splitlines()  # the same output
    assert [line["seq"] for line in mine] == list(range(len(mine)))
    assert {(m["source"], m["stream"], m["gate_type"], m["role"]) for m in mine} == {
        ("sandbox", "combined", "unit_tests", "backend_dev")
    }
    # Oldest command first, so the view reads top to bottom.
    order = list(dict.fromkeys(line["exec_id"] for line in lines["items"]))
    assert order == [e["id"] for e in reversed(execs) if e["id"] in order]
    few = (await viewer.get(f"{base(w)}/logs", params={"limit": 1})).json()
    assert (len(few["items"]), few["truncated"]) == (1, True)
    by_task = (await viewer.get(f"{base(w)}/logs", params={"task_id": str(uuid4())})).json()
    assert by_task["items"] == []
    assert (await viewer.get(f"{base(w)}/logs", params={"source": "agent"})).json()["items"] == []

    # --- the same lines went out as an event when the command ended, so an open log view
    # fills in without a reload and shows each line once; the timeline leaves log lines out.
    [event] = await owner_sql(
        w.owner_url,
        "SELECT payload, task_id FROM run_events WHERE type = 'log.lines' "
        "AND payload ->> 'exec_id' = :e",
        {"e": tests["id"]},
    )
    payload = event[0]
    assert payload["lines"] == [line["text"] for line in mine]
    assert (payload["source"], payload["stream"], payload["first_seq"]) == (
        "sandbox",
        "combined",
        0,
    )
    assert (payload["sandbox_id"], event[1]) == (tests["sandbox_id"], task.id)
    assert (payload["gate_type"], payload["exit_code"]) == ("unit_tests", 0)
    timeline = (
        await viewer.get(f"{base(w)}/runs/{w.run_id}/timeline", params={"limit": 500})
    ).json()
    assert not [e for e in timeline["items"] if e["type"].startswith("log.")]

    stranger = await users.register("stranger@logs.test", "Elsewhere")
    for path in (
        "/sandboxes",
        "/execs",
        f"/execs/{tests['id']}",
        f"/execs/{tests['id']}/log",
        "/logs",
    ):
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404, path
