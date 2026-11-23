"""The runner without Docker: request signing, the hardened container arguments (09 SC-28), the
sandbox/exec/service API over an in-memory engine, limits and the reaper."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from sandbox_runner.app import create_app
from sandbox_runner.auth import AuthError, Verifier, sign
from sandbox_runner.engine import Completed, Container, EngineError
from sandbox_runner.manager import SandboxManager
from sandbox_runner.settings import Environment, SandboxRuntime, Settings
from sandbox_runner.spec import (
    CreateSandbox,
    ExecRequest,
    cache_volume,
    container_args,
    container_name,
    filter_env,
)

KEY = "k" * 40
ORG, PROJECT = uuid4(), uuid4()


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": Environment.LOCAL,
        "sandbox_runtime": SandboxRuntime.RUNC,
        "sandbox_runner_keys": SecretStr(f"worker:{KEY}"),
        "workspace_root": Path("/srv/workspaces"),
    }
    values.update(overrides)
    return Settings(**values)


def spec(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "sandbox_id": str(uuid4()),
        "org_id": str(ORG),
        "project_id": str(PROJECT),
        "kind": "gate",
        "image": "python312",
        "workspace_path": f"{ORG}/{PROJECT}/worktrees/_run-1",
    }
    values.update(overrides)
    return values


class FakeEngine:
    """Containers as names; execs answered by ``script`` (argv tail -> result) or exit 0."""

    def __init__(self) -> None:
        self.created: dict[str, list[str]] = {}
        self.networks: list[str] = []
        self.execs: list[tuple[str, list[str], str, dict[str, str], bool]] = []
        self.script: dict[str, Completed] = {}
        self.gate: asyncio.Event | None = None  # when set, execs of "block" wait for it
        self.labels: dict[str, dict[str, str]] = {}
        self.net_ops: list[tuple[str, str]] = []
        self.removed_networks: list[str] = []
        self.once: list[tuple[list[str], float]] = []
        self.volumes: dict[str, dict[str, str]] = {}
        # Cache volumes handed to the sandbox user (their one-off `chown`), apart from `once`.
        self.cache_inits: list[list[str]] = []
        self.cache_init_exit = 0

    async def run(self, args: list[str]) -> None:
        name = args[args.index("--name") + 1]
        if name in self.created:
            raise EngineError("docker run failed", "name in use")
        self.created[name] = args

    async def run_once(self, args: list[str], timeout_s: float) -> Completed:
        if "aifp.kind=cache-init" in args:
            self.cache_inits.append(args)
            return Completed(self.cache_init_exit, b"", b"chown: denied", 0, 13, False)
        self.once.append((args, timeout_s))
        return Completed(0, b"done" + bytes([10]), b"", 5, 0, False)

    async def remove(self, name: str) -> None:
        self.created.pop(name, None)
        self.labels.pop(name, None)

    async def containers(self) -> list[Container]:
        return [Container(n, True, self.labels.get(n, {})) for n in [*self.created, *self.labels]]

    async def ensure_network(self, name: str) -> None:
        self.networks.append(name)

    async def ensure_volume(self, name: str, labels: dict[str, str]) -> None:
        self.volumes.setdefault(name, labels)

    async def remove_network(self, name: str) -> None:
        self.removed_networks.append(name)
        if name in self.networks:
            self.networks.remove(name)

    async def list_networks(self) -> list[str]:
        return list(self.networks)

    async def network_connect(self, network: str, name: str) -> None:
        self.net_ops.append(("connect", network))

    async def network_disconnect(self, network: str, name: str) -> None:
        self.net_ops.append(("disconnect", network))

    async def exec(
        self,
        name: str,
        argv: list[str],
        *,
        workdir: str,
        env: dict[str, str],
        stdin: bytes | None = None,
        timeout_s: float,
        detach: bool = False,
    ) -> Completed:
        if name not in self.created:
            raise EngineError("docker exec failed", "no such container")
        self.execs.append((name, argv, workdir, env, detach))
        if argv[-1] == "block" and self.gate is not None:
            await self.gate.wait()
        for key, result in self.script.items():
            if key in argv:
                return result
        return Completed(0, b"ok\n", b"", 3, 0, False)


def signed(method: str, path: str, body: bytes = b"", *, key: str = KEY) -> dict[str, str]:
    timestamp, nonce = str(int(time.time())), secrets.token_hex(16)
    return {
        "X-AIFP-Key-Id": "worker",
        "X-AIFP-Timestamp": timestamp,
        "X-AIFP-Nonce": nonce,
        "X-AIFP-Signature": sign(key, timestamp, nonce, method, path, body),
    }


class Runner:
    def __init__(self, engine: FakeEngine, config: Settings | None = None) -> None:
        self.app = create_app(config or settings(), engine)
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://runner"
        )

    async def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        data = json.dumps(body).encode() if body is not None else b""
        headers = signed(method, path, data)
        if body is not None:
            headers["Content-Type"] = "application/json"
        return await self.http.request(method, path, content=data, headers=headers)


# --- signing ------------------------------------------------------------------------------------


def test_signature_checks() -> None:
    verifier = Verifier({"worker": KEY})
    now = 1_800_000_000.0
    ts, nonce = str(int(now)), "ab" * 16
    good = {
        "x-aifp-key-id": "worker",
        "x-aifp-timestamp": ts,
        "x-aifp-nonce": nonce,
        "x-aifp-signature": sign(KEY, ts, nonce, "POST", "/v1/sandboxes", b"{}"),
    }
    assert verifier.verify(good, "POST", "/v1/sandboxes", b"{}", now=now) == "worker"

    def reason(headers: dict[str, str], body: bytes = b"{}", at: float = now) -> str:
        with pytest.raises(AuthError) as caught:
            verifier.verify(headers, "POST", "/v1/sandboxes", body, now=at)
        return caught.value.reason

    assert reason(good) == "replayed"  # the same nonce twice
    fresh = {**good, "x-aifp-nonce": "cd" * 16}
    assert reason(fresh) == "bad_signature"  # a new nonce needs a new signature
    assert reason({**good, "x-aifp-key-id": "other"}) == "unknown_key"
    assert reason(good, at=now + 61) == "stale_timestamp"
    assert reason({**good, "x-aifp-nonce": "zz"}) == "bad_nonce"
    resigned = {
        **fresh,
        "x-aifp-signature": sign(KEY, ts, "cd" * 16, "POST", "/v1/sandboxes", b"{}"),
    }
    assert reason(resigned, body=b'{"x":1}') == "bad_signature"  # the body is signed


async def test_v1_needs_a_signed_request() -> None:
    runner = Runner(FakeEngine())
    assert (await runner.http.get("/healthz")).status_code == 200
    assert (await runner.http.get("/v1/health")).status_code == 401
    wrong = signed("GET", "/v1/health", key="x" * 40)
    assert (await runner.http.get("/v1/health", headers=wrong)).status_code == 401
    health = (await runner.call("GET", "/v1/health")).json()
    assert health["status"] == "ok"
    # What a worker may keep in the sandbox's memory (it asks only for what is listed here).
    assert health["dependency_dirs"] == ["node_modules", "vendor"]
    # Without configured keys nothing under /v1 is reachable.
    closed = Runner(FakeEngine(), settings(sandbox_runner_keys=None))
    assert (await closed.call("GET", "/v1/health")).status_code == 401
    assert Settings(sandbox_runner_keys=SecretStr("a:short")).keys() == {}


def test_settings_listed_unset_in_the_env_example_start_the_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """deploy/.env.example lists them empty (`AIFP_SANDBOX_MAX_ACTIVE=`): a runner started from a
    copy of it treats them as not set instead of failing to parse "" as a number or a name."""
    monkeypatch.setenv("AIFP_SANDBOX_MAX_ACTIVE", "")
    monkeypatch.setenv("AIFP_SANDBOX_RUNNER_ID", "")
    loaded = Settings()
    assert loaded.sandbox_max_active is None
    assert loaded.sandbox_runner_id is None
    monkeypatch.setenv("AIFP_SANDBOX_MAX_ACTIVE", "6")
    assert Settings().sandbox_max_active == 6


# --- the container specification ----------------------------------------------------------------


def test_container_arguments_are_hardened() -> None:
    request = CreateSandbox.model_validate(
        spec(limits={"cpus": 8, "memory_mb": 65536, "pids": 4096})
    )
    args = container_args(request, settings(), expires_at=1_900_000_000)
    for flag in (
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--network=none",
        "--init",
        "--ipc=private",
        "--restart=no",
        "--pids-limit=512",  # capped: a request never raises the limits
        "--memory=4096m",
        "--memory-swap=4096m",  # no swap
        "--cpus=2",
        "--oom-score-adj=500",
    ):
        assert flag in args, flag
    assert args[args.index("--user") + 1] == "10001:10001"
    assert args[args.index("--tmpfs") + 1] == "/tmp:rw,exec,nosuid,nodev,size=1g"
    mount = args[args.index("--mount") + 1]
    assert mount == f"type=bind,src=/srv/workspaces/{ORG}/{PROJECT}/worktrees/_run-1,dst=/workspace"
    assert "--privileged" not in args
    assert not any("docker.sock" in a for a in args)
    assert "--runtime=runsc" not in args  # runc in local
    assert args[-3:] == ["aifp/sbx-python312:latest", "sleep", "infinity"]
    assert f"aifp.sandbox={request.sandbox_id}" in args
    assert "aifp.expires_at=1900000000" in args

    gvisor = settings(env=Environment.PRODUCTION, sandbox_runtime=SandboxRuntime.RUNSC)
    hardened = container_args(
        CreateSandbox.model_validate(spec(mount_mode="ro", network="project")),
        gvisor,
        expires_at=1,
    )
    assert "--runtime=runsc" in hardened
    assert hardened[hardened.index("--mount") + 1].endswith(",readonly")
    assert f"--network=aifp-p-{PROJECT.hex[:12]}" in hardened
    volume = container_args(
        request, settings(workspace_root=None, workspace_volume="aifp-workspaces"), expires_at=1
    )
    assert "volume-subpath=" in volume[volume.index("--mount") + 1]
    with pytest.raises(ValueError, match="unknown image"):
        container_args(CreateSandbox.model_validate(spec(image="evil")), settings(), expires_at=1)


def test_dependency_directories_live_in_the_sandbox_memory() -> None:
    node = CreateSandbox.model_validate(
        spec(image="node22", dependency_dirs=["frontend/node_modules", "./node_modules"])
    )
    args = container_args(node, settings(), expires_at=1)
    tmpfs = [args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"]
    assert tmpfs == [
        "/tmp:rw,exec,nosuid,nodev,size=1g",
        "/workspace/frontend/node_modules:rw,exec,nosuid,nodev,uid=10001,gid=10001,mode=0755,"
        "size=2048m",
        "/workspace/node_modules:rw,exec,nosuid,nodev,uid=10001,gid=10001,mode=0755,size=2048m",
    ]
    # After the workspace mount, so they cover it.
    assert args.index("--mount") < args.index(tmpfs[1])
    # A read-only workspace cannot take the mount points.
    readonly = CreateSandbox.model_validate(spec(mount_mode="ro", dependency_dirs=["node_modules"]))
    assert sum(a == "--tmpfs" for a in container_args(readonly, settings(), expires_at=1)) == 1
    # PHP's Composer packages too: an install on the mounted workspace of a loaded laptop ran
    # past Composer's own 300 s for one package's unzip.
    php = CreateSandbox.model_validate(spec(image="php83", dependency_dirs=["vendor"]))
    php_args = container_args(php, settings(), expires_at=1)
    tmpfs = [php_args[i + 1] for i, a in enumerate(php_args) if a == "--tmpfs"]
    assert tmpfs[1].startswith("/workspace/vendor:rw,exec,nosuid,nodev,uid=10001")
    for bad in (["src"], ["../node_modules"], ["/node_modules"], ["a/b/.env"], ["vendors"]):
        with pytest.raises(ValidationError):
            CreateSandbox.model_validate(spec(dependency_dirs=bad))


def test_dependency_caches_are_per_organisation() -> None:
    """Package downloads are kept between sandboxes in one volume per organisation, mounted
    with the package tools pointed at it; never another organisation's, never for a sandbox
    that does not install."""
    request = CreateSandbox.model_validate(spec(image="node22"))
    volume = cache_volume(request, settings())
    assert volume == f"aifp-cache-{ORG.hex}"
    other = CreateSandbox.model_validate(spec(org_id=str(uuid4())))
    assert cache_volume(other, settings()) not in {None, volume}
    for kind in ("task", "preview"):
        assert cache_volume(CreateSandbox.model_validate(spec(kind=kind)), settings()) == volume
    assert cache_volume(CreateSandbox.model_validate(spec(kind="import")), settings()) is None
    assert cache_volume(CreateSandbox.model_validate(spec(mount_mode="ro")), settings()) is None
    assert cache_volume(request, settings(dependency_cache_prefix="")) is None
    with pytest.raises(ValidationError):
        settings(dependency_cache_prefix="../x")

    args = container_args(request, settings(), expires_at=1, cache=volume)
    mounts = [args[i + 1] for i, a in enumerate(args) if a == "--mount"]
    assert mounts[1] == f"type=volume,src={volume},dst=/cache"
    envs = [args[i + 1] for i, a in enumerate(args) if a == "--env"]
    for env in (
        "PIP_CACHE_DIR=/cache/pip",
        "npm_config_cache=/cache/npm",
        "COMPOSER_CACHE_DIR=/cache/composer",
    ):
        assert env in envs
    # The hardening is unchanged.
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    assert args[args.index("--user") + 1] == "10001:10001"
    plain = container_args(request, settings(), expires_at=1)
    assert sum(a == "--mount" for a in plain) == 1
    assert not any(a.startswith("PIP_CACHE_DIR=") for a in plain)
    # A command cannot point the tools elsewhere: their settings are not exec env.
    allowed, dropped = filter_env(
        {"PIP_CACHE_DIR": "/tmp/x", "npm_config_cache": "/tmp/y", "NPM_CONFIG_CACHE": "/tmp/z"},
        settings(),
    )
    assert allowed == {}
    assert dropped == ["NPM_CONFIG_CACHE", "PIP_CACHE_DIR", "npm_config_cache"]


async def test_a_cache_volume_is_made_the_sandbox_users_once() -> None:
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    first = CreateSandbox.model_validate(spec())
    await manager.create(first)
    volume = f"aifp-cache-{ORG.hex}"
    assert engine.volumes == {volume: {"aifp.org": str(ORG), "aifp.cache": "dependencies"}}
    [init] = engine.cache_inits
    # A one-off `chown` of the volume's root and nothing else: no network, only CHOWN.
    assert init[:3] == ["run", "--rm", "--name"]
    assert init[init.index("--user") + 1] == "0:0"
    for flag in (
        "--read-only",
        "--cap-drop=ALL",
        "--cap-add=CHOWN",
        "--network=none",
        "--security-opt=no-new-privileges:true",
    ):
        assert flag in init
    assert init[init.index("--mount") + 1] == f"type=volume,src={volume},dst=/cache"
    assert init[init.index("--entrypoint") + 1] == "chown"
    assert init[-3:] == ["aifp/sbx-python312:latest", "10001:10001", "/cache"]
    assert f"type=volume,src={volume},dst=/cache" in engine.created[f"aifp-sbx-{first.sandbox_id}"]
    # The organisation's next sandbox mounts it at once.
    await manager.create(CreateSandbox.model_validate(spec(image="node22")))
    assert len(engine.cache_inits) == 1
    # Another organisation gets its own.
    await manager.create(CreateSandbox.model_validate(spec(org_id=str(uuid4()))))
    assert len(engine.volumes) == len(engine.cache_inits) == 2


async def test_a_sandbox_starts_without_a_cache_that_could_not_be_prepared() -> None:
    engine = FakeEngine()
    engine.cache_init_exit = 1
    manager = SandboxManager(engine, settings())
    request = CreateSandbox.model_validate(spec())
    sandbox, _ = await manager.create(request)
    assert sandbox.status == "ready"
    args = engine.created[f"aifp-sbx-{request.sandbox_id}"]
    assert sum(a == "--mount" for a in args) == 1  # the workspace only
    assert not any(a.startswith("PIP_CACHE_DIR=") for a in args)
    # Tried again for the next sandbox, which gets it once it works.
    engine.cache_init_exit = 0
    again = CreateSandbox.model_validate(spec())
    await manager.create(again)
    assert len(engine.cache_inits) == 2
    assert sum(a == "--mount" for a in engine.created[f"aifp-sbx-{again.sandbox_id}"]) == 2


def test_paths_and_env_are_validated() -> None:
    for bad in ("../other", "/etc", "a/../../b", "a\\b", "", "a/$(x)"):
        with pytest.raises(ValidationError):
            CreateSandbox.model_validate(spec(workspace_path=bad))
    with pytest.raises(ValidationError):
        ExecRequest.model_validate({"exec_id": str(uuid4()), "argv": ["ls"], "cwd": "../.."})
    with pytest.raises(ValidationError):
        ExecRequest.model_validate({"exec_id": str(uuid4()), "argv": []})
    env = {
        "PYTHONPATH": "/workspace",
        "APP_MODE": "test",
        "AWS_SECRET_ACCESS_KEY": "x",
        "bad key": "y",
        "VITE_API_URL": "http://p.preview.localhost:8201",  # a preview frontend's backend
        "VITE_SECRET": "z",
        # An ASP.NET Core application's database and environment.
        "CONNECTIONSTRINGS__DEFAULT": "Data Source=/workspace/.aifp-db-1.sqlite3",
        "ASPNETCORE_ENVIRONMENT": "Production",
    }
    assert filter_env(env, settings()) == (
        {
            "APP_MODE": "test",
            "ASPNETCORE_ENVIRONMENT": "Production",
            "CONNECTIONSTRINGS__DEFAULT": "Data Source=/workspace/.aifp-db-1.sqlite3",
            "PYTHONPATH": "/workspace",
            "VITE_API_URL": "http://p.preview.localhost:8201",
        },
        ["AWS_SECRET_ACCESS_KEY", "VITE_SECRET", "bad key"],
    )


# --- the API ------------------------------------------------------------------------------------


async def test_a_sandbox_starts_without_dependency_dirs_its_mount_refuses() -> None:
    class RefusesTmpfs(FakeEngine):
        async def run(self, args: list[str]) -> None:
            if any(a.startswith("/workspace/frontend/node_modules:") for a in args):
                raise EngineError("docker run failed", "error mounting tmpfs: no such file")
            await super().run(args)

    engine = RefusesTmpfs()
    runner = Runner(engine)
    body = spec(image="node22", dependency_dirs=["frontend/node_modules"])
    created = await runner.call("POST", "/v1/sandboxes", body)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "ready"
    [args] = engine.created.values()
    assert sum(a == "--tmpfs" for a in args) == 1  # only /tmp: started without the mount
    # Idempotent on the id with the original request.
    assert (await runner.call("POST", "/v1/sandboxes", body)).status_code == 200


async def test_sandbox_exec_and_service_lifecycle() -> None:
    engine = FakeEngine()
    runner = Runner(engine)
    body = spec(network="project")
    sandbox_id = body["sandbox_id"]
    created = await runner.call("POST", "/v1/sandboxes", body)
    assert created.status_code == 201
    assert created.json()["status"] == "ready"
    assert created.json()["network_name"] == f"aifp-p-{PROJECT.hex[:12]}"
    assert engine.networks == [f"aifp-p-{PROJECT.hex[:12]}"]
    name = f"aifp-sbx-{sandbox_id}"
    assert "--cap-drop=ALL" in engine.created[name]
    # Idempotent on the id; a different specification under the same id is refused.
    assert (await runner.call("POST", "/v1/sandboxes", body)).status_code == 200
    assert (await runner.call("POST", "/v1/sandboxes", {**body, "kind": "task"})).status_code == 409
    assert len(engine.created) == 1

    base = f"/v1/sandboxes/{sandbox_id}"
    exec_id = str(uuid4())
    engine.script["pytest"] = Completed(1, b"1 failed\n", b"boom\n", 9, 5, False)
    started = await runner.call(
        "POST",
        f"{base}/exec",
        {
            "exec_id": exec_id,
            "argv": ["pytest", "-q"],
            "cwd": "backend",
            "env": {"PYTHONPATH": "/workspace", "SECRET_TOKEN": "x"},
            "timeout_s": 120,
        },
    )
    assert started.status_code == 202
    assert started.json()["dropped_env"] == ["SECRET_TOKEN"]
    result = (await runner.call("GET", f"{base}/exec/{exec_id}?wait_s=5")).json()
    assert (result["status"], result["exit_code"], result["stdout"], result["stderr"]) == (
        "exited",
        1,
        "1 failed\n",
        "boom\n",
    )
    _, argv, workdir, env, detach = engine.execs[-1]
    assert argv[:3] == ["setsid", "-w", "sh"]  # its own process group, under `timeout`
    assert argv[-3:] == ["120", "pytest", "-q"]
    assert (workdir, env, detach) == ("/workspace/backend", {"PYTHONPATH": "/workspace"}, False)
    # The same exec id is not run twice.
    again = await runner.call(
        "POST", f"{base}/exec", {"exec_id": exec_id, "argv": ["pytest", "-q"]}
    )
    assert again.json()["status"] == "exited"
    assert sum(1 for e in engine.execs if "pytest" in e[1]) == 1

    service_id = str(uuid4())
    service = await runner.call(
        "POST",
        f"{base}/services",
        {
            "service_id": service_id,
            "name": "backend",
            "argv": ["uvicorn", "app.main:app"],
            "port": 8000,
        },
    )
    assert service.status_code == 201
    assert service.json()["status"] == "running"
    assert engine.execs[-1][4] is True  # detached
    engine.script["curl"] = Completed(0, b"200", b"", 3, 0, False)
    probe = await runner.call("POST", f"{base}/services/{service_id}/probe", {"path": "/health"})
    assert probe.json() == {"reachable": True, "status_code": 200}
    assert engine.execs[-1][1][-1] == "http://127.0.0.1:8000/health"
    engine.script["curl"] = Completed(7, b"000", b"", 3, 0, False)
    refused = await runner.call("POST", f"{base}/services/{service_id}/probe", {"path": "/health"})
    assert refused.json() == {"reachable": False, "status_code": None}
    stopped = await runner.call("DELETE", f"{base}/services/{service_id}")
    assert stopped.json()["status"] == "exited"

    assert (await runner.call("GET", base)).json()["services"][0]["stopped"] is True
    assert (await runner.call("DELETE", base)).json() == {
        "sandbox_id": sandbox_id,
        "status": "destroyed",
    }
    assert engine.created == {}
    assert (await runner.call("GET", base)).status_code == 404
    assert (await runner.call("DELETE", base)).status_code == 200  # idempotent
    assert (await runner.call("POST", "/v1/sandboxes", spec(image="nope"))).status_code == 400


async def test_timeouts_kills_and_limits() -> None:
    engine = FakeEngine()
    config = settings(sandbox_max_execs=1, sandbox_max_per_host=1, sandbox_admission_wait_s=0)
    manager = SandboxManager(engine, config)
    request = CreateSandbox.model_validate(spec())
    sandbox, _ = await manager.create(request)
    sid = request.sandbox_id

    # `timeout` ended the command: exit 124 after its time is up.
    slow = ExecRequest(exec_id=uuid4(), argv=["sleep", "9"], timeout_s=1)
    engine.script["sleep"] = Completed(124, b"", b"", 0, 0, False)
    state = manager.start_exec(sid, slow)
    state.started -= 2  # two seconds ago
    await state.done.wait()
    assert (state.status, state.exit_code) == ("timed_out", None)
    # The same exit code within the time limit is the program's own.
    quick = manager.start_exec(sid, ExecRequest(exec_id=uuid4(), argv=["sleep", "0"], timeout_s=60))
    await quick.done.wait()
    assert (quick.status, quick.exit_code) == ("exited", 124)

    # A running command is killed through its process group, and limits apply meanwhile.
    engine.gate = asyncio.Event()
    blocked = manager.start_exec(sid, ExecRequest(exec_id=uuid4(), argv=["block"]))
    await asyncio.sleep(0)
    with pytest.raises(Exception, match="too many commands"):
        manager.start_exec(sid, ExecRequest(exec_id=uuid4(), argv=["ls"]))
    killer = asyncio.create_task(manager.kill_exec(sid, blocked.id))
    await asyncio.sleep(0.05)
    assert any(e[1][0] == "sh" and e[1][-1] == "TERM" for e in engine.execs)
    engine.gate.set()
    assert (await killer).status == "killed"

    with pytest.raises(Exception, match="at capacity"):
        await manager.create(CreateSandbox.model_validate(spec()))
    assert sandbox.status == "ready"


async def test_reaper_removes_expired_and_unknown_containers() -> None:
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    kept = CreateSandbox.model_validate(spec(ttl_s=3600))
    gone = CreateSandbox.model_validate(spec(ttl_s=60))
    await manager.create(kept)
    await manager.create(gone)
    engine.labels["aifp-sbx-orphan-old"] = {"aifp.sandbox": "x", "aifp.expires_at": "100"}
    future = str(int(time.time()) + 3600)
    engine.labels["aifp-sbx-orphan-new"] = {"aifp.sandbox": "y", "aifp.expires_at": future}

    removed = await manager.reap(now=time.time() + 120)
    assert sorted(removed) == sorted([f"aifp-sbx-{gone.sandbox_id}", "aifp-sbx-orphan-old"])
    assert list(engine.created) == [f"aifp-sbx-{kept.sandbox_id}"]
    assert "aifp-sbx-orphan-new" in engine.labels  # another runner's live sandbox is left alone
    assert manager.get(kept.sandbox_id).status == "ready"
    assert isinstance(UUID(str(kept.sandbox_id)), UUID)


async def test_reaper_keeps_a_sandbox_created_while_it_lists_containers() -> None:
    """A create that lands while the reaper lists the containers (seconds on a busy host) has
    its container listed as not running yet; it is this runner's, not an orphan."""
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    late = CreateSandbox.model_validate(spec(ttl_s=3600))

    async def listing_during_a_create() -> list[Container]:
        await manager.create(late)  # recorded, then its container started
        return [Container(name, False, {}) for name in engine.created]  # still starting

    engine.containers = listing_during_a_create  # type: ignore[method-assign]
    assert await manager.reap() == []
    assert f"aifp-sbx-{late.sandbox_id}" in engine.created
    assert manager.get(late.sandbox_id).status == "ready"


async def test_reaper_keeps_a_database_its_sandbox_has_not_recorded_yet() -> None:
    """The database container starts before its sandbox records it: listed as not running in
    between, it is still the sandbox's."""
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    request = CreateSandbox.model_validate(spec(ttl_s=3600))
    await manager.create(request)
    database = f"aifp-db-{request.sandbox_id}"
    engine.created[database] = []  # started; the sandbox has no database recorded yet
    assert manager.get(request.sandbox_id).database is None

    async def listing() -> list[Container]:
        return [Container(name, name != database, {}) for name in engine.created]

    engine.containers = listing  # type: ignore[method-assign]
    assert await manager.reap() == []
    assert database in engine.created


async def test_making_room_keeps_a_sandbox_that_became_ready_during_the_listing() -> None:
    """At capacity the containers are listed to find gone ones; a sandbox that finished
    starting during the listing was listed as not running yet, and is not gone."""
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    request = CreateSandbox.model_validate(spec(ttl_s=3600))
    await manager.create(request)
    sandbox = manager.get(request.sandbox_id)
    sandbox.status = "provisioning"  # its container is still starting

    async def listing_while_it_starts() -> list[Container]:
        sandbox.status = "ready"  # the start finished meanwhile
        return [Container(name, False, {}) for name in engine.created]  # listed as "created"

    engine.containers = listing_while_it_starts  # type: ignore[method-assign]
    await manager._make_room(capacity=1)
    # Read afresh: the listing changed the status behind the assignment above.
    assert manager.get(request.sandbox_id).status == "ready"
    assert sandbox.name in engine.created


async def test_egress_is_attached_for_one_exec_only() -> None:
    engine = FakeEngine()
    manager = SandboxManager(engine, settings(egress_network="aifp-egress"))
    request = CreateSandbox.model_validate(spec())
    await manager.create(request)
    sid = request.sandbox_id

    install = ExecRequest(
        exec_id=uuid4(),
        argv=["pip", "install", "-r", "requirements.txt"],
        env={"HTTPS_PROXY": "http://evil:1"},  # a caller cannot choose the proxy
        egress_profile="pypi",
    )
    state = manager.start_exec(sid, install)
    await state.done.wait()
    assert state.status == "exited"
    # The sandbox leaves `none` for the proxy network during the command, then returns.
    assert engine.net_ops == [
        ("disconnect", "none"),
        ("connect", "aifp-egress"),
        ("disconnect", "aifp-egress"),
        ("connect", "none"),
    ]
    env = engine.execs[-1][3]
    assert env["HTTPS_PROXY"] == env["https_proxy"] == "http://egress-proxy:3128"
    assert state.dropped_env == ["HTTPS_PROXY"]

    # A command without a profile gets no proxy and no network change.
    engine.net_ops.clear()
    plain = manager.start_exec(sid, ExecRequest(exec_id=uuid4(), argv=["pytest"]))
    await plain.done.wait()
    assert engine.net_ops == []
    assert "HTTPS_PROXY" not in engine.execs[-1][3]

    with pytest.raises(ValueError, match="only for import sandboxes"):
        manager.start_exec(
            sid, ExecRequest(exec_id=uuid4(), argv=["git"], egress_profile="git-import")
        )
    closed = SandboxManager(FakeEngine(), settings())
    other = CreateSandbox.model_validate(spec())
    await closed.create(other)
    with pytest.raises(ValueError, match="egress is not configured"):
        closed.start_exec(
            other.sandbox_id, ExecRequest(exec_id=uuid4(), argv=["pip"], egress_profile="pypi")
        )


async def test_database_sidecar_is_started_once_and_removed_with_the_sandbox() -> None:
    engine = FakeEngine()
    client = Runner(engine)
    created = spec()
    sandbox_id = created["sandbox_id"]
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    base = f"/v1/sandboxes/{sandbox_id}/databases"
    first_id, second_id = str(uuid4()), str(uuid4())

    first = await client.call("POST", base, {"database_id": first_id})
    assert first.status_code == 201, first.text
    answer = first.json()
    sidecar = f"aifp-db-{sandbox_id}"
    args = engine.created[sidecar]
    # 09 SC-28 for the sidecar: never root, read-only, no capabilities, only the private network.
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    assert args[args.index("--user") + 1] == "70:70"
    network = next(a for a in args if a.startswith("--network=")).split("=", 1)[1]
    assert network.startswith("aifp-s-")
    assert args[args.index("--network-alias") + 1] == "db"
    assert "--publish" not in args
    assert not any(a.startswith("-p") for a in args)
    password = next(a for a in args if a.startswith("POSTGRES_PASSWORD=")).split("=", 1)[1]
    assert len(password) == 32
    assert answer["name"] == "d_" + first_id.replace("-", "")
    assert answer["url"] == f"postgresql://app:{password}@db:5432/{answer['name']}"
    assert (answer["host"], answer["port"]) == ("db", 5432)
    # The sandbox left `none` for its own network.
    assert engine.networks == [network]
    assert engine.net_ops == [("disconnect", "none"), ("connect", network)]

    # The same id answers the same database; a new id is a new database in the same server.
    again = await client.call("POST", base, {"database_id": first_id})
    assert (again.status_code, again.json()["url"]) == (200, answer["url"])
    second = await client.call("POST", base, {"database_id": second_id})
    assert second.status_code == 201
    assert second.json()["name"] != answer["name"]
    created_dbs = [e[1][-1] for e in engine.execs if e[0] == sidecar and e[1][0] == "psql"]
    assert created_dbs == [
        f'CREATE DATABASE "{answer["name"]}"',
        f'CREATE DATABASE "{second.json()["name"]}"',
    ]
    assert len([n for n in engine.created if n.startswith("aifp-db-")]) == 1
    assert (await client.call("POST", base, {"database_id": "nope"})).status_code == 422
    assert (
        await client.call("POST", base, {"database_id": first_id, "engine": "mysql"})
    ).status_code == 422

    assert (await client.call("DELETE", f"/v1/sandboxes/{sandbox_id}")).status_code == 200
    assert engine.created == {}
    assert engine.removed_networks == [network]
    missing = await client.call("POST", base, {"database_id": first_id})
    assert missing.status_code == 404


class SlowDatabaseEngine(FakeEngine):
    """PostgreSQL that answers ``pg_isready`` only once ``up`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.up = asyncio.Event()
        self.waiting = asyncio.Event()  # the start is waiting for PostgreSQL

    async def exec(self, name: str, argv: list[str], **kwargs: Any) -> Completed:
        if argv[0] == "pg_isready":
            self.waiting.set()
            await self.up.wait()
        return await super().exec(name, argv, **kwargs)


async def test_a_database_request_during_the_sidecars_start_waits_for_it() -> None:
    """The worker gives up on a slow start; its next request must not create a database on a
    server that is not up yet (that failed as a 502), but wait for the start."""
    engine = SlowDatabaseEngine()
    client = Runner(engine)
    created = spec()
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    base = f"/v1/sandboxes/{created['sandbox_id']}/databases"
    sidecar = f"aifp-db-{created['sandbox_id']}"
    first = asyncio.create_task(client.call("POST", base, {"database_id": str(uuid4())}))
    await asyncio.wait_for(engine.waiting.wait(), 5)
    second = asyncio.create_task(client.call("POST", base, {"database_id": str(uuid4())}))
    await asyncio.sleep(0.2)
    assert not second.done()
    assert not [e for e in engine.execs if e[1][0] == "psql"]  # nothing ran on the sidecar yet
    engine.up.set()
    answers = await asyncio.gather(first, second)
    assert [a.status_code for a in answers] == [201, 201]
    assert len({a.json()["name"] for a in answers}) == 2
    assert [n for n in engine.created if n.startswith("aifp-db-")] == [sidecar]  # started once


async def test_at_capacity_unused_sandboxes_give_way() -> None:
    from sandbox_runner.manager import IDLE_EVICT_S

    engine = FakeEngine()
    manager = SandboxManager(engine, settings(sandbox_max_per_host=3, sandbox_admission_wait_s=0))
    gone, idle, busy = (CreateSandbox.model_validate(spec()) for _ in range(3))
    for request in (gone, idle, busy):
        await manager.create(request)
    long_ago = time.time() - IDLE_EVICT_S - 1

    # All three are in recent use: a fourth is refused.
    with pytest.raises(Exception, match="at capacity"):
        await manager.create(CreateSandbox.model_validate(spec()))

    # A sandbox whose container was removed behind the runner's back stops counting.
    await engine.remove(f"aifp-sbx-{gone.sandbox_id}")
    first = CreateSandbox.model_validate(spec())
    await manager.create(first)
    assert manager.sandboxes[gone.sandbox_id].status == "destroyed"

    # Full again. The one nobody has used for a long time goes; the one with a command
    # running stays however long ago it was last asked about.
    engine.gate = asyncio.Event()
    manager.start_exec(busy.sandbox_id, ExecRequest(exec_id=uuid4(), argv=["block"]))
    await asyncio.sleep(0)
    for request in (idle, busy):
        manager.sandboxes[request.sandbox_id].used_at = long_ago
    second = CreateSandbox.model_validate(spec())
    await manager.create(second)
    assert manager.sandboxes[idle.sandbox_id].status == "destroyed"
    assert manager.sandboxes[busy.sandbox_id].status == "ready"
    assert f"aifp-sbx-{idle.sandbox_id}" not in engine.created

    # Nothing left to give way: refused.
    with pytest.raises(Exception, match="at capacity"):
        await manager.create(CreateSandbox.model_validate(spec()))
    engine.gate.set()


async def test_sandbox_networks_do_not_pile_up() -> None:
    from sandbox_runner.spec import sandbox_network

    engine = FakeEngine()
    manager = SandboxManager(engine, settings(preview_gateway_container="gateway"))
    request = CreateSandbox.model_validate(spec())
    await manager.create(request)
    mine = sandbox_network(request.sandbox_id)
    engine.networks.append(mine)
    manager.sandboxes[request.sandbox_id].networks.add(mine)

    # Left by an earlier runner: one whose sandbox container is gone, one whose container is
    # still there (another runner's), and a project network, which is not a sandbox's own.
    lost, alive = uuid4(), uuid4()
    engine.labels[f"aifp-sbx-{alive}"] = {
        "aifp.sandbox": "x",
        "aifp.expires_at": str(int(time.time()) + 3600),
    }
    engine.networks += [sandbox_network(lost), sandbox_network(alive), "aifp-p-0123456789ab"]

    removed = await manager.reap()
    assert removed == [sandbox_network(lost)]
    # The gateway was taken off it first: a network with a container on it cannot be removed.
    assert ("disconnect", sandbox_network(lost)) in engine.net_ops
    assert engine.networks == [mine, sandbox_network(alive), "aifp-p-0123456789ab"]

    # Destroying a sandbox takes the gateway off its network and removes it.
    await manager.destroy(request.sandbox_id)
    assert ("disconnect", mine) in engine.net_ops
    assert mine not in engine.networks


def test_a_service_takes_its_example_settings_but_not_runtime_keys() -> None:
    from sandbox_runner.spec import filter_config_env

    allowed, dropped = filter_config_env(
        {
            "SUPERADMIN_EMAIL": "admin@example.com",
            "SECRET_KEY": "change-me",
            "PATH": "/evil",
            "LD_PRELOAD": "/x.so",
            "HTTPS_PROXY": "http://elsewhere",
            "DATABASE_URL": "sqlite://",
            "NODE_OPTIONS": "--require /x",
            "bad key": "y",
        }
    )
    assert allowed == {"SECRET_KEY": "change-me", "SUPERADMIN_EMAIL": "admin@example.com"}
    assert dropped == [
        "DATABASE_URL", "HTTPS_PROXY", "LD_PRELOAD", "NODE_OPTIONS", "PATH", "bad key"
    ]  # fmt: skip


async def test_a_browser_companion_shares_only_the_sandboxs_network() -> None:
    """P6 UI slice 2: screenshots of a sandbox's own service by a one-off companion in the
    sandbox's network namespace (it reaches 127.0.0.1 there and nothing more), hardened like the
    sandbox, with the runner's own script; the worker names only the port, pages and folder."""
    engine = FakeEngine()
    client = Runner(engine)
    created = spec(image="php83")
    sandbox_id = created["sandbox_id"]
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    browse_id = str(uuid4())
    body = {
        "browse_id": browse_id,
        "port": 8123,
        "pages": [{"key": "UI-auth-login", "path": "/login"}],
        "out_dir": ".aifp-shots-1",
        "timeout_s": 120,
    }
    answer = await client.call("POST", f"/v1/sandboxes/{sandbox_id}/browse", body)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "browse_id": browse_id, "exit_code": 0, "timed_out": False, "output_tail": "done" + chr(10),
    }  # fmt: skip
    [(args, timeout_s)] = engine.once
    assert timeout_s == 120
    assert args[:4] == ["run", "--rm", "--name", f"aifp-browse-{browse_id}"]
    assert args[args.index("--network") + 1] == f"container:aifp-sbx-{sandbox_id}"
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    assert args[args.index("--user") + 1] == "10001:10001"
    # The reaper leaves it alone until its time is up (it removes unknown expired containers).
    expires = int(next(a for a in args if a.startswith("aifp.expires_at=")).split("=", 1)[1])
    assert time.time() + 120 < expires <= time.time() + 120 + 61
    sandbox_mount = engine.created[f"aifp-sbx-{sandbox_id}"]
    mount = args[args.index("--mount") + 1]
    assert mount == sandbox_mount[sandbox_mount.index("--mount") + 1]  # the same workspace
    image = args.index("aifp/sbx-playwright:latest")
    assert args[image + 1 : image + 3] == ["python3", "-c"]
    assert "sync_playwright" in args[image + 3]  # the runner's script, not the worker's
    assert args[image + 4 :] == [
        "8123", ".aifp-shots-1", '[{"key":"UI-auth-login","path":"/login"}]',
    ]  # fmt: skip
    # Only paths, a known port range, a workspace folder and at most 30 pages.
    base = f"/v1/sandboxes/{sandbox_id}/browse"
    for bad in (
        {**body, "out_dir": "../../etc"},
        {**body, "pages": [{"key": "x", "path": "javascript:alert(1)"}]},
        {**body, "pages": [{"key": "x", "path": "/a b"}]},
        {**body, "pages": [{"key": "x", "path": "/"}] * 31},
        {**body, "port": 22},
    ):
        assert (await client.call("POST", base, bad)).status_code == 422, bad
    missing = await client.call("POST", f"/v1/sandboxes/{uuid4()}/browse", body)
    assert missing.status_code == 404


# --- admission ----------------------------------------------------------------------------------


class MemoryEngine(FakeEngine):
    """An engine that reports its memory (``docker info``), or cannot."""

    def __init__(self, memory_mb: int | None) -> None:
        super().__init__()
        self.memory = memory_mb

    async def memory_mb(self) -> int | None:
        return self.memory


async def test_capacity_comes_from_the_setting_or_the_engines_memory() -> None:
    # 16 GiB of Docker memory at 1.5 GiB a sandbox: 10, within the host's ceiling.
    assert await SandboxManager(MemoryEngine(16384), settings()).capacity() == 10
    assert await SandboxManager(MemoryEngine(64 * 1024), settings()).capacity() == 12  # ceiling
    assert await SandboxManager(MemoryEngine(2048), settings()).capacity() == 2  # at least two
    assert await SandboxManager(MemoryEngine(None), settings()).capacity() == 10  # unknown
    explicit = SandboxManager(MemoryEngine(16384), settings(sandbox_max_active=3))
    assert await explicit.capacity() == 3
    assert explicit.usage() == {"sandboxes": 0, "capacity": 3, "waiting": 0, "oldest_wait_s": 0.0}


async def test_creates_beyond_capacity_wait_in_line_and_go_first_come_first_served() -> None:
    engine = FakeEngine()
    manager = SandboxManager(engine, settings(sandbox_max_active=2, sandbox_admission_wait_s=5))
    first, second = (CreateSandbox.model_validate(spec()) for _ in range(2))
    await manager.create(first)
    await manager.create(second)

    early, late = (CreateSandbox.model_validate(spec()) for _ in range(2))
    waiting_early = asyncio.create_task(manager.create(early))
    await asyncio.sleep(0.05)
    waiting_late = asyncio.create_task(manager.create(late))
    await asyncio.sleep(0.05)
    assert not waiting_early.done()
    assert not waiting_late.done()
    usage = manager.usage()
    assert (usage["sandboxes"], usage["capacity"], usage["waiting"]) == (2, 2, 2)
    assert usage["oldest_wait_s"] >= 0

    # One slot frees: the create that asked first gets it, the other keeps waiting.
    await manager.destroy(first.sandbox_id)
    sandbox, created = await asyncio.wait_for(waiting_early, 2)
    assert created
    assert sandbox.status == "ready"
    await asyncio.sleep(0.05)
    assert not waiting_late.done()
    await manager.destroy(second.sandbox_id)
    assert (await asyncio.wait_for(waiting_late, 2))[1] is True
    assert manager.usage()["waiting"] == 0


async def test_a_create_that_waited_too_long_is_refused_and_keeps_its_place() -> None:
    engine = FakeEngine()
    config = settings(sandbox_max_active=1, sandbox_admission_wait_s=0.1)
    runner = Runner(engine, config)
    manager: SandboxManager = runner.app.state.manager
    held = spec()
    assert (await runner.call("POST", "/v1/sandboxes", held)).status_code == 201

    queued = spec()
    refused = await runner.call("POST", "/v1/sandboxes", queued)
    assert refused.status_code == 429
    assert refused.headers["Retry-After"]
    assert refused.json()["code"] == "capacity_exhausted"
    assert "1 of 1 sandboxes live" in refused.json()["detail"]

    # A newcomer cannot jump the line: the refused create asked first and is still in it.
    newcomer = CreateSandbox.model_validate(spec())
    await manager.destroy(UUID(held["sandbox_id"]))
    with pytest.raises(Exception, match="at capacity"):
        await manager.create(newcomer)
    again = await runner.call("POST", "/v1/sandboxes", queued)
    assert again.status_code == 201
    health = (await runner.http.get("/healthz")).json()
    assert (health["sandboxes"], health["capacity"], health["waiting"]) == (1, 1, 1)
    signed_health = (await runner.call("GET", "/v1/health")).json()
    assert (signed_health["sandboxes"], signed_health["capacity"]) == (1, 1)

    # A create whose caller stopped asking loses its place after the grace.
    from sandbox_runner import manager as manager_module

    manager._waiting[newcomer.sandbox_id].seen -= manager_module.WAITER_GRACE_S + 1
    assert manager.usage()["waiting"] == 0


async def test_a_failed_start_gives_its_slot_back() -> None:
    class Failing(FakeEngine):
        async def run(self, args: list[str]) -> None:
            raise EngineError("docker run failed", "no space left")

    manager = SandboxManager(Failing(), settings(sandbox_max_active=1, sandbox_admission_wait_s=0))
    for _ in range(2):  # the second create is admitted: the failed one does not count
        with pytest.raises(EngineError):
            await manager.create(CreateSandbox.model_validate(spec()))
    assert manager.usage()["sandboxes"] == 0


async def test_the_database_waits_up_to_its_deadline() -> None:
    class NeverReady(FakeEngine):
        async def exec(self, name: str, argv: list[str], **kwargs: Any) -> Completed:
            if argv[0] == "pg_isready":
                return Completed(2, b"", b"no response", 0, 11, False)
            return await super().exec(name, argv, **kwargs)

    assert settings().database_ready_s == 180
    engine = NeverReady()
    manager = SandboxManager(engine, settings(database_ready_s=1))
    request = CreateSandbox.model_validate(spec())
    await manager.create(request)
    from sandbox_runner.spec import DatabaseRequest

    started = time.monotonic()
    with pytest.raises(EngineError, match="did not become ready"):
        await manager.create_database(request.sandbox_id, DatabaseRequest(database_id=uuid4()))
    assert 0.9 <= time.monotonic() - started < 5
    # Forgotten and removed: the next request starts a new sidecar.
    assert manager.sandboxes[request.sandbox_id].database is None
    assert not [n for n in engine.created if n.startswith("aifp-db-")]


async def test_at_capacity_a_sandbox_its_worker_keeps_asking_about_is_never_evicted() -> None:
    """P8: a gate sequence's sandbox between two commands, or an attempt's while its agent
    thought, looked idle and was evicted at capacity; the worker's client then made it again,
    empty (`vite: not found`, `No module named 'bcrypt'` right after a passing install). The
    worker asks about its open sandboxes every few minutes (GET), which keeps them in use."""
    from sandbox_runner.manager import IDLE_EVICT_S

    engine = FakeEngine()
    runner = Runner(engine, settings(sandbox_max_per_host=2, sandbox_admission_wait_s=0))
    manager: SandboxManager = runner.app.state.manager
    kept, orphan = spec(), spec()
    for created in (kept, orphan):
        assert (await runner.call("POST", "/v1/sandboxes", created)).status_code == 201
    long_ago = time.time() - IDLE_EVICT_S - 1
    for created in (kept, orphan):
        manager.sandboxes[UUID(created["sandbox_id"])].used_at = long_ago
    # The kept one's worker asks about it (its keep-alive); nobody asks about the orphan.
    assert (await runner.call("GET", f"/v1/sandboxes/{kept['sandbox_id']}")).status_code == 200
    assert (await runner.call("POST", "/v1/sandboxes", spec())).status_code == 201
    assert manager.sandboxes[UUID(kept["sandbox_id"])].status == "ready"
    assert manager.sandboxes[UUID(orphan["sandbox_id"])].status == "destroyed"


# --- the manager's lock -------------------------------------------------------------------------


class Hangs(FakeEngine):
    """A command (argv ending in "hang") that never ends by itself: its ``docker exec`` outlived
    the container it ran in."""

    async def exec(self, name: str, argv: list[str], **kwargs: Any) -> Completed:
        if argv[-1] == "hang":
            if name not in self.created:
                raise EngineError("docker exec failed", "no such container")
            await asyncio.Event().wait()
        return await super().exec(name, argv, **kwargs)


async def test_a_create_never_waits_on_a_command_while_holding_the_lock() -> None:
    """The runner stopped creating sandboxes for hours while ``/healthz`` still answered. A
    create at capacity found a sandbox whose container was gone and destroyed it under the lock,
    waiting for its install to end; the install, cancelled after 15 s, then waited for that same
    lock to switch its egress off. Every later create waited behind the two."""
    engine = Hangs()
    config = settings(
        egress_network="aifp-egress", sandbox_max_active=1, sandbox_admission_wait_s=1
    )
    manager = SandboxManager(engine, config)
    gone = CreateSandbox.model_validate(spec())
    await manager.create(gone)
    install = manager.start_exec(
        gone.sandbox_id, ExecRequest(exec_id=uuid4(), argv=["npm", "hang"], egress_profile="npm")
    )
    await asyncio.sleep(0.05)
    assert manager.sandboxes[gone.sandbox_id].egress_users == 1
    await engine.remove(container_name(gone.sandbox_id))  # behind the runner's back

    creating = asyncio.create_task(manager.create(CreateSandbox.model_validate(spec())))
    done, _ = await asyncio.wait({creating}, timeout=3)
    assert creating in done, "the create waited on a command while holding the lock"
    sandbox, created = creating.result()
    assert created
    assert sandbox.status == "ready"
    assert manager.sandboxes[gone.sandbox_id].status == "destroyed"
    assert not manager._lock.locked()

    # The command ends at last (its docker exec killed): it needs no lock, nothing stays counted.
    assert install.task is not None
    install.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await install.task
    assert manager.sandboxes[gone.sandbox_id].egress_users == 0
    assert not manager._lock.locked()


async def test_a_command_of_a_destroyed_sandbox_ends_without_the_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sandbox_runner import manager as manager_module

    monkeypatch.setattr(manager_module, "EXEC_STOP_WAIT_S", 0.1)
    engine = Hangs()
    manager = SandboxManager(engine, settings(egress_network="aifp-egress"))
    request = CreateSandbox.model_validate(spec())
    await manager.create(request)
    install = manager.start_exec(
        request.sandbox_id,
        ExecRequest(exec_id=uuid4(), argv=["pip", "hang"], egress_profile="pypi"),
    )
    await asyncio.sleep(0.05)
    engine.net_ops.clear()

    # A destroy that stops waiting for the command ends it; switching its egress off then
    # needs no lock, whoever holds it.
    async with manager._lock:
        destroying = asyncio.create_task(manager.destroy(request.sandbox_id))
        done, _ = await asyncio.wait({destroying}, timeout=3)
        assert destroying in done, "the command's end waited for the lock"
    assert install.task is not None
    assert install.task.done()
    assert manager.sandboxes[request.sandbox_id].egress_users == 0
    assert engine.net_ops == []  # no network switched for a container that is going


async def test_a_lock_held_too_long_is_reported_with_where_its_holder_waits(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from sandbox_runner.manager import LOCK_HELD_WARN_S

    manager = SandboxManager(FakeEngine(), settings())
    assert manager.held_lock_report() is None
    stuck = asyncio.Event()

    async def holder() -> None:
        async with manager._lock:
            await stuck.wait()

    task = asyncio.create_task(holder())
    await asyncio.sleep(0.05)
    assert manager._lock.holder is task
    assert manager.held_lock_report() is None  # held briefly: nothing to say
    later = time.monotonic() + LOCK_HELD_WARN_S + 1
    report = manager.held_lock_report(now=later)
    assert report is not None
    assert "held for" in report
    assert "in holder" in report  # the holder's own frame
    assert "in wait" in report  # what it awaits (Event.wait)
    assert "waiting on <Future pending" in report

    # A holder waiting on another task (a command) shows that task's chain too.
    async def command() -> None:
        await stuck.wait()

    async def waits_on_command() -> None:
        await asyncio.create_task(command())

    other = asyncio.create_task(waits_on_command())
    await asyncio.sleep(0.05)
    from sandbox_runner.manager import await_chain

    chain = "\n".join(await_chain(other))
    assert "waiting on <Task pending" in chain
    assert "in command" in chain

    # The reaper says so on every pass, and leaves the lock alone.
    assert manager._lock.since is not None
    manager._lock.since -= LOCK_HELD_WARN_S + 1
    with caplog.at_level("WARNING", logger="sandbox_runner"):
        reaper = asyncio.create_task(manager.reap_forever(interval_s=0.01))
        await asyncio.sleep(0.05)
        reaper.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reaper
    assert "the sandbox lock has been held" in caplog.text
    assert manager._lock.holder is task

    stuck.set()
    await task
    await other
    assert not manager._lock.locked()
    assert manager.held_lock_report(now=later) is None  # no holder, no time held


async def test_a_restarted_runner_removes_what_its_earlier_process_left() -> None:
    """P10 slice 14: with a runner id, containers carry the runner and its process; the next
    process removes the earlier one's, running and unexpired, and leaves another runner's and
    unlabelled ones (a laptop's live stack and its tests share the engine) to their expiry."""
    engine = FakeEngine()
    first = SandboxManager(engine, settings(sandbox_runner_id="runner-a"))
    lost = CreateSandbox.model_validate(spec(ttl_s=3600))
    await first.create(lost)
    args = engine.created[f"aifp-sbx-{lost.sandbox_id}"]
    assert args[:5] == ["run", "--label", "aifp.runner=runner-a", "--label",
                        f"aifp.boot={first.boot}"]  # fmt: skip
    future = str(int(time.time()) + 3600)
    engine.labels[f"aifp-sbx-{lost.sandbox_id}"] = {
        "aifp.sandbox": str(lost.sandbox_id), "aifp.expires_at": future,
        "aifp.runner": "runner-a", "aifp.boot": first.boot,
    }  # fmt: skip
    engine.labels["aifp-sbx-other-runner"] = {
        "aifp.sandbox": "o", "aifp.expires_at": future, "aifp.runner": "runner-b", "aifp.boot": "x",
    }  # fmt: skip
    engine.labels["aifp-sbx-unlabelled"] = {"aifp.sandbox": "u", "aifp.expires_at": future}

    # The same process keeps its own sandbox.
    assert await first.reap() == []

    # A new process of the same runner: the earlier one's container goes, the others stay.
    second = SandboxManager(engine, settings(sandbox_runner_id="runner-a"))
    assert second.boot != first.boot
    kept = CreateSandbox.model_validate(spec(ttl_s=3600))
    await second.create(kept)
    engine.labels[f"aifp-sbx-{kept.sandbox_id}"] = {
        "aifp.sandbox": str(kept.sandbox_id), "aifp.expires_at": future,
        "aifp.runner": "runner-a", "aifp.boot": second.boot,
    }  # fmt: skip
    assert set(await second.reap()) == {f"aifp-sbx-{lost.sandbox_id}"}
    assert "aifp-sbx-other-runner" in engine.labels
    assert "aifp-sbx-unlabelled" in engine.labels
    assert f"aifp-sbx-{kept.sandbox_id}" in engine.created

    # Without a runner id nothing is labelled and only expiry counts (the old behaviour).
    plain = SandboxManager(engine, settings())
    loose = CreateSandbox.model_validate(spec(ttl_s=3600))
    await plain.create(loose)
    assert "--label" not in engine.created[f"aifp-sbx-{loose.sandbox_id}"][:2]


async def test_destroying_an_unknown_sandbox_removes_its_database_and_network() -> None:
    """The worker destroys the sandboxes it lost at a restart: by name, the container, the
    database sidecar and the sandbox's network go, though this process never knew them."""
    engine = FakeEngine()
    manager = SandboxManager(engine, settings())
    sandbox_id = uuid4()
    engine.created[f"aifp-sbx-{sandbox_id}"] = []
    engine.created[f"aifp-db-{sandbox_id}"] = []
    await manager.destroy(sandbox_id)
    assert engine.created == {}
    assert engine.removed_networks == [f"aifp-s-{sandbox_id.hex[:20]}"]


# --- a container gone under its sandbox ----------------------------------------------------------

GONE = b"Error response from daemon: No such container: aifp-sbx-x\n"


def test_only_the_docker_clis_own_error_counts_as_a_gone_container() -> None:
    from sandbox_runner.engine import container_gone

    assert container_gone(GONE)
    assert container_gone("Error response from daemon: container abc is not running")
    # A command's own output that mentions it is the command's, not Docker's.
    assert not container_gone(b"FAILED test_x - Error response from daemon: No such container")
    assert not container_gone(b"Error response from daemon: pull access denied")
    assert not container_gone(b"")
    assert Container("a", False, {}, "created").stopped is False  # still starting
    assert Container("a", False, {}, "exited").stopped is True
    assert Container("a", False, {}).stopped is True  # state not known: not running


async def test_a_command_whose_container_is_gone_is_lost_with_its_sandbox() -> None:
    """The 10-build load test: a sandbox's container was removed a second after it started, and
    the next gate's ``docker exec`` exited 1 with "No such container", reported as the command's
    exit: ``compile`` failed on evidence and working code went to debugging. The command is lost
    instead, and so is the sandbox: the poll answers 404 "no such sandbox", as after a restart,
    and the worker starts over in a new sandbox."""
    engine = FakeEngine()
    runner = Runner(engine)
    manager: SandboxManager = runner.app.state.manager
    body = spec()
    assert (await runner.call("POST", "/v1/sandboxes", body)).status_code == 201
    sandbox_id = UUID(body["sandbox_id"])
    engine.script["compileall"] = Completed(1, b"", GONE, 0, len(GONE), False)
    exec_id = str(uuid4())
    base = f"/v1/sandboxes/{sandbox_id}"
    argv = ["python", "-m", "compileall", "-q", "app"]
    started = await runner.call("POST", f"{base}/exec", {"exec_id": exec_id, "argv": argv})
    assert started.status_code == 202
    polled = await runner.call("GET", f"{base}/exec/{exec_id}?wait_s=5")
    assert polled.status_code == 404
    assert "no such sandbox" in polled.text
    assert manager.sandboxes[sandbox_id].execs[UUID(exec_id)].status == "lost"
    assert manager.sandboxes[sandbox_id].status == "destroyed"
    assert f"aifp-sbx-{sandbox_id}" not in engine.created

    # A command that fails on its own stays a failure with its exit code.
    other = spec()
    await runner.call("POST", "/v1/sandboxes", other)
    engine.script["pytest"] = Completed(1, b"1 failed\n", b"E   assert 1 == 2\n", 9, 18, False)
    exec_id = str(uuid4())
    base = f"/v1/sandboxes/{other['sandbox_id']}"
    await runner.call("POST", f"{base}/exec", {"exec_id": exec_id, "argv": ["pytest"]})
    result = (await runner.call("GET", f"{base}/exec/{exec_id}?wait_s=5")).json()
    assert (result["status"], result["exit_code"]) == ("exited", 1)


async def test_an_install_whose_container_is_gone_is_lost_with_its_sandbox() -> None:
    """With egress, the first step is ``docker network connect``; on a gone container it fails
    with the same Docker error."""

    class Gone(FakeEngine):
        async def network_connect(self, network: str, name: str) -> None:
            raise EngineError("docker network failed", GONE.decode())

    engine = Gone()
    manager = SandboxManager(engine, settings(egress_network="aifp-egress"))
    request = CreateSandbox.model_validate(spec())
    await manager.create(request)
    install = ExecRequest(
        exec_id=uuid4(), argv=["pip", "install", "-r", "requirements.txt"], egress_profile="pypi"
    )
    state = manager.start_exec(request.sandbox_id, install)
    await asyncio.wait_for(state.done.wait(), 5)
    assert state.status == "lost"
    assert manager.sandboxes[request.sandbox_id].status == "destroyed"
    assert not any("pip" in argv for _, argv, *_ in engine.execs)  # it never ran


async def test_the_reaper_leaves_another_runners_starting_container_alone() -> None:
    """Runners share a laptop's engine. A container another runner had just created is listed
    as "created" (not running) for a moment: it is that runner's, never an orphan here. Only
    an expired one of another runner goes; this runner's stopped unknown containers go."""
    engine = FakeEngine()
    manager = SandboxManager(engine, settings(sandbox_runner_id="live"))
    future, past = str(int(time.time()) + 3600), "100"
    listed = {
        "aifp-sbx-load-starting": ("created", {"aifp.runner": "load-runner", "aifp.expires_at": future}),
        "aifp-sbx-load-exited": ("exited", {"aifp.runner": "load-runner", "aifp.expires_at": future}),
        "aifp-sbx-load-expired": ("running", {"aifp.runner": "load-runner", "aifp.expires_at": past}),
        "aifp-sbx-plain-starting": ("created", {"aifp.expires_at": future}),
        "aifp-sbx-plain-exited": ("exited", {"aifp.expires_at": future}),
        "aifp-sbx-mine-exited": ("exited", {"aifp.runner": "live", "aifp.boot": manager.boot,
                                            "aifp.expires_at": future}),
    }  # fmt: skip

    async def containers() -> list[Container]:
        return [
            Container(name, state == "running", labels, state)
            for name, (state, labels) in listed.items()
        ]

    engine.containers = containers  # type: ignore[method-assign]
    removed = await manager.reap()
    assert sorted(removed) == [
        "aifp-sbx-load-expired",
        "aifp-sbx-mine-exited",
        "aifp-sbx-plain-exited",
    ]

    # A runner without an id leaves every labelled runner's live containers alone too.
    plain = SandboxManager(engine, settings())
    assert sorted(await plain.reap()) == ["aifp-sbx-load-expired", "aifp-sbx-plain-exited"]
