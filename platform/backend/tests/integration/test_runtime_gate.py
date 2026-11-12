"""The ``runtime`` gate (08 §B2, basic): the backend started the production way must keep
answering its health path and must not log failures. Scripted agents; the server runs as a local
development process. No real model is called."""

from __future__ import annotations

from typing import Any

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
from tests.integration.test_gates_runtime import APP, gates_on

# Healthy, but a startup step fails and only the log says so.
NOISY_APP = APP.replace(
    "app = FastAPI()",
    "import logging\n\napp = FastAPI()\nlogging.basicConfig()\n"
    'logging.error("payment provider unreachable")',
)
SERVICE = task("service", owned_paths=["app/**"], gates=["compile", "runtime"])


def turns(app: str) -> list[Any]:
    return [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": app}),
        ],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Items service.",
                    "changed_files": ["app/__init__.py", "app/main.py"],
                },
            )
        ],
    ]


async def gate_row(w: World) -> tuple[str, dict[str, Any], int]:
    [row] = await owner_sql(
        w.owner_url,
        "SELECT status, result, cardinality(evidence_exec_ids) FROM quality_gate_results "
        "WHERE gate_type = 'runtime'",
    )
    return row[0], row[1], row[2]


async def test_a_healthy_quiet_backend_passes_in_production_mode(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(APP)
    await w.execute("service")
    status, result, execs = await gate_row(w)
    assert status == "pass", result
    assert execs == 1
    metrics = result["metrics"]
    assert (metrics["mode"], metrics["probe"], metrics["status_code"]) == (
        "production", "/health", 200,
    )  # fmt: skip
    assert (metrics["probes_ok"], metrics["error_lines"]) == (3, 0)
    command = result["evidence"]["command"]
    assert "--workers" in command
    assert "--reload" not in command
    assert (await w.task("service")).status == "completed"


async def test_a_backend_that_logs_a_failure_fails_the_gate(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(NOISY_APP)
    await w.execute("service")
    status, result, _ = await gate_row(w)
    assert status == "fail", result
    assert result["metrics"]["status_code"] == 200  # healthy: only the log shows the problem
    assert result["metrics"]["error_lines"] >= 1
    blocker = result["blockers"][0]
    assert blocker["id"] == "runtime-log-1"
    assert "payment provider unreachable" in blocker["summary"]
    assert (await w.task("service")).merged_commit is None  # a failed gate never merges
