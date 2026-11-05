"""Sandbox clients (08 §C2, §C7).

:class:`LocalProcessSandbox` runs fixed adapter commands as subprocesses inside the attempt
worktree. It has **no isolation**: it exists so gates can be developed and tested where the
container runner is unavailable, and the settings refuse it outside ``local``/``ci``. Agent tools
that take arbitrary commands (``exec.*``) are not offered on it.

- ``python`` resolves to the worker's interpreter, so the project's tests import the same
  framework versions the worker has (installs need a real sandbox with the egress proxy).
- The environment is an allowlist (PATH and the OS essentials, ``HOME`` = the worktree, the
  variables the caller passes); no worker secrets leak into commands.
- Output is captured up to 1 MiB per stream with an explicit truncation flag; a command over its
  timeout is killed and reported ``timed_out``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from aifp.workspace.paths import resolve

MAX_STREAM_BYTES = 1024 * 1024
_BASE_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "LANG", "LC_ALL", "PATHEXT")
ExecStatus = Literal["exited", "timed_out", "killed", "lost"]


@dataclass(frozen=True, slots=True)
class ExecResult:
    status: ExecStatus
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: int
    stdout_bytes: int = 0
    stderr_bytes: int = 0
    output_truncated: bool = False

    @property
    def output_tail(self) -> str:
        return (self.stdout + ("\n" + self.stderr if self.stderr else ""))[-4000:]


@dataclass
class ServiceHandle:
    name: str
    port: int
    process: asyncio.subprocess.Process | None = None
    started: float = field(default_factory=time.monotonic)


class SandboxClient(Protocol):
    host: str  # recorded as sandbox_environments.runner_host
    isolated: bool  # False for the local development backend

    async def exec(
        self,
        workdir: Path,
        argv: list[str],
        *,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout_s: int = 900,
    ) -> ExecResult: ...

    async def start_service(
        self,
        workdir: Path,
        name: str,
        argv: list[str],
        *,
        port: int,
        env: dict[str, str] | None = None,
    ) -> ServiceHandle: ...

    async def stop_service(self, handle: ServiceHandle) -> None: ...


def _env(workdir: Path, extra: dict[str, str] | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _BASE_ENV}
    env.update(
        {
            "HOME": str(workdir),
            "USERPROFILE": str(workdir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            "PYTHONPATH": str(workdir),
        }
    )
    env.update(extra or {})
    return env


def _argv(argv: list[str]) -> list[str]:
    if argv and argv[0] in {"python", "python3"}:
        return [sys.executable, *argv[1:]]
    return list(argv)


async def _read(stream: asyncio.StreamReader | None) -> tuple[bytes, int, bool]:
    if stream is None:
        return b"", 0, False
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if sum(len(c) for c in chunks) < MAX_STREAM_BYTES:
            chunks.append(chunk)
    data = b"".join(chunks)
    return data[:MAX_STREAM_BYTES], total, total > MAX_STREAM_BYTES


class LocalProcessSandbox:
    host = "local"
    isolated = False

    async def exec(
        self,
        workdir: Path,
        argv: list[str],
        *,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout_s: int = 900,
    ) -> ExecResult:
        directory = workdir if cwd in {"", "."} else resolve(workdir, cwd)
        started = time.perf_counter()
        process = await asyncio.create_subprocess_exec(
            *_argv(argv),
            cwd=str(directory),
            env=_env(workdir, env),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        readers = asyncio.gather(_read(process.stdout), _read(process.stderr))
        status: ExecStatus = "exited"
        try:
            await asyncio.wait_for(process.wait(), timeout_s)
        except TimeoutError:
            status = "timed_out"
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        (out, out_total, out_cut), (err, err_total, err_cut) = await readers
        return ExecResult(
            status=status,
            exit_code=process.returncode if status == "exited" else None,
            stdout=out.decode("utf-8", "replace"),
            stderr=err.decode("utf-8", "replace"),
            duration_ms=round((time.perf_counter() - started) * 1000),
            stdout_bytes=out_total,
            stderr_bytes=err_total,
            output_truncated=out_cut or err_cut,
        )

    async def start_service(
        self,
        workdir: Path,
        name: str,
        argv: list[str],
        *,
        port: int,
        env: dict[str, str] | None = None,
    ) -> ServiceHandle:
        process = await asyncio.create_subprocess_exec(
            *_argv(argv),
            cwd=str(workdir),
            env=_env(workdir, env),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        return ServiceHandle(name=name, port=port, process=process)

    async def stop_service(self, handle: ServiceHandle) -> None:
        process = handle.process
        if process is None or process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


def create_sandbox_client(backend: str) -> SandboxClient | None:
    """``none`` → None (gates report ``not_run``); ``local`` → the development backend."""
    if backend == "none":
        return None
    if backend == "local":
        return LocalProcessSandbox()
    msg = "the sandbox-runner client arrives with E3.7; use AIFP_SANDBOX_BACKEND=none or local"
    raise RuntimeError(msg)
