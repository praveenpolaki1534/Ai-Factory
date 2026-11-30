"""Sandbox clients (08 §C2, §C7).

:class:`SandboxClient` is what gates and ``exec.*`` tools run commands through. Two backends:
the hardened container runner (:mod:`aifp.sandbox.runner`, isolated) and the local development
backend below.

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
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from aifp.jobs.worker import TransientInfraError
from aifp.workspace.paths import resolve

if TYPE_CHECKING:
    from aifp.core.settings import Settings

MAX_STREAM_BYTES = 1024 * 1024
_BASE_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "LANG", "LC_ALL", "PATHEXT")
ExecStatus = Literal["exited", "timed_out", "killed", "lost"]


class SandboxUnavailableError(TransientInfraError):
    """The sandbox backend cannot run commands right now (unreachable, at capacity): an
    infrastructure condition, retried by the caller; never a verdict on the code. A job whose
    handler lets it through is deferred without counting the delivery."""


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
    process: asyncio.subprocess.Process | None = None  # the local backend's process
    ref: str | None = None  # the runner's service path
    started: float = field(default_factory=time.monotonic)


class SandboxClient(Protocol):
    host: str  # recorded as sandbox_environments.runner_host
    isolated: bool  # False for the local development backend
    egress: bool  # True when package installs can reach their registries (08 §C8)

    async def exec(
        self,
        workdir: Path,
        argv: list[str],
        *,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout_s: int = 900,
        egress: str | None = None,
        image: str | None = None,
    ) -> ExecResult:
        """Run ``argv``. ``egress`` names a registry profile (``pypi``, ``npm``…) the command
        may reach through the allowlisting proxy; backends without egress ignore it. ``image``
        is the sandbox image key the command needs (the backend's default when None)."""
        ...

    async def start_service(
        self,
        workdir: Path,
        name: str,
        argv: list[str],
        *,
        port: int,
        env: dict[str, str] | None = None,
        cwd: str = ".",
        image: str | None = None,
        config_env: dict[str, str] | None = None,
    ) -> ServiceHandle: ...

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        """The HTTP status the service answers on ``path``; None while it is unreachable."""
        ...

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        """The service's exit code once it has ended; None while it runs."""
        ...

    async def stop_service(self, handle: ServiceHandle) -> str:
        """Stop the service; returns the tail of its output."""
        ...

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        """A new empty PostgreSQL database reachable from this work directory's sandbox of
        ``image`` (the default one when None), as a ``postgresql://`` URL; None when the backend
        has no database service (08 §C5)."""
        ...

    async def snapshot(
        self, workdir: Path, url: str, image: str | None = None, *, max_rows: int = 1000
    ) -> list[dict[str, Any]] | None:
        """The rows of a database :meth:`database` made (its ``public`` tables with their
        columns, primary key, row count and at most ``max_rows`` rows), read without changing
        it; None when the backend has no database service (15 §5.6, §5.8)."""
        ...

    async def browse(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        pages: list[dict[str, str]],
        out_dir: str,
        timeout_s: int = 180,
    ) -> dict[str, Any] | None:
        """Screenshots of the pages a service of this work directory's sandbox of ``image``
        serves on ``port`` (P6 UI slice 2): ``pages`` are ``{key, path}``; the pictures and a
        ``results.json`` land in ``out_dir`` (relative to the work directory). Returns the
        browser's ``{exit_code, timed_out, output_tail}``, or None when the backend cannot."""
        ...

    async def e2e(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        tests_dir: str = "e2e",
        record: bool = False,
        stories: list[str] | None = None,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 900,
    ) -> dict[str, Any] | None:
        """The project's end-to-end tests (``tests_dir/test_*.py``) against the service of this
        work directory's sandbox of ``image`` on ``port``, by the runner's browser harness;
        recorded as one video clip per test with ``record``. ``results.json``, the screenshots
        and the clips land in ``out_dir``. Returns ``{exit_code, timed_out, output_tail}``, or
        None when the backend cannot."""
        ...

    async def browser(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        steps: list[dict[str, Any]],
        viewport: str = "desktop",
        sign_in: bool = False,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 120,
    ) -> dict[str, Any] | None:
        """A few steps in the application the sandbox of ``image`` serves on ``port``, by the
        runner's browser script (``browser.check``): ``steps`` are ``{action, path | ref | role
        + name | label, text}``; ``result.json`` (the steps, the screen at the end as an
        outline, what the page reported) and at most one ``shot.png`` land in ``out_dir``.
        Returns ``{exit_code, timed_out, output_tail}``, or None when the backend cannot."""
        ...

    async def audit(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        pages: list[str] | None = None,
        max_pages: int = 10,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 600,
    ) -> dict[str, Any] | None:
        """Accessibility (axe-core) and performance of the web app the service of this work
        directory's sandbox of ``image`` serves on ``port``, measured by the runner's browser
        companion after signing in as the administrator: ``pages``, or the links of the app's
        navigation (at most ``max_pages``). ``results.json`` lands in ``out_dir``. Returns
        ``{exit_code, timed_out, output_tail}``, or None when the backend cannot."""
        ...

    async def design_view(
        self,
        *,
        file_key: str,
        mode: str = "frame",
        node_id: str | None = None,
        follow: str | None = None,
        max_frames: int = 40,
        timeout_s: int = 180,
    ) -> dict[str, Any] | None:
        """A person's public Figma prototype, opened in the runner's design companion (no
        sign-in): ``mode="frame"`` one screen (``node_id``, after following the link named
        ``follow``) with its outline, links and a JPEG picture; ``mode="map"`` the screens its
        links reach. Returns the companion's answer (``{ok, error, ...}``), or None when the
        backend cannot open designs."""
        ...

    async def release(self, workdir: Path) -> None:
        """Free what the backend holds for this work directory (its container)."""
        ...

    async def publish_preview(self, workdir: Path, preview_id: str, route: dict[str, Any]) -> bool:
        """Tell the backend where a preview's services listen, so the preview gateway can reach
        them (08 §D3). The route has status, token_hash, expires_at, services (name, port,
        image) and routes (path_prefix, service). Returns False when the backend keeps no
        routes: the local development backend runs services
        on the host, and the api answers the gateway itself."""
        ...

    async def withdraw_preview(self, workdir: Path, preview_id: str) -> None:
        """Forget a published preview."""
        ...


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
    if argv and sys.platform == "win32":
        # npm and npx are .cmd shims on Windows: only their resolved path can be started.
        found = shutil.which(argv[0])
        if found is not None:
            return [found, *argv[1:]]
    return list(argv)


def _kill_tree(process: asyncio.subprocess.Process) -> None:
    """End a service and what it started. On Windows a shim (npm.cmd) is not the server, so
    the whole tree is ended; elsewhere the process itself is."""
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603 - fixed arguments, the pid of our own child
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=20,
        )
    with contextlib.suppress(ProcessLookupError):
        process.kill()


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


def _http_status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - fixed loopback URL
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


class LocalProcessSandbox:
    host = "local"
    isolated = False
    egress = False

    async def exec(
        self,
        workdir: Path,
        argv: list[str],
        *,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout_s: int = 900,
        egress: str | None = None,
        image: str | None = None,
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
        cwd: str = ".",
        image: str | None = None,
        config_env: dict[str, str] | None = None,
    ) -> ServiceHandle:
        directory = workdir if cwd in {"", "."} else resolve(workdir, cwd)
        process = await asyncio.create_subprocess_exec(
            *_argv(argv),
            cwd=str(directory),
            env=_env(workdir, {**(config_env or {}), **(env or {})}),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        return ServiceHandle(name=name, port=port, process=process)

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        url = f"http://127.0.0.1:{handle.port}{path}"
        try:
            return await asyncio.to_thread(_http_status, url)
        except OSError:  # refused while starting, timeouts
            return None

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        return handle.process.returncode if handle.process is not None else None

    async def stop_service(self, handle: ServiceHandle) -> str:
        process = handle.process
        if process is None:
            return ""
        if process.returncode is None:
            await asyncio.to_thread(_kill_tree, process)
            await process.wait()
        stderr = await process.stderr.read() if process.stderr is not None else b""
        return stderr.decode("utf-8", "replace")

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        return None  # the development backend has no database service

    async def snapshot(
        self, workdir: Path, url: str, image: str | None = None, *, max_rows: int = 1000
    ) -> list[dict[str, Any]] | None:
        return None

    async def browse(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        pages: list[dict[str, str]],
        out_dir: str,
        timeout_s: int = 180,
    ) -> dict[str, Any] | None:
        return None  # screenshots need the runner's browser image

    async def e2e(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        tests_dir: str = "e2e",
        record: bool = False,
        stories: list[str] | None = None,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 900,
    ) -> dict[str, Any] | None:
        return None  # end-to-end tests need the runner's browser image

    async def browser(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        steps: list[dict[str, Any]],
        viewport: str = "desktop",
        sign_in: bool = False,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 120,
    ) -> dict[str, Any] | None:
        return None  # the agents' browser needs the runner's browser image

    async def audit(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        pages: list[str] | None = None,
        max_pages: int = 10,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 600,
    ) -> dict[str, Any] | None:
        return None  # the audit needs the runner's browser image

    async def design_view(
        self,
        *,
        file_key: str,
        mode: str = "frame",
        node_id: str | None = None,
        follow: str | None = None,
        max_frames: int = 40,
        timeout_s: int = 180,
    ) -> dict[str, Any] | None:
        return None  # designs open in the runner's browser image, through its egress proxy

    async def release(self, workdir: Path) -> None:
        return None

    async def publish_preview(self, workdir: Path, preview_id: str, route: dict[str, Any]) -> bool:
        return False

    async def withdraw_preview(self, workdir: Path, preview_id: str) -> None:
        return None


def create_sandbox_client(backend: str, settings: Settings | None = None) -> SandboxClient | None:
    """``none`` → None (gates report ``not_run``); ``local`` → the development backend;
    ``runner`` → the hardened container runner (needs its URL and signing key)."""
    if backend == "none":
        return None
    if backend == "local":
        return LocalProcessSandbox()
    if settings is None or not settings.sandbox_runner_url or settings.sandbox_runner_key is None:
        msg = (
            "AIFP_SANDBOX_BACKEND=runner needs AIFP_SANDBOX_RUNNER_URL and AIFP_SANDBOX_RUNNER_KEY"
        )
        raise RuntimeError(msg)
    from aifp.sandbox.runner import RunnerSandbox

    key_id, _, secret = settings.sandbox_runner_key.get_secret_value().partition(":")
    return RunnerSandbox(
        settings.sandbox_runner_url,
        key_id=key_id,
        secret=secret,
        workspace_root=settings.workspace_root,
        image=settings.sandbox_image,
        egress=settings.sandbox_egress,
    )
