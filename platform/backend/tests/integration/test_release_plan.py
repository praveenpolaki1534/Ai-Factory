"""A release of an approved scope is planned story by story: the planner reads every feature of
the release by module with its acceptance criteria, and a plan that leaves a feature without an
implementation task goes back with the missing keys (V3). Scripted providers stand in for the
model; the scope analyst's answer is stored directly."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from aifp.agents.scope import parse
from aifp.core.db import tenant_transaction
from aifp.requirements import scope
from tests.integration.conftest import owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.integration.test_planner import PROMPT, World, graph, world  # noqa: F401 - fixtures
from tests.integration.test_scope import ANSWER

REACT_STACK = {
    "backend": {"framework": "fastapi", "language": "python"},
    "frontend": {"framework": "react", "language": "typescript"},
    "database": {"engine": "postgresql"},
}


async def approved_scope(w: World) -> None:
    """Courses (REQ-0001) and the audit log (REQ-0002) in release 1, the AI outline (REQ-0003)
    in release 2."""
    base = f"{w.base}/scope"
    proposal = (await w.user.post(f"{base}/propose")).json()
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.user.org_id):
        await scope.store(
            s,
            organization_id=w.user.org_id,
            project_id=w.project,
            scope_id=UUID(proposal["id"]),
            proposal=parse(ANSWER, {}),
            cost_usd=0.1,
        )
    items = {i["title"]: i["id"] for i in (await w.user.get(base)).json()["items"]}
    choices = [
        {"id": items["Create a course"], "selected": True, "release_no": 1},
        {"id": items["Audit log"], "selected": True, "release_no": 1},
        {"id": items["AI course outline"], "selected": True, "release_no": 2},
    ]
    approved = await w.user.post(f"{base}/{proposal['id']}/approve", json={"items": choices})
    assert approved.status_code == 200, approved.text


def task(key: str, module: str, requirements: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
        "spec": f"The {module} API.", "requirements": requirements,
        "owned_paths": [f"app/modules/{module}/**", f"tests/{module}/**"],
        "depends_on": ["scaffold"], "gates": ["compile", "unit_tests"], "priority": 70,
        "estimate": {"complexity": "s"}, **extra,
    }  # fmt: skip


def release_graph(*, audit: bool) -> dict[str, Any]:
    tasks = [
        {"key": "scaffold", "role": "integrator", "task_type": "scaffold", "title": "Scaffold",
         "spec": "FastAPI skeleton with module auto-discovery.", "requirements": [],
         "owned_paths": ["app/main.py", "app/__init__.py", "pyproject.toml", "requirements.txt"],
         "depends_on": [], "gates": ["compile"], "priority": 90,
         "estimate": {"complexity": "s"}},
        task("be-courses", "courses", ["REQ-0001"]),
    ]  # fmt: skip
    if audit:
        tasks.append(task("be-admin-audit", "admin", ["REQ-0002"]))
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


async def test_a_release_is_planned_story_by_story_with_every_feature(world: World) -> None:  # noqa: F811
    w = world
    await approved_scope(w)
    started = await w.user.post(
        f"{w.base}/execute", json={"options": {"release": 1, "skip_plan_approval": True}}
    )
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    # The first graph forgets the audit log; the repair round brings it in.
    w.provider.answers = [
        json.dumps(release_graph(audit=False)),
        json.dumps(release_graph(audit=True)),
    ]
    await w.plan_job(run_id)
    # Two planner rounds, then the one call of the plan review (aifp.agents.planreview): its
    # answer here ("{}") is not the schema, so the plan is applied as validated.
    assert w.provider.calls == 3

    brief = w.provider.requests[0].messages[0].content[-1].text or ""
    assert "Features of release 1 by module" in brief
    assert "courses:\n- REQ-0001 Create a course (must, M): It is listed; It has a slug" in brief
    assert "admin:\n- REQ-0002 Audit log (should, S): Every change is recorded" in brief
    assert "REQ-0003" not in brief  # release 2 is not part of this build
    assert "story by story" in brief
    assert "3 to 20 tasks" not in brief
    repair = w.provider.requests[1].messages[-1].content[0].text or ""
    assert "V3 1 features of the release have no implementation task" in repair
    assert "REQ-0002" in repair

    run = await w.run(run_id)
    assert run.plan_version == 1
    rows = await w.owner_sql(
        f"SELECT task_key, requirement_keys FROM execution_tasks WHERE run_id = '{run_id}' "
        "AND task_type = 'implement_backend' ORDER BY task_key"
    )
    assert [tuple(r) for r in rows] == [
        ("be-admin-audit", ["REQ-0002"]),
        ("be-courses", ["REQ-0001"]),
    ]


async def test_a_new_application_starts_from_the_starter_kit(world: World) -> None:  # noqa: F811
    w = world
    # The planner world plans from scratch (starter_kit: false); this project uses the default.
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET tech_stack = CAST(:s AS jsonb), settings = settings - 'starter_kit' "
        "WHERE id = :p",
        {"s": json.dumps(REACT_STACK), "p": w.project},
    )
    started = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    w.provider.answers = [json.dumps(graph())]
    await w.plan_job(run_id)

    brief = w.provider.requests[0].messages[0].content[-1].text or ""
    assert "starts from the platform's starter kit" in brief
    assert "Start with a `scaffold` task" not in brief
    run = await w.run(run_id)
    plan = run.plan or {}
    assert plan["tasks"][0]["key"] == "starter-kit"
    # The planner's first development task waits for the kit.
    assert {"from": "starter-kit", "to": "scaffold", "kind": "hard"} in plan["edges"]
    [row] = await w.owner_sql(
        "SELECT spec->'kit'->>'key', spec->'kit'->'values'->>'app_name', gates "
        f"FROM execution_tasks WHERE run_id = '{run_id}' AND task_key = 'starter-kit'"
    )
    assert tuple(row) == ("fastapi-react", "Items", ["install", "compile", "build", "unit_tests"])


async def test_a_backend_service_gets_no_starter_kit(world: World) -> None:  # noqa: F811
    w = world
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET tech_stack = CAST(:s AS jsonb) WHERE id = :p",
        {"s": json.dumps({"backend": {"framework": "fastapi"}}), "p": w.project},
    )
    started = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    w.provider.answers = [json.dumps(graph())]
    await w.plan_job(run_id)
    brief = w.provider.requests[0].messages[0].content[-1].text or ""
    assert "Start with a `scaffold` task" in brief
    plan = (await w.run(run_id)).plan or {}
    assert "starter-kit" not in [t["key"] for t in plan["tasks"]]
