"""The terminal (13 §4): a one-time ticket, then a WebSocket that relays between the browser and
a shell in the project's preview sandbox, with its limits, exec record, transcript and audit.

A real WebSocket against the api on a real port, and real PostgreSQL. The shell itself is a
stand-in for the sandbox-runner's (the runner's half has its own tests and a Docker check)."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import uvicorn
import websockets
from pydantic import SecretStr
from websockets.exceptions import ConnectionClosed, InvalidStatus

from aifp.main_api import create_app
from aifp.sandbox.tty import TtyChunk, TtyError
from tests.integration.conftest import (
    OBJECT_ROOT,
    ORIGIN,
    ApiUser,
    Users,
    add_org_member,
    make_settings,
    owner_sql,
)

RUNNER_SANDBOX = UUID("01a1e30e-8635-7252-abbf-2a47db132367")


class FakeShell:
    """Echoes input in upper case; ``exit`` ends it with code 3."""

    def __init__(self) -> None:
        self.text = "$ "
        self.closed = False
        self.exit_code: int | None = None
        self.changed = asyncio.Event()
        self.resized: list[tuple[int, int]] = []
        self.opened: list[tuple[UUID, int, int]] = []
        self.refuse: int | None = None

    async def open(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None:
        if self.refuse is not None:
            raise TtyError(self.refuse)
        self.opened.append((sandbox_id, cols, rows))
        self.text, self.closed, self.exit_code = "$ ", False, None  # a new shell each time

    async def write(self, sandbox_id: UUID, tty_id: UUID, data: str) -> None:
        if data.strip() == "exit":
            self.closed, self.exit_code = True, 3
        else:
            self.text += data.upper()
        self.changed.set()

    async def resize(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None:
        self.resized.append((cols, rows))

    async def read(self, sandbox_id: UUID, tty_id: UUID, after: int) -> TtyChunk:
        while len(self.text) <= after and not self.closed:
            self.changed.clear()
            await self.changed.wait()
        return TtyChunk(self.text[after:], len(self.text), 0, self.closed, self.exit_code)

    async def close(self, sandbox_id: UUID, tty_id: UUID) -> None:
        self.closed = True
        self.changed.set()


class Stack:
    def __init__(
        self, users: Users, user: ApiUser, project: str, owner_url: str, port: int
    ) -> None:
        self.users, self.user, self.project, self.owner_url = users, user, project, owner_url
        self.base = f"/api/v1/projects/{project}"
        self.ws = f"ws://127.0.0.1:{port}{self.base}"
        self.shell = FakeShell()
        users.app.state.terminal_backend = self.shell
        self.sandbox = uuid4()

    async def ready_preview(self) -> None:
        """A ready preview whose backend runs in a runner sandbox, as the worker records it."""
        org, project = self.user.org_id, UUID(self.project)
        await owner_sql(
            self.owner_url,
            "INSERT INTO sandbox_environments (id, organization_id, project_id, kind, image, "
            "runner_host, status, workspace_path, expires_at) VALUES (:id, :o, :p, 'preview', "
            "'aifp/sbx-python312', 'runner', 'ready', '/w', now() + interval '1 hour')",
            {"id": self.sandbox, "o": org, "p": project},
        )
        services = [
            {
                "name": "backend",
                "status": "ready",
                "port": 8000,
                "ref": f"/v1/sandboxes/{RUNNER_SANDBOX}/services/{uuid4()}",
            }
        ]
        await owner_sql(
            self.owner_url,
            "INSERT INTO preview_sessions (id, organization_id, project_id, public_id, sandbox_id, "
            "commit_sha, source_ref, services, status, token_hash, expires_at) VALUES (:id, :o, "
            ":p, :pub, :s, :sha, 'checkpoint', CAST(:services AS jsonb), 'ready', :hash, "
            "now() + interval '1 hour')",
            {
                "id": uuid4(),
                "o": org,
                "p": project,
                "pub": "abcdefghijklmnopqrstuvwxyz",
                "s": self.sandbox,
                "sha": "a" * 40,
                "services": json.dumps(services),
                "hash": b"\x01" * 32,
            },
        )

    async def ticket(self, user: ApiUser | None = None) -> str:
        answer = await (user or self.user).post(
            f"{self.base}/sandboxes/{self.sandbox}/terminal/ticket"
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["expires_in"] == 30
        return str(answer.json()["ticket"])

    def connect(self, ticket: str, *, user: ApiUser | None = None, origin: str = ORIGIN) -> Any:
        cookies = (user or self.user).client.cookies
        cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
        return websockets.connect(
            f"{self.ws}/sandboxes/{self.sandbox}/terminal?ticket={ticket}",
            additional_headers={"Cookie": cookie, "Origin": origin},
        )


@pytest.fixture
async def stack(db_urls: tuple[str, str]) -> AsyncIterator[Stack]:
    app = create_app(
        make_settings(
            db_urls[0],
            sandbox_runner_url="http://sandbox-runner.invalid",
            sandbox_runner_key=SecretStr("worker:" + "k" * 32),
        )
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    serving = asyncio.create_task(server.serve())
    factory = Users(app)
    try:
        user = await factory.register("shell@terminal.test", "Shell Co")
        created = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        yield Stack(factory, user, created.json()["id"], db_urls[1], port)
    finally:
        server.should_exit = True
        await serving
        await factory.close()
        await app.state.engine.dispose()


async def frames(ws: Any, until: str, limit: int = 20) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    for _ in range(limit):
        frame = json.loads(await asyncio.wait_for(ws.recv(), 10))
        seen.append(frame)
        if frame["t"] == until:
            return seen
    raise AssertionError(f"no {until!r} frame in {seen}")


async def test_a_shell_session_is_relayed_recorded_and_audited(stack: Stack) -> None:
    s = stack
    none_yet = await s.user.post(f"{s.base}/sandboxes/{s.sandbox}/terminal/ticket")
    assert none_yet.status_code == 404  # not a sandbox of this project
    await s.ready_preview()
    ticket = await s.ticket()

    async with s.connect(ticket) as ws:
        first = json.loads(await asyncio.wait_for(ws.recv(), 10))
        assert first == {"t": "out", "d": "$ "}
        assert s.shell.opened == [(RUNNER_SANDBOX, 120, 32)]  # the runner's sandbox, not ours
        await ws.send(json.dumps({"t": "in", "d": "ls -la\r"}))
        assert json.loads(await asyncio.wait_for(ws.recv(), 10)) == {"t": "out", "d": "LS -LA\r"}
        await ws.send(json.dumps({"t": "ping"}))
        assert json.loads(await asyncio.wait_for(ws.recv(), 10)) == {"t": "pong"}
        await ws.send(json.dumps({"t": "resize", "cols": 100, "rows": 40}))
        await ws.send("not json")  # ignored, not fatal
        await ws.send(json.dumps({"t": "in", "d": "exit\r"}))
        ended = await frames(ws, "exit")
        assert ended[-1] == {"t": "exit", "code": 3}
        with pytest.raises(ConnectionClosed) as closed:
            await asyncio.wait_for(ws.recv(), 10)
        assert closed.value.rcvd is not None
        assert closed.value.rcvd.code == 1000
    assert s.shell.resized == [(100, 40)]

    # --- the record: an exec row, the transcript and two audit entries that name it
    await asyncio.sleep(0.3)  # the session is closed after the socket
    [row] = await owner_sql(
        s.owner_url,
        "SELECT id, origin, status, exit_code, tty, log_ref, output_excerpt FROM sandbox_execs "
        "WHERE project_id = :p",
        {"p": UUID(s.project)},
    )
    exec_id, origin, status, code, tty, log_ref, excerpt = row
    assert (origin, status, code, tty) == ("terminal", "exited", 3, True)
    assert "LS -LA" in excerpt
    transcript = (Path(OBJECT_ROOT) / log_ref).read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in transcript]
    assert [(e["d"], e["data"]) for e in entries] == [
        ("out", "$ "),
        ("in", "ls -la\r"),
        ("out", "LS -LA\r"),
        ("in", "exit\r"),
    ]
    audits = await owner_sql(
        s.owner_url,
        "SELECT action, target_id, details FROM audit_logs WHERE action LIKE 'terminal.%' "
        "ORDER BY created_at",
    )
    assert [a[0] for a in audits] == ["terminal.open", "terminal.close"]
    assert {a[1] for a in audits} == {str(exec_id)}
    assert (audits[1][2]["reason"], audits[1][2]["exit_code"]) == ("exit", 3)
    assert audits[1][2]["transcript"] == log_ref
    shown = (await s.user.get(f"{s.base}/execs", params={"origin": "terminal"})).json()["items"]
    assert [e["id"] for e in shown] == [str(exec_id)]


async def test_who_and_what_the_terminal_refuses(stack: Stack) -> None:
    s = stack
    await s.ready_preview()

    # A ticket works once, for its sandbox, its user and its browser session.
    ticket = await s.ticket()
    async with s.connect(ticket) as ws:
        await asyncio.wait_for(ws.recv(), 10)
    with pytest.raises(ConnectionClosed) as reused:
        async with s.connect(ticket) as ws:
            await asyncio.wait_for(ws.recv(), 10)
    assert reused.value.rcvd is not None
    assert reused.value.rcvd.code == 4401
    for bad in ("", "tkt_made.up", ticket[:-4] + "0000"):
        with pytest.raises(ConnectionClosed) as refused:
            async with s.connect(bad) as ws:
                await asyncio.wait_for(ws.recv(), 10)
        assert refused.value.rcvd is not None
        assert refused.value.rcvd.code == 4401, bad

    # Another site cannot open the socket, whatever it holds.
    with pytest.raises(InvalidStatus) as foreign:
        async with s.connect(await s.ticket(), origin="https://evil.example"):
            pass
    assert foreign.value.response.status_code == 403

    # A viewer may not have a shell; someone else's ticket is not theirs to use.
    viewer = await s.users.register("viewer@terminal.test", "Elsewhere")
    await add_org_member(s.owner_url, s.user.org_id, viewer.id, "member")
    granted = await s.user.put(f"{s.base}/members/{viewer.id}", json={"role": "viewer"})
    assert granted.status_code in {200, 201}, granted.text
    denied = await viewer.post(f"{s.base}/sandboxes/{s.sandbox}/terminal/ticket")
    assert denied.status_code == 403
    with pytest.raises(ConnectionClosed) as stolen:
        async with s.connect(await s.ticket(), user=viewer) as ws:
            await asyncio.wait_for(ws.recv(), 10)
    assert stolen.value.rcvd is not None
    assert stolen.value.rcvd.code == 4401
    stranger = await s.users.register("stranger@terminal.test", "Far Away")
    gone = await stranger.post(f"{s.base}/sandboxes/{s.sandbox}/terminal/ticket")
    assert gone.status_code == 404

    # Input beyond a frame's limit ends the session; a runner that is full says so.
    async with s.connect(await s.ticket()) as ws:
        await asyncio.wait_for(ws.recv(), 10)
        await ws.send(json.dumps({"t": "in", "d": "x" * 4000}))
        await ws.send(json.dumps({"t": "in", "d": "y" * 4097}))
        with pytest.raises(ConnectionClosed) as fast:  # noqa: PT012 - reads until closed
            for _ in range(10):
                await asyncio.wait_for(ws.recv(), 10)
        assert fast.value.rcvd is not None
        assert fast.value.rcvd.code == 4413
    s.shell.refuse = 429
    with pytest.raises(ConnectionClosed) as full:  # noqa: PT012 - reads until closed
        async with s.connect(await s.ticket()) as ws:
            for _ in range(5):
                await asyncio.wait_for(ws.recv(), 10)
    assert full.value.rcvd is not None
    assert full.value.rcvd.code == 4429

    # Without a ready preview on the runner there is nothing to open a shell in.
    await owner_sql(
        s.owner_url,
        "UPDATE preview_sessions SET status = 'stopped', stopped_at = now() WHERE project_id = :p",
        {"p": UUID(s.project)},
    )
    stopped = await s.user.post(f"{s.base}/sandboxes/{s.sandbox}/terminal/ticket")
    assert (stopped.status_code, stopped.json()["code"]) == (409, "preview_not_running")
