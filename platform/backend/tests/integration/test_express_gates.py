"""An Express-style Node backend through the start gates (08 §B2, §E3): the adapter is picked
from ``package.json``, the server gets its port from ``PORT``, and ``runtime`` starts it with
``npm run start``. Real git, PostgreSQL, Node and npm; a scripted model.

The server is a plain Node program, so nothing has to be installed: the test is about the
adapter and the gates, not about Express. Skipped where Node is not installed.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from aifp.adapters.base import Migration
from aifp.adapters.node import NodeAdapter
from aifp.agents.runtime import Outcome
from aifp.gates.runner import GateRunner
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
from tests.integration.test_db_migration_gate import WithDatabase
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


BUILT_PACKAGE = json.dumps(
    {
        "name": "api",
        "private": True,
        "type": "module",
        "scripts": {
            "dev": "node server.mjs",
            "build": "node build.mjs",
            "start": "node dist/server.mjs",
        },
        "dependencies": {"express": "^5.0.0"},
    },
    indent=2,
)
BUILD = """import { copyFileSync, mkdirSync } from "node:fs";

mkdirSync("dist", { recursive: true });
copyFileSync("server.mjs", "dist/server.mjs");
"""
BROKEN_BUILD = 'console.error("cannot compile server.mjs");\nprocess.exit(2);\n'


async def test_runtime_builds_the_server_before_it_starts_it(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    owned = ["package.json", "server.mjs", "build.mjs"]
    await plan(
        w,
        task("api", owned_paths=owned, gates=["runtime"]),
        task("broken", owned_paths=["build.mjs"], gates=["runtime"], depends_on=["api"]),
    )
    files = {"package.json": BUILT_PACKAGE, "server.mjs": SERVER, "build.mjs": BUILD}
    turns: list[Any] = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        [
            (
                "task.report",
                {"status": "completed", "summary": "API.", "changed_files": sorted(files)},
            )
        ],
    ]
    w.provider.turns = turns
    assert await w.execute("api") is Outcome.REPORTED, (await w.task("api")).last_error
    [(status, execs, result)] = await owner_sql(
        w.owner_url,
        "SELECT status, cardinality(evidence_exec_ids), result FROM quality_gate_results",
    )
    assert (status, execs) == ("pass", 2)  # the build, then the server
    assert result["metrics"]["built"] is True
    assert result["evidence"]["command"] == ["npm", "run", "start"]
    # `start` runs dist/server.mjs, which only the build makes; the output is not kept.
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not (tree / "dist").exists()

    # A build that fails is the gate's blocker, and nothing is started.
    await w.tick()
    w.provider.turns = [
        [("fs.delete", {"path": "build.mjs"})],
        [("fs.write_new", {"path": "build.mjs", "content": BROKEN_BUILD})],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Build.", "changed_files": ["build.mjs"]},
            )
        ],
    ]
    assert await w.execute("broken") is Outcome.FAILED
    broken = await w.task("broken")
    assert broken.last_error is not None
    [gate] = broken.last_error["gates"]
    assert (gate["gate_type"], gate["status"]) == ("runtime", "fail")
    assert gate["blockers"][0]["id"] == "runtime-build"
    assert "cannot compile server.mjs" in gate["blockers"][0]["excerpt"]


MIGRATE = """import { appendFileSync } from "node:fs";

const url = process.env.DATABASE_URL ?? "";
if (!url.startsWith("postgresql://app:pw@db:5432/d_")) {
  console.error("no database: " + url);
  process.exit(1);
}
appendFileSync("migrate.log", "deploy ");
"""


async def test_node_migrations_without_a_downgrade_are_applied_twice(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate's handling of a tool like Prisma: no downgrade, no SQLite stand-in. The tool
    itself is a plain Node script here, so nothing has to be installed."""

    def migration(self: NodeAdapter, root: Path) -> Migration | None:
        if not (root / "migrate.mjs").is_file():
            return None
        return Migration(up=["node", "migrate.mjs"], down_one=None, tool="prisma", sqlite=False)

    monkeypatch.setattr(NodeAdapter, "migration", migration)
    w = world
    gates_on(w)  # the local backend: no database service
    owned = ["package.json", "server.mjs", "migrate.mjs"]
    await plan(
        w,
        task("api", owned_paths=owned, gates=["db_migration", "backend_start"]),
        task("again", owned_paths=["notes.md"], gates=["db_migration"], depends_on=["api"]),
    )
    files = {**FILES, "migrate.mjs": MIGRATE}
    turns: list[Any] = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        [
            (
                "task.report",
                {"status": "completed", "summary": "API.", "changed_files": sorted(files)},
            )
        ],
    ]
    w.provider.turns = turns
    assert await w.execute("api") is Outcome.REPORTED, (await w.task("api")).last_error
    rows = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, cardinality(evidence_exec_ids), result "
        "FROM quality_gate_results ORDER BY created_at",
    )
    # Nothing ran against a stand-in database, and the gate says why; the server still starts.
    assert [tuple(r[:3]) for r in rows] == [
        ("db_migration", "not_run", 0),
        ("backend_start", "pass", 1),
    ]
    assert "need a database service" in rows[0][3]["reason"]

    # With a database service: applied, then applied again, with the database's URL.
    await w.tick()
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, WithDatabase()), probe_timeout_s=60
    )
    w.provider.turns = [
        [("fs.write_new", {"path": "notes.md", "content": "Migrations run at deploy."})],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Notes.", "changed_files": ["notes.md"]},
            )
        ],
    ]
    assert await w.execute("again") is Outcome.REPORTED, (await w.task("again")).last_error
    rows = await owner_sql(
        w.owner_url,
        "SELECT status, cardinality(evidence_exec_ids), result -> 'metrics' "
        "FROM quality_gate_results WHERE gate_type = 'db_migration' ORDER BY created_at",
    )
    assert tuple(rows[-1]) == (
        "pass",
        2,
        {
            "tool": "prisma",
            "database": "postgres",
            "upgrade": "ok",
            "downgrade": "unsupported",
            "reapply": "ok",
        },
    )
