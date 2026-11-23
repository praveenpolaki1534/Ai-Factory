"""The worker's sandbox-runner client (08 Part C, 09 SC-18) against a simulated runner: signed
requests, one sandbox per work directory, exec polling, services, and unavailability."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from aifp.core.settings import Environment, Settings
from aifp.sandbox.client import SandboxUnavailableError, create_sandbox_client
from aifp.sandbox.runner import RunnerSandbox, sign

SECRET = "s" * 40
ORG, PROJECT = "0193a000-0000-7000-8000-000000000001", "0193a000-0000-7000-8000-000000000002"


class FakeRunner:
    """Answers the runner's API and checks every signature."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.polls = 0
        self.fail: int | None = None
        self.nonces: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        headers = request.headers
        expected = sign(
            SECRET,
            headers["x-aifp-timestamp"],
            headers["x-aifp-nonce"],
            request.method,
            path,
            request.content,
        )
        assert headers["x-aifp-key-id"] == "worker"
        assert headers["x-aifp-signature"] == expected
        assert headers["x-aifp-nonce"] not in self.nonces  # a fresh nonce per request
        self.nonces.add(headers["x-aifp-nonce"])
        body: Any = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, body))
        if self.fail is not None:
            return httpx.Response(self.fail, json={"code": "x"})
        if request.method == "POST" and path == "/v1/sandboxes":
            return httpx.Response(201, json={"sandbox_id": body["sandbox_id"], "status": "ready"})
        if request.method == "POST" and path.endswith("/exec"):
            return httpx.Response(202, json={"exec_id": body["exec_id"], "status": "running"})
        if request.method == "GET" and "/exec/" in path:
            self.polls += 1
            if self.polls < 2:
                return httpx.Response(200, json={"status": "running"})
            return httpx.Response(
                200,
                json={
                    "status": "exited",
                    "exit_code": 1,
                    "duration_ms": 1234,
                    "stdout": "1 failed\n",
                    "stderr": "boom\n",
                    "stdout_bytes": 9,
                    "stderr_bytes": 5,
                    "output_truncated": False,
                },
            )
        if request.method == "POST" and path.endswith("/databases"):
            name = "d_" + body["database_id"].replace("-", "")
            return httpx.Response(
                201, json={"name": name, "url": f"postgresql://app:pw@db:5432/{name}"}
            )
        if request.method == "POST" and path.endswith("/services"):
            return httpx.Response(201, json={"service_id": body["service_id"], "status": "running"})
        if request.method == "POST" and path.endswith("/probe"):
            return httpx.Response(200, json={"reachable": True, "status_code": 200})
        if request.method == "GET" and "/services/" in path:
            return httpx.Response(200, json={"status": "running", "exit_code": None})
        if request.method == "DELETE" and "/services/" in path:
            return httpx.Response(200, json={"status": "exited", "log_tail": "started\n"})
        if request.method == "DELETE":
            return httpx.Response(200, json={"status": "destroyed"})
        return httpx.Response(404, json={"code": "not_found"})


def client(runner: FakeRunner, root: Path) -> RunnerSandbox:
    return RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=root,
        transport=httpx.MockTransport(runner),
    )


async def test_exec_services_and_release(tmp_path: Path) -> None:
    runner = FakeRunner()
    sandbox = client(runner, tmp_path)
    assert (sandbox.isolated, sandbox.egress, sandbox.host) == (True, False, "runner")
    workdir = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    workdir.mkdir(parents=True)

    result = await sandbox.exec(workdir, ["pytest", "-q"], cwd="backend", env={"CI": "1"})
    assert (result.status, result.exit_code, result.stdout, result.stderr, result.duration_ms) == (
        "exited",
        1,
        "1 failed\n",
        "boom\n",
        1234,
    )
    created = runner.calls[0]
    assert created[:2] == ("POST", "/v1/sandboxes")
    assert created[2]["workspace_path"] == f"{ORG}/{PROJECT}/worktrees/_run-1"
    assert (created[2]["org_id"], created[2]["project_id"], created[2]["image"]) == (
        ORG,
        PROJECT,
        "python312",
    )
    started = runner.calls[1][2]
    assert (started["argv"], started["cwd"], started["env"], started["timeout_s"]) == (
        ["pytest", "-q"],
        "backend",
        {"CI": "1"},
        900,
    )
    assert runner.polls == 2  # polled until it ended

    # The same work directory reuses its sandbox.
    await sandbox.exec(workdir, ["ls"])
    # Without the proxy configured, an egress request is not forwarded; with it, it is.
    await sandbox.exec(workdir, ["pip", "install", "x"], egress="pypi")
    assert "egress_profile" not in runner.calls[-2][2]
    sandbox.egress = True
    runner.polls = 0
    await sandbox.exec(workdir, ["pip", "install", "x"], egress="pypi")
    posted = next(c for c in reversed(runner.calls) if c[0] == "POST" and c[1].endswith("/exec"))
    assert posted[2]["egress_profile"] == "pypi"
    assert sum(1 for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")) == 1

    # A database is asked of the same sandbox; every call is a new one.
    first, second = await sandbox.database(workdir), await sandbox.database(workdir)
    assert first is not None
    assert first.startswith("postgresql://app:pw@db:5432/d_")
    assert first != second
    assert sum(1 for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")) == 1

    # A command for another image gets its own sandbox for the same work directory.
    runner.polls = 0
    await sandbox.exec(workdir, ["npm", "run", "build"], cwd="frontend", image="node22")
    opened = [c[2] for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]
    assert [c["image"] for c in opened] == ["python312", "node22"]
    assert opened[0]["workspace_path"] == opened[1]["workspace_path"]
    runner.polls = 0
    await sandbox.exec(workdir, ["npm", "test"], cwd="frontend", image="node22")
    assert sum(1 for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")) == 2

    handle = await sandbox.start_service(workdir, "backend", ["uvicorn", "app.main:app"], port=8000)
    assert await sandbox.service_exit(handle) is None
    assert await sandbox.probe(handle, "/health") == 200
    assert await sandbox.stop_service(handle) == "started\n"

    await sandbox.release(workdir)
    assert runner.calls[-1][0] == "DELETE"
    await sandbox.release(workdir)  # nothing left to free
    # Both sandboxes of the work directory were destroyed, once.
    assert sum(1 for c in runner.calls if c[0] == "DELETE" and "/services/" not in c[1]) == 2
    await sandbox.aclose()


async def test_node_sandboxes_keep_their_packages_in_memory(tmp_path: Path) -> None:
    runner = FakeRunner()
    sandbox = client(runner, tmp_path)
    workdir = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    (workdir / "frontend").mkdir(parents=True)
    (workdir / "package.json").write_text("{}", encoding="utf-8")
    (workdir / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    (workdir / "web").mkdir()  # no package.json: not a Node project

    def opened() -> list[dict[str, Any]]:
        return [c[2] for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]

    # Without egress nothing is installed, so what is in the workspace must stay visible.
    await sandbox.exec(workdir, ["npm", "test"], image="node22")
    assert "dependency_dirs" not in opened()[-1]
    assert not (workdir / "frontend" / "node_modules").exists()
    await sandbox.release(workdir)

    sandbox.egress = True
    await sandbox.exec(workdir, ["npm", "test"], image="node22")
    assert opened()[-1]["dependency_dirs"] == ["node_modules", "frontend/node_modules"]
    # The mount points exist before the sandbox starts (Docker Desktop could not create them).
    assert (workdir / "node_modules").is_dir()
    assert (workdir / "frontend" / "node_modules").is_dir()
    assert not (workdir / "web" / "node_modules").exists()
    await sandbox.exec(workdir, ["pytest"])  # the Python image installs elsewhere
    assert "dependency_dirs" not in opened()[-1]
    await sandbox.aclose()


async def test_unavailable_runner_and_bad_paths(tmp_path: Path) -> None:
    runner = FakeRunner()
    sandbox = client(runner, tmp_path)
    workdir = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    workdir.mkdir(parents=True)
    for status in (429, 502):
        runner.fail = status
        with pytest.raises(SandboxUnavailableError):
            await sandbox.exec(workdir, ["ls"])
    runner.fail = 400
    with pytest.raises(RuntimeError, match="refused"):
        await sandbox.exec(workdir, ["ls"])
    with pytest.raises(RuntimeError, match="outside the workspace root"):
        await sandbox.exec(tmp_path.parent, ["ls"])

    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    offline = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=tmp_path,
        transport=httpx.MockTransport(down),
    )
    with pytest.raises(SandboxUnavailableError, match="unreachable"):
        await offline.exec(workdir, ["ls"])


def test_runner_settings() -> None:
    with pytest.raises(ValidationError, match="SANDBOX_RUNNER_KEY"):
        Settings(
            env=Environment.LOCAL,
            sandbox_backend="runner",
            sandbox_runner_url="http://runner:8100",
            sandbox_runner_key=SecretStr("worker:short"),
        )
    settings = Settings(
        env=Environment.LOCAL,
        sandbox_backend="runner",
        sandbox_runner_url="http://runner:8100",
        sandbox_runner_key=SecretStr(f"worker:{SECRET}"),
    )
    made = create_sandbox_client("runner", settings)
    assert isinstance(made, RunnerSandbox)
    assert (made.key_id, made.secret, made.image) == ("worker", SECRET, "python312")


async def test_a_sandbox_the_runner_lost_is_created_again(tmp_path: Path) -> None:
    """After a runner restart its sandboxes are gone; the worker still knows their ids. The
    first request that hits "no such sandbox" makes a new sandbox and goes through, once."""
    runner = FakeRunner()
    sandbox = client(runner, tmp_path)
    work = tmp_path / ORG / PROJECT / "worktrees" / "_preview-x"
    work.mkdir(parents=True)
    first = await sandbox.start_service(work, "backend", ["serve"], port=8000)
    assert first.ref is not None
    lost = first.ref.split("/")[3]

    forgotten = {lost}
    original = runner.__call__

    def restarted(request: httpx.Request) -> httpx.Response:
        if any(f"/v1/sandboxes/{sid}/" in request.url.path for sid in forgotten):
            runner.calls.append((request.method, request.url.path, None))
            return httpx.Response(404, json={"code": "not_found", "detail": "no such sandbox"})
        return original(request)

    sandbox._http._transport = httpx.MockTransport(restarted)
    again = await sandbox.start_service(work, "backend", ["serve"], port=8000)
    assert again.ref is not None
    fresh = again.ref.split("/")[3]
    assert fresh != lost  # a new sandbox, made after the 404
    created = [c for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]
    assert len(created) == 2
    # The new sandbox is remembered: the next command goes straight to it.
    url = await sandbox.database(work)
    assert url is not None
    assert url.startswith("postgresql://")
    assert len([c for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]) == 2

    # Lost again later: the same recovery, one more new sandbox, and the command runs.
    forgotten.add(fresh)
    result = await sandbox.exec(work, ["true"])
    assert result.status == "exited"
    assert len([c for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]) == 3


async def test_a_clone_runs_in_a_one_off_import_sandbox(tmp_path: Path) -> None:
    runner = FakeRunner()
    sandbox = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=tmp_path,
        egress=True,
        transport=httpx.MockTransport(runner),
    )
    work = tmp_path / ORG / PROJECT / "imports" / "s1"
    work.mkdir(parents=True)
    result = await sandbox.import_exec(
        work, ["sh", "-c", "clone"], stdin="user\ntoken\n", timeout_s=600
    )
    assert result.status == "exited"
    create = next(c for c in runner.calls if c[1] == "/v1/sandboxes")
    assert (create[2]["kind"], create[2]["workspace_path"]) == (
        "import",
        f"{ORG}/{PROJECT}/imports/s1",
    )
    run = next(c for c in runner.calls if c[0] == "POST" and c[1].endswith("/exec"))
    assert (run[2]["egress_profile"], run[2]["stdin"]) == ("git-import", "user\ntoken\n")
    assert "token" not in json.dumps(run[2]["argv"])
    assert runner.calls[-1][0] == "DELETE"  # the sandbox goes, whatever happened

    # A failure still removes the sandbox; without egress there is no clone at all.
    runner.calls.clear()
    runner.polls = 0
    runner.fail = None
    no_egress = client(runner, tmp_path)
    with pytest.raises(SandboxUnavailableError, match="egress"):
        await no_egress.import_exec(work, ["sh"], stdin=None, timeout_s=60)
    assert runner.calls == []


async def test_a_post_answered_late_is_asked_again_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 10-build load test: a loaded runner answered a ``backend_start`` request too late
    (``ReadTimeout``) and the gate became an infrastructure error. A POST or DELETE is idempotent
    on its id, so it is asked again, once; a second late answer, a refused connection or a
    late GET still raise."""
    import aifp.sandbox.runner as runner_module

    monkeypatch.setattr(runner_module, "TIMEOUT_PAUSE_S", 0.0)
    late: dict[str, int] = {}
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        asked.append(key)
        if late.get(key, 0) > 0:
            late[key] -= 1
            raise httpx.ReadTimeout("slow", request=request)
        if request.url.path.endswith("/connect"):
            raise httpx.ConnectTimeout("no route", request=request)
        return httpx.Response(200, json={"ok": True})

    sandbox = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=tmp_path,
        transport=httpx.MockTransport(answer),
    )
    late["POST /v1/sandboxes/a/services"] = 1
    assert await sandbox._call("POST", "/v1/sandboxes/a/services", {"x": 1}) == {"ok": True}
    assert asked.count("POST /v1/sandboxes/a/services") == 2

    late["POST /v1/sandboxes/b/databases"] = 2
    with pytest.raises(SandboxUnavailableError, match="ReadTimeout"):
        await sandbox._call("POST", "/v1/sandboxes/b/databases", {})
    assert asked.count("POST /v1/sandboxes/b/databases") == 2

    late["GET /v1/health"] = 1
    with pytest.raises(SandboxUnavailableError, match="ReadTimeout"):
        await sandbox._call("GET", "/v1/health")
    assert asked.count("GET /v1/health") == 1

    with pytest.raises(SandboxUnavailableError, match="ConnectTimeout"):
        await sandbox._call("POST", "/v1/connect", {})
    assert asked.count("POST /v1/connect") == 1
    await sandbox.aclose()


async def test_a_php_sandbox_keeps_its_vendor_in_memory_where_the_runner_takes_it(
    tmp_path: Path,
) -> None:
    """A live Laravel migration's ``composer install`` wrote vendor/ on the mounted workspace
    and ran past Composer's own 300 s for one package's unzip. A runner that lists ``vendor``
    in its health keeps it in the sandbox's memory; an older runner, which would refuse the
    name and so every PHP sandbox, is never asked for it."""

    class Runner(FakeRunner):
        def __init__(self, names: list[str] | None) -> None:
            super().__init__()
            self.names = names

        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/health":
                self.calls.append(("GET", "/v1/health", {}))
                body: dict[str, Any] = {"status": "ok", "capacity": 10}
                if self.names is not None:
                    body["dependency_dirs"] = self.names
                return httpx.Response(200, json=body)
            return super().__call__(request)

    workdir = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    workdir.mkdir(parents=True)
    (workdir / "composer.json").write_text("{}", encoding="utf-8")

    def opened(runner: FakeRunner) -> list[dict[str, Any]]:
        return [c[2] for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]

    current = Runner(["node_modules", "vendor"])
    sandbox = client(current, tmp_path)
    sandbox.egress = True
    await sandbox.exec(workdir, ["composer", "install"], image="php83")
    assert opened(current)[-1]["dependency_dirs"] == ["vendor"]
    assert (workdir / "vendor").is_dir()  # the mount point exists before the sandbox starts
    await sandbox.release(workdir)
    await sandbox.exec(workdir, ["composer", "install"], image="php83")
    assert sum(c[1] == "/v1/health" for c in current.calls) == 1  # asked once
    await sandbox.exec(workdir, ["pytest"])  # the Python image: nothing in memory
    assert "dependency_dirs" not in opened(current)[-1]
    await sandbox.aclose()

    older = Runner(None)
    sandbox = client(older, tmp_path)
    sandbox.egress = True
    await sandbox.exec(workdir, ["composer", "install"], image="php83")
    assert "dependency_dirs" not in opened(older)[-1]
    await sandbox.aclose()
