"""``e2e.run`` through the real runtime, ToolGateway and the ``e2e_tests`` gate's machinery
(aifp.tools.e2e_tools, GateRunner.e2e_for_tool): a debugging agent reproduces a failing story,
fixes the code, confirms the fix and runs every test; a run that cannot start is a tool error.

The development machine has no container runner or browser image, so the sandbox is a test
double declared isolated: the web app's build writes ``dist/``, the backend "starts" and answers,
and the browser harness is a small stand-in that loads the test files exactly as the runner's
harness does (module per file, every ``test_*`` function, ``step``) and writes ``results.json``
and a screenshot per failing test. No real model is called.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.sandbox.client import ExecResult, LocalProcessSandbox, ServiceHandle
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
from tests.integration.test_code_index import commit

PACKAGE = json.dumps(
    {"name": "web", "private": True, "scripts": {"build": "vite build"},
     "devDependencies": {"vite": "^5.0.0", "react": "^18.0.0"}}
)  # fmt: skip
ORDER = '''"""REQ-0003 Place an order"""
import pathlib

STORY = "REQ-0003"


def test_place_an_order(page, app, step):
    step("AC-0003.1 In the cart")
    step("AC-0003.2 The order is placed")
    assert pathlib.Path("app/fixed.py").is_file(), (
        "Locator expected to be visible: get_by_text('Order placed')"
    )


def test_list_orders(step):
    step("AC-0003.3 The orders are listed")
'''
SIGN_IN = '''"""REQ-0001 Sign in"""
STORY = "REQ-0001"


def test_sign_in(page, app, step):
    step("AC-0001.1 Signed in")
'''
FILES: dict[str, str | None] = {
    "app/main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
    "frontend/package.json": PACKAGE,
    "e2e/test_req_0003.py": ORDER,
    "e2e/test_req_0001.py": SIGN_IN,
}
# The runner's harness, reduced: the same loading and calling, no browser.
HARNESS = r"""
import importlib.util, inspect, json, pathlib, sys, traceback
tests_dir, out = sys.argv[1], pathlib.Path(sys.argv[2])
sys.path.insert(0, ".")
results = []
for n, path in enumerate(sorted(pathlib.Path(tests_dir).glob("test_*.py"))):
    spec = importlib.util.spec_from_file_location("aifp_e2e_%03d" % n, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    story = str(getattr(module, "STORY", "") or "")
    for name, fn in [(k, v) for k, v in vars(module).items()
                     if k.startswith("test_") and inspect.isfunction(v)]:
        steps = []

        def step(text, steps=steps):
            if steps:
                steps[-1]["ok"] = True
            steps.append({"text": text, "ok": None, "shot": None})

        entry = {"file": str(path), "test": name, "story": story, "title": name}
        wanted = inspect.signature(fn).parameters
        try:
            fn(**{k: v for k, v in (("page", None), ("app", None), ("step", step)) if k in wanted})
            entry["status"], entry["error"] = "pass", None
        except Exception as exc:
            entry["status"], entry["error"] = "fail", "%s: %s" % (type(exc).__name__, exc)
            entry["trace"] = traceback.format_exc()
        if steps:
            steps[-1]["ok"] = entry["status"] == "pass"
            shot = "%03d-%02d.png" % (n, len(steps))
            (out / shot).write_bytes(b"PNG")
            steps[-1]["shot"] = shot
        entry["steps"] = steps
        entry["console_errors"] = [] if entry["status"] == "pass" else ["GET /api/orders 500"]
        results.append(entry)
(out / "results.json").write_text(json.dumps(results), encoding="utf-8")
"""


class BrowserSandbox(LocalProcessSandbox):
    """Declared isolated; builds, starts and tests without containers (see the docstring)."""

    host = "test-browser"
    isolated = True

    def __init__(self) -> None:
        self.tests_dirs: list[str] = []
        self.config_env: list[dict[str, str]] = []
        self.no_browser = False
        self.broken_build = False

    async def exec(self, workdir: Path, argv: list[str], **kwargs: Any) -> ExecResult:
        if kwargs.get("cwd") == "frontend":  # the web app's build
            if self.broken_build:
                return ExecResult("exited", 2, "", "src/App.tsx(3,1): error TS1005", 40)
            (workdir / "frontend" / "dist").mkdir(parents=True, exist_ok=True)
            (workdir / "frontend" / "dist" / "index.html").write_text("<div id=root>")
            return ExecResult("exited", 0, "built in 1s", "", 40)
        return ExecResult("exited", 0, "", "", 5)

    async def start_service(
        self, workdir: Path, name: str, argv: list[str], *, port: int, **kwargs: Any
    ) -> ServiceHandle:
        self.config_env.append(dict(kwargs.get("config_env") or {}))
        return ServiceHandle(name=name, port=port)

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        return 200

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        return None

    async def stop_service(self, handle: ServiceHandle) -> str:
        return "INFO: Uvicorn running\nERROR: POST /api/orders 500 Internal Server Error\n"

    async def e2e(self, workdir: Path, image: str | None, **kwargs: Any) -> dict[str, Any] | None:
        if self.no_browser:
            return None
        self.tests_dirs.append(kwargs["tests_dir"])
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", HARNESS, kwargs["tests_dir"], kwargs["out_dir"],
            cwd=str(workdir), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        _, err = await process.communicate()
        return {"exit_code": process.returncode, "timed_out": False,
                "output_tail": err.decode()[-4000:]}  # fmt: skip


@pytest.fixture
def objects() -> Iterator[LocalObjectStore]:
    root = Path(tempfile.mkdtemp(prefix="aifp-obj-"))
    try:
        yield LocalObjectStore(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


async def tool_results(w: World) -> list[tuple[str, bool, dict[str, Any]]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT tool_name, is_error, content FROM agent_messages WHERE type = 'tool_result' "
        "AND tool_name = 'e2e.run' ORDER BY seq",
    )
    return [(r[0], r[1], json.loads(r[2]) if isinstance(r[2], str) else r[2]) for r in rows]


def debug_task(key: str) -> dict[str, Any]:
    return task(key, role="debugging", task_type="debug_failure", owned_paths=["app/**"])


async def test_the_debugger_reproduces_a_story_and_confirms_its_fix(
    world: World,  # noqa: F811
    objects: LocalObjectStore,
) -> None:
    w = world
    sandbox = BrowserSandbox()
    w.executor.runtime.sandboxes = SandboxService(w.sessions, sandbox)
    w.executor.runtime.object_store = objects
    await commit(w, 1, FILES)
    await plan(w, debug_task("debug-final-1"))
    failing = {"files": ["e2e/test_req_0003.py"], "tests": ["test_place_an_order"]}
    w.provider.turns = [
        [("e2e.run", failing)],  # reproduce
        [("fs.write_new", {"path": "app/fixed.py", "content": "FIXED = True\n"})],
        [("e2e.run", failing)],  # confirm
        [("e2e.run", {})],  # every story still passes
        [("e2e.run", {"files": ["e2e/test_req_0009.py"]})],  # no such file
        [("task.report", {"status": "completed", "summary": "Fixed the order story.",
                          "changed_files": ["app/fixed.py"]})],
    ]  # fmt: skip
    assert await w.execute("debug-final-1") is Outcome.REPORTED
    offered = {t.name for t in w.provider.requests[0].tools or ()}
    assert {"e2e.run", "exec.run"} <= offered

    reproduced, confirmed, everything, missing = [r for _, _, r in await tool_results(w)]
    assert reproduced["status"] == "failed"
    [test] = reproduced["tests"]
    assert (test["file"], test["test"], test["story"]) == (
        "e2e/test_req_0003.py", "test_place_an_order", "REQ-0003",
    )  # fmt: skip  # the project's file, not the selection's
    assert test["failed_step"] == "AC-0003.2 The order is placed"
    assert "get_by_text('Order placed')" in test["error"]
    assert "Traceback" in test["excerpt"]
    assert test["console_errors"] == ["GET /api/orders 500"]
    assert test["screenshot"].startswith(f"objects/{w.org}/{w.project}/e2e-runs/")
    assert await objects.read_head(test["screenshot"], 3) == b"PNG"
    assert "POST /api/orders 500" in reproduced["server_log"]

    assert (confirmed["status"], confirmed["passed"], confirmed["failed"]) == ("passed", 1, 0)
    assert (everything["status"], everything["tests_run"]) == ("passed", 3)
    assert missing["error"] == "not_found"
    assert missing["available"] == ["e2e/test_req_0001.py", "e2e/test_req_0003.py"]

    # Narrowed runs ran from a selection folder; the full run from e2e/ itself.
    assert [d.startswith(".aifp-e2e-only-") for d in sandbox.tests_dirs] == [True, True, False]
    # The app ran as the gate runs it: serving the build, with the tests' administrator.
    assert all(c["FRONTEND_DIST"] == "frontend/dist" for c in sandbox.config_env)
    assert all(c["ADMIN_EMAIL"] == "e2e-admin@example.test" for c in sandbox.config_env)
    # Recorded as the agent's commands, not as a gate's; and the attempt's one sandbox.
    rows = await owner_sql(
        w.owner_url,
        "SELECT DISTINCT origin, gate_type, agent_execution_id IS NOT NULL FROM sandbox_execs",
    )
    assert [tuple(r) for r in rows] == [("agent_tool", None, True)]
    sandboxes = await owner_sql(w.owner_url, "SELECT status FROM sandbox_environments")
    assert [r[0] for r in sandboxes] == ["destroyed"]  # closed with the attempt
    # Nothing a run made (the build, the results, the selection) stayed in the work tree: the
    # report's changed_files had to equal the attempt's diff for the task to report.


async def test_a_run_that_cannot_start_is_a_tool_error(world: World) -> None:  # noqa: F811
    w = world
    sandbox = BrowserSandbox()
    w.executor.runtime.sandboxes = SandboxService(w.sessions, sandbox)
    await commit(w, 1, FILES)
    await plan(w, debug_task("debug-final-2"))

    def no_browser(_req: Any) -> list[tuple[str, dict[str, Any]]]:
        sandbox.no_browser = True
        return [("e2e.run", {})]

    def broken_build(_req: Any) -> list[tuple[str, dict[str, Any]]]:
        sandbox.no_browser, sandbox.broken_build = False, True
        return [("e2e.run", {"tests": ["test_sign_in"]})]

    w.provider.turns = [
        no_browser,
        broken_build,
        [("e2e.run", {"tests": ["test_nope"]})],
        [("task.report", {"status": "completed", "summary": "Could not run the tests.",
                          "changed_files": []})],
    ]  # fmt: skip
    assert await w.execute("debug-final-2") is Outcome.REPORTED
    calls = await tool_results(w)
    assert [is_error for _, is_error, _ in calls] == [True, True, True]
    (_, _, infra), (_, _, build), (_, _, unknown) = calls
    assert infra["error"] == "unavailable"
    assert "browser image" in infra["message"]
    assert build["error"] == "not_run"
    assert "the web app did not build" in build["message"]
    assert "TS1005" in build["problems"][0]["excerpt"]
    assert unknown["error"] == "not_found"
    assert "e2e/test_req_0003.py::test_place_an_order" in unknown["available"]
