"""``requirements_coverage`` end to end (08 §B4): a task planned for a requirement lands, its
marked tests pass at the final checkpoint, and the requirement becomes ``implemented`` from that
evidence; one without a task stays ``not_implemented``. Real git, PostgreSQL and pytest; a
scripted model."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.orchestrator import service
from aifp.orchestrator.plan import validate
from aifp.requirements import service as requirements
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import run_final_gates
from tests.integration.test_gates_runtime import APP, FILES, gates_on

TESTS = """import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.mark.req("REQ-0002")
def test_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.req("REQ-0001")
def test_create_and_list() -> None:
    assert client.post("/items", json={"name": "pen"}).status_code == 201
    assert client.get("/items").json() == [{"name": "pen"}]
"""


async def add(w: World, title: str, priority: str) -> Any:
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        return await requirements.create(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind="functional",
            title=title,
            description=title,
            priority=priority,
            created_by="user",
        )


async def test_coverage_comes_from_tasks_and_passing_tests(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    assert w.user is not None
    items = await add(w, "Create and list items", "must")
    health = await add(w, "Health endpoint", "should")
    assert (items.req_key, health.req_key) == ("REQ-0001", "REQ-0002")

    graph = {
        "schema_version": 1,
        "tasks": [
            task(
                "service",
                owned_paths=["app/**", "tests/**"],
                gates=["compile"],
                requirements=["REQ-0001"],
            )
        ],
        "checkpoints": [
            {
                "name": "final",
                "after": ["service"],
                "gates": ["compile", "unit_tests", "requirements_coverage"],
            }
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": APP}),
            ("fs.write_new", {"path": "tests/test_main.py", "content": TESTS}),
        ],
        [("task.report", {"status": "completed", "summary": "Service.", "changed_files": FILES})],
    ]
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    # A `should` without a task is a warning, not a failure: the checkpoint passes.
    assert state["status"] == "passed", state
    assert state["gates"] == {
        "compile": "pass",
        "unit_tests": "pass",
        "requirements_coverage": "warn",
    }

    base = f"/api/v1/projects/{w.project}"
    rows = {r["req_key"]: r for r in (await w.user.get(f"{base}/requirements")).json()["items"]}
    assert rows["REQ-0001"]["impl_status"] == "implemented"
    evidence = rows["REQ-0001"]["impl_evidence"]
    assert (evidence["tasks"], evidence["test_ids"], evidence["tests_passed"]) == (
        ["service"],
        ["tests.test_main::test_create_and_list"],
        1,
    )
    assert evidence["commit_sha"] == state["commit"]
    # A passing test alone proves nothing was built for the requirement.
    assert rows["REQ-0002"]["impl_status"] == "not_implemented"
    matrix = (await w.user.get(f"{base}/traceability")).json()
    first = matrix["rows"][0]
    assert (first["req_key"], first["tests"]) == (
        "REQ-0001",
        ["tests.test_main::test_create_and_list"],
    )
    assert len(first["tasks"]) == 1
    assert matrix["totals"]["implemented"] == 1
    [gate] = await owner_sql(
        w.owner_url,
        "SELECT status, result FROM quality_gate_results WHERE gate_type = 'requirements_coverage'",
    )
    assert gate[0] == "warn"
    assert gate[1]["blockers"][0]["req_key"] == "REQ-0002"
    stored = await owner_sql(
        w.owner_url,
        "SELECT test_id, requirement_keys FROM test_results ORDER BY test_id",
    )
    assert [tuple(r) for r in stored] == [
        ("tests.test_main::test_create_and_list", ["REQ-0001"]),
        ("tests.test_main::test_health", ["REQ-0002"]),
    ]

    # A `must` with no evidence fails the gate.
    await add(w, "Export orders", "must")
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    [outcome] = await w.executor.gates.run(
        organization_id=w.org,
        project_id=w.project,
        run_id=w.run_id,
        task_id=None,
        gates=["requirements_coverage"],
        workdir=tree,
        commit_sha=state["commit"],
        scope="checkpoint",
        checkpoint_name="final",
        attempt=2,
    )
    assert outcome.status == "fail"
    assert [b["req_key"] for b in outcome.blockers] == ["REQ-0002", "REQ-0003"]
    assert outcome.metrics == {
        "requirements": 3,
        "implemented": 1,
        "partial": 0,
        "not_implemented": 2,
        "blocked": 0,
        "needs_human_input": 0,
    }
