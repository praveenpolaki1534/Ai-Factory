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


API_TEST = """import json
import os
import urllib.request


def test_items_over_http() -> None:
    base = os.environ["APP_BASE_URL"]
    with urllib.request.urlopen(base + "/health", timeout=10) as response:
        assert json.load(response) == {"status": "ok"}
    with urllib.request.urlopen(base + "/items", timeout=10) as response:
        assert json.load(response) == []
"""
FLOW_TEST = """import os


def test_flow_has_no_server() -> None:
    assert "APP_BASE_URL" not in os.environ
"""
BROKEN_API_TEST = """import os
import urllib.request


def test_missing_route() -> None:
    urllib.request.urlopen(os.environ["APP_BASE_URL"] + "/nope", timeout=10)
"""
SUITE_FILES = [*FILES, "tests/api/test_api.py", "tests/integration/test_flow.py"]


def suite_turns(api_test: str) -> list[Any]:
    return [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": APP}),
            ("fs.write_new", {"path": "tests/test_main.py", "content": TESTS.format(code=201)}),
            ("fs.write_new", {"path": "tests/api/test_api.py", "content": api_test}),
            ("fs.write_new", {"path": "tests/integration/test_flow.py", "content": FLOW_TEST}),
        ],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Suites.", "changed_files": SUITE_FILES},
            )
        ],
    ]


SUITES_TASK = task(
    "service",
    owned_paths=["app/**", "tests/**"],
    gates=["compile", "unit_tests", "api_tests", "integration_tests"],
)


async def test_api_and_integration_suites_run_as_their_own_gates(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SUITES_TASK)
    w.provider.turns = suite_turns(API_TEST)
    assert await w.execute("service") is Outcome.REPORTED
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, cardinality(evidence_exec_ids), "
        "result->'metrics'->>'tests_total' FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", 1, None),
        ("unit_tests", "pass", 1, "2"),  # the other suites are not part of the unit run
        ("api_tests", "pass", 2, "1"),  # the server, then the suite against it
        ("integration_tests", "pass", 1, "1"),
    ]
    runs = await owner_sql(
        w.owner_url, "SELECT suite_kind, status, tests_total FROM test_runs ORDER BY started_at"
    )
    assert [tuple(r) for r in runs] == [
        ("unit", "passed", 2),
        ("api", "passed", 1),
        ("integration", "passed", 1),
    ]
    execs = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status FROM sandbox_execs WHERE gate_type = 'api_tests' "
        "ORDER BY started_at",
    )
    assert [tuple(e) for e in execs] == [
        ("api_tests", "killed"),  # the dev server, stopped after the suite
        ("api_tests", "exited"),
    ]


async def test_a_failing_api_test_fails_the_attempt(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SUITES_TASK)
    w.provider.turns = suite_turns(BROKEN_API_TEST)
    assert await w.execute("service") is Outcome.FAILED
    service = await w.task("service")
    assert service.last_error is not None
    [gate] = service.last_error["gates"]
    assert (gate["gate_type"], gate["status"]) == ("api_tests", "fail")
    assert gate["blockers"][0]["id"] == "api-1"
    assert "test_missing_route" in gate["blockers"][0]["summary"]


async def test_a_project_without_the_suites_does_not_run_them(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(
        w,
        task(
            "service",
            owned_paths=["app/**", "tests/**"],
            gates=["compile", "unit_tests", "api_tests", "integration_tests"],
        ),
    )
    w.provider.turns = turns(201)
    await w.execute("service")
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result->>'reason' FROM quality_gate_results "
        "WHERE gate_type IN ('api_tests', 'integration_tests') ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("api_tests", "not_run", "the project has no API tests"),
        ("integration_tests", "not_run", "the project has no integration tests"),
    ]
