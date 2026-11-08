"""Run timeline, task diff and artifacts, and the maintainer's skip (13 §2.10-2.11), through the
API with scripted agents. No real model is called."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql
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

API = "ITEMS: list[str] = []\n\n\ndef items() -> list[str]:\n    return ITEMS\n"


def owner(w: World) -> ApiUser:
    assert w.user is not None
    return w.user


def base(w: World) -> str:
    return f"/api/v1/projects/{w.project}"


async def member(w: World, users: Users, email: str, role: str) -> ApiUser:
    user = await users.register(email, "Elsewhere")
    await add_org_member(w.owner_url, w.org, user.id, "member")
    granted = await owner(w).put(f"{base(w)}/members/{user.id}", json={"role": role})
    assert granted.status_code in {200, 201}, granted.text
    return user


async def test_a_landed_task_shows_its_diff_artifacts_and_timeline(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]), task("docs", owned_paths=["docs/**"]))
    api, docs = await w.task("api"), await w.task("docs")
    none = (await owner(w).get(f"{base(w)}/tasks/{docs.id}/diff")).json()
    assert (none["source"], none["files"], none["stats"]["files_changed"]) == ("none", [], 0)

    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"

    viewer = await member(w, users, "viewer@views.test", "viewer")
    diff = await viewer.get(f"{base(w)}/tasks/{api.id}/diff")
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert (body["source"], body["format"], body["truncated"]) == (
        "landed_attempt", "structured", False,
    )  # fmt: skip
    assert body["stats"] == {"files_changed": 1, "insertions": 5, "deletions": 0}
    [changed] = body["files"]
    assert (changed["path"], changed["status"], changed["additions"]) == ("app/api.py", "added", 5)
    assert changed["hunks"][0]["lines"][0] == {"op": "+", "text": "ITEMS: list[str] = []"}
    assert body["merged_commit"] is not None
    assert body["attempt_commit"] is not None
    unified = (await viewer.get(f"{base(w)}/tasks/{api.id}/diff",
                                params={"format": "unified"})).json()  # fmt: skip
    assert unified["files"] == []
    assert "+ITEMS: list[str] = []" in unified["patch"]
    other = (await viewer.get(f"{base(w)}/tasks/{api.id}/diff",
                              params={"path": "nope.py"})).json()  # fmt: skip
    assert other["files"] == []

    listed = await viewer.get(f"{base(w)}/tasks/{api.id}/artifacts")
    assert listed.status_code == 200, listed.text
    kinds = {a["type"]: a for a in listed.json()["items"]}
    assert set(kinds) == {"task_report", "diff"}
    assert kinds["diff"]["stored"] == "inline"
    assert "content" not in kinds["diff"]
    only = (await viewer.get(f"{base(w)}/tasks/{api.id}/artifacts",
                             params={"type": "diff"})).json()["items"]  # fmt: skip
    assert [a["type"] for a in only] == ["diff"]
    one = await viewer.get(f"{base(w)}/tasks/{api.id}/artifacts/{kinds['task_report']['id']}")
    assert one.status_code == 200, one.text
    assert '"summary": "The API module."' in one.json()["content"]
    wrong_task = f"{base(w)}/tasks/{docs.id}/artifacts/{kinds['diff']['id']}"
    assert (await viewer.get(wrong_task)).status_code == 404

    timeline = f"{base(w)}/runs/{w.run_id}/timeline"
    first = await viewer.get(timeline, params={"limit": 3})
    assert first.status_code == 200, first.text
    page = first.json()
    assert len(page["items"]) == 3
    assert page["next_cursor"] is not None
    ids = [e["id"] for e in page["items"]]
    assert ids == sorted(ids)
    rest = (await viewer.get(timeline, params={"cursor": page["next_cursor"],
                                              "limit": 500})).json()  # fmt: skip
    assert rest["items"][0]["id"] > ids[-1]
    assert rest["next_cursor"] is None
    everything = [*page["items"], *rest["items"]]
    assert not any(e["type"].startswith("log.") for e in everything)
    task_events = (await viewer.get(timeline, params={"type": "task.", "task_id": str(api.id),
                                                      "limit": 500})).json()  # fmt: skip
    statuses = [e["data"]["to"] for e in task_events["items"]
                if e["type"] == "task.status_changed"]  # fmt: skip
    assert statuses[-1] == "completed"
    assert {e["task_id"] for e in task_events["items"]} == {str(api.id)}
    assert (await viewer.get(timeline, params={"cursor": "nonsense"})).status_code in {400, 422}


async def test_a_maintainer_skips_a_failed_task_and_its_dependents_proceed(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    await plan(
        w,
        task("alpha", owned_paths=["app/a.py"]),
        task("beta", owned_paths=["app/b.py"], depends_on=["alpha"]),
    )
    alpha = await w.task("alpha")
    skip = f"{base(w)}/tasks/{alpha.id}/skip"
    running = await owner(w).post(skip, json={"force": True, "reason": "Not needed."})
    assert running.status_code == 409, running.text  # its attempt is still running

    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET status = 'failed', completed_at = now() WHERE id = :t",
        {"t": alpha.id},
    )
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET status = 'blocked', blocked_reason = 'dependency_failed:alpha' "
        "WHERE task_key = 'beta'",
    )
    editor = await member(w, users, "editor@views.test", "editor")
    assert (await editor.post(skip, json={"force": True, "reason": "x"})).status_code == 403
    unforced = await owner(w).post(skip, json={})
    assert unforced.status_code == 422, unforced.text  # mandatory: force and a reason
    assert unforced.json()["errors"][0]["loc"] == ["body", "force"]

    skipped = await owner(w).post(skip, json={"force": True, "reason": "Done by hand."})
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "skipped"
    alpha = await w.task("alpha")
    assert (alpha.blocked_reason, (alpha.result or {})["skipped"]) == (
        "manual_skip", {"reason": "Done by hand.", "forced": True, "from": "failed"},
    )  # fmt: skip
    assert (await w.task("beta")).status == "pending"  # unblocked: a skip satisfies the edge
    audit: list[Any] = await owner_sql(
        w.owner_url,
        "SELECT details->>'from', details->>'forced' FROM audit_logs WHERE action = 'task.skip'",
    )
    assert [tuple(r) for r in audit] == [("failed", "true")]
    assert (await owner(w).post(skip, json={"force": True, "reason": "again"})).status_code == 409

    await w.tick()
    assert (await w.task("beta")).status == "running"
