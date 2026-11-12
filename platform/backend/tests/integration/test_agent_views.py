"""The agent monitor, attempts, transcripts and model calls through the API (13 §2.12), with
scripted agents. No real model is called."""

from __future__ import annotations

from uuid import uuid4

from aifp.agents.runtime import Outcome
from tests.integration.conftest import Users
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
from tests.integration.test_followups import report
from tests.integration.test_run_views import API, base, member, owner


async def test_agent_monitor_attempts_transcript_and_calls(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    nothing = await owner(w).get(f"{base(w)}/agent-executions")
    assert nothing.json() == {"items": [], "next_cursor": None}

    await plan(w, task("api", owned_paths=["app/api.py"]), task("docs", owned_paths=["docs/**"]))
    api, docs = await w.task("api"), await w.task("docs")
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"

    viewer = await member(w, users, "viewer@agents.test", "viewer")
    monitor = await viewer.get(f"{base(w)}/agents")  # the latest run by default
    assert monitor.status_code == 200, monitor.text
    body = monitor.json()
    assert body["run_id"] == str(w.run_id)
    rows = {r["role"]: r for r in body["items"]}
    assert set(rows) == {api.role, docs.role}
    worked = rows[api.role]
    if api.role != docs.role:
        assert (worked["status"], worked["tasks_total"], worked["tasks_completed"]) == (
            "completed", 1, 1,
        )  # fmt: skip
        assert worked["completed_at"] is not None
        idle = rows[docs.role]
        assert idle["status"] in {"pending", "running"}
        assert (idle["executions"], idle["model"], idle["started_at"]) == (0, None, None)
        assert idle["current_task"]["id"] == str(docs.id)
    assert worked["executions"] == 1
    assert worked["tokens"]["input"] > 0
    assert worked["model"] is not None
    assert worked["responsibility"] != ""

    listed = await viewer.get(f"{base(w)}/agent-executions", params={"run_id": str(w.run_id)})
    assert listed.status_code == 200, listed.text
    [attempt] = listed.json()["items"]
    assert (attempt["task_id"], attempt["task_key"], attempt["status"]) == (
        str(api.id), api.task_key, "reported",
    )  # fmt: skip
    assert (attempt["attempt_no"], attempt["attempt_kind"]) == (1, "initial")
    assert attempt["usage"]["input_tokens"] == worked["tokens"]["input"]
    assert "context_manifest" not in attempt
    for query in ({"task_id": str(docs.id)}, {"status": "failed"}, {"role": "nobody"}):
        assert (await viewer.get(f"{base(w)}/agent-executions", params=query)).json()["items"] == []
    same = (
        await viewer.get(
            f"{base(w)}/agent-executions", params={"role": api.role, "task_id": str(api.id)}
        )
    ).json()["items"]
    assert [a["id"] for a in same] == [attempt["id"]]

    one = f"{base(w)}/agent-executions/{attempt['id']}"
    detail = await viewer.get(one)
    assert detail.status_code == 200, detail.text
    assert detail.json()["context_manifest"] != {}
    assert detail.json()["output"]["summary"] == "The API module."
    assert detail.json()["attempt_commit"] is not None
    assert (await viewer.get(f"{base(w)}/agent-executions/{uuid4()}")).status_code == 404

    transcript = await viewer.get(f"{one}/messages", params={"limit": 200})
    assert transcript.status_code == 200, transcript.text
    messages = transcript.json()["items"]
    assert [m["seq"] for m in messages] == sorted(m["seq"] for m in messages)
    kinds = [m["type"] for m in messages]
    assert kinds[:2] == ["system", "user"]
    assert {"tool_call", "tool_result"} <= set(kinds)
    system = messages[0]["content"]
    assert set(system) == {"playbook_role", "prefix_sha256"}  # never the prompt text
    write = next(m for m in messages if m["type"] == "tool_call")
    assert write["tool_name"] == "fs.write_new"
    assert write["content"]["input"]["path"] == "app/api.py"
    first = (await viewer.get(f"{one}/messages", params={"limit": 2})).json()
    assert first["next_cursor"] is not None
    rest = (
        await viewer.get(f"{one}/messages", params={"cursor": first["next_cursor"], "limit": 200})
    ).json()
    assert [m["seq"] for m in (*first["items"], *rest["items"])] == [m["seq"] for m in messages]
    assert (await viewer.get(f"{one}/messages", params={"cursor": "nope"})).status_code == 422

    calls = await viewer.get(f"{one}/usage")
    assert calls.status_code == 200, calls.text
    ledger = calls.json()["items"]
    assert len(ledger) >= 2  # one model call per turn
    assert sum(c["input_tokens"] for c in ledger) == attempt["usage"]["input_tokens"]
    assert {c["status"] for c in ledger} == {"success"}

    catalogue = await viewer.get("/api/v1/agents/definitions")
    assert catalogue.status_code == 200, catalogue.text
    roles = {d["role"]: d for d in catalogue.json()["items"]}
    assert api.role in roles
    assert "task.report" in roles[api.role]["allowed_tools"]

    stranger = await users.register("stranger@agents.test", "Elsewhere")
    for path in ("/agents", "/agent-executions", f"/agent-executions/{attempt['id']}",
                 f"/agent-executions/{attempt['id']}/messages",
                 f"/agent-executions/{attempt['id']}/usage"):  # fmt: skip
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404
