"""Scenario: build a FastAPI service from a prompt, end to end (the M1 path, 10 §P3; the backend
half of TS-A and TS-K, 11 §7).

Scripted model, local sandbox (see ``harness.py``): the plan and the agents' tool calls are the
scenario's, everything they trigger is real. A prompt becomes a plan, tasks, commits, gate
evidence, a reviewed and validated checkpoint, and a downloadable ZIP, and every step is read
back through the public API.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from tests.integration.test_gates_runtime import APP, TESTS
from tests.scenarios.harness import ScenarioRunner, Turns

PROMPT = "Create a FastAPI service with /health and an in-memory /items CRUD, with tests."
FINAL_GATES = ["compile", "unit_tests", "backend_start", "runtime", "security", "code_review"]
PLAN: dict[str, Any] = {
    "schema_version": 1,
    "tasks": [
        {"key": "service", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Items service", "spec": "FastAPI app with /health and /items.",
         "requirements": [], "owned_paths": ["app/**"], "depends_on": [], "gates": ["compile"],
         "priority": 80, "estimate": {"complexity": "m"}},
        {"key": "tests", "role": "testing", "task_type": "generate_tests",
         "title": "Service tests", "spec": "pytest for /health and /items.", "requirements": [],
         "owned_paths": ["tests/**"], "depends_on": ["service"], "gates": ["unit_tests"],
         "priority": 60, "estimate": {"complexity": "s"}},
    ],
    "checkpoints": [{"name": "final", "after": ["tests"], "gates": FINAL_GATES}],
}  # fmt: skip


REQUIREMENTS = "# Requirements\n\n- FR-1 GET /health answers ok.\n- FR-2 /items CRUD.\n"
NO_DATABASE = "# Database\n\nThe service stores nothing: items live in memory.\n"
DOCKERFILE = "FROM python:3.12-slim\nCOPY . /app\nWORKDIR /app\n"
COMPOSE = "services:\n  app:\n    build: .\n    ports: ['8000:8000']\n"


def report(summary: str, files: list[str], **extra: Any) -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "task.report",
            {"status": "completed", "summary": summary, "changed_files": files, **extra},
        )
    ]


SCRIPTS: dict[str, Turns] = {
    "service": [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": APP}),
        ],
        report("Items service.", ["app/__init__.py", "app/main.py"]),
    ],
    "tests": [
        [("fs.write_new", {"path": "tests/test_main.py", "content": TESTS.format(code=201)})],
        report("Tests for the service.", ["tests/test_main.py"]),
    ],
    # The review the platform added for the medium-sized task (plan rule V9).
    "review-service": [report("Nothing to fix.", [], role_payload={"findings": []})],
    # The delivery stages the platform added around the planner's tasks (plan rule V11).
    "requirements-analysis": [
        [("fs.write_new", {"path": "docs/requirements.md", "content": REQUIREMENTS})],
        report("Requirements.", ["docs/requirements.md"]),
    ],
    "architecture-design": [
        [("fs.write_new", {"path": "docs/architecture/overview.md", "content": "# Overview\n"})],
        report("Architecture.", ["docs/architecture/overview.md"]),
    ],
    "database-design": [
        [("fs.write_new", {"path": "docs/database/schema.md", "content": NO_DATABASE})],
        report("No database: items live in memory.", ["docs/database/schema.md"]),
    ],
    "api-integration": [report("Every route is mounted; nothing to change.", [])],
    "security-review": [report("No findings.", [])],
    "deployment-setup": [
        [
            ("fs.write_new", {"path": "Dockerfile", "content": DOCKERFILE}),
            ("fs.write_new", {"path": "docker-compose.yml", "content": COMPOSE}),
            ("fs.write_new", {"path": ".env.example", "content": "PORT=8000\n"}),
        ],
        report("Docker files.", ["Dockerfile", "docker-compose.yml", ".env.example"]),
    ],
    "project-docs": [
        [("fs.write_new", {"path": "README.md", "content": "# Items\n\nRun: uvicorn.\n"})],
        report("README.", ["README.md"]),
    ],
}
STAGES = [
    "requirements-analysis",
    "architecture-design",
    "database-design",
    "api-integration",
    "security-review",
    "deployment-setup",
    "project-docs",
]


async def test_a_prompt_becomes_a_validated_reviewed_and_exported_service(
    runner: ScenarioRunner,
) -> None:
    r = runner
    user = await r.tenant("builder@scenario.test", "Scenario Co")
    project = await r.create_project(user, "Items")
    started = await r.execute(user, project, PROMPT)
    assert (started["kind"], started["status"]) == ("build", "queued")

    final = await r.drive(user, UUID(started["id"]), plan=PLAN, scripts=SCRIPTS)
    assert final.status == "completed", (final.failure_reason, final.error, r.log)
    assert r.log[0] == "plan"
    assert r.log[-1] == "checkpoint:final:0"  # validated at the first attempt

    # --- the run and the project, as the UI reads them
    run = await r.get(user, project, f"/runs/{started['id']}")
    assert (run["status"], run["plan_version"]) == ("completed", 1)
    assert (await r.get(user, project, ""))["status"] == "completed"
    tasks = {t["key"]: t["status"] for t in (await r.get(user, project, "/tasks"))["items"]}
    assert tasks == dict.fromkeys(["service", "tests", "review-service", *STAGES], "completed")

    # --- gate evidence: every final gate has a verdict computed from what ran
    gates = (await r.get(user, project, "/gates", history="true", limit=100))["items"]
    final_gates = {g["gate_type"]: g for g in gates if g["scope"] == "final"}
    assert set(final_gates) == set(FINAL_GATES)
    assert {g["status"] for g in final_gates.values()} == {"pass"}
    unit = await r.get(user, project, f"/gates/{final_gates['unit_tests']['id']}")
    assert unit["result"]["evidence"]["exit_code"] == 0
    assert unit["result"]["metrics"]["tests_total"] == 2
    runtime = await r.get(user, project, f"/gates/{final_gates['runtime']['id']}")
    assert runtime["result"]["metrics"]["mode"] == "production"
    security = await r.get(user, project, f"/gates/{final_gates['security']['id']}")
    assert security["result"]["metrics"]["secret_findings"] == 0
    review = await r.get(user, project, f"/gates/{final_gates['code_review']['id']}")
    assert review["result"]["metrics"]["review_tasks"] == ["review-service"]

    # --- tests: the runs the gates recorded, with per-test results
    test_runs = (await r.get(user, project, "/tests"))["items"]
    assert {t["status"] for t in test_runs} == {"passed"}
    results = (await r.get(user, project, f"/tests/{test_runs[0]['id']}/results"))["items"]
    assert sorted(x["name"] for x in results) == ["test_create_and_list", "test_health"]

    # --- agents: who did what, and what they said
    agents = {a["role"]: a for a in (await r.get(user, project, "/agents"))["items"]}
    assert set(agents) == {
        "backend_dev",
        "testing",
        "code_review",
        # the delivery stages' agents
        "requirements_analyst",
        "architect",
        "database",
        "integrator",
        "security",
        "devops",
        "documentation",
    }
    assert {a["status"] for a in agents.values()} == {"completed"}
    attempts = (await r.get(user, project, "/agent-executions", role="backend_dev"))["items"]
    transcript = await r.get(user, project, f"/agent-executions/{attempts[0]['id']}/messages")
    assert any(m["tool_name"] == "fs.write_new" for m in transcript["items"])

    # --- the code: on the main branch, with the project context, and in the history
    tree = await r.get(user, project, "/files", depth=3)
    paths = {e["path"] for e in tree["entries"]}
    assert {"app/main.py", "tests/test_main.py", ".ai-factory/DESCRIPTION.md"} <= paths
    source = await r.get(user, project, "/files/content", path="app/main.py")
    assert source["content"] == APP
    authors = {c["author_kind"] for c in (await r.get(user, project, "/commits"))["items"]}
    assert "agent" in authors

    # --- delivery: the checkpoint as a scanned ZIP
    export, names = await r.export(user, project)
    assert (export["status"], export["secret_scan"]["findings_count"]) == ("succeeded", 0)
    assert {"app/main.py", "tests/test_main.py", "SECURITY_REPORT.md", "README.md"} <= names
    assert {"Dockerfile", "docker-compose.yml", ".env.example", "docs/requirements.md"} <= names

    # --- the timeline tells the story in order
    events = (await r.get(user, project, f"/runs/{started['id']}/timeline", limit=500))["items"]
    types = [e["type"] for e in events]
    assert types.index("run.created") < types.index("run.plan_ready")
    assert types.index("run.plan_ready") < len(types) - 1
    completed = [
        e for e in events if e["type"] == "run.status_changed" and e["data"]["to"] == "completed"
    ]
    assert len(completed) == 1

    # --- and the organization's dashboard counts it
    dashboard = (await user.get(f"/api/v1/orgs/{user.org_id}/dashboard")).json()
    assert dashboard["projects"]["completed"] == 1
    assert dashboard["success_rate"] == {
        "value": 1.0,
        "definition": "completed runs / finished runs (completed+failed+budget_exhausted)",
        "window": "30d",
        "sample": 1,
    }
    assert dashboard["test_pass_rate"]["value"] == 1.0
