"""The terminal: a shell in the project's preview sandbox (13 §4).

- ``POST /projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket``
  (``project:terminal``, browser session only) → ``{ticket, expires_in: 30}``. The ticket is
  single-use and bound to the user, the browser session and the sandbox.
- ``GET (WebSocket) /projects/{project_id}/sandboxes/{sandbox_id}/terminal?ticket=…``: the
  shell. The server checks ``Origin`` (``403`` otherwise), the session cookie and the ticket
  (close ``4401``), the permission (``4403``), and that the sandbox is the project's running
  preview sandbox on the container runner (``4409``).

Only the preview sandbox takes a terminal, and there is no shell on the host: the local
development sandbox backend has none, so there the ticket is ``409``.

Frames are JSON text (13 §4.2): ``in``, ``resize`` and ``ping`` from the client; ``out``,
``exit``, ``err`` and ``pong`` from the server. Limits (13 §4.3): input ≤ 4 KiB per frame and
≤ 64 KiB per second (close ``4413``), 15 minutes without input (``4408``), 60 minutes in all.

Every session is recorded: a ``sandbox_execs`` row with origin ``terminal``, the transcript
(input and output with times, redacted) in the object store, and ``terminal.open`` /
``terminal.close`` audit entries that name it.

Tickets and the used-ticket list are in this process's memory: with several api instances a
ticket must be redeemed on the instance that issued it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.api.deps import (
    DbDep,
    SessionPrincipalDep,
    SettingsDep,
    cookie_names,
    session_policy,
)
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, not_found
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger, redact_text
from aifp.core.objectstore import ObjectStore, project_key
from aifp.core.settings import Settings
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.iam.service import resolve_session
from aifp.projects.service import load_access, require
from aifp.sandbox.tty import TtyBackend, TtyError

log = get_logger(__name__)
router = APIRouter(tags=["terminal"])

TICKET_TTL_S = 30
MAX_FRAME_BYTES = 4096
MAX_INPUT_PER_S = 64 * 1024
IDLE_TIMEOUT_S = 15 * 60
MAX_SESSION_S = 60 * 60
MAX_TRANSCRIPT_BYTES = 5 * 1024 * 1024
_RUNNER_SANDBOX = re.compile(r"^/v1/sandboxes/([0-9a-f-]{36})/services/")


class TicketOut(BaseModel):
    ticket: str
    expires_in: int


@dataclass
class Tickets:
    """Issued tickets are self-describing (signed); this remembers the ones already used."""

    used: dict[str, float] = field(default_factory=dict)

    def use(self, jti: str, exp: float, now: float) -> bool:
        for old in [j for j, until in self.used.items() if until <= now]:
            del self.used[old]
        if jti in self.used:
            return False
        self.used[jti] = exp + 5
        return True


def _secret(settings: Settings) -> bytes:
    assert settings.session_secret is not None  # enforced in create_app
    return b"terminal-ticket:" + settings.session_secret.get_secret_value().encode()


def _sign(settings: Settings, payload: str) -> str:
    return hmac.new(_secret(settings), payload.encode(), hashlib.sha256).hexdigest()


def issue_ticket(
    settings: Settings, *, user_id: UUID, session_id: UUID, sandbox_id: UUID, now: float
) -> str:
    payload = (
        f"{user_id}.{session_id}.{sandbox_id}.{int(now) + TICKET_TTL_S}.{secrets.token_hex(8)}"
    )
    return f"tkt_{payload}.{_sign(settings, payload)}"


def check_ticket(
    settings: Settings,
    tickets: Tickets,
    ticket: str,
    *,
    user_id: UUID,
    session_id: UUID,
    sandbox_id: UUID,
    now: float,
) -> bool:
    payload, _, signature = ticket.removeprefix("tkt_").rpartition(".")
    if not ticket.startswith("tkt_") or not hmac.compare_digest(
        _sign(settings, payload), signature
    ):
        return False
    parts = payload.split(".")
    if len(parts) != 5 or parts[:3] != [str(user_id), str(session_id), str(sandbox_id)]:
        return False
    if not parts[3].isdigit() or int(parts[3]) < now:
        return False
    return tickets.use(parts[4], float(parts[3]), now)


async def _runner_sandbox(db: AsyncSession, project_id: UUID, sandbox_id: UUID) -> UUID | None:
    """The runner's sandbox behind the project's ready preview sandbox ``sandbox_id``: where
    the backend runs, else the frontend. None when there is no such preview, or its services
    are host processes (the local development backend has no shell to offer)."""
    row = (
        await db.execute(
            text(
                "SELECT services FROM preview_sessions WHERE project_id = :p "
                "AND sandbox_id = :s AND status = 'ready'"
            ),
            {"p": project_id, "s": sandbox_id},
        )
    ).one_or_none()
    if row is None:
        return None
    services = sorted(row.services, key=lambda s: s.get("name") != "backend")
    for service in services:
        match = _RUNNER_SANDBOX.match(str(service.get("ref") or ""))
        if match and service.get("status") == "ready":
            return UUID(match.group(1))
    return None


@router.post(
    "/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket", response_model=TicketOut
)
async def terminal_ticket(
    project_id: UUID,
    sandbox_id: UUID,
    request: Request,
    db: DbDep,
    principal: SessionPrincipalDep,
    settings: SettingsDep,
) -> TicketOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.TERMINAL)
        known = await db.scalar(
            text("SELECT 1 FROM sandbox_environments WHERE project_id = :p AND id = :s"),
            {"p": project_id, "s": sandbox_id},
        )
        if known is None:
            raise not_found()
        target = await _runner_sandbox(db, project_id, sandbox_id)
    if target is None or getattr(request.app.state, "terminal_backend", None) is None:
        raise conflict(
            "A terminal needs the project's running preview on the container sandbox",
            ProblemCode.PREVIEW_NOT_RUNNING,
        )
    ticket = issue_ticket(
        settings,
        user_id=principal.user_id,
        session_id=principal.session_id,
        sandbox_id=sandbox_id,
        now=time.time(),
    )
    return TicketOut(ticket=ticket, expires_in=TICKET_TTL_S)


@dataclass
class _Transcript:
    """What was typed and shown, with times; cut at :data:`MAX_TRANSCRIPT_BYTES`."""

    started: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)
    size: int = 0
    truncated: bool = False
    tail: str = ""

    def add(self, direction: str, data: str) -> None:
        if direction == "out":
            self.tail = (self.tail + data)[-4000:]
        if self.truncated:
            return
        line = json.dumps(
            {"t": round(time.time() - self.started, 3), "d": direction, "data": redact_text(data)},
            ensure_ascii=False,
        )
        self.size += len(line) + 1
        if self.size > MAX_TRANSCRIPT_BYTES:
            self.truncated = True
            self.lines.append(json.dumps({"truncated": True}))
            return
        self.lines.append(line)


def _origin_ok(websocket: WebSocket, settings: Settings) -> bool:
    expected = urlsplit(settings.app_base_url)
    presented = urlsplit(websocket.headers.get("origin") or "")
    return bool(presented.scheme) and (presented.scheme, presented.netloc.lower()) == (
        expected.scheme,
        expected.netloc.lower(),
    )


@router.websocket("/projects/{project_id}/sandboxes/{sandbox_id}/terminal")
async def terminal(websocket: WebSocket, project_id: UUID, sandbox_id: UUID) -> None:
    app = websocket.app
    settings: Settings = app.state.settings
    sessions: async_sessionmaker[AsyncSession] = app.state.sessionmaker
    backend: TtyBackend | None = getattr(app.state, "terminal_backend", None)
    if not _origin_ok(websocket, settings):
        await websocket.close(code=1008)  # before accept: the handshake is refused (403)
        return
    await websocket.accept()

    # --- who is asking, and for what
    raw = websocket.cookies.get(cookie_names(settings)[0])
    async with sessions() as db:
        principal = None
        if raw:
            async with db.begin():
                principal = await resolve_session(db, raw, session_policy(settings))
        tickets: Tickets = app.state.terminal_tickets
        if principal is None or not check_ticket(
            settings,
            tickets,
            websocket.query_params.get("ticket", ""),
            user_id=principal.user_id,
            session_id=principal.session_id,
            sandbox_id=sandbox_id,
            now=time.time(),
        ):
            await websocket.close(code=4401)
            return
        try:
            async with tenant_transaction(db, user_id=principal.user_id):
                access = await load_access(db, user_id=principal.user_id, project_id=project_id)
                require(access, ProjectPermission.TERMINAL)
                org_id = access.project.organization_id
                target = await _runner_sandbox(db, project_id, sandbox_id)
        except Exception:
            await websocket.close(code=4403)
            return
    if target is None or backend is None:
        await websocket.close(code=4409)
        return

    # --- the shell
    tty_id = uuid7()
    try:
        await backend.open(target, tty_id, 120, 32)
    except TtyError as exc:
        code = 4429 if exc.status == 429 else 4500
        await _send(
            websocket, {"t": "err", "code": "sandbox_error", "msg": "The shell did not start"}
        )
        await websocket.close(code=code)
        return
    meta = RequestMeta(
        ip=websocket.client.host if websocket.client else None,
        user_agent=websocket.headers.get("user-agent"),
    )
    exec_id = uuid7()
    async with (
        sessions() as db,
        tenant_transaction(db, user_id=principal.user_id, org_id=org_id),
    ):
        await db.execute(
            text(
                "INSERT INTO sandbox_execs (id, organization_id, project_id, sandbox_id, origin, "
                "argv, tty, timeout_s) VALUES (:id, :org, :p, :s, 'terminal', :argv, true, :t)"
            ),
            {
                "id": exec_id,
                "org": org_id,
                "p": project_id,
                "s": sandbox_id,
                "argv": ["bash", "-i"],
                "t": MAX_SESSION_S,
            },
        )
        await audit.record(
            db,
            action="terminal.open",
            meta=_meta(meta),
            actor_id=principal.user_id,
            organization_id=org_id,
            project_id=project_id,
            target_type="sandbox_exec",
            target_id=exec_id,
            details={"sandbox_id": str(sandbox_id)},
        )

    transcript = _Transcript()
    outcome: dict[str, Any] = {"close": 1000, "exit_code": None, "reason": "closed"}

    async def pump_output() -> None:
        position = 0
        while True:
            chunk = await backend.read(target, tty_id, position)
            if chunk.missed:
                await _send(websocket, {"t": "out", "d": "\r\n[output truncated]\r\n"})
            if chunk.data:
                transcript.add("out", chunk.data)
                await _send(websocket, {"t": "out", "d": chunk.data})
            position = chunk.next
            if chunk.closed:
                outcome.update(exit_code=chunk.exit_code, reason="exit")
                await _send(websocket, {"t": "exit", "code": chunk.exit_code or 0})
                return

    async def pump_input() -> None:
        started = time.monotonic()
        window, used = time.monotonic(), 0
        while True:
            remaining = min(IDLE_TIMEOUT_S, MAX_SESSION_S - (time.monotonic() - started))
            try:
                raw_frame = await asyncio.wait_for(websocket.receive_text(), max(remaining, 0.01))
            except TimeoutError:
                over = time.monotonic() - started >= MAX_SESSION_S
                code = "session_limit" if over else "idle_timeout"
                msg = "The session reached its time limit" if over else "No input for 15 minutes"
                outcome.update(close=4408, reason=code)
                await _send(websocket, {"t": "err", "code": code, "msg": msg})
                return
            if len(raw_frame.encode()) > MAX_FRAME_BYTES + 256:
                outcome.update(close=4413, reason="input_rate")
                return
            try:
                frame = json.loads(raw_frame)
            except ValueError:
                continue
            kind = frame.get("t") if isinstance(frame, dict) else None
            if kind == "ping":
                await _send(websocket, {"t": "pong"})
            elif kind == "resize":
                cols, rows = frame.get("cols"), frame.get("rows")
                if isinstance(cols, int) and isinstance(rows, int):
                    with contextlib.suppress(TtyError):
                        await backend.resize(
                            target, tty_id, max(20, min(cols, 400)), max(5, min(rows, 200))
                        )
            elif kind == "in" and isinstance(frame.get("d"), str):
                data = frame["d"]
                size = len(data.encode())
                now = time.monotonic()
                if now - window >= 1:
                    window, used = now, 0
                used += size
                if size > MAX_FRAME_BYTES or used > MAX_INPUT_PER_S:
                    outcome.update(close=4413, reason="input_rate")
                    await _send(
                        websocket,
                        {"t": "err", "code": "input_rate", "msg": "Input was sent too fast"},
                    )
                    return
                transcript.add("in", data)
                await backend.write(target, tty_id, data)

    tasks = [asyncio.create_task(pump_output()), asyncio.create_task(pump_input())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            error = task.exception()
            if isinstance(error, WebSocketDisconnect):
                outcome.update(reason="disconnected")
            elif isinstance(error, TtyError):
                outcome.update(close=4500, reason="sandbox_error")
            elif error is not None:
                log.warning("terminal.failed", error_type=type(error).__name__)
                outcome.update(close=4500, reason="error")
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with contextlib.suppress(TtyError):
            await backend.close(target, tty_id)
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close(code=int(outcome["close"]))
        await _finish(
            app.state.object_store,
            sessions,
            principal.user_id,
            org_id,
            project_id,
            sandbox_id,
            exec_id,
            transcript,
            outcome,
            _meta(meta),
        )


def _meta(meta: RequestMeta) -> RequestMeta:
    """The audit row's address column takes IP literals only."""
    from aifp.api.deps import _valid_ip

    return RequestMeta(ip=_valid_ip(meta.ip), user_agent=meta.user_agent, request_id=None)


async def _send(websocket: WebSocket, frame: dict[str, Any]) -> None:
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await websocket.send_text(json.dumps(frame, ensure_ascii=False))


async def _finish(
    store: ObjectStore,
    sessions: async_sessionmaker[AsyncSession],
    user_id: UUID,
    org_id: UUID,
    project_id: UUID,
    sandbox_id: UUID,
    exec_id: UUID,
    transcript: _Transcript,
    outcome: dict[str, Any],
    meta: RequestMeta,
) -> None:
    """Close the exec record, store the transcript and write the closing audit entry."""
    key: str | None = project_key(org_id, project_id, "terminal", f"{exec_id}.jsonl")
    body = ("\n".join(transcript.lines) + "\n").encode("utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="aifp-terminal-") as tmp:
            path = Path(tmp) / "transcript.jsonl"
            await asyncio.to_thread(path.write_bytes, body)
            assert key is not None
            await store.put_file(key, path, content_type="application/x-ndjson")
    except Exception as exc:
        log.warning("terminal.transcript_not_stored", error_type=type(exc).__name__)
        key = None
    exited = outcome["reason"] == "exit"
    duration_ms = round((time.time() - transcript.started) * 1000)
    async with sessions() as db, tenant_transaction(db, user_id=user_id, org_id=org_id):
        await db.execute(
            text(
                "UPDATE sandbox_execs SET status = :status, exit_code = :code, log_ref = :log, "
                "output_excerpt = :excerpt, output_truncated = :cut, ended_at = now(), "
                "duration_ms = :ms WHERE id = :id AND status = 'running'"
            ),
            {
                "id": exec_id,
                "status": "exited" if exited else "killed",
                "code": (outcome["exit_code"] or 0) if exited else None,
                "log": key,
                "excerpt": redact_text(transcript.tail),
                "cut": transcript.truncated,
                "ms": duration_ms,
            },
        )
        await audit.record(
            db,
            action="terminal.close",
            meta=meta,
            actor_id=user_id,
            organization_id=org_id,
            project_id=project_id,
            target_type="sandbox_exec",
            target_id=exec_id,
            details={
                "sandbox_id": str(sandbox_id),
                "reason": outcome["reason"],
                "exit_code": outcome["exit_code"],
                "transcript": key,
                "duration_ms": duration_ms,
            },
        )
