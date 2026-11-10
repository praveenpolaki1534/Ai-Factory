"""The runner against a real Docker engine (roadmap M1 exit criterion 5: hardening verified by
an automated container-inspect test). Skipped where Docker is not available.

Needs the ``aifp/sbx-python312:latest`` image (``platform/sandbox-images/python312``)::

    uv run pytest -m docker
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from sandbox_runner.engine import DockerCli
from sandbox_runner.manager import SandboxManager
from sandbox_runner.settings import Environment, SandboxRuntime, Settings
from sandbox_runner.spec import CreateSandbox, ExecRequest, ServiceRequest, container_name

IMAGE = "aifp/sbx-python312:latest"
pytestmark = pytest.mark.docker


def _docker_ready() -> bool:
    binary = shutil.which("docker")
    if binary is None:
        return False
    try:
        engine = subprocess.run(
            [binary, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        image = subprocess.run(
            [binary, "image", "inspect", IMAGE], capture_output=True, timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return engine.returncode == 0 and image.returncode == 0


@pytest.fixture(scope="module")
def docker() -> str:
    if not _docker_ready():
        pytest.skip(f"needs a Docker engine and the {IMAGE} image")
    return shutil.which("docker") or "docker"


def _inspect(binary: str, name: str) -> dict[str, Any]:
    out = subprocess.run(
        [binary, "inspect", name], capture_output=True, timeout=30, check=True
    ).stdout
    found: dict[str, Any] = json.loads(out)[0]
    return found


async def test_container_is_hardened_and_runs_commands(docker: str, tmp_path: Path) -> None:
    workspace = tmp_path / "org" / "project"
    workspace.mkdir(parents=True)
    workspace.chmod(0o777)
    (workspace / "app.py").write_text("print('hello from the sandbox')\n", encoding="utf-8")
    settings = Settings(
        env=Environment.LOCAL, sandbox_runtime=SandboxRuntime.RUNC, workspace_root=tmp_path
    )
    manager = SandboxManager(DockerCli(docker), settings)
    spec = CreateSandbox(
        sandbox_id=uuid4(),
        org_id=uuid4(),
        project_id=uuid4(),
        kind="gate",
        image="python312",
        workspace_path="org/project",
    )
    await manager.create(spec)
    try:
        info = _inspect(docker, container_name(spec.sandbox_id))
        host, config = info["HostConfig"], info["Config"]
        # 09 SC-28, verified on the running container.
        assert config["User"] == "10001:10001"
        assert host["ReadonlyRootfs"] is True
        assert host["CapDrop"] == ["ALL"]
        assert "no-new-privileges:true" in host["SecurityOpt"]
        assert host["NetworkMode"] == "none"
        assert host["Privileged"] is False
        assert host["PidsLimit"] == 512
        assert host["Memory"] == host["MemorySwap"] == 4096 * 1024 * 1024
        assert host["NanoCpus"] == 2_000_000_000
        assert host["Init"] is True
        assert host["IpcMode"] == "private"
        assert not any("docker.sock" in str(m) for m in info.get("Mounts", []))

        async def run(*argv: str, timeout_s: int = 60) -> tuple[str, int | None, str]:
            state = manager.start_exec(
                spec.sandbox_id, ExecRequest(exec_id=uuid4(), argv=list(argv), timeout_s=timeout_s)
            )
            await asyncio.wait_for(state.done.wait(), timeout_s + 40)
            return state.status, state.exit_code, (state.stdout + state.stderr).decode()

        assert await run("python", "app.py") == ("exited", 0, "hello from the sandbox\n")
        status, code, output = await run("id", "-u")
        assert (status, code, output.strip()) == ("exited", 0, "10001")
        # The root filesystem is read-only; the workspace and /tmp are writable.
        status, code, _ = await run("sh", "-c", "touch /etc/x")
        assert (status, code) == ("exited", 1)
        assert (await run("sh", "-c", "touch /workspace/made && touch /tmp/made"))[:2] == (
            "exited",
            0,
        )
        assert (workspace / "made").exists()
        # No network: nothing resolves, nothing connects.
        status, code, _ = await run("curl", "-s", "--max-time", "3", "https://pypi.org")
        assert status == "exited"
        assert code != 0
        # A command over its time limit is ended, with everything it started.
        status, code, _ = await run("sh", "-c", "sleep 30 & sleep 30", timeout_s=2)
        assert (status, code) == ("timed_out", None)
        status, _, output = await run("sh", "-c", "pgrep -c sleep || true")
        assert output.strip() == "1"  # only the container's own `sleep infinity`

        service = ServiceRequest(
            service_id=uuid4(),
            name="web",
            argv=["python", "-m", "http.server", "8000", "--bind", "127.0.0.1"],
            port=8000,
        )
        await manager.start_service(spec.sandbox_id, service)
        answered = None
        for _ in range(40):
            answered = await manager.probe(spec.sandbox_id, service.service_id, "/", 2)
            if answered is not None:
                break
            await asyncio.sleep(0.5)
        assert answered == 200
        state, log = await manager.stop_service(spec.sandbox_id, service.service_id)
        assert state.stopped
        assert "GET /" in log
    finally:
        await manager.destroy(spec.sandbox_id)
    names = subprocess.run(  # noqa: ASYNC221
        [docker, "ps", "--all", "--format", "{{.Names}}"], capture_output=True, check=True
    ).stdout.decode()
    assert container_name(spec.sandbox_id) not in names
