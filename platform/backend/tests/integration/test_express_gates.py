"""An Express-style Node backend through the start gates (08 §B2, §E3): the adapter is picked
from ``package.json``, the server gets its port from ``PORT``, and ``runtime`` starts it with
``npm run start``. Real git, PostgreSQL, Node and npm; a scripted model.

The server is a plain Node program, so nothing has to be installed: the test is about the
adapter and the gates, not about Express. Skipped where Node is not installed.
"""

from __future__ import annotations

import json
import shutil
from typing import Any

import pytest

from aifp.agents.runtime import Outcome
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
from tests.integration.test_gates_runtime import gates_on

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("npm") is None, reason="needs Node and npm"
)

PACKAGE = json.dumps(
    {
        "name": "api",
        "private": True,
        "type": "module",
        "scripts": {"dev": "node server.mjs", "start": "node server.mjs"},
        "dependencies": {"express": "^5.0.0"},
    },
    indent=2,
)
SERVER = """import http from "node:http";

const port = Number(process.env.PORT);
const host = process.env.HOST;
http
  .createServer((request, response) => {
    const ok = request.url === "/health";
    response.writeHead(ok ? 200 : 404, { "content-type": "application/json" });
    response.end(JSON.stringify(ok ? { status: "ok", mode: process.env.NODE_ENV ?? "dev" } : {}));
  })
  .listen(port, host);
"""
FILES = {"package.json": PACKAGE, "server.mjs": SERVER}


async def test_a_node_backend_starts_in_development_and_production_mode(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(
        w,
        task(
            "api",
            owned_paths=["package.json", "server.mjs"],
            gates=["backend_start", "runtime"],
        ),
    )
    turns: list[Any] = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in FILES.items()],
        [
            (
                "task.report",
                {"status": "completed", "summary": "API.", "changed_files": sorted(FILES)},
            )
        ],
    ]
    w.provider.turns = turns
    assert await w.execute("api") is Outcome.REPORTED, (await w.task("api")).last_error
    rows = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result FROM quality_gate_results ORDER BY created_at",
    )
    assert [(r[0], r[1]) for r in rows] == [("backend_start", "pass"), ("runtime", "pass")]
    start, runtime = rows[0][2], rows[1][2]
    assert start["evidence"]["command"] == ["npm", "run", "dev"]
    assert start["metrics"] == {"probe": "/health", "status_code": 200}
    assert runtime["evidence"]["command"] == ["npm", "run", "start"]
    assert (runtime["metrics"]["mode"], runtime["metrics"]["probes_ok"]) == ("production", 3)
    assert (await w.task("api")).status == "completed"
