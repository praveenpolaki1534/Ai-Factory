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
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from sandbox_runner.engine import DockerCli
from sandbox_runner.manager import NotFound, SandboxManager
from sandbox_runner.settings import Environment, SandboxRuntime, Settings
from sandbox_runner.spec import (
    CreateSandbox,
    DatabaseRequest,
    ExecRequest,
    ServiceRequest,
    SnapshotRequest,
    container_name,
    database_container,
    sandbox_network,
)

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


@pytest.fixture(autouse=True)
def _remove_cache_volumes(docker: str) -> Iterator[None]:
    """The dependency cache volumes a test's organisations got (each test has its own)."""
    listed = [docker, "volume", "ls", "--quiet", "--filter", "label=aifp.cache"]
    before = set(subprocess.run(listed, capture_output=True, check=True).stdout.decode().split())
    yield
    after = set(subprocess.run(listed, capture_output=True, check=True).stdout.decode().split())
    for volume in sorted(after - before):
        subprocess.run([docker, "volume", "rm", volume], capture_output=True, check=False)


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
        # The organisation's dependency cache is the sandbox user's, and the package tools
        # are pointed at it.
        status, code, output = await run(
            "sh",
            "-c",
            'mkdir -p "$PIP_CACHE_DIR" && touch "$PIP_CACHE_DIR/x" && echo "$npm_config_cache"',
        )
        assert (status, code, output.strip()) == ("exited", 0, "/cache/npm")
        assert any(m.get("Name") == f"aifp-cache-{spec.org_id.hex}" for m in info["Mounts"])
        # No network: nothing resolves, nothing connects.
        status, code, _ = await run("curl", "-s", "--max-time", "3", "https://pypi.org")
        assert status == "exited"
        assert code != 0
        # A command over its time limit is ended, with everything it started.
        status, code, _ = await run("sh", "-c", "sleep 30 & sleep 30", timeout_s=2)
        assert (status, code) == ("timed_out", None)
        # The image has no procps, so the processes are counted from /proc.
        count = 'n=0; for f in /proc/[0-9]*/comm; do read c < "$f" 2>/dev/null || continue; '
        count += '[ "$c" = sleep ] && n=$((n+1)); done; echo $n'
        status, _, output = await run("sh", "-c", count)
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


PROXY_IMAGE = "ubuntu/squid:6.6-24.04_beta"
PROXY_CONFIG = Path(__file__).resolve().parents[2] / "deploy" / "egress-proxy"


def _docker(binary: str, *args: str, check: bool = True) -> str:
    done = subprocess.run([binary, *args], capture_output=True, timeout=120, check=check)
    return done.stdout.decode()


async def test_egress_reaches_only_allowed_registries(docker: str, tmp_path: Path) -> None:
    """08 §C8, 09 SC-32 against the real proxy: an exec with an egress profile reaches PyPI
    through Squid and nothing else; without one, and afterwards, the sandbox has no network.
    Needs the Squid image and Internet access."""
    if subprocess.run([docker, "image", "inspect", PROXY_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {PROXY_IMAGE} image")
    tag = uuid4().hex[:8]
    network, proxy = f"aifp-egress-test-{tag}", f"aifp-proxy-test-{tag}"
    workspace = tmp_path / "org" / "project"
    workspace.mkdir(parents=True)
    workspace.chmod(0o777)
    settings = Settings(
        env=Environment.LOCAL,
        sandbox_runtime=SandboxRuntime.RUNC,
        workspace_root=tmp_path,
        egress_network=network,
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
    created = False
    try:
        _docker(docker, "network", "create", "--internal", network)
        _docker(
            docker,
            "run",
            "--detach",
            "--name",
            proxy,
            "--network",
            network,
            "--network-alias",
            "egress-proxy",
            "--volume",
            f"{PROXY_CONFIG / 'squid.conf'}:/etc/squid/squid.conf:ro",
            "--volume",
            f"{PROXY_CONFIG / 'conf.d'}:/etc/squid/conf.d:ro",
            PROXY_IMAGE,
        )
        _docker(docker, "network", "connect", "bridge", proxy)  # the proxy's way out
        await manager.create(spec)
        created = True

        async def curl(url: str, profile: str | None) -> tuple[int | None, str]:
            request = ExecRequest(
                exec_id=uuid4(),
                argv=[
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "--max-time",
                    "20",
                    url,
                ],
                timeout_s=40,
                egress_profile=profile,
            )
            state = manager.start_exec(spec.sandbox_id, request)
            await asyncio.wait_for(state.done.wait(), 80)
            return state.exit_code, state.stdout.decode().strip()

        def networks() -> list[str]:
            info = _inspect(docker, container_name(spec.sandbox_id))
            return sorted(info["NetworkSettings"]["Networks"])

        assert (await curl("https://pypi.org/simple/pip/", None))[0] != 0  # no network at all
        answered: tuple[int | None, str] = (None, "")
        for _ in range(20):  # Squid needs a moment to listen
            answered = await curl("https://pypi.org/simple/pip/", "pypi")
            if answered[0] == 0:
                break
            await asyncio.sleep(1)
        assert answered == (0, "200")
        # A host outside the allowlist is refused by the proxy; plain HTTP is refused too.
        code, _ = await curl("https://example.com/", "pypi")
        assert code != 0
        code, status = await curl("http://pypi.org/simple/pip/", "pypi")
        assert status == "403"
        assert networks() == ["none"]  # back to no network after every exec
        assert (await curl("https://pypi.org/simple/pip/", None))[0] != 0
        log = _docker(docker, "logs", proxy)
        assert "CONNECT pypi.org:443" in log
        assert "TCP_DENIED" in log
    finally:
        if created:
            await manager.destroy(spec.sandbox_id)
        _docker(docker, "rm", "--force", proxy, check=False)
        _docker(docker, "network", "rm", network, check=False)


DB_IMAGE = "postgres:16-alpine"
QUERY = (
    "import os, psycopg\n"
    "with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as c:\n"
    "    c.execute('create table if not exists t (id int)')\n"
    "    c.execute('insert into t values (1)')\n"
    "    print(c.execute('select current_database(), count(*) from t').fetchone())\n"
)


async def test_database_sidecar_is_private_to_its_sandbox(docker: str, tmp_path: Path) -> None:
    """08 §C5 against a real engine: the sandbox reaches a hardened PostgreSQL under ``db``,
    each request is an empty database, nothing else is reachable, and everything is removed."""
    if subprocess.run([docker, "image", "inspect", DB_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {DB_IMAGE} image")
    workspace = tmp_path / "org" / "project"
    workspace.mkdir(parents=True)
    workspace.chmod(0o777)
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
    sidecar, network = database_container(spec.sandbox_id), sandbox_network(spec.sandbox_id)
    try:

        async def query(url: str) -> tuple[int | None, str]:
            request = ExecRequest(
                exec_id=uuid4(),
                argv=["python", "-c", QUERY],
                env={"DATABASE_URL": url},
                timeout_s=60,
            )
            state = manager.start_exec(spec.sandbox_id, request)
            await asyncio.wait_for(state.done.wait(), 100)
            return state.exit_code, (state.stdout + state.stderr).decode().strip()

        first, first_name, new = await manager.create_database(
            spec.sandbox_id, DatabaseRequest(database_id=uuid4())
        )
        assert new
        info = _inspect(docker, sidecar)
        host, config = info["HostConfig"], info["Config"]
        assert config["User"] == "70:70"
        assert host["ReadonlyRootfs"] is True
        assert host["CapDrop"] == ["ALL"]
        assert "no-new-privileges:true" in host["SecurityOpt"]
        assert host["Privileged"] is False
        assert host["Memory"] == 512 * 1024 * 1024
        assert not host["PortBindings"]
        assert sorted(info["NetworkSettings"]["Networks"]) == [network]
        sandbox = _inspect(docker, container_name(spec.sandbox_id))
        assert sorted(sandbox["NetworkSettings"]["Networks"]) == [network]
        net = json.loads(_docker(docker, "network", "inspect", network))[0]
        assert net["Internal"] is True

        assert await query(first.url(first_name)) == (0, f"('{first_name}', 1)")
        # A second request is another, empty database in the same server.
        _, second_name, _ = await manager.create_database(
            spec.sandbox_id, DatabaseRequest(database_id=uuid4())
        )
        assert second_name != first_name
        assert await query(first.url(second_name)) == (0, f"('{second_name}', 1)")
        assert await query(first.url(first_name)) == (0, f"('{first_name}', 2)")
        # A wrong password is refused, and the sandbox still has no way out.
        code, _ = await query(first.url(first_name).replace(first.password, "wrong"))
        assert code != 0
        request = ExecRequest(
            exec_id=uuid4(), argv=["curl", "-s", "--max-time", "3", "https://pypi.org"]
        )
        state = manager.start_exec(spec.sandbox_id, request)
        await asyncio.wait_for(state.done.wait(), 60)
        assert state.exit_code != 0
    finally:
        await manager.destroy(spec.sandbox_id)
    names = _docker(docker, "ps", "--all", "--format", "{{.Names}}")
    assert sidecar not in names
    assert container_name(spec.sandbox_id) not in names
    assert network not in _docker(docker, "network", "ls", "--format", "{{.Name}}")


SEED = (
    "import os, psycopg\n"
    "with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as c:\n"
    "    c.execute('create table users (id serial primary key, email text, born date)')\n"
    "    c.execute(\"insert into users (email, born) values ('b@x.test', '2001-02-03'), \"\n"
    "              \"('a@x.test', null), ('c@x.test', null)\")\n"
    '    c.execute(\'create table "odd ""name" (label text, n numeric(8,2))\')\n'
    '    c.execute("insert into \\"odd \\"\\"name\\" values (\'z\', 1.50), (\'y\', 2)")\n'
)


async def test_a_database_is_read_back_without_being_changed(docker: str, tmp_path: Path) -> None:
    """15 §5.6/§5.8: the seeded rows of a sandbox database, read through the sidecar's own
    psql: ordered by primary key (or by the whole row), bounded per table, read-only."""
    if subprocess.run([docker, "image", "inspect", DB_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {DB_IMAGE} image")
    workspace = tmp_path / "org" / "project"
    workspace.mkdir(parents=True)
    workspace.chmod(0o777)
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
        database_id = uuid4()
        state, name, _ = await manager.create_database(
            spec.sandbox_id, DatabaseRequest(database_id=database_id)
        )
        request = ExecRequest(
            exec_id=uuid4(),
            argv=["python", "-c", SEED],
            env={"DATABASE_URL": state.url(name)},
            timeout_s=60,
        )
        seeded = manager.start_exec(spec.sandbox_id, request)
        await asyncio.wait_for(seeded.done.wait(), 100)
        assert seeded.exit_code == 0, (seeded.stdout + seeded.stderr).decode()

        tables = await manager.snapshot_database(
            spec.sandbox_id, database_id, SnapshotRequest(max_rows=2)
        )
        assert tables == [
            {
                "table": 'odd "name',
                "columns": ["label", "n"],
                "key": [],
                "total": 2,
                "rows": [{"label": "y", "n": 2}, {"label": "z", "n": 1.50}],
                "truncated": False,
            },
            {
                "table": "users",
                "columns": ["id", "email", "born"],
                "key": ["id"],
                "total": 3,
                "rows": [
                    {"id": 1, "email": "b@x.test", "born": "2001-02-03"},
                    {"id": 2, "email": "a@x.test", "born": None},
                ],
                "truncated": True,
            },
        ]
        again = await manager.snapshot_database(
            spec.sandbox_id, database_id, SnapshotRequest(max_rows=10)
        )
        assert [t["total"] for t in again] == [2, 3]
        with pytest.raises(NotFound):
            await manager.snapshot_database(spec.sandbox_id, uuid4(), SnapshotRequest())
    finally:
        await manager.destroy(spec.sandbox_id)
