"""Sprints of a phase, end to end on PostgreSQL: the approved features of a release grouped into
sprints, moved by a person before the build, and read back with the development tasks of the
release's build (aifp.api.v1.sprints)."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.scope import parse
from aifp.core.db import tenant_transaction
from aifp.orchestrator import service
from aifp.orchestrator.plan import validate
from aifp.orchestrator.sprints import with_sprints
from aifp.requirements import scope
from tests.integration.conftest import Users
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)

FEATURES: list[dict[str, Any]] = [
    {"module": "orders", "title": "Place an order", "size": "M", "priority": "must"},
    {"module": "orders", "title": "Track an order", "size": "M", "priority": "must"},
    {"module": "accounts", "title": "Sign in", "size": "S", "priority": "should"},
    {"module": "orders", "title": "Cancel an order", "size": "L", "priority": "could"},
    {"module": "reports", "title": "Sales report", "size": "M", "priority": "must"},
]
ANSWER = json.dumps(
    {
        "domain": "Shop",
        "summary": "A shop.",
        "roles": [{"name": "Customer", "description": "buys"}],
        "modules": [
            {"key": "orders", "name": "Orders", "purpose": "buying"},
            {"key": "reports", "name": "Reports", "purpose": "insight"},
            {"key": "accounts", "name": "Accounts", "purpose": "sign-in"},
        ],
        "features": [
            {
                **f,
                "story": f"As a customer, I want to {f['title'].lower()}.",
                "description": "",
                "roles": ["Customer"],
                "acceptance": [f"{f['title']} works"],
                "tier": "prd",
                "rationale": "PRD",
                "sources": [],
                "release": 1,
            }
            for f in FEATURES
        ],
    }
)


async def approved_scope(
    users: Users, sessions: async_sessionmaker[AsyncSession], email: str
) -> tuple[Any, UUID, str, dict[str, Any]]:
    user, project = await org_with_project(users, email)
    base = f"/api/v1/projects/{project}/scope"
    started = (await user.post(f"{base}/propose")).json()
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(started["id"]),
            proposal=parse(ANSWER, {}),
            cost_usd=0.1,
        )
    proposed = (await user.get(base)).json()
    items = [{"id": i["id"], "selected": True, "release_no": 1} for i in proposed["items"]]
    approved = await user.post(f"{base}/{started['id']}/approve", json={"items": items})
    assert approved.status_code == 200, approved.text
    return user, project, started["id"], {i["title"]: i for i in proposed["items"]}


def titles(sprint: dict[str, Any]) -> list[str]:
    return [s["title"] for s in sprint["stories"]]


async def test_a_phase_is_planned_in_sprints_a_person_can_change_before_the_build(
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project, scope_id, by_title = await approved_scope(
        users, app_sessions, "sprints@product.test"
    )
    url = f"/api/v1/projects/{project}/scope/sprints?release=1"
    plan = (await user.get(url)).json()
    assert (plan["capacity"], plan["capacity_chosen"], plan["editable"]) == (8, False, True)
    assert plan["run_id"] is None
    # Sign-in first (the foundation), then must (orders before reports), then could. 2 + 2 + 2
    # + 1 = 7 fits sprint 1; the L story goes on to sprint 2.
    assert [(s["number"], titles(s)) for s in plan["sprints"]] == [
        (1, ["Sign in", "Place an order", "Track an order", "Sales report"]),
        (2, ["Cancel an order"]),
    ]
    first = plan["sprints"][0]["stories"][0]
    assert first["requirement_key"].startswith("REQ-")
    assert (first["points"], first["acceptance"], first["pinned"]) == (1, ["Sign in works"], False)

    # A person moves the report to sprint 2 and makes sprints smaller.
    save = f"/api/v1/projects/{project}/scope/{scope_id}/sprints"
    moved = await user.post(
        save,
        json={
            "release": 1,
            "capacity": 4,
            "moves": [{"id": by_title["Sales report"]["id"], "sprint_no": 2}],
        },
    )
    assert moved.status_code == 200, moved.text
    assert [(s["number"], titles(s)) for s in moved.json()["sprints"]] == [
        (1, ["Sign in", "Place an order"]),  # 1 + 2; Track (2) would make 5
        (2, ["Track an order", "Sales report"]),  # the report stays where it was put
        (3, ["Cancel an order"]),
    ]
    reset = (await user.post(save, json={"release": 1, "reset": True, "capacity": 8})).json()
    assert not any(s["pinned"] for sprint in reset["sprints"] for s in sprint["stories"])

    # The build of release 1 is planned in those sprints; its tasks come back by story.
    build = await user.post(
        f"/api/v1/projects/{project}/execute",
        json={"options": {"release": 1, "skip_plan_approval": True}},
    )
    assert build.status_code == 202, build.text
    run_id = UUID(build.json()["id"])
    # The runs say which phase they build: the scope page marks a phase built, building or stopped.
    listed = (await user.get(f"/api/v1/projects/{project}/runs")).json()["items"]
    assert [(r["id"], r["release"]) for r in listed if r["kind"] == "build"] == [(str(run_id), 1)]
    keys = {s["title"]: s["requirement_key"] for sp in reset["sprints"] for s in sp["stories"]}
    sprint_of = {
        s["requirement_key"]: sp["number"] for sp in reset["sprints"] for s in sp["stories"]
    }

    def task(key: str, reqs: list[str], depends_on: list[str] | None = None) -> dict[str, Any]:
        return {
            "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
            "spec": key, "requirements": reqs, "owned_paths": [f"app/modules/{key}/**"],
            "depends_on": depends_on or [], "gates": [], "priority": 50,
        }  # fmt: skip

    graph = {
        "schema_version": 1,
        "tasks": [
            task("signin", [keys["Sign in"]]),
            task("orders", [keys["Place an order"], keys["Track an order"]], ["signin"]),
            task("report", [keys["Sales report"]], ["orders"]),
            task("cancel", [keys["Cancel an order"]], ["orders"]),
            task("docs", [], ["report", "cancel"]),
        ],
        "checkpoints": [],
    }
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        run = await service.get_run(s, project, run_id, lock=True)
        await service.insert_plan(s, run, with_sprints(validate(graph), sprint_of))

    after = (await user.get(url)).json()
    assert (after["editable"], after["run_no"]) == (False, 1)
    sprint_one, sprint_two = after["sprints"]
    by_story = {s["title"]: [t["key"] for t in s["tasks"]] for s in sprint_one["stories"]}
    assert by_story == {
        "Sign in": ["signin"],
        "Place an order": ["orders"],
        "Track an order": ["orders"],
        "Sales report": ["report"],
    }
    assert (sprint_one["total"], sprint_one["done"]) == (3, 0)
    assert [t["key"] for t in sprint_two["tasks"]] == ["docs"]  # after the last sprint's code
    assert sprint_two["checkpoint"] is None  # the run's final checkpoint, not reached yet
    tasks = (await user.get(f"/api/v1/projects/{project}/tasks?run_id={run_id}")).json()["items"]
    assert {t["key"]: t["sprint"] for t in tasks} == {
        "signin": 1, "orders": 1, "report": 1, "cancel": 2, "docs": 2,
    }  # fmt: skip

    # Once its build has started, a release's sprints are fixed.
    late = await user.post(save, json={"release": 1, "capacity": 6})
    assert late.status_code == 422, late.text
