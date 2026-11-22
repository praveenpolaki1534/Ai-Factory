"""``browser.check`` for real (GateRunner.browser_for_tool): the starter kit copied without a
model, installed through the allowlisting proxy, built and served in the sandbox, and looked at by
the runner's browser companion: signed in as the seeded administrator, the screen read as an
outline with references, a picture taken, and a phone-width look.

Needs what ``test_e2e_on_runner.py`` needs; skipped otherwise.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aifp.adapters import kits
from aifp.agents.planner import kit_plan
from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import GateRunner
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService
from aifp.tools import browser_tools
from aifp.tools.exec_tools import ExecAccess
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.integration.test_gates_on_runner import (  # noqa: F401 - fixtures
    NODE_IMAGE,
    SECRET,
    egress_network,
    runner,
)

PLAYWRIGHT_IMAGE = "aifp/sbx-playwright:latest"
PNG = b"\x89PNG\r\n\x1a\n"


async def test_an_agent_looks_at_the_kits_screens_in_a_browser(
    world: World,  # noqa: F811
    runner: str,  # noqa: F811
    egress_network: str | None,  # noqa: F811
    tmp_path: Path,
) -> None:
    docker = shutil.which("docker") or "docker"
    if egress_network is None:
        pytest.skip("needs the egress proxy image")
    for image in (NODE_IMAGE, PLAYWRIGHT_IMAGE):
        if subprocess.run([docker, "image", "inspect", image], capture_output=True).returncode:  # noqa: ASYNC221
            pytest.skip(f"needs the {image} image")
    w = world
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    planned = kit_plan(kit, kits.variables("Academy LMS", "Learn anything.", ["Student"]))
    await plan(
        w,
        task(
            "starter-kit",
            role="integrator",
            task_type="scaffold",
            owned_paths=list(planned.owned),
            gates=[],
            kit={"key": planned.key, "values": dict(planned.values)},
        ),
    )
    assert await w.execute("starter-kit") is Outcome.REPORTED

    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root, egress=True)
    sandboxes = SandboxService(w.sessions, client)
    store = LocalObjectStore(tmp_path / "objects")
    gates = GateRunner(w.sessions, sandboxes, probe_timeout_s=120, store=store)
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    # What the agent runtime gives a task's tools: the attempt's own sandbox, opened on the first
    # call, with the project's dependencies installed before the application is built.
    access = ExecAccess(
        sandboxes=sandboxes,
        store=store,
        organization_id=w.org,
        project_id=w.project,
        run_id=w.run_id,
        task_id=None,
        agent_execution_id=None,
        workdir=tree,
        browser=gates.browser_for_tool,
    )
    try:
        signed_out, _ = await browser_tools.check(
            access,
            {"steps": [{"action": "open", "path": "/login"}, {"action": "snapshot"}]},
        )
        assert signed_out["status"] == "ok", signed_out
        outline = str(signed_out)
        # The labels the story tests sign in by, each with a reference to act on.
        assert 'textbox \\"Email\\" [ref=' in outline or 'textbox "Email" [ref=' in outline, outline
        assert 'button "Sign in" [ref=' in outline or 'button \\"Sign in\\" [ref=' in outline

        signed_in, shot = await browser_tools.check(
            access,
            {
                "steps": [
                    {"action": "open", "path": "/"},
                    {"action": "snapshot"},
                    {"action": "screenshot"},
                ],
                "viewport": "phone",
                "sign_in": True,
            },
        )
        assert signed_in["status"] == "ok", signed_in
        assert signed_in["signed_in"] is True
        assert "/login" not in signed_in["url"]  # the seeded administrator is in
        assert shot is not None
        assert shot[:8] == PNG
        # The administrator's password is the platform's: it is in nothing an agent is given.
        assert "password" not in str(signed_in).lower().replace('textbox "password"', "")
    finally:
        await access.close()
        await client.aclose()
    assert not list(tree.glob(".aifp-browser-*"))  # nothing the look made is left in the tree
