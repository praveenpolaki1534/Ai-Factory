"""The frontend gates (08 §B2): ``frontend_start`` and ``build`` for a React/Vite frontend in
``frontend/`` next to a FastAPI backend. Real git, PostgreSQL, Node and npm; a scripted model.

The frontend's scripts are plain Node programs, so nothing has to be installed: the test is
about the gates (the directory, the dev server probe, the build output), not about Vite.
Skipped where Node is not installed.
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
from tests.integration.test_gates_runtime import APP, gates_on

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("npm") is None, reason="needs Node and npm"
)

PACKAGE = json.dumps(
    {
        "name": "web",
        "private": True,
        "type": "module",
        "scripts": {"dev": "node dev.mjs", "build": "node build.mjs"},
        "devDependencies": {"vite": "^5.0.0", "react": "^18.0.0"},
    },
    indent=2,
)
DEV = """import http from "node:http";

const args = process.argv.slice(2);
const port = Number(args[args.indexOf("--port") + 1]);
const host = args[args.indexOf("--host") + 1];
http
  .createServer((request, response) => {
    response.writeHead(request.url === "/" ? 200 : 404, { "content-type": "text/html" });
    response.end("<div id=\\"root\\"></div>");
  })
  .listen(port, host);
"""
BUILD = """import fs from "node:fs";

fs.mkdirSync("dist/assets", { recursive: true });
fs.writeFileSync("dist/index.html", "<div id=\\"root\\"></div>");
fs.writeFileSync("dist/assets/app.js", "console.log(1);");
"""
BROKEN_BUILD = 'console.error("src/App.tsx(3,1): error TS1005");\nprocess.exit(2);\n'
FILES = {
    "frontend/package.json": PACKAGE,
    "frontend/dev.mjs": DEV,
    "frontend/build.mjs": BUILD,
}


def report(files: list[str]) -> list[tuple[str, dict[str, Any]]]:
    return [("task.report", {"status": "completed", "summary": "Web.", "changed_files": files})]


def web(key: str, **overrides: Any) -> dict[str, Any]:
    return task(
        key,
        role="frontend_dev",
        task_type="implement_frontend",
        owned_paths=["frontend/**"],
        gates=["frontend_start", "build"],
        **overrides,
    )


async def test_frontend_starts_and_builds_in_its_directory(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(
        w,
        task("api", owned_paths=["app/**"], gates=["compile", "frontend_start", "build"]),
        web("web", depends_on=["api"]),
        web("broken", depends_on=["web"]),
    )
    # A backend without a frontend: the frontend gates have nothing to run.
    w.provider.turns = [
        [
            ("fs.write_new", {"path": "app/__init__.py", "content": ""}),
            ("fs.write_new", {"path": "app/main.py", "content": APP}),
        ],
        report(["app/__init__.py", "app/main.py"]),
    ]
    assert await w.execute("api") is Outcome.REPORTED
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result ->> 'reason' FROM quality_gate_results "
        "ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", None),
        ("frontend_start", "not_run", "the project has no frontend"),
        ("build", "not_run", "the project has no frontend"),
    ]

    await w.tick()
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in FILES.items()],
        report(sorted(FILES)),
    ]
    assert await w.execute("web") is Outcome.REPORTED, (await w.task("web")).last_error
    rows = await owner_sql(
        w.owner_url,
        "SELECT g.gate_type, g.status, g.result -> 'metrics' FROM quality_gate_results g "
        "JOIN execution_tasks t ON t.id = g.task_id WHERE t.task_key = 'web' "
        "ORDER BY g.created_at",
    )
    assert [(r[0], r[1]) for r in rows] == [("frontend_start", "pass"), ("build", "pass")]
    assert rows[0][2] == {"probe": "/", "status_code": 200}
    assert rows[1][2] == {"dist_files": 2, "dist_bytes": 21 + 15}
    execs = await owner_sql(
        w.owner_url,
        "SELECT e.gate_type, e.cwd, e.status, e.argv[1:3] FROM sandbox_execs e "
        "JOIN execution_tasks t ON t.id = e.task_id WHERE t.task_key = 'web' "
        "ORDER BY e.started_at",
    )
    assert [tuple(e) for e in execs] == [
        ("frontend_start", "frontend", "killed", ["npm", "run", "dev"]),
        ("build", "frontend", "exited", ["npm", "run", "build"]),
    ]
    # The build output is measured and removed: it never reaches the repository.
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert (tree / "frontend" / "package.json").is_file()
    assert not (tree / "frontend" / "dist").exists()

    # A build that fails stops the attempt with the build's own output.
    await w.tick()
    w.provider.turns = [
        [("fs.delete", {"path": "frontend/build.mjs"})],
        [("fs.write_new", {"path": "frontend/build.mjs", "content": BROKEN_BUILD})],
        report(["frontend/build.mjs"]),
    ]
    outcome = await w.execute("broken")
    broken = await w.task("broken")
    assert outcome is Outcome.FAILED, broken.result
    assert broken.last_error is not None
    [gate] = broken.last_error["gates"]
    assert (gate["gate_type"], gate["status"]) == ("build", "fail")
    assert "TS1005" in gate["blockers"][0]["excerpt"]
