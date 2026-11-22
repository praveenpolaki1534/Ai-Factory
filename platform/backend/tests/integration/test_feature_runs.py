"""Feature runs (13 §2.17, FR-MOD-09): ``POST /features`` on a project with a checkpoint, a plan
that must study the existing code first, and regression suites at the final checkpoint. The
planner's model is scripted; no real model is called."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from aifp.core.ids import uuid7
from tests.integration.conftest import owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_planner import World, world  # noqa: F401 - fixture

DESCRIPTION = "Let customers cancel an order before it ships."


def feature_graph(*, with_impact: bool = True) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = [
        {"key": "cancel-api", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Cancel endpoint", "spec": "POST /orders/{id}/cancel.", "requirements": [],
         "owned_paths": ["app/orders/**"], "depends_on": ["impact"] if with_impact else [],
         "gates": ["compile"], "priority": 70, "estimate": {"complexity": "m"}},
        {"key": "cancel-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Cancel tests", "spec": "Tests for cancelling.", "requirements": [],
         "owned_paths": ["tests/**"], "depends_on": ["cancel-api"], "gates": ["unit_tests"],
         "priority": 60},
    ]  # fmt: skip
    if with_impact:
        tasks.insert(
            0,
            {"key": "impact", "role": "architect", "task_type": "impact_analysis",
             "title": "Impact of order cancellation", "spec": "Read the orders module.",
             "requirements": [], "owned_paths": [], "depends_on": [], "gates": [],
             "priority": 90},
        )  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


async def checkpoint(w: World) -> UUID:
    """Give the project a validated checkpoint, as a finished build run would."""
    version_id = uuid7()
    await owner_sql(
        w.owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha) VALUES (:id, :org, :p, 1, 'run_final', 'aif/cp/1/final', :sha)",
        {"id": version_id, "org": w.user.org_id, "p": w.project, "sha": "a" * 40},
    )
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET current_version_id = :v WHERE id = :p",
        {"v": version_id, "p": w.project},
    )
    return version_id


def request_text(request: Any) -> str:
    blocks = [*request.system, *(b for m in request.messages for b in m.content)]
    return "\n".join(b.text or "" for b in blocks)


async def test_a_feature_run_plans_with_impact_analysis_and_regression(world: World) -> None:  # noqa: F811
    w = world
    features = f"{w.base}/features"
    body = {
        "description": DESCRIPTION,
        "constraints": ["Do not change the GET /orders response"],
        "regression": {"suites": ["unit", "api"]},
    }
    nothing = await w.user.post(features, json=body)
    assert nothing.status_code == 409, nothing.text  # nothing built yet
    assert "no validated checkpoint" in nothing.json()["detail"]

    version_id = await checkpoint(w)
    baseline = await w.user.post(
        features, json={**body, "regression": {"suites": ["unit"], "require_baseline_pass": True}}
    )
    assert baseline.status_code == 422, baseline.text
    assert (await w.user.post(features, json={"description": ""})).status_code == 422
    viewer = await w.user_viewer()
    assert (await viewer.post(features, json=body)).status_code == 403

    started = await w.user.post(features, json=body, headers={"Idempotency-Key": "feature-1"})
    assert started.status_code == 202, started.text
    run = started.json()
    assert (run["kind"], run["status"]) == ("feature", "queued")
    again = await w.user.post(features, json=body, headers={"Idempotency-Key": "feature-1"})
    assert again.json()["id"] == run["id"]
    run_id = UUID(run["id"])
    stored = await w.run(run_id)
    assert stored.params == {
        "prompt": DESCRIPTION,
        "constraints": ["Do not change the GET /orders response"],
        "regression": {"suites": ["unit", "api"]},
        "base_version_id": str(version_id),
    }

    assert await w.tick(run_id) == "running"
    # First answer: a plan that changes code without studying it. Second: a proper one.
    w.provider.answers = [json.dumps(feature_graph(with_impact=False)), json.dumps(feature_graph())]
    await w.plan_job(run_id)

    first, second = w.provider.requests
    prompt = request_text(first)
    assert "adds a feature to an existing, working codebase" in prompt
    assert "- Do not change the GET /orders response" in prompt
    assert "Existing files (path, lines):" in prompt
    assert "V10 a feature plan needs an impact_analysis task" in request_text(second)

    planned = await w.run(run_id)
    assert planned.plan_version == 1
    plan = planned.plan or {}
    keys = [t["key"] for t in plan["tasks"]]
    assert keys == ["impact", "cancel-api", "cancel-tests", "review-cancel-api"]  # V9 review
    [final] = [c for c in plan["checkpoints"] if c["name"] == "final"]
    assert final["gates"] == ["compile", "unit_tests", "backend_start", "api_tests", "security"]
    # A feature plan waits for a person by default (08 §A12).
    assert planned.status == "waiting_approval"
    [approval] = (await w.user.get(f"{w.base}/approvals")).json()["items"]
    assert (approval["kind"], approval["status"]) == ("plan", "pending")
