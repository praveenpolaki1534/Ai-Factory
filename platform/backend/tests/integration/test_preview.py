"""Preview sessions (13 §2.18, 08 Part D): the project's checkpoint is checked out, its server
is started in a preview sandbox and answers, a restart replaces it, a stop ends it, and an
application that does not start is reported with the end of its output.

Real git, PostgreSQL and a real server process (the local development sandbox). Reaching the
application through the preview gateway is not part of this."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import secrets
import shutil
import socket
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.main_api import create_app
from aifp.preview import tokens
from aifp.preview.service import HANDLERS, SANDBOX_UNAVAILABLE, UNEXPECTED, PreviewManager
from aifp.sandbox.client import LocalProcessSandbox, SandboxUnavailableError, ServiceHandle
from aifp.sandbox.runner import UnknownSandboxError, sign
from aifp.sandbox.service import SandboxService
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, ApiUser, Users, make_settings, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import app_sessions  # noqa: F401 - fixture
from tests.integration.test_db_migration_gate import APP_SQLITE, ENV, INI, ITEMS, MAKO
from tests.integration.test_gates_runtime import APP

BROKEN = "raise RuntimeError('the application cannot start: missing SETTING')\n"


def archive(entries: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return data.getvalue()


class Harness:
    """A project whose code came from a ZIP, and the worker's preview jobs run in-process."""

    def __init__(
        self,
        user: ApiUser,
        project: str,
        sessions: async_sessionmaker[AsyncSession],
        ws: WorkspaceService,
        owner_url: str,
    ) -> None:
        self.user = user
        self.project = project
        self.base = f"/api/v1/projects/{project}"
        self.owner_url = owner_url
        self.ws = ws
        manager = PreviewManager(
            sessions=sessions,
            sandboxes=SandboxService(sessions, LocalProcessSandbox()),
            workspace=ws,
            probe_timeout_s=60,
        )
        self.manager = manager
        self.ctx = JobContext(
            app_sessions=sessions,
            services={
                "workspace": ws,
                "object_store": LocalObjectStore(OBJECT_ROOT),
                "previews": manager,
            },
        )

    async def import_zip(self, entries: dict[str, str]) -> None:
        sent = await self.user.post(
            f"{self.base}/repository/upload",
            files={"file": ("app.zip", archive(entries), "application/zip")},
        )
        assert sent.status_code == 202, sent.text
        payload = {"source_id": sent.json()["id"], "project_id": self.project}
        await source_import(
            Job(1, self.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), self.ctx
        )

    async def pump(self) -> list[str]:
        """Run the queued preview jobs, oldest first, as the worker would."""
        rows = await owner_sql(
            self.owner_url,
            "UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE status = 'queued' "
            "AND job_type LIKE 'preview_%' RETURNING id, job_type, payload",
        )
        ran: list[str] = []
        for job_id, job_type, payload in sorted(rows):
            job = Job(job_id, self.user.org_id, "sandbox", job_type, payload, 1, 1, 0)
            await HANDLERS[job_type](job, self.ctx)
            ran.append(job_type)
        return ran

    async def state(self) -> dict[str, Any]:
        answer = await self.user.get(f"{self.base}/preview")
        assert answer.status_code == 200, answer.text
        body: dict[str, Any] = answer.json()
        return body


@pytest.fixture
async def harness(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> Harness:
    user = await users.register("previewer@preview.test", "Preview Co")
    created = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    return Harness(user, created.json()["id"], app_sessions, workspace, db_urls[1])


async def answers(port: int, path: str = "/health") -> int | None:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            return (await client.get(f"http://127.0.0.1:{port}{path}")).status_code
    except httpx.HTTPError:
        return None


async def test_a_preview_starts_answers_restarts_and_stops(harness: Harness, users: Users) -> None:
    h = harness
    assert await h.state() == {
        "preview_id": None,
        "status": None,
        "commit_sha": None,
        "stop_reason": None,
        "error": None,
        "expires_at": None,
        "created_at": None,
        "sandbox": None,
        "sessions": [],
    }
    early = await h.user.post(f"{h.base}/preview/start", json={"ref": "head", "services": None})
    assert early.status_code == 409, early.text  # nothing to preview yet
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})

    started = await h.user.post(f"{h.base}/preview/start", json={"ref": "head", "services": None})
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["status"], body["sessions"]) == ("starting", [])
    assert body["sandbox"] == {"id": None, "status": "provisioning", "image": None}
    assert len(body["preview_id"]) == 26
    again = await h.user.post(f"{h.base}/preview/start")
    assert again.json()["preview_id"] == body["preview_id"]  # the same preview, not a second one

    # --- the worker checks the code out and starts the server
    assert await h.pump() == ["preview_start"]
    ready = await h.state()
    assert (ready["status"], ready["error"]) == ("ready", None)
    [backend] = ready["sessions"]
    assert backend["id"] == f"{body['preview_id']}--backend"
    assert (backend["service_name"], backend["status"], backend["url"]) == (
        "backend",
        "ready",
        None,
    )
    port = backend["container_port"]
    assert await answers(port) == 200  # the application really runs
    assert ready["sandbox"]["status"] == "ready"
    tree = h.ws.preview_worktree(h.user.org_id, UUID(h.project), body["preview_id"])
    assert (tree / "app" / "main.py").read_text(encoding="utf-8") == APP
    [sandbox] = (await h.user.get(f"{h.base}/sandboxes", params={"kind": "preview"})).json()[
        "items"
    ]
    execs = (await h.user.get(f"{h.base}/sandboxes/{sandbox['id']}/execs")).json()["items"]
    assert [(e["origin"], e["status"]) for e in execs] == [("preview", "running")]

    # --- a restart replaces the server
    restart = await h.user.post(f"{h.base}/preview/restart", json={"service": "backend"})
    assert (restart.status_code, restart.json()["status"]) == (202, "starting")
    assert await h.pump() == ["preview_restart"]
    after = await h.state()
    [backend] = after["sessions"]
    assert (after["status"], backend["status"]) == ("ready", "ready")
    assert await answers(backend["container_port"]) == 200
    assert backend["container_port"] != port
    assert await answers(port) is None  # the old server is gone
    unknown = await h.user.post(f"{h.base}/preview/restart", json={"service": "frontend"})
    assert (unknown.status_code, unknown.json()["code"]) == (409, "preview_not_running")

    # --- who may do what
    stranger = await users.register("stranger@preview.test", "Elsewhere")
    for method, path in (("get", ""), ("post", "/start"), ("post", "/stop"), ("post", "/restart")):
        call = getattr(stranger, method)
        assert (await call(f"{h.base}/preview{path}")).status_code == 404, path

    # --- a stop ends the server, the sandbox and the worktree
    stopped = await h.user.post(f"{h.base}/preview/stop")
    assert (stopped.status_code, stopped.json()["status"]) == (202, "stopped")
    assert stopped.json()["stop_reason"] == "user"
    assert await h.pump() == ["preview_stop"]
    assert await answers(backend["container_port"]) is None
    final = await h.state()
    assert [s["status"] for s in final["sessions"]] == ["stopped"]
    assert not tree.exists()
    ended = (await h.user.get(f"{h.base}/sandboxes/{sandbox['id']}/execs")).json()["items"]
    assert {e["status"] for e in ended} == {"killed"}
    assert (await h.user.post(f"{h.base}/preview/stop")).json()["status"] == "stopped"  # no-op
    nothing = await h.user.post(f"{h.base}/preview/restart")
    assert nothing.status_code == 409
    events = await owner_sql(
        h.owner_url,
        "SELECT type FROM run_events WHERE project_id = :p AND type LIKE 'preview.%' ORDER BY id",
        {"p": UUID(h.project)},
    )
    assert [e[0] for e in events] == [
        "preview.starting",
        "preview.ready",
        "preview.starting",
        "preview.ready",
        "preview.stopped",
    ]


async def test_an_application_that_does_not_start_is_reported(harness: Harness) -> None:
    h = harness
    await h.import_zip(
        {"app/__init__.py": "", "app/main.py": BROKEN, "requirements.txt": "fastapi\n"}
    )
    assert (await h.user.post(f"{h.base}/preview/start")).status_code == 202
    assert await h.pump() == ["preview_start"]
    failed = await h.state()
    assert (failed["status"], failed["error"]) == ("error", "The backend did not start")
    [backend] = failed["sessions"]
    assert backend["status"] == "error"
    assert "missing SETTING" in backend["error"]  # the end of the server's output

    # Starting again replaces the failed preview with a new one.
    retry = await h.user.post(f"{h.base}/preview/start")
    assert retry.status_code == 202, retry.text
    assert retry.json()["preview_id"] != failed["preview_id"]
    assert sorted(await h.pump()) == ["preview_start", "preview_stop"]
    rows = await owner_sql(
        h.owner_url,
        "SELECT status, stop_reason FROM preview_sessions WHERE project_id = :p "
        "ORDER BY created_at",
        {"p": UUID(h.project)},
    )
    assert [tuple(r) for r in rows] == [("stopped", "error"), ("error", None)]


async def test_a_restart_after_the_runner_lost_the_sandbox_starts_again(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sandbox runner that restarted (or reaped the container) no longer knows the preview's
    sandbox: its services and its database went with it. A restart starts them again, with a
    new database, where it used to fail on stopping the old service and leave the preview
    starting for ever."""
    h = harness
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    sandbox_client = h.manager.sandboxes.client
    database, stop_service = sandbox_client.database, sandbox_client.stop_service
    asked: list[str | None] = []

    async def recording(workdir: Path, image: str | None = None) -> str | None:
        asked.append(image)
        return await database(workdir, image)

    monkeypatch.setattr(sandbox_client, "database", recording)
    await h.user.post(f"{h.base}/preview/start")
    assert await h.pump() == ["preview_start"]
    [old] = (await h.state())["sessions"]

    async def lost(handle: ServiceHandle) -> str:
        await stop_service(handle)  # as the runner's restart ended the local process
        msg = "sandbox-runner refused DELETE: 404 no such sandbox"
        raise UnknownSandboxError(msg)

    monkeypatch.setattr(sandbox_client, "stop_service", lost)
    assert (await h.user.post(f"{h.base}/preview/restart")).status_code == 202
    assert await h.pump() == ["preview_restart"]
    after = await h.state()
    [backend] = after["sessions"]
    assert (after["status"], after["error"], backend["status"]) == ("ready", None, "ready")
    assert await answers(backend["container_port"]) == 200
    assert await answers(old["container_port"]) is None
    assert asked == ["python312", "python312"]  # a new database: the old one went too

    # A stop completes too when the runner no longer knows the sandbox: it is already gone.
    async def gone(workdir: Path) -> None:
        msg = "sandbox-runner refused DELETE: 404 no such sandbox"
        raise UnknownSandboxError(msg)

    monkeypatch.setattr(sandbox_client, "release", gone)
    tree = h.ws.preview_worktree(h.user.org_id, UUID(h.project), str(after["preview_id"]))
    await h.user.post(f"{h.base}/preview/stop")
    assert await h.pump() == ["preview_stop"]
    assert [s["status"] for s in (await h.state())["sessions"]] == ["stopped"]
    assert await answers(backend["container_port"]) is None
    assert not tree.exists()
    [record] = await owner_sql(
        h.owner_url,
        "SELECT status FROM sandbox_environments WHERE project_id = :p AND kind = 'preview'",
        {"p": UUID(h.project)},
    )
    assert record[0] == "destroyed"


async def test_a_start_that_fails_unexpectedly_ends_in_an_error(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview job runs once: starting twice would start the servers twice. When it fails on
    something unforeseen, the job fails and the preview ends in an error a person can act on,
    instead of starting for ever; starting it again replaces it."""
    h = harness
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    sandbox_client = h.manager.sandboxes.client
    start_service = sandbox_client.start_service

    async def broken(*args: Any, **kwargs: Any) -> ServiceHandle:
        msg = "the runner answered nonsense"
        raise RuntimeError(msg)

    monkeypatch.setattr(sandbox_client, "start_service", broken)
    await h.user.post(f"{h.base}/preview/start")
    with pytest.raises(RuntimeError, match="nonsense"):
        await h.pump()
    failed = await h.state()
    assert (failed["status"], failed["error"]) == ("error", UNEXPECTED)
    [backend] = failed["sessions"]  # recorded although never reached, so a restart starts it
    assert (backend["service_name"], backend["status"]) == ("backend", "error")

    monkeypatch.setattr(sandbox_client, "start_service", start_service)
    assert (await h.user.post(f"{h.base}/preview/restart")).status_code == 202
    assert await h.pump() == ["preview_restart"]
    ready = await h.state()
    [backend] = ready["sessions"]
    assert (ready["status"], backend["status"]) == ("ready", "ready")
    assert await answers(backend["container_port"]) == 200

    # The same for a restart: the service it was restarting is in error.
    monkeypatch.setattr(sandbox_client, "start_service", broken)
    assert (await h.user.post(f"{h.base}/preview/restart")).status_code == 202
    with pytest.raises(RuntimeError, match="nonsense"):
        await h.pump()
    again = await h.state()
    [backend] = again["sessions"]
    assert (again["status"], again["error"], backend["status"]) == ("error", UNEXPECTED, "error")

    monkeypatch.setattr(sandbox_client, "start_service", start_service)
    retry = await h.user.post(f"{h.base}/preview/start")
    assert retry.json()["preview_id"] != failed["preview_id"]
    assert sorted(await h.pump()) == ["preview_start", "preview_stop"]
    assert (await h.state())["status"] == "ready"
    await h.user.post(f"{h.base}/preview/stop")
    await h.pump()


async def test_a_restart_the_runner_does_not_answer_says_so(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live restart during a build's checkpoint gates got a ReadTimeout from the loaded runner
    and ended as "an unexpected error". It is infrastructure: the preview says the sandbox is not
    available, the job does not fail, and a restart afterwards brings it back."""
    h = harness
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    sandbox_client = h.manager.sandboxes.client
    start_service = sandbox_client.start_service
    await h.user.post(f"{h.base}/preview/start")
    assert await h.pump() == ["preview_start"]

    async def late(*args: Any, **kwargs: Any) -> ServiceHandle:
        msg = "sandbox-runner unreachable: ReadTimeout"
        raise SandboxUnavailableError(msg)

    monkeypatch.setattr(sandbox_client, "start_service", late)
    assert (await h.user.post(f"{h.base}/preview/restart")).status_code == 202
    assert await h.pump() == ["preview_restart"]  # no exception: the job succeeds
    failed = await h.state()
    [backend] = failed["sessions"]
    assert (failed["status"], failed["error"]) == ("error", SANDBOX_UNAVAILABLE)
    assert backend["status"] == "error"

    monkeypatch.setattr(sandbox_client, "start_service", start_service)
    assert (await h.user.post(f"{h.base}/preview/restart")).status_code == 202
    assert await h.pump() == ["preview_restart"]
    ready = await h.state()
    [backend] = ready["sessions"]
    assert (ready["status"], backend["status"]) == ("ready", "ready")
    assert await answers(backend["container_port"]) == 200
    await h.user.post(f"{h.base}/preview/stop")
    await h.pump()


# --- opening a preview from a browser: the exchange URL and the gateway's route lookup ---------

HMAC_SECRET = "gateway-route-lookup-secret-0123456789abcdef"


@pytest.fixture
async def keyed(
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> AsyncIterator[tuple[Harness, str]]:
    """A harness whose api signs preview tokens and answers the gateway's route lookups."""
    private, public = tokens.new_pair()
    app = create_app(
        make_settings(
            db_urls[0],
            preview_signing_key=SecretStr(private),
            sandbox_runner_hmac_secret=SecretStr(HMAC_SECRET),
        )
    )
    factory = Users(app)
    try:
        user = await factory.register("opener@preview.test", "Open Co")
        created = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
        yield Harness(user, created.json()["id"], app_sessions, workspace, db_urls[1]), public
    finally:
        await factory.close()
        await app.state.engine.dispose()


def signed(path: str, *, nonce: str | None = None, secret: str = HMAC_SECRET) -> dict[str, str]:
    timestamp = str(int(time.time()))
    nonce = nonce or secrets.token_hex(16)
    return {
        "X-AIFP-Key-Id": "gateway",
        "X-AIFP-Timestamp": timestamp,
        "X-AIFP-Nonce": nonce,
        "X-AIFP-Signature": sign(secret, timestamp, nonce, "GET", path, b""),
    }


def cookie_of(response: httpx.Response) -> str:
    """The ``name=value`` of the cookie a gateway exchange set."""
    return response.headers["set-cookie"].split(";")[0]


def decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


async def test_a_ready_preview_gets_a_signed_url_and_a_route(keyed: tuple[Harness, str]) -> None:
    h, public = keyed
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    started = (await h.user.post(f"{h.base}/preview/start")).json()
    pid = started["preview_id"]
    not_yet = await h.user.post(f"{h.base}/preview/{pid}/url")
    assert (not_yet.status_code, not_yet.json()["code"]) == (409, "preview_not_running")
    assert await h.pump() == ["preview_start"]
    port = (await h.state())["sessions"][0]["container_port"]

    # --- the exchange URL: on the preview's own host, with a token only the api can sign
    issued = await h.user.post(f"{h.base}/preview/{pid}/url")
    assert issued.status_code == 200, issued.text
    body = issued.json()
    prefix = f"http://{pid}.preview.localhost:8200/__aifp/auth?t="
    assert body["url"].startswith(prefix)
    assert body["expires_in"] == 300
    # A FastAPI backend with no frontend opens on its API docs, not on a 404 at `/`.
    token, _, landing = body["url"].removeprefix(prefix).partition("&")
    assert landing == "next=/docs"
    header, payload, signature = token.split(".")
    assert json.loads(decode(header)) == {"alg": "EdDSA", "typ": "JWT"}
    Ed25519PublicKey.from_public_bytes(decode(public)).verify(
        decode(signature), f"{header}.{payload}".encode()
    )  # raises when the signature is not the api's
    claims = json.loads(decode(payload))
    assert (claims["aud"], claims["pid"], claims["prj"]) == ("preview", pid, h.project)
    assert (claims["sub"], claims["org"]) == (str(h.user.id), str(h.user.org_id))
    assert claims["exp"] - claims["iat"] == 300
    other = (await h.user.post(f"{h.base}/preview/{pid}/url")).json()["url"]
    assert other != body["url"]  # a fresh token each time
    service = await h.user.post(f"{h.base}/preview/{pid}--backend/url")
    assert service.json()["url"].startswith(f"http://{pid}--backend.preview.localhost:8200/")
    absent = await h.user.post(f"{h.base}/preview/{pid}--frontend/url")
    assert absent.status_code == 409
    for wrong in ("a" * 26, "not-an-id", pid.upper()):
        assert (await h.user.post(f"{h.base}/preview/{wrong}/url")).status_code == 404, wrong

    # --- the gateway's lookup: signed, once per nonce, and nothing about the tenant
    path = f"/internal/preview-routes/{pid}"
    client = h.user.client
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=signed(path, secret="x" * 40))).status_code == 401
    headers = signed(path)
    found = await client.get(path, headers=headers)
    assert found.status_code == 200, found.text
    route = found.json()
    assert route["status"] == "ready"
    assert route["routes"] == [
        {
            "path_prefix": "/",
            "service": "backend",
            "upstream_host": "127.0.0.1",
            "upstream_port": port,
        }
    ]
    assert route["services"] == [{"name": "backend", "host": "127.0.0.1", "port": port}]
    assert len(route["token_hash"]) == 64
    assert set(route) == {"preview_id", "status", "routes", "services", "token_hash", "expires_at"}
    assert (await client.get(path, headers=headers)).status_code == 401  # a replayed request
    unknown = f"/internal/preview-routes/{'b' * 26}"
    assert (await client.get(unknown, headers=signed(unknown))).status_code == 404

    # --- a restart rotates the hash (old cookies die); a stop removes the route
    await h.user.post(f"{h.base}/preview/restart")
    assert await h.pump() == ["preview_restart"]
    rotated = (await client.get(path, headers=signed(path))).json()
    assert rotated["token_hash"] != route["token_hash"]
    await h.user.post(f"{h.base}/preview/stop")
    assert await h.pump() == ["preview_stop"]
    assert (await client.get(path, headers=signed(path))).status_code == 404
    assert (await h.user.post(f"{h.base}/preview/{pid}/url")).status_code == 409


async def test_without_a_signing_key_the_api_offers_no_urls_and_no_routes(harness: Harness) -> None:
    h = harness
    assert (await h.user.post(f"{h.base}/preview/{'a' * 26}/url")).status_code == 404
    path = f"/internal/preview-routes/{'a' * 26}"
    assert (await h.user.client.get(path, headers=signed(path))).status_code == 404


# --- the whole chain: api, gateway process, token, route lookup, application ------------------

GATEWAY_DIR = Path(__file__).resolve().parents[3] / "preview-gateway"
TSX = GATEWAY_DIR / "node_modules" / "tsx" / "dist" / "cli.mjs"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.skipif(
    shutil.which("node") is None or not TSX.is_file(),
    reason="needs Node and the preview gateway's dependencies (npm ci in platform/preview-gateway)",
)
async def test_a_browser_reaches_the_application_through_the_gateway(
    keyed: tuple[Harness, str],
) -> None:
    h, public = keyed
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    pid = (await h.user.post(f"{h.base}/preview/start")).json()["preview_id"]
    assert await h.pump() == ["preview_start"]

    # The api on a real port, so the gateway process can ask it for routes.
    api_port, gateway_port = free_port(), free_port()
    app = h.user.client._transport.app  # type: ignore[attr-defined]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="warning", lifespan="off")
    )
    serving = asyncio.create_task(server.serve())
    gateway = await asyncio.create_subprocess_exec(
        "node",
        str(TSX),
        "src/main.ts",
        cwd=str(GATEWAY_DIR),
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("AIFP_")},
            "AIFP_ENV": "local",
            "AIFP_PREVIEW_GATEWAY_PORT": str(gateway_port),
            "AIFP_PREVIEW_DOMAIN": "preview.localhost:8200",
            "AIFP_APP_BASE_URL": "http://localhost:5173",
            "AIFP_SANDBOX_RUNNER_ROUTES_URL": f"http://127.0.0.1:{api_port}/internal/preview-routes",
            "AIFP_SANDBOX_RUNNER_HMAC_SECRET": HMAC_SECRET,
            "AIFP_PREVIEW_VERIFY_KEYS": public,
        },
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    host = {"Host": f"{pid}.preview.localhost:8200"}
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{gateway_port}") as browser:
            for _ in range(100):  # the gateway and the api come up
                try:
                    if (await browser.get("/healthz")).status_code == 200 and server.started:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.2)
            else:
                pytest.fail("the gateway did not start")

            # Without the link there is nothing to see.
            assert (await browser.get("/health", headers=host)).status_code == 401

            # The link the workspace gets from the api, opened as a browser would.
            link = (await h.user.post(f"{h.base}/preview/{pid}/url")).json()["url"]
            path = link.removeprefix(f"http://{pid}.preview.localhost:8200")
            exchanged = await browser.get(path, headers=host)
            assert exchanged.status_code == 302, exchanged.text
            # A FastAPI backend with no frontend: the browser lands on its API docs.
            assert exchanged.headers["location"] == "/docs"
            docs = await browser.get("/docs", headers={**host, "Cookie": cookie_of(exchanged)})
            assert docs.status_code == 200
            assert "swagger" in docs.text.lower()
            cookie = cookie_of(exchanged)
            assert (await browser.get(path, headers=host)).status_code == 401  # single use

            # The application answers through the gateway.
            answer = await browser.get("/health", headers={**host, "Cookie": cookie})
            assert answer.status_code == 200, answer.text
            assert answer.json() == {"status": "ok"}
            assert answer.headers["content-security-policy"] == (
                "frame-ancestors http://localhost:5173"
            )
            assert answer.headers["x-robots-tag"] == "noindex, nofollow"
            made = await browser.post(
                "/items", headers={**host, "Cookie": cookie}, json={"name": "tea"}
            )
            assert made.status_code == 201, made.text

            # Another preview's host is another world.
            other = {"Host": f"{'b' * 26}.preview.localhost:8200", "Cookie": cookie}
            assert (await browser.get("/health", headers=other)).status_code == 404
    finally:
        gateway.kill()
        await gateway.wait()
        server.should_exit = True
        await serving
        await h.user.post(f"{h.base}/preview/stop")
        await h.pump()


# --- a database for the previewed application --------------------------------------------------


async def test_a_preview_gets_a_migrated_database(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project with migrations: they are applied before the server starts, the application
    reads its table, and a restart keeps the data. On the local sandbox the database is a
    SQLite file in the preview worktree; the container runner gives a PostgreSQL database."""
    h = harness
    # The container runner puts a database on the network of the sandbox of the image it is
    # asked for: the stack's own, where its backend runs (a Laravel app reaches host "db" only
    # from the PHP image's sandbox).
    sandbox_client = h.manager.sandboxes.client
    database = sandbox_client.database
    asked: list[str | None] = []

    async def recording(workdir: Path, image: str | None = None) -> str | None:
        asked.append(image)
        return await database(workdir, image)

    monkeypatch.setattr(sandbox_client, "database", recording)
    app = APP_SQLITE.replace(
        '@app.get("/health")',
        '@app.post("/items", status_code=201)\n'
        "def add() -> dict[str, bool]:\n"
        "    with engine.begin() as connection:\n"
        '        connection.execute(text("INSERT INTO items DEFAULT VALUES"))\n'
        '    return {"ok": True}\n\n\n'
        '@app.get("/health")',
    )
    await h.import_zip(
        {
            "app/__init__.py": "",
            "app/main.py": app,
            "requirements.txt": "fastapi\nsqlalchemy\nalembic\n",
            "alembic.ini": INI,
            "migrations/env.py": ENV,
            "migrations/script.py.mako": MAKO,
            "migrations/versions/0001_items.py": ITEMS,
        }
    )
    assert (await h.user.post(f"{h.base}/preview/start")).status_code == 202
    assert await h.pump() == ["preview_start"]
    ready = await h.state()
    assert (ready["status"], ready["error"]) == ("ready", None), ready["sessions"]
    assert asked == ["python312"]  # the FastAPI adapter's image
    port = ready["sessions"][0]["container_port"]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
        assert (await client.get("/health")).json() == {"items": 0}  # the table exists
        assert (await client.post("/items")).status_code == 201
        assert (await client.get("/health")).json() == {"items": 1}
    tree = h.ws.preview_worktree(h.user.org_id, UUID(h.project), str(ready["preview_id"]))
    assert (tree / ".aifp-preview.sqlite3").is_file()
    [sandbox] = (await h.user.get(f"{h.base}/sandboxes", params={"kind": "preview"})).json()[
        "items"
    ]
    execs = (await h.user.get(f"{h.base}/sandboxes/{sandbox['id']}/execs")).json()["items"]
    commands = [(e["argv"][-2:], e["status"]) for e in reversed(execs)]
    assert commands[0] == (["upgrade", "head"], "exited")  # migrated first, then started
    assert commands[1][1] == "running"

    # A restart applies the migrations again (nothing to do) and keeps the data.
    await h.user.post(f"{h.base}/preview/restart")
    assert await h.pump() == ["preview_restart"]
    port = (await h.state())["sessions"][0]["container_port"]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
        assert (await client.get("/health")).json() == {"items": 1}
    await h.user.post(f"{h.base}/preview/stop")
    await h.pump()
    assert not tree.exists()  # the database goes with the preview


async def test_a_migration_that_fails_stops_the_preview_with_its_output(harness: Harness) -> None:
    h = harness
    broken = ITEMS.replace(
        'op.create_table("items", sa.Column("id", sa.Integer, primary_key=True))',
        'raise RuntimeError("cannot create items: disk quota")',
    )
    await h.import_zip(
        {
            "app/__init__.py": "",
            "app/main.py": APP_SQLITE,
            "requirements.txt": "fastapi\n",
            "alembic.ini": INI,
            "migrations/env.py": ENV,
            "migrations/script.py.mako": MAKO,
            "migrations/versions/0001_items.py": broken,
        }
    )
    await h.user.post(f"{h.base}/preview/start")
    assert await h.pump() == ["preview_start"]
    failed = await h.state()
    assert failed["status"] == "error"
    [backend] = failed["sessions"]
    assert backend["status"] == "error"
    assert backend["error"].startswith("the database migrations failed")
    assert "disk quota" in backend["error"]
    assert backend["container_port"] == 0  # the server was never started


async def test_a_build_preview_without_an_active_run_shows_the_checkpoint(harness: Harness) -> None:
    h = harness
    nothing = await h.user.post(f"{h.base}/preview/start", json={"ref": "run", "services": None})
    assert nothing.status_code == 409, nothing.text  # no checkpoint and no build to show
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})
    started = await h.user.post(f"{h.base}/preview/start", json={"ref": "run", "services": None})
    assert started.status_code == 202, started.text
    rows = await owner_sql(
        h.owner_url,
        "SELECT s.source_ref, s.commit_sha = v.commit_sha FROM preview_sessions s "
        "JOIN projects p ON p.id = s.project_id JOIN project_versions v "
        "ON v.id = p.current_version_id WHERE s.id::text <> '' ",
    )
    assert [tuple(r) for r in rows] == [("checkpoint", True)]
