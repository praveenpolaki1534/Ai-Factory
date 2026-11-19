"""The ``e2e_tests`` gate for real (aifp.gates.e2e): the starter kit copied without a model, its
dependencies installed through the allowlisting proxy, its web app built in the Node image, its
backend started on PostgreSQL serving that build, and its end-to-end test of the sign-in story
run and recorded by the runner's browser companion, at a release's final checkpoint, which keeps
the recording as the phase's demo.

Needs what ``test_gates_on_runner.py`` needs, the Node and Playwright images, and the Internet
(PyPI and npm through the proxy); skipped otherwise.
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
from aifp.gates import e2e
from aifp.gates.runner import GateRunner
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService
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


async def test_the_kits_sign_in_story_runs_in_a_browser_and_is_recorded(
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
    store = LocalObjectStore(tmp_path / "objects")
    sandboxes = SandboxService(w.sessions, client)
    gates = GateRunner(w.sessions, sandboxes, probe_timeout_s=120, store=store)
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    head = await w.executor.workspace.rev_parse(tree, "HEAD")
    assert head is not None
    try:
        outcomes = await gates.run(
            organization_id=w.org,
            project_id=w.project,
            run_id=w.run_id,
            task_id=None,
            gates=["install", "compile", "e2e_tests"],
            workdir=tree,
            commit_sha=head,
            scope="final",  # the release's final checkpoint records the demo
        )
    finally:
        await client.aclose()
    by_gate = {o.gate_type: o for o in outcomes}
    story = by_gate["e2e_tests"]
    assert (by_gate["install"].status, by_gate["compile"].status) == ("pass", "pass"), outcomes
    assert story.status == "pass", (story.reason, story.blockers)
    assert story.metrics["tests"] == 1
    assert story.metrics["stories"] == ["Sign in"]
    assert story.metrics["demo"] is True

    demo = await e2e.stored_demo(store, w.org, w.project, w.run_id)
    assert demo is not None
    [clip] = demo["tests"]
    assert (clip["story"], clip["status"]) == ("Sign in", "pass")
    assert [s["ok"] for s in clip["steps"]] == [True, True, True]
    video = await store.read_head(e2e.demo_key(w.org, w.project, w.run_id, clip["video"]), 64)
    assert video[:4] == b"\x1a\x45\xdf\xa3"  # a WebM (EBML) file
    # Nothing the gate made is left in the work tree: no build, no results.
    assert not (tree / "frontend" / "dist").exists()
    assert not list(tree.glob(".aifp-e2e-*"))
