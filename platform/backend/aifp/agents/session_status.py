"""Whether this host can run Claude Code sessions, and for which account (``claude auth status``).

The answer describes the host that asks. The api shows it on the providers page; that is the
worker's account when the api and the worker run on one host with one user, which is the
deployment the ``claude_session`` backend is meant for. Nothing here reads or returns a token.

``signed_in`` means the CLI has a login or was given a token. A token from
``AIFP_CLAUDE_SESSION_TOKEN`` is reported as configured, not as verified: the CLI does not check
it until a session starts.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import claude_agent_sdk

from aifp.core.logging import get_logger

log = get_logger(__name__)
TIMEOUT_S = 20.0
CACHE_S = 60.0
State = Literal["signed_in", "signed_out", "unavailable"]


@dataclass(frozen=True, slots=True)
class SessionStatus:
    state: State
    auth: Literal["login", "token"] | None = None
    account: str | None = None
    organization: str | None = None
    subscription: str | None = None
    login_expires_at: datetime | None = None
    detail: str | None = None  # why it is unavailable


def cli_path() -> str | None:
    """The CLI the Agent SDK runs: its bundled binary, else ``claude`` on PATH."""
    windows = platform.system() == "Windows"
    bundled = (
        Path(claude_agent_sdk.__file__).parent
        / "_bundled"
        / ("claude.exe" if windows else "claude")
    )
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("claude.exe" if windows else "claude")
    return found


def parse(raw: str, *, token: bool) -> SessionStatus:
    try:
        data: dict[str, Any] = json.loads(raw)
    except ValueError:
        return SessionStatus("unavailable", detail="the CLI did not answer with its status")
    if not data.get("loggedIn"):
        return SessionStatus("signed_out")
    expires: datetime | None = None
    if isinstance(data.get("loginExpiresAt"), str):
        try:
            expires = datetime.fromisoformat(data["loginExpiresAt"].replace("Z", "+00:00"))
        except ValueError:
            expires = None
    return SessionStatus(
        "signed_in",
        auth="token" if token or data.get("authMethod") == "oauth_token" else "login",
        account=data.get("email") or None,
        organization=data.get("orgName") or None,
        subscription=data.get("subscriptionType") or None,
        login_expires_at=expires,
    )


async def check(token: str | None = None) -> SessionStatus:
    cli = cli_path()
    if cli is None:
        return SessionStatus("unavailable", detail="the Claude Code CLI is not installed")
    # The same environment a session gets: no API key, the configured token if there is one.
    env = {**os.environ, "ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": ""}
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    try:
        process = await asyncio.create_subprocess_exec(
            cli,
            "auth",
            "status",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(), TIMEOUT_S)
        except TimeoutError:
            process.kill()
            return SessionStatus("unavailable", detail="the CLI did not answer in time")
    except OSError as exc:
        log.warning("session_status.failed", error_type=type(exc).__name__)
        return SessionStatus("unavailable", detail="the Claude Code CLI could not be started")
    return parse(out.decode("utf-8", "replace"), token=bool(token))


class StatusCache:
    """One check per minute at most: every look at the providers page would start a process."""

    def __init__(self, token: str | None = None) -> None:
        self._token = token
        self._lock = asyncio.Lock()
        self._at = 0.0
        self._status: SessionStatus | None = None

    async def get(self, *, refresh: bool = False) -> SessionStatus:
        async with self._lock:
            fresh = time.monotonic() - self._at < CACHE_S
            if self._status is None or refresh or not fresh:
                self._status = await check(self._token)
                self._at = time.monotonic()
            return self._status
