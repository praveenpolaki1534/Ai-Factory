"""The api's client for a sandbox shell on the sandbox-runner (08 §C2, 13 §4).

The runner keeps the shell and its output; this client opens it, types into it, resizes it,
reads output after a position (the request waits for more) and closes it. Requests are signed
like the worker's (09 SC-18).
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import httpx

from aifp.sandbox.runner import sign

READ_WAIT_S = 20.0


@dataclass(frozen=True, slots=True)
class TtyChunk:
    data: str
    next: int  # the position to read after next time
    missed: int  # characters no longer kept by the runner
    closed: bool
    exit_code: int | None


class TtyError(Exception):
    """The runner refused or could not be reached; ``status`` is its answer (0: unreachable)."""

    def __init__(self, status: int, detail: str = "") -> None:
        super().__init__(f"sandbox-runner tty: {status} {detail}".strip())
        self.status = status


class TtyBackend(Protocol):
    async def open(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None: ...

    async def write(self, sandbox_id: UUID, tty_id: UUID, data: str) -> None: ...

    async def resize(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None: ...

    async def read(self, sandbox_id: UUID, tty_id: UUID, after: int) -> TtyChunk: ...

    async def close(self, sandbox_id: UUID, tty_id: UUID) -> None: ...


class RunnerTty:
    def __init__(
        self,
        url: str,
        *,
        key_id: str,
        secret: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.key_id, self.secret = key_id, secret
        self._http = httpx.AsyncClient(
            base_url=url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(READ_WAIT_S + 15, connect=5),
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else b""
        timestamp, nonce = str(int(time.time())), secrets.token_hex(16)
        headers = {
            "X-AIFP-Key-Id": self.key_id,
            "X-AIFP-Timestamp": timestamp,
            "X-AIFP-Nonce": nonce,
            "X-AIFP-Signature": sign(self.secret, timestamp, nonce, method, path, data),
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            response = await self._http.request(method, path, content=data, headers=headers)
        except httpx.HTTPError as exc:
            raise TtyError(0, type(exc).__name__) from exc
        if response.status_code >= 400:
            raise TtyError(response.status_code, response.text[:200])
        answer: dict[str, Any] = response.json()
        return answer

    async def open(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None:
        body = {"tty_id": str(tty_id), "cols": cols, "rows": rows}
        await self._call("POST", f"/v1/sandboxes/{sandbox_id}/tty", body)

    async def write(self, sandbox_id: UUID, tty_id: UUID, data: str) -> None:
        await self._call("POST", f"/v1/sandboxes/{sandbox_id}/tty/{tty_id}/input", {"data": data})

    async def resize(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None:
        body = {"cols": cols, "rows": rows}
        await self._call("POST", f"/v1/sandboxes/{sandbox_id}/tty/{tty_id}/resize", body)

    async def read(self, sandbox_id: UUID, tty_id: UUID, after: int) -> TtyChunk:
        path = f"/v1/sandboxes/{sandbox_id}/tty/{tty_id}?after={after}&wait_s={READ_WAIT_S:g}"
        answer = await self._call("GET", path)
        code = answer.get("exit_code")
        return TtyChunk(
            data=str(answer.get("data") or ""),
            next=int(answer.get("next") or after),
            missed=int(answer.get("missed") or 0),
            closed=bool(answer.get("closed")),
            exit_code=int(code) if code is not None else None,
        )

    async def close(self, sandbox_id: UUID, tty_id: UUID) -> None:
        await self._call("DELETE", f"/v1/sandboxes/{sandbox_id}/tty/{tty_id}")
