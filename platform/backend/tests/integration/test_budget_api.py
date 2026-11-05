"""Budget API (13 §2.21) and routing simulation (13 §2.22)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from tests.integration.conftest import Users, add_org_member, owner_sql
from tests.integration.test_budget_gateway import org_with_project, verify_all
from tests.integration.test_registry import seed


async def test_project_budget_defaults_roles_and_rules(
    users: Users, db_urls: tuple[str, str]
) -> None:
    alice, project = await org_with_project(users, "alice@budgetapi.test")
    bob = await users.register("bob@budgetapi.test")
    mallory = await users.register("mallory@budgetapi.test", "Mallet")
    await add_org_member(db_urls[1], alice.org_id, bob.id, "viewer")
    path = f"/api/v1/projects/{project}/budget"
    await alice.patch(f"/api/v1/projects/{project}", json={"visibility": "organization"})

    current = await alice.get(path)
    assert current.status_code == 200, current.text
    body = current.json()
    assert (body["scope"], body["period"], body["limit_usd"], body["policy"]) == (
        "project",
        "lifetime",
        "25.000000",
        "pause_for_approval",
    )
    assert (body["spent_usd"], body["remaining_usd"], body["warn_threshold_pct"]) == (
        "0.000000",
        "25.000000",
        80,
    )
    etag = current.headers["etag"]
    assert (await bob.get(path)).status_code == 200  # project viewer may read

    stale = await alice.put(path, json={"limit_usd": "10"}, headers={"If-Match": '"old"'})
    assert stale.status_code == 412
    updated = await alice.put(
        path,
        json={"limit_usd": "10", "policy": "stop", "warn_threshold_pct": 70},
        headers={"If-Match": etag},
    )
    assert updated.status_code == 200, updated.text
    assert (updated.json()["limit_usd"], updated.json()["policy"]) == ("10.000000", "stop")
    assert (await bob.put(path, json={"limit_usd": "99"})).status_code == 403
    for bad in ({"limit_usd": "-1"}, {"policy": "spend_freely"}, {"warn_threshold_pct": 0}):
        assert (await alice.put(path, json=bad)).status_code == 422, bad

    # Spend some, then: a limit below spend is refused; raising it lifts exhaustion.
    await owner_sql(
        db_urls[1],
        "UPDATE budgets SET spent_usd = 9.5, last_warned_pct = 90, exhausted_at = now() "
        "WHERE scope_type = 'project' AND scope_id = :p",
        {"p": project},
    )
    below = await alice.put(path, json={"limit_usd": "9"})
    assert below.status_code == 422
    assert below.json()["errors"][0]["loc"] == ["body", "limit_usd"]
    raised = (await alice.put(path, json={"limit_usd": "20"})).json()
    assert (raised["exhausted_at"], raised["last_warned_pct"]) == (None, None)  # 47.5%
    unlimited = (await alice.put(path, json={"limit_usd": None})).json()
    assert (unlimited["limit_usd"], unlimited["remaining_usd"]) == (None, None)

    for response in (await mallory.get(path), await mallory.put(path, json={"limit_usd": "1"})):
        assert response.status_code == 404  # TS-Q
    audit = await owner_sql(
        db_urls[1], "SELECT count(*) FROM audit_logs WHERE action = 'budget.update'"
    )
    assert audit[0][0] == 3


async def test_org_budget_is_owner_managed(users: Users, db_urls: tuple[str, str]) -> None:
    owner, _ = await org_with_project(users, "owner@orgbudget.test")
    admin = await users.register("admin@orgbudget.test")
    mallory = await users.register("mallory@orgbudget.test", "Mallet")
    await add_org_member(db_urls[1], owner.org_id, admin.id, "admin")
    path = f"/api/v1/orgs/{owner.org_id}/budget"

    body = (await admin.get(path)).json()
    assert (body["scope"], body["period"], body["limit_usd"], body["policy"]) == (
        "organization",
        "monthly",
        None,
        "stop",
    )
    assert body["period_start"].endswith("-01")
    assert (await admin.put(path, json={"limit_usd": "100"})).status_code == 403
    set_ = await owner.put(path, json={"limit_usd": "100", "policy": "pause_for_approval"})
    assert set_.status_code == 200, set_.text
    assert set_.json()["limit_usd"] == "100.000000"
    assert (await owner.put(path, json={"limit_tokens": 5})).status_code == 422  # not settable
    assert (await mallory.get(path)).status_code == 404
    assert (await mallory.put(path, json={"limit_usd": "1"})).status_code == 404


async def test_routing_simulation_explains_every_candidate(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    await seed(system_url)
    alice, _ = await org_with_project(users, "alice@simulate.test")
    mallory = await users.register("mallory@simulate.test", "Mallet")
    path = f"/api/v1/orgs/{alice.org_id}/routing-policy/simulate"

    async def simulate(**body: Any) -> dict[str, Any]:
        response = await alice.post(path, json={"task_type": "implement_backend", **body})
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    unverified = await simulate(context_tokens=20_000)
    assert (unverified["selected"], unverified["error"]) == (None, "no_route_available")
    reasons = {c["model_id"]: c["reasons"] for c in unverified["candidates"]}
    assert reasons["claude-sonnet-5-5"] == ["pricing_unverified"]
    assert "tier_ineligible" in reasons["claude-haiku-5-5"]

    await verify_all(db_urls[1])
    routed = await simulate(context_tokens=20_000, complexity_score=70)
    selected = routed["selected"]
    assert (selected["model_id"], selected["tier"], selected["effort"]) == (
        "claude-sonnet-5-5",
        "t2_balanced",
        "high",
    )
    assert selected["fallback_chain"] == ["claude-opus-5-5"]
    assert selected["estimated_cost_usd"] == "0.360000"
    assert {c["model_id"]: c["eligible"] for c in routed["candidates"]} == {
        "claude-haiku-5-5": False,
        "claude-sonnet-5-5": True,
        "claude-opus-5-5": False,
        "claude-fable-5-1": False,
    }
    denied = await simulate(context_tokens=20_000, budget_remaining_usd="0.10")
    assert (denied["selected"], denied["error"]) == (None, "budget_denied")
    cheaper = await simulate(
        context_tokens=20_000, budget_remaining_usd="0.10", budget_policy="downgrade_tier"
    )
    assert cheaper["selected"]["model_id"] == "claude-haiku-5-5"
    assert cheaper["selected"]["routing_reason"] == "budget_downgrade"
    vision = await simulate(task_type="design_ui", requires={"vision": True})
    assert vision["selected"]["model_id"] == "claude-sonnet-5-5"
    escalated = await simulate(attempt_no=3, failure="quality")
    assert escalated["selected"]["tier"] == "t3_reasoning"

    assert (await alice.post(path, json={"task_type": ""})).status_code == 422
    other = await mallory.post(path, json={"task_type": "implement_backend"})
    assert other.status_code == 404
    usage = await owner_sql(db_urls[1], "SELECT count(*) FROM model_usage")
    assert usage[0][0] == 0  # simulation spends and records nothing
    assert isinstance(UUID(selected["model_config_id"]), UUID)


async def test_project_creation_sets_the_budget(users: Users) -> None:
    alice = await users.register("alice@newbudget.test", "Alpha")
    created = await alice.post(
        "/api/v1/projects", json={"name": "Big", "mode": "build", "budget_usd": "40.50"}
    )
    assert created.status_code == 201, created.text
    budget = (await alice.get(f"/api/v1/projects/{created.json()['id']}/budget")).json()
    assert budget["limit_usd"] == "40.500000"
    default = await alice.post("/api/v1/projects", json={"name": "Small", "mode": "build"})
    budget = (await alice.get(f"/api/v1/projects/{default.json()['id']}/budget")).json()
    assert budget["limit_usd"] == "25.000000"
    bad = await alice.post(
        "/api/v1/projects", json={"name": "X", "mode": "build", "budget_usd": "-5"}
    )
    assert bad.status_code == 422
