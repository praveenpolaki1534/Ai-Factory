"""The sandbox-runner killed in the middle of a command, and restarted (E8.4; P10 slice 14).

A real runner (its own virtualenv) on a real Docker engine, with a runner id. The worker's client
opens a sandbox with a PostgreSQL sidecar and starts a long command; the runner process is then
killed outright. Without its runner the command is infrastructure trouble
(:class:`SandboxUnavailableError`), never a verdict on the code, and its containers keep running.

The runner is started again under the same id. Its first reaper pass removes what the killed
process started (the sandbox and the database, running and far from expiry), so nothing waits
for its four-hour expiry. The client's next command finds its sandbox lost, opens a new one
(counted in ``losses``) and runs; releasing it leaves no container of the project behind.

Skipped without Docker, the sandbox and PostgreSQL images or the runner's virtualenv::

    docker build -t aifp/sbx-python312:latest platform/sandbox-images/python312
    (cd platform/sandbox-runner && uv sync)
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.runner import RunnerSandbox
from tests.integration.test_gates_on_runner import (
    RUNNER_DIR,
    RUNNER_PYTHON,
    SECRET,
    _project_containers,
    _ready,
)

pytestmark = pytest.mark.docker


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start(root: Path, port: int, runner_id: str) -> subprocess.Popen[bytes]:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("AIFP_")},
        "AIFP_ENV": "local",
        "AIFP_SANDBOX_RUNTIME": "runc",
        "AIFP_WORKSPACE_ROOT": str(root),
        "AIFP_SANDBOX_RUNNER_KEYS": f"worker:{SECRET}",
        "AIFP_SANDBOX_RUNNER_ID": runner_id,
    }
    process = subprocess.Popen(
        [str(RUNNER_PYTHON), "-m", "uvicorn", "sandbox_runner.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=RUNNER_DIR, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )  # fmt: skip
    deadline = time.monotonic() + 30
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as answer:
                if answer.status == 200:
                    return process
        except OSError:
            if process.poll() is not None or time.monotonic() > deadline:
                process.kill()
                pytest.fail("the sandbox-runner did not start")
            time.sleep(0.3)


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()  # TerminateProcess on Windows, SIGKILL elsewhere: no shutdown at all
    process.wait(15)


@contextlib.contextmanager
def _cleanup(project: object) -> Iterator[None]:
    """Whatever the test leaves on the shared engine goes, whether it passes or not."""
    try:
        yield
    finally:
        docker = _ready()
        if docker is not None:
            for name in _project_containers(project):
                subprocess.run([docker, "rm", "--force", name], capture_output=True, check=False)


async def _containers_gone(project: object, timeout_s: float) -> list[str]:
    deadline = time.monotonic() + timeout_s
    while (left := _project_containers(project)) and time.monotonic() < deadline:  # noqa: ASYNC110 - polls Docker
        await asyncio.sleep(1)
    return left


async def test_a_runner_killed_mid_command_is_recovered(tmp_path: Path) -> None:
    if _ready() is None:
        pytest.skip("needs Docker, the sandbox and PostgreSQL images, and the runner's virtualenv")
    root = tmp_path / "workspaces"
    org, project = uuid4(), uuid4()
    workdir = root / str(org) / str(project) / "worktrees" / "_run-1"
    workdir.mkdir(parents=True)
    port, runner_id = _free_port(), f"chaos-{uuid4().hex[:8]}"
    url = f"http://127.0.0.1:{port}"

    with _cleanup(project):
        first = _start(root, port, runner_id)
        client = RunnerSandbox(url, key_id="worker", secret=SECRET, workspace_root=root)
        try:
            assert (await client.database(workdir)) is not None  # the sandbox and its sidecar
            running = asyncio.create_task(client.exec(workdir, ["sleep", "90"], timeout_s=120))
            await asyncio.sleep(3)  # the command is running in the sandbox
            assert not running.done()
            assert len(_project_containers(project)) == 2

            # Killed outright: the command is infrastructure trouble, and its containers stay.
            _stop(first)
            with pytest.raises(SandboxUnavailableError):
                await asyncio.wait_for(running, 60)
            assert len(_project_containers(project)) == 2

            # The same runner again: its first reaper pass removes the killed process's
            # sandbox and database, running and hours from expiry.
            second = _start(root, port, runner_id)
            try:
                assert await _containers_gone(project, 60) == []

                # The client's next command finds its sandbox lost and runs in a new one.
                done = await client.exec(workdir, ["echo", "after the restart"], timeout_s=60)
                assert (done.exit_code, done.stdout.strip()) == (0, "after the restart")
                assert client.losses(workdir) == 1
                assert len(_project_containers(project)) == 1
                await client.release(workdir)
                assert await _containers_gone(project, 30) == []
            finally:
                _stop(second)
        finally:
            _stop(first)
            await client.aclose()
