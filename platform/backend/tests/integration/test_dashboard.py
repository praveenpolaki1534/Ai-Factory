"""The organization dashboard (13 §2.4): numbers from real rows, over the projects the caller
can see. A scripted agent's task and its gates produce the rows; no real model is called."""

from __future__ import annotations

from aifp.agents.runtime import Outcome
from aifp.analytics.dashboard import summarize
from tests.integration.conftest import Users, add_org_member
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
from tests.integration.test_run_views import owner


def test_activity_lines_come_from_the_event_fields() -> None:
    assert summarize("run.created", {"kind": "build", "run_no": 3}) == "Build run #3 started"
    assert summarize("run.status_changed", {"run_no": 3, "to": "waiting_approval"}) == (
        "Run #3 is waiting approval"
    )
    assert (
        summarize("run.plan_ready", {"run_no": 2, "tasks": 7}) == "Plan ready for run #2: 7 tasks"
    )
    assert summarize("document.uploaded", {"filename": "PRD.pdf"}) == "Document uploaded: PRD.pdf"
    assert summarize("project.checkpoint_created", {"version_no": 4}) == "Checkpoint v4 created"
    assert summarize("export.status_changed", {"kind": "source_zip", "to": "succeeded"}) == (
        "Export source zip is succeeded"
    )


async def test_an_empty_organization_has_zeros_and_no_rates(users: Users) -> None:
    user = await users.register("empty@dashboard.test", "Empty Co")
    response = await user.get(f"/api/v1/orgs/{user.org_id}/dashboard")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["projects"] == {"total": 0, "active": 0, "completed": 0, "failed": 0, "paused": 0}
    assert (body["agents"], body["executions"]) == ({"running": 0}, {"failed": 0, "window": "30d"})
    for rate in ("success_rate", "build_success_rate", "test_pass_rate"):
        assert (body[rate]["value"], body[rate]["sample"]) == (None, 0)  # never a made-up rate
    assert body["tokens"] == {"input": 0, "output": 0, "cache_read": 0, "window": "30d"}
    assert body["cost"]["window_usd"] == "0.000000"
    assert (body["recent_activity"], body["recent_projects"]) == ([], [])
    assert (await user.get(f"/api/v1/orgs/{user.org_id}/dashboard?window=1y")).status_code == 422


async def test_the_dashboard_counts_what_ran_and_respects_visibility(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED

    url = f"/api/v1/orgs/{w.org}/dashboard"
    response = await owner(w).get(url, params={"window": "7d"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["projects"]["total"] == 1
    assert body["agents"] == {"running": 0}
    assert body["executions"] == {"failed": 0, "window": "7d"}
    # One compile gate passed; the unit suite's tests all passed.
    assert body["build_success_rate"]["value"] == 1.0
    assert body["build_success_rate"]["sample"] == 1
    assert body["test_pass_rate"]["value"] == 1.0
    assert body["test_pass_rate"]["sample"] == 2
    assert body["success_rate"]["value"] is None  # the run has not finished
    assert body["tokens"]["input"] > 0
    assert float(body["cost"]["window_usd"]) == float(body["cost"]["month_to_date_usd"])
    [project] = body["recent_projects"]
    assert (project["id"], project["name"]) == (str(w.project), "Shop")
    kinds = {a["type"] for a in body["recent_activity"]}
    assert "run.created" in kinds
    first = body["recent_activity"][0]
    assert first["project"] == {"id": str(w.project), "name": "Shop"}
    assert first["summary"] != ""
    ids = [a["id"] for a in body["recent_activity"]]
    assert ids == sorted(ids, reverse=True)  # newest first

    # A member who is not on the private project sees none of it, and no costs.
    member = await users.register("member@dashboard.test", "Elsewhere")
    await add_org_member(w.owner_url, w.org, member.id, "member")
    limited = (await member.get(url)).json()
    assert limited["projects"]["total"] == 0
    assert (limited["recent_projects"], limited["recent_activity"]) == ([], [])
    assert limited["build_success_rate"]["value"] is None
    assert (limited["tokens"], limited["cost"]) == (None, None)

    # On the project, the member sees its numbers but still not the costs.
    granted = await owner(w).put(
        f"/api/v1/projects/{w.project}/members/{member.id}", json={"role": "viewer"}
    )
    assert granted.status_code in {200, 201}, granted.text
    joined = (await member.get(url)).json()
    assert joined["projects"]["total"] == 1
    assert joined["build_success_rate"]["value"] == 1.0
    assert joined["cost"] is None

    stranger = await users.register("stranger@dashboard.test", "Other Co")
    assert (await stranger.get(url)).status_code == 404
