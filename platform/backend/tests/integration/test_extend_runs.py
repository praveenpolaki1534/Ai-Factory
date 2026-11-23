"""Extend an existing application (17 §5, FR-EXT-01..04): an ``extend`` project imports its code,
and each feature is a ``feature`` run that records the untouched code's baseline before planning,
gets the extend rules, and is held to the baseline at the end. Gates run for real in a local
process sandbox on the fastapi-mini fixture; the planner's model is scripted."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml

from aifp.agents.planner import run_plan
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import BASELINE_CHECKPOINT, GateRunner
from aifp.indexing.jobs import INDEX_JOB, index_codebase
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.knowledge.checks import ExtendRules
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_feature_runs import checkpoint, request_text
from tests.integration.test_planner import World, world  # noqa: F401 - fixture
from tests.integration.test_source_analysis import zipped

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
FEATURE = "Add a pinned flag to notes, with an endpoint to pin and unpin a note."
# E4: the requirements analyst's answer for the feature request, before the planner's.
STORIES_ANSWER = {
    "requirements": [
        {"kind": "user_story", "title": "A writer pins a note",
         "description": "As a writer I pin a note so it stays on top.", "priority": "must",
         "sources": [0], "acceptance_criteria": ["Pinned notes are listed first",
                                                 "Unpinning restores the order"],
         "ambiguity": ""},
    ]
}  # fmt: skip


def extend_graph() -> dict[str, Any]:
    tasks = [
        {"key": "impact", "role": "architect", "task_type": "impact_analysis",
         "title": "Impact of pinned notes", "spec": "Read the notes routes and their tests.",
         "owned_paths": ["docs/architecture/impact-pinned-notes.md"], "depends_on": [],
         "gates": [], "priority": 90},
        {"key": "pin-api", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Pin and unpin", "spec": "PUT /api/notes/{id}/pin in the notes module.",
         "owned_paths": ["app/notes.py"], "depends_on": ["impact"],
         "gates": ["compile", "unit_tests"], "priority": 70, "estimate": {"complexity": "s"}},
        {"key": "pin-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Tests for pinning", "spec": "Pin, unpin, list pinned first.",
         "owned_paths": ["tests/test_pinned.py"], "depends_on": ["pin-api"],
         "gates": ["unit_tests"], "priority": 60},
    ]  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


async def test_an_extend_project_measures_the_imported_code_then_plans_the_feature(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
) -> None:
    w = world
    w.users.app.state.workspace = workspace
    await owner_sql(
        w.owner_url, "UPDATE projects SET mode = 'extend' WHERE id = :p", {"p": w.project}
    )
    expected = yaml.safe_load((FIXTURES / "fastapi-mini" / "fixture.yaml").read_text("utf-8"))
    store = LocalObjectStore(OBJECT_ROOT)
    gates = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"planner": w.planner, "workspace": workspace, "gates": gates,
                  "object_store": store, "llm_gateway": w.planner.llm},
    )  # fmt: skip
    url = f"{w.base}/features"
    body = {"description": FEATURE, "constraints": ["Do not change GET /api/notes"]}

    # Nothing to extend before the application is imported.
    early = await w.user.post(url, json=body)
    assert early.status_code == 409, early.text
    assert "no code to extend yet" in early.json()["detail"]

    data = zipped(FIXTURES / "fastapi-mini", "fastapi-mini-main")
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("notes.zip", data, "application/zip")}
    )
    assert accepted.status_code in {201, 202}, accepted.text
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, w.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    index = {"project_id": str(w.project), "ref": "main"}
    await index_codebase(Job(1, w.user.org_id, "indexing", INDEX_JOB, index, 1, 3, 0), ctx)

    # An extend project's feature records a baseline without being asked to.
    started = await w.user.post(url, json=body, headers={"Idempotency-Key": "extend-1"})
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    stored = await w.run(run_id)
    assert stored.kind == "feature"
    assert stored.params["regression"] == {"suites": ["unit"], "baseline": True}
    assert stored.params["constraints"] == ["Do not change GET /api/notes"]

    assert await w.tick(run_id) == "running"
    w.provider.answers = [json.dumps(STORIES_ANSWER), json.dumps(extend_graph())]
    await run_plan(
        Job(1, w.user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx
    )

    # The baseline: the untouched code, measured before the planner saw anything.
    planned = await w.run(run_id)
    baseline = (planned.summary or {})["baseline"]
    assert baseline["gates"] == expected["baseline"]["gates"], baseline
    tests = baseline["tests"]
    assert (tests["total"], tests["passed"], tests["failed"]) == (5, 5, 0)
    recorded = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status FROM quality_gate_results WHERE run_id = :r "
        "AND checkpoint_name = :c ORDER BY gate_type",
        {"r": run_id, "c": BASELINE_CHECKPOINT},
    )
    assert dict(tuple(r) for r in recorded) == expected["baseline"]["gates"]
    events = await owner_sql(
        w.owner_url,
        "SELECT type FROM run_events WHERE run_id = :r AND type LIKE 'run.baseline%' ORDER BY id",
        {"r": run_id},
    )
    assert [e[0] for e in events] == ["run.baseline_started", "run.baseline_recorded"]

    # E2: the knowledge base of the untouched commit, on the run branch and in project memory.
    knowledge = (planned.summary or {})["knowledge"]
    assert knowledge["status"] == "ready", knowledge
    assert knowledge["commit"] == baseline["commit_sha"]
    assert [s.split()[0] for s in knowledge["summary"]["stack"]] == ["FastAPI"]
    assert "_knowledge" not in knowledge  # the documents themselves stay in the object store
    branch = workspace.run_worktree(w.user.org_id, w.project, planned.run_no)
    overview = (branch / ".ai-factory" / "knowledge" / "PROJECT_OVERVIEW.md").read_text("utf-8")
    assert "FastAPI" in overview
    api = (branch / ".ai-factory" / "knowledge" / "API_DOCUMENTATION.md").read_text("utf-8")
    assert "| POST | /api/notes |" in api
    ready = await owner_sql(
        w.owner_url,
        "SELECT payload FROM run_events WHERE run_id = :r AND type = 'run.knowledge_ready'",
        {"r": run_id},
    )
    assert ready[0][0]["status"] == "ready"

    # E4: the request became stories with acceptance criteria before the planner ran.
    stories = (planned.summary or {})["stories"]
    assert stories["status"] == "ready", stories
    [story] = stories["items"]
    assert (story["kind"], story["title"], story["priority"]) == (
        "user_story",
        "A writer pins a note",
        "must",
    )
    assert [c["title"] for c in story["criteria"]] == [
        "Pinned notes are listed first",
        "Unpinning restores the order",
    ]

    # The planner got the feature, the extend rules, the baseline and the existing files.
    prompt = request_text(w.provider.requests[1])
    assert "Stories and acceptance criteria of this feature" in prompt
    assert f"- {story['key']} (user_story, must): A writer pins a note" in prompt
    # ... and the knowledge base, through project memory.
    assert "An existing backend application the user imported to extend" in prompt
    assert "Knowledge base: .ai-factory/knowledge/" in prompt
    assert "`.ai-factory/knowledge/` (PROJECT_OVERVIEW" in prompt
    assert "(mode: extend)" in prompt
    assert FEATURE in prompt
    assert "adds a feature to an existing, working codebase" in prompt
    assert "never build a separate application beside it" in prompt
    assert "Reuse what exists" in prompt
    assert "Rules for the recorded baseline:" in prompt
    assert "- tests: 5 (unit 5): 5 pass, 0 fail" in prompt
    assert "- app/notes.py (" in prompt

    # The plan is held to what the untouched code passed.
    plan = planned.plan or {}
    gates_of = {t["key"]: t["gates"] for t in plan["tasks"]}
    assert gates_of["pin-api"] == ["compile", "regression_tests"]
    assert gates_of["pin-tests"] == ["regression_tests"]
    [final] = [c for c in plan["checkpoints"] if c["name"] == "final"]
    # ... and, as an extend project's feature, to the extend rules (E4).
    assert final["gates"] == [*expected["final_gates"], "requirements_coverage", "extend_rules"]
    # E6: the feature is built in layered sprints; the first ends at a checkpoint held to the
    # baseline like the final one (test gates as the regression check).
    sprint_of = {t["key"]: t.get("sprint") for t in plan["tasks"]}
    assert (sprint_of["impact"], sprint_of["pin-api"], sprint_of["pin-tests"]) == (0, 1, 2)
    [sprint_1] = [c for c in plan["checkpoints"] if c["name"] == "sprint-1"]
    assert sprint_1["after"] == ["pin-api"]
    assert "regression_tests" in sprint_1["gates"]
    assert not {"unit_tests", "e2e_tests"} & set(sprint_1["gates"])

    # It waits for approval, which shows the baseline and the impact on the existing code.
    assert planned.status == "waiting_approval"
    [approval] = (await w.user.get(f"{w.base}/approvals")).json()["items"]
    details = approval["details"]
    assert (approval["kind"], details["run_kind"]) == ("plan", "feature")
    assert details["feature"]["constraints"] == ["Do not change GET /api/notes"]
    assert details["feature"]["baseline"]["tests"]["passed"] == 5
    assert [s["title"] for s in details["feature"]["stories"]] == ["A writer pins a note"]
    assert details["sprint_names"] == {"1": "Data and APIs", "2": "Tests and review"}
    assert "app/notes.py" in details["impact"]["existing"]
    # E3: how the plan fits into the application, from its knowledge base.
    fitted = details["fit"]
    assert {"module": "app", "paths": ["app/notes.py"]} in fitted["modules"]
    assert fitted["builds_screens"] is False
    assert fitted["reuse"] == []  # no screens: no components to reuse
    assert any(e.endswith("/api/notes/{id}") for e in fitted["endpoints"])

    # E4: the extend rules hold the run's whole change to what the untouched code served. A
    # change that drops DELETE /api/notes/{id} fails them, and the verdict is stored.
    notes = branch / "app" / "notes.py"
    source = notes.read_text("utf-8")
    notes.write_text(source[: source.index('@router.delete("/api/notes/{id}"')], "utf-8")
    await workspace.git(branch, "commit", "--quiet", "-am", "Drop deleting notes")
    _, head, _ = await workspace.git(branch, "rev-parse", "HEAD")
    checker = GateRunner(w.sessions, None, store=store, extend_rules=ExtendRules(w.sessions, store))
    [outcome] = await checker.run(
        organization_id=w.user.org_id,
        project_id=w.project,
        run_id=run_id,
        task_id=None,
        gates=["extend_rules"],
        workdir=branch,
        commit_sha=head.strip(),
        scope="final",
    )
    assert outcome.status == "fail", outcome
    assert outcome.metrics["removed_endpoints"] == ["DELETE /api/notes/{id}"]
    assert outcome.metrics["changed_files"] == 1
    assert "keep existing API contracts backward compatible" in outcome.blockers[0]["summary"]
    stored_gate = await owner_sql(
        w.owner_url,
        "SELECT status, result -> 'metrics' FROM quality_gate_results WHERE run_id = :r "
        "AND gate_type = 'extend_rules'",
        {"r": run_id},
    )
    assert [(s, m["removed_endpoints"]) for s, m in stored_gate] == [
        ("fail", ["DELETE /api/notes/{id}"])
    ]


async def test_the_baseline_is_a_choice_outside_extend_projects(world: World) -> None:  # noqa: F811
    w = world
    await checkpoint(w)
    # A built project's feature may ask for a baseline; it no longer answers 422.
    asked = await w.user.post(
        f"{w.base}/features",
        json={"description": "Add CSV export.", "regression": {"require_baseline_pass": True}},
    )
    assert asked.status_code == 202, asked.text
    run = await w.run(UUID(asked.json()["id"]))
    assert run.params["regression"] == {"suites": ["unit"], "baseline": True}

    # An extend project is created like any other, and may opt out of the baseline explicitly.
    created = await w.user.post("/api/v1/projects", json={"name": "HRMS", "mode": "extend"})
    assert created.status_code == 201, created.text
    assert created.json()["mode"] == "extend"
    other = UUID(created.json()["id"])
    listed = await w.user.get("/api/v1/projects", params={"mode": "extend"})
    assert [p["id"] for p in listed.json()["items"]] == [str(other)]
    version_id = await owner_sql(
        w.owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha) VALUES (gen_random_uuid(), :org, :p, 1, 'baseline', "
        "'aif/import/1', :sha) RETURNING id",
        {"org": w.user.org_id, "p": other, "sha": "b" * 40},
    )
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET current_version_id = :v WHERE id = :p",
        {"v": version_id[0][0], "p": other},
    )
    opted_out = await w.user.post(
        f"/api/v1/projects/{other}/features",
        json={"description": "Add leave balances.", "regression": {"require_baseline_pass": False}},
    )
    assert opted_out.status_code == 202, opted_out.text
    [(params,)] = await owner_sql(
        w.owner_url,
        "SELECT params FROM execution_runs WHERE id = :r",
        {"r": UUID(opted_out.json()["id"])},
    )
    assert params["regression"] == {"suites": ["unit"]}
