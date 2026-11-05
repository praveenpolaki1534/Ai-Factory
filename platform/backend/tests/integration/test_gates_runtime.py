"""Gates v0 in the task executor (08 §A15.2 step 5, §B1-B3): a scripted agent writes a FastAPI
service with tests; compile, unit tests (pytest, JUnit-parsed) and the backend start probe run as
local development processes before the merge, and their evidence is stored. A failing test fails
the attempt with the gate result as its digest. No real model is called."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from aifp.gates.runner import GateRunner
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from tests.integration.conftest import owner_sql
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

APP = """from fastapi import FastAPI

app = FastAPI()
ITEMS: list[dict[str, str]] = []


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/items")
def list_items() -> list[dict[str, str]]:
    return ITEMS


@app.post("/items", status_code=201)
def create_item(item: dict[str, str]) -> dict[str, str]:
    ITEMS.append(item)
    return item
"""

TESTS = """from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/health").json() == {{"status": "ok"}}


def test_create_and_list() -> None:
    assert client.post("/items", json={{"name": "pen"}}).status_code == {code}
    assert client.get("/items").json() == [{{"name": "pen"}}]
"""

FILES = ["app/__init__.py", "app/main.py", "tests/test_main.py"]


def turns(expected_code: int) -> list[Any]:
    return [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": APP}),
            (
                "fs.write_new",
                {"path": "tests/test_main.py", "content": TESTS.format(code=expected_code)},
            ),
        ],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Items service with tests.",
                    "changed_files": FILES,
                },
            )
        ],
    ]


def gates_on(w: World) -> None:
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60
    )


SERVICE = task(
    "service", owned_paths=["app/**", "tests/**"], gates=["compile", "unit_tests", "backend_start"]
)


async def test_gates_pass_and_the_work_merges(world: World) -> None:  # noqa: F811 - fixture
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    service = await w.task("service")
    assert service.status == "completed"
    assert service.merged_commit is not None

    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, scope, cardinality(evidence_exec_ids), "
        "result->'metrics'->>'tests_total' FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", "task", 1, None),
        ("unit_tests", "pass", "task", 1, "2"),
        ("backend_start", "pass", "task", 1, None),
    ]
    [run] = await owner_sql(
        w.owner_url, "SELECT status, tests_total, tests_passed, framework FROM test_runs"
    )
    assert tuple(run) == ("passed", 2, 2, "pytest")
    results = await owner_sql(w.owner_url, "SELECT name, status FROM test_results ORDER BY name")
    assert [tuple(r) for r in results] == [
        ("test_create_and_list", "passed"),
        ("test_health", "passed"),
    ]
    execs = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, exit_code FROM sandbox_execs ORDER BY started_at",
    )
    assert [tuple(e) for e in execs] == [
        ("compile", "exited", 0),
        ("unit_tests", "exited", 0),
        ("backend_start", "killed", None),  # the dev server is stopped after a healthy probe
    ]
    sandboxes = await owner_sql(w.owner_url, "SELECT runner_host, status FROM sandbox_environments")
    assert [tuple(s) for s in sandboxes] == [("local", "destroyed")]


async def test_a_failing_test_fails_the_attempt_with_the_evidence(world: World) -> None:  # noqa: F811 - fixture
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(200)  # the endpoint answers 201
    assert await w.execute("service") is Outcome.FAILED
    service = await w.task("service")
    assert (service.status, service.merged_commit) == ("retrying", None)
    assert service.last_error is not None
    [gate] = service.last_error["gates"]
    assert gate["gate_type"] == "unit_tests"
    assert gate["status"] == "fail"
    assert any("test_create_and_list" in b["summary"] for b in gate["blockers"])
    statuses = await owner_sql(
        w.owner_url, "SELECT gate_type, status FROM quality_gate_results ORDER BY created_at"
    )
    assert [tuple(s) for s in statuses] == [
        ("compile", "pass"),
        ("unit_tests", "fail"),
        ("backend_start", "pass"),
    ]
    [execution] = await owner_sql(w.owner_url, "SELECT status, error_class FROM agent_executions")
    assert tuple(execution) == ("failed", "tool_error")
