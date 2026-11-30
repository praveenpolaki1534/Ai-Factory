"""The worker's client for the hardened sandbox-runner (08 Part C, 09 SC-18, SC-28).

:class:`RunnerSandbox` implements :class:`~aifp.sandbox.client.SandboxClient` over the runner's
``/v1`` API. It is the only **isolated** backend: commands run in a container with no network,
no capabilities and a read-only root, so agents get ``exec.*`` on it.

- One sandbox per work directory and image, created on first use (``POST /v1/sandboxes``,
  idempotent on
  the id) and destroyed by :meth:`release`. The runner mounts the same workspace volume the
  worker writes to; the client sends the directory relative to ``AIFP_WORKSPACE_ROOT``. Where
  the sandbox can install (egress), a Node image's sandbox keeps each Node project's
  ``node_modules`` in its own memory (``dependency_dirs``), not on the workspace mount.
  Each new sandbox's id goes to :attr:`RunnerSandbox.on_create` (the SandboxService notes it on
  the directory's records), so that another worker can :meth:`destroy` it if this one stops
  without releasing it.
- A command is started, then polled with long waits until it ends; past its timeout plus a
  margin it is killed. Output arrives capped at 1 MiB per stream.
- Services (the ``backend_start`` gate) start detached; health probes run inside the sandbox.
- :meth:`database` asks the runner for a new empty PostgreSQL database in the sandbox's
  sidecar (alias ``db``); it goes with the sandbox.
- Every request is signed (key id, timestamp, nonce, HMAC-SHA256 over the method, path and body
  hash); :func:`sign` must stay byte-identical to ``sandbox_runner.auth.sign``.
- An unreachable runner, a 429 (capacity) or a 5xx raise :class:`SandboxUnavailableError`:
  infrastructure trouble, never a verdict on the code. A request the runner cannot take yet
  (429 ``capacity_exhausted``: the host at capacity, or a sandbox running its most commands) is
  asked again after its ``Retry-After`` (+/-20%, at most ``capacity_pause_s``) for up to
  ``capacity_wait_s`` (30 minutes) in all; every such request (create, exec, service, database)
  is idempotent on its id, and a create keeps its place in the runner's line. A gate or an
  attempt used to fail at once on the 429, burning the attempt: 910 of 1,330 gate results in
  three hours of ten builds were "sandbox-runner answered 429".
- A sandbox the runner no longer has (404 "no such sandbox": the runner restarted, reaped or
  evicted it) is forgotten at once, so the next use creates a new one, and counted in
  :meth:`RunnerSandbox.losses`. The first request of a command or a service creates the sandbox
  again (once); any later request about work in the lost sandbox (polling a command, a
  service's probe, exit or stop) raises :class:`SandboxLostError`: what ran there is gone, and
  the caller starts it over (the gates run the step again in a fresh sandbox).
- :attr:`RunnerSandbox.health` counts the answers: consecutive failures and since when, and the
  creates waiting for capacity (:mod:`aifp.sandbox.health` turns them into a dispatch hold).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import random
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.jobs.worker import TransientInfraError
from aifp.sandbox.client import (
    ExecResult,
    ExecStatus,
    SandboxUnavailableError,
    ServiceHandle,
)
from aifp.workspace.paths import FRONTEND_DIRS

WAIT_S = 25
# A create may wait in the runner's line (AIFP_SANDBOX_ADMISSION_WAIT_S, 20 s) and then start a
# container on a loaded engine.
CREATE_WAIT_S = 120
CAPACITY_WAIT_S = 30 * 60  # how long a create keeps asking a runner at capacity
CAPACITY_PAUSE_S = 30.0  # the longest wait between those tries (the runner's Retry-After)
RETRY_AFTER_S = 15.0  # when a 429 names no Retry-After
KEEPALIVE_S = 240.0  # how often the open sandboxes are asked about (the runner's idle: 20 min)
USAGE_WAIT_S = 5.0  # GET /v1/health, for the dispatch hold (aifp.sandbox.health)
# Creating a sandbox's first database starts a PostgreSQL sidecar and waits for it: the runner
# tries for up to a minute (``database_ready_s``), longer than an ordinary call may take.
DATABASE_WAIT_S = 180
SNAPSHOT_WAIT_S = 90  # two read-only statements of at most 30 s each, plus the engine
KILL_MARGIN_S = 60
NODE_ONLY = frozenset({"node_modules"})  # the dependency dirs of a runner that does not say
POLL_RETRIES = 5  # unanswered polls of a running command in a row before it is given up
POLL_PAUSE_S = 3.0
TIMEOUT_PAUSE_S = 2.0  # before a POST or DELETE whose answer timed out is asked again, once
SANDBOX_TTL_S = 2 * 3600
log = get_logger(__name__)


class UnknownSandboxError(RuntimeError):
    """The runner does not know the sandbox (404): it was restarted or reaped the container."""


class SandboxLostError(UnknownSandboxError, TransientInfraError):
    """The sandbox some work was running in is gone (the runner restarted, reaped or evicted
    it): what ran there is lost and must start over in a new sandbox. Infrastructure trouble,
    never a verdict on the code."""


class RunnerCapacityError(SandboxUnavailableError):
    """The runner is at capacity (429): no new sandbox (or command) for now. ``retryable`` when
    the runner said ``capacity_exhausted``, to be asked again after ``retry_after_s``."""

    def __init__(self, message: str, *, retry_after_s: float = RETRY_AFTER_S,
                 retryable: bool = False) -> None:  # fmt: skip
        super().__init__(message)
        self.retry_after_s = retry_after_s
        self.retryable = retryable


@dataclass
class RunnerHealth:
    """What the runner's answers say about it, for :mod:`aifp.sandbox.health`."""

    failures: int = 0  # consecutive failed requests (unreachable, 5xx)
    failing_since: float | None = None  # monotonic time of the first of them
    last_ok: float | None = None
    capacity_waiting: int = 0  # creates waiting for the runner's capacity right now
    capacity_since: float | None = None  # since when one has been waiting

    def ok(self) -> None:
        self.failures, self.failing_since, self.last_ok = 0, None, time.monotonic()

    def failed(self) -> None:
        self.failures += 1
        if self.failing_since is None:
            self.failing_since = time.monotonic()

    def waiting(self, delta: int) -> None:
        self.capacity_waiting = max(0, self.capacity_waiting + delta)
        if self.capacity_waiting == 0:
            self.capacity_since = None
        elif self.capacity_since is None:
            self.capacity_since = time.monotonic()


_rng = random.Random()  # noqa: S311 - jitter, not security


def _retry_after(response: httpx.Response) -> float:
    """The 429's ``Retry-After`` (seconds), or the body's ``retry_after_s``; 15 s otherwise."""
    for value in (response.headers.get("retry-after"), _body(response).get("retry_after_s")):
        try:
            seconds = float(value) if value is not None else None
        except (TypeError, ValueError):
            seconds = None
        if seconds is not None and seconds >= 0:
            return seconds
    return RETRY_AFTER_S


def _body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _detail(response: httpx.Response) -> str:
    """The runner's problem code and detail (``{"code", "detail"}``), short."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict):
        return f"{body.get('code', '')} {body.get('detail', '')}".strip()[:300]
    return str(body)[:200]


def sign(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    digest = hashlib.sha256(body).hexdigest()
    message = "\n".join([timestamp, nonce, method.upper(), path, digest]).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class RunnerSandbox:
    isolated = True

    def __init__(
        self,
        url: str,
        *,
        key_id: str,
        secret: str,
        workspace_root: str | Path,
        image: str = "python312",
        egress: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # True when the runner has the allowlisting egress proxy (08 §C8): installs can run.
        self.egress = egress
        self.url = url.rstrip("/")
        self.host = httpx.URL(self.url).host or "runner"
        self.key_id, self.secret = key_id, secret
        self.workspace_root = Path(workspace_root)
        self.image = image
        self._http = httpx.AsyncClient(
            base_url=self.url, transport=transport, timeout=httpx.Timeout(WAIT_S + 15, connect=5)
        )
        self._sandboxes: dict[tuple[Path, str], UUID] = {}
        self._lock = asyncio.Lock()
        # One lock per work directory and image: a create waiting for the runner's capacity
        # holds up only the commands of its own directory, not every create of the worker.
        self._creating: dict[tuple[Path, str], asyncio.Lock] = {}
        self._losses: dict[Path, int] = {}  # sandboxes found lost, per work directory
        # The dependency directory names the runner takes (its health says), asked once.
        self._dependency_names: frozenset[str] | None = None
        self.capacity_wait_s: float = CAPACITY_WAIT_S
        self.capacity_pause_s: float = CAPACITY_PAUSE_S
        self.health = RunnerHealth()
        # Keep-alive: the sandboxes this client has open are asked about every keepalive_s, so
        # the runner never takes one for idle (it evicts sandboxes unused for 20 minutes when it
        # is full): a gate sequence between two commands, or an attempt whose agent thinks for
        # long, kept its sandbox; an evicted one came back empty (no node_modules, no packages).
        self.keepalive_s: float = KEEPALIVE_S
        self._keepalive: asyncio.Task[None] | None = None
        # Called with (work directory, image, runner sandbox id) after each sandbox it creates
        # (the SandboxService records the id on the directory's open records).
        self.on_create: Callable[[Path, str, UUID], Awaitable[None]] | None = None

    async def aclose(self) -> None:
        if self._keepalive is not None:
            self._keepalive.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._keepalive
        await self._http.aclose()

    def _keep_alive(self) -> None:
        if self._keepalive is None or self._keepalive.done():
            self._keepalive = asyncio.create_task(self._touch_forever(), name="sandbox-keepalive")

    async def _touch_forever(self) -> None:
        while True:
            await asyncio.sleep(self.keepalive_s)
            await self.touch()

    async def touch(self) -> None:
        """Ask the runner about every sandbox this client has open (``GET``: the runner notes
        the use). One it no longer has is found lost here (:meth:`losses`), before a command."""
        async with self._lock:
            open_ids = sorted(set(self._sandboxes.values()), key=str)
        for sandbox_id in open_ids:
            with contextlib.suppress(Exception):
                await self._call("GET", f"/v1/sandboxes/{sandbox_id}", wait_s=10)

    # --- transport ------------------------------------------------------------------------------

    async def _call(
        self, method: str, path: str, body: Any = None, *, wait_s: float | None = None
    ) -> dict[str, Any]:
        """One signed request; a ``POST`` the runner cannot take yet (429 ``capacity_exhausted``)
        is asked again after its Retry-After, for up to ``capacity_wait_s`` in all. A ``POST`` or
        ``DELETE`` whose answer did not come in time is asked again once (each is idempotent on
        its id): a loaded runner that answered late failed a gate to infrastructure (the 10-build
        load test's ``backend_start``). Polls have their own retries (:meth:`_wait`)."""
        deadline: float | None = None
        waiting = False
        timed_out = False
        try:
            while True:
                try:
                    return await self._request(method, path, body, wait_s=wait_s)
                except RunnerCapacityError as exc:  # before its base class, below
                    now = time.monotonic()
                    deadline = deadline if deadline is not None else now + self.capacity_wait_s
                    if method != "POST" or not exc.retryable or now >= deadline:
                        raise
                    if not waiting:
                        waiting = True
                        self.health.waiting(+1)
                        log.info("sandbox.runner_capacity_wait", path=path.split("?")[0])
                    pause = min(exc.retry_after_s, self.capacity_pause_s)
                    pause *= 0.8 + _rng.random() * 0.4
                    await asyncio.sleep(max(0.0, min(pause, deadline - now)))
                except SandboxUnavailableError as exc:
                    if (
                        timed_out
                        or method not in {"POST", "DELETE"}
                        or not isinstance(exc.__cause__, httpx.TimeoutException)
                        or isinstance(exc.__cause__, httpx.ConnectTimeout)
                    ):
                        raise
                    timed_out = True
                    log.info("sandbox.runner_answer_late", method=method, path=path.split("?")[0])
                    await asyncio.sleep(TIMEOUT_PAUSE_S)
        finally:
            if waiting:
                self.health.waiting(-1)

    async def _request(
        self, method: str, path: str, body: Any = None, *, wait_s: float | None = None
    ) -> dict[str, Any]:
        data = json.dumps(body, sort_keys=True).encode("utf-8") if body is not None else b""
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
            response = await self._http.request(
                method,
                path,
                content=data,
                headers=headers,
                timeout=(
                    httpx.Timeout(wait_s, connect=5)
                    if wait_s is not None
                    else httpx.USE_CLIENT_DEFAULT
                ),
            )
        except httpx.HTTPError as exc:
            self.health.failed()
            raise SandboxUnavailableError(
                f"sandbox-runner unreachable: {type(exc).__name__}"
            ) from exc
        if response.status_code >= 500:
            self.health.failed()
            raise SandboxUnavailableError(
                f"sandbox-runner answered {response.status_code}: {_detail(response)}"
            )
        self.health.ok()
        if response.status_code == 429:
            detail = _detail(response)
            raise RunnerCapacityError(
                f"sandbox-runner answered 429: {detail}",
                retry_after_s=_retry_after(response),
                retryable=detail.startswith("capacity_exhausted"),
            )
        if response.status_code >= 400:
            detail = response.text[:300]
            message = f"sandbox-runner refused {method} {path}: {response.status_code} {detail}"
            if response.status_code == 404 and "no such sandbox" in detail:
                await self._lost(path)
                raise SandboxLostError(message)
            error = UnknownSandboxError if response.status_code == 404 else RuntimeError
            raise error(message)
        result: dict[str, Any] = response.json()
        return result

    async def _lost(self, path: str) -> None:
        """Forget the sandbox a 404 "no such sandbox" named, and count the loss."""
        parts = path.split("?")[0].split("/")
        if len(parts) < 4 or parts[2] != "sandboxes":
            return
        async with self._lock:
            for key in [k for k, v in self._sandboxes.items() if str(v) == parts[3]]:
                del self._sandboxes[key]
                self._losses[key[0]] = self._losses.get(key[0], 0) + 1
                log.warning("sandbox.runner_sandbox_lost", runner_sandbox=parts[3])

    def losses(self, workdir: Path) -> int:
        """How many of the work directory's sandboxes this client found lost (404): a caller
        that sees the number grow knows a later command ran in a new, empty sandbox."""
        return self._losses.get(workdir, 0)

    def _relative(self, workdir: Path) -> str:
        try:
            return workdir.resolve().relative_to(self.workspace_root.resolve()).as_posix()
        except ValueError as exc:
            msg = f"{workdir} is outside the workspace root"
            raise RuntimeError(msg) from exc

    async def _dependency_names_taken(self) -> frozenset[str]:
        """The dependency directory names the runner takes (``dependency_dirs`` in its health),
        asked once. A runner that does not say (one older than ``vendor``) takes only
        ``node_modules``: asking it for ``vendor`` would fail every PHP sandbox's create. A
        runner that did not answer is asked again next time."""
        if self._dependency_names is None:
            usage = await self.usage()
            if usage is None:
                return NODE_ONLY
            listed = usage.get("dependency_dirs")
            names = (
                frozenset(n for n in listed if isinstance(n, str))
                if isinstance(listed, list)
                else NODE_ONLY
            )
            self._dependency_names = names
        return self._dependency_names

    def _dependency_dirs(self, workdir: Path, image: str, names: frozenset[str]) -> list[str]:
        """The installed packages kept in the sandbox's memory (the runner's ``dependency_dirs``,
        of the ``names`` it takes): the ``node_modules`` of each Node project, and a PHP
        project's ``vendor``. Both are read file by file, which on a bind mount through a VM
        (Docker Desktop) made a test run 30 times slower, and a Composer install of a Laravel
        app ran past Composer's own 300 s for one package's unzip. Only where the sandbox
        installs (egress): an empty directory would hide what is already installed.

        The mount points are created here, on the workspace: Docker Desktop could not create one
        inside a directory that had just been removed and checked out again (the preview's
        worktree), and the sandbox failed to start."""
        if not self.egress:
            return []
        dirs: list[str] = []
        if image.startswith("node") and "node_modules" in names:
            for directory in FRONTEND_DIRS:
                root = workdir / directory
                if (root / "package.json").is_file():
                    (root / "node_modules").mkdir(exist_ok=True)
                    dirs.append("node_modules" if directory == "." else f"{directory}/node_modules")
        if image.startswith("php") and "vendor" in names and (workdir / "composer.json").is_file():
            (workdir / "vendor").mkdir(exist_ok=True)
            dirs.append("vendor")
        return dirs

    async def _in_sandbox(
        self, workdir: Path, image: str | None, call: Callable[[UUID], Awaitable[dict[str, Any]]]
    ) -> tuple[UUID, dict[str, Any]]:
        """Run the first request against the work directory's sandbox. When the runner no
        longer knows that sandbox (it was restarted, or its reaper removed the container), the
        sandbox is forgotten (and the loss counted, :meth:`losses`) and created again, once.
        Without this every later command for the directory failed with "no such sandbox" until
        the worker restarted."""
        for attempt in (1, 2):
            sandbox_id = await self._sandbox(workdir, image)
            try:
                return sandbox_id, await call(sandbox_id)
            except UnknownSandboxError:
                if attempt == 2:
                    raise
                async with self._lock:
                    key = (workdir, image or self.image)
                    if self._sandboxes.get(key) == sandbox_id:  # _lost has not seen it
                        del self._sandboxes[key]
                        self._losses[workdir] = self._losses.get(workdir, 0) + 1
        raise AssertionError("unreachable")

    async def import_exec(
        self, workdir: Path, argv: list[str], *, stdin: str | None, timeout_s: int
    ) -> ExecResult:
        """Run a clone (09 SC-30) in a one-off ``import`` sandbox mounted on ``workdir``, whose
        only way out is the egress proxy's git port (profile ``git-import``). The sandbox is
        destroyed afterwards, whatever happened. ``stdin`` carries a token, never argv."""
        if not self.egress:
            raise SandboxUnavailableError("Git import needs the sandbox-runner's egress proxy")
        relative = self._relative(workdir)
        parts = relative.split("/")
        sandbox_id = uuid7()
        await self._call(
            "POST",
            "/v1/sandboxes",
            {
                "sandbox_id": str(sandbox_id),
                "org_id": parts[0],
                "project_id": parts[1],
                "kind": "import",
                "image": self.image,
                "workspace_path": relative,
                "ttl_s": timeout_s + KILL_MARGIN_S * 2,
            },
        )
        try:
            exec_id = uuid7()
            body: dict[str, Any] = {
                "exec_id": str(exec_id),
                "argv": argv,
                "cwd": ".",
                "env": {},
                "timeout_s": timeout_s,
                "egress_profile": "git-import",
            }
            if stdin is not None:
                body["stdin"] = stdin
            started = time.perf_counter()
            await self._call("POST", f"/v1/sandboxes/{sandbox_id}/exec", body)
            return await self._wait(sandbox_id, exec_id, started, timeout_s)
        finally:
            # When the runner cannot be reached, its reaper removes the sandbox at its TTL.
            with contextlib.suppress(SandboxUnavailableError, RuntimeError):
                await self._call("DELETE", f"/v1/sandboxes/{sandbox_id}")

    async def _wait(
        self, sandbox_id: UUID, exec_id: UUID, started: float, timeout_s: int
    ) -> ExecResult:
        base = f"/v1/sandboxes/{sandbox_id}/exec"
        state: dict[str, Any] = {"status": "running"}
        missed = 0
        while state["status"] == "running":
            try:
                if time.perf_counter() - started > timeout_s + KILL_MARGIN_S:
                    state = await self._call("POST", f"{base}/{exec_id}/kill")
                    break
                state = await self._call("GET", f"{base}/{exec_id}?wait_s={WAIT_S}")
                missed = 0
            except SandboxUnavailableError:
                # A loaded runner may answer one long poll late or not at all while the command
                # still runs there: ask again a few times before giving the command up.
                missed += 1
                if missed > POLL_RETRIES:
                    raise
                await asyncio.sleep(POLL_PAUSE_S)
        status: ExecStatus = state["status"] if state["status"] != "running" else "lost"
        return ExecResult(
            status=status,
            exit_code=state.get("exit_code"),
            stdout=state.get("stdout") or "",
            stderr=state.get("stderr") or "",
            duration_ms=state.get("duration_ms") or round((time.perf_counter() - started) * 1000),
            stdout_bytes=state.get("stdout_bytes") or 0,
            stderr_bytes=state.get("stderr_bytes") or 0,
            output_truncated=bool(state.get("output_truncated")),
        )

    async def _sandbox(self, workdir: Path, image: str | None = None) -> UUID:
        image = image or self.image
        key = (workdir, image)
        async with self._lock:
            known = self._sandboxes.get(key)
            if known is not None:
                return known
            creating = self._creating.setdefault(key, asyncio.Lock())
        async with creating:
            async with self._lock:
                known = self._sandboxes.get(key)
            if known is not None:
                return known  # made while this call waited for the directory's lock
            relative = self._relative(workdir)
            parts = relative.split("/")
            sandbox_id = uuid7()
            body: dict[str, Any] = {
                "sandbox_id": str(sandbox_id),
                "org_id": parts[0],
                "project_id": parts[1],
                "kind": "gate",
                "image": image,
                "workspace_path": relative,
                "ttl_s": SANDBOX_TTL_S,
            }
            names = await self._dependency_names_taken() if self.egress else NODE_ONLY
            dirs = await asyncio.to_thread(self._dependency_dirs, workdir, image, names)
            if dirs:
                body["dependency_dirs"] = dirs
            await self._create(body)
            async with self._lock:
                self._sandboxes[key] = sandbox_id
            self._keep_alive()
        if self.on_create is not None:
            # The record of the work directory notes the runner's id, so that another worker
            # can destroy the container if this one stops without closing it. Best effort: a
            # failed note never fails the command.
            try:
                await self.on_create(workdir, image, sandbox_id)
            except Exception as exc:  # the command must not fail on a note
                log.warning("sandbox.runner_id_not_recorded", error=type(exc).__name__)
        return sandbox_id

    async def _create(self, body: dict[str, Any]) -> None:
        """``POST /v1/sandboxes``; at capacity :meth:`_call` asks again with the same id, which
        keeps its place in the runner's line."""
        await self._call("POST", "/v1/sandboxes", body, wait_s=CREATE_WAIT_S)

    async def usage(self) -> dict[str, Any] | None:
        """The runner's admission (``GET /v1/health``: live sandboxes, capacity, the creates
        waiting in its line and the longest wait); None when it cannot be asked."""
        try:
            return await self._call("GET", "/v1/health", wait_s=USAGE_WAIT_S)
        except (SandboxUnavailableError, RuntimeError, ValueError):
            return None

    def known(self, workdir: Path) -> list[UUID]:
        """The runner sandboxes this client has open for ``workdir`` (one per image)."""
        return [v for (path, _), v in self._sandboxes.items() if path == workdir]

    async def destroy(self, sandbox_id: UUID) -> None:
        """Destroy a runner sandbox by its id, whichever worker created it: an orphan a stopped
        worker left (:func:`aifp.sandbox.service.close_orphans`). Idempotent; a sandbox the
        runner no longer knows is gone already (the runner removes its container by name)."""
        with contextlib.suppress(UnknownSandboxError):
            await self._call("DELETE", f"/v1/sandboxes/{sandbox_id}")
        async with self._lock:
            for key in [k for k, v in self._sandboxes.items() if v == sandbox_id]:
                del self._sandboxes[key]

    # --- SandboxClient --------------------------------------------------------------------------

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
        exec_id = uuid7()
        started = time.perf_counter()
        body: dict[str, Any] = {
            "exec_id": str(exec_id),
            "argv": argv,
            "cwd": cwd or ".",
            "env": env or {},
            "timeout_s": timeout_s,
        }
        if egress is not None and self.egress:
            body["egress_profile"] = egress
        sandbox_id, _ = await self._in_sandbox(
            workdir, image, lambda sid: self._call("POST", f"/v1/sandboxes/{sid}/exec", body)
        )
        return await self._wait(sandbox_id, exec_id, started, timeout_s)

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
        service_id = uuid7()
        body = {
            "service_id": str(service_id),
            "name": name,
            "argv": argv,
            "cwd": cwd or ".",
            "env": env or {},
            "port": port,
        }
        if config_env:  # the app's example settings; the runner drops runtime/network keys
            body["config_env"] = config_env
        sandbox_id, _ = await self._in_sandbox(
            workdir, image, lambda sid: self._call("POST", f"/v1/sandboxes/{sid}/services", body)
        )
        return ServiceHandle(
            name=name, port=port, ref=f"/v1/sandboxes/{sandbox_id}/services/{service_id}"
        )

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        assert handle.ref is not None
        answer = await self._call("POST", f"{handle.ref}/probe", {"path": path, "timeout_s": 3})
        status = answer.get("status_code")
        return int(status) if status is not None else None

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        assert handle.ref is not None
        code = (await self._call("GET", handle.ref)).get("exit_code")
        return int(code) if code is not None else None

    async def stop_service(self, handle: ServiceHandle) -> str:
        assert handle.ref is not None
        return str((await self._call("DELETE", handle.ref)).get("log_tail") or "")

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        # The sidecar joins the network of the sandbox that uses it: the one of ``image``.
        request = {"database_id": str(uuid7())}
        _, answer = await self._in_sandbox(
            workdir,
            image,
            lambda sid: self._call(
                "POST", f"/v1/sandboxes/{sid}/databases", request, wait_s=DATABASE_WAIT_S
            ),
        )
        return str(answer["url"])

    async def snapshot(
        self, workdir: Path, url: str, image: str | None = None, *, max_rows: int = 1000
    ) -> list[dict[str, Any]] | None:
        # The database's name is ``d_<database_id hex>`` (the runner's create_database).
        name = urlsplit(url).path.lstrip("/")
        if not name.startswith("d_"):
            msg = f"not a database the runner made: {name!r}"
            raise ValueError(msg)
        database_id = UUID(hex=name[2:])
        _, answer = await self._in_sandbox(
            workdir,
            image,
            lambda sid: self._call(
                "POST",
                f"/v1/sandboxes/{sid}/databases/{database_id}/snapshot",
                {"max_rows": max_rows},
                wait_s=SNAPSHOT_WAIT_S,
            ),
        )
        tables: list[dict[str, Any]] = answer["tables"]
        return tables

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
        # The companion joins the sandbox whose service it photographs: the one of ``image``.
        body = {
            "browse_id": str(uuid7()),
            "port": port,
            "pages": pages,
            "out_dir": out_dir,
            "timeout_s": timeout_s,
        }
        _, answer = await self._in_sandbox(
            workdir,
            image,
            lambda sid: self._call(
                "POST", f"/v1/sandboxes/{sid}/browse", body, wait_s=timeout_s + 30
            ),
        )
        return answer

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
        # The companion joins the sandbox whose service it tests: the one of ``image``.
        body = {
            "run_id": str(uuid7()),
            "port": port,
            "tests_dir": tests_dir,
            "out_dir": out_dir,
            "record": record,
            "stories": list(stories or []),
            "admin_email": admin_email,
            "admin_password": admin_password,
            "timeout_s": timeout_s,
        }
        _, answer = await self._in_sandbox(
            workdir,
            image,
            lambda sid: self._call("POST", f"/v1/sandboxes/{sid}/e2e", body, wait_s=timeout_s + 30),
        )
        return answer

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
        # The companion joins the sandbox whose application it opens: the one of ``image``.
        body = {
            "check_id": str(uuid7()),
            "port": port,
            "out_dir": out_dir,
            "steps": steps,
            "viewport": viewport,
            "sign_in": sign_in,
            "admin_email": admin_email,
            "admin_password": admin_password,
            "timeout_s": timeout_s,
        }
        _, answer = await self._in_sandbox(
            workdir,
            image,
            lambda sid: self._call(
                "POST", f"/v1/sandboxes/{sid}/browser", body, wait_s=timeout_s + 30
            ),
        )
        return answer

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
        # The companion joins the sandbox whose service it audits: the one of ``image``. That
        # sandbox runs the service, so it is never forgotten and created again here: a 404 (a
        # runner without the route, or one that lost the sandbox) reaches the gate, which reports
        # the audit as not run.
        body = {
            "audit_id": str(uuid7()),
            "port": port,
            "out_dir": out_dir,
            "pages": list(pages or []),
            "max_pages": max_pages,
            "admin_email": admin_email,
            "admin_password": admin_password,
            "timeout_s": timeout_s,
        }
        sandbox_id = await self._sandbox(workdir, image)
        return await self._call(
            "POST", f"/v1/sandboxes/{sandbox_id}/audit", body, wait_s=timeout_s + 30
        )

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
        # No sandbox: the companion is on the egress network alone. A runner without the route
        # (404) or without an egress network (409) cannot open designs.
        body: dict[str, Any] = {
            "view_id": str(uuid7()),
            "file_key": file_key,
            "mode": mode,
            "max_frames": max_frames,
            "timeout_s": timeout_s,
        }
        if node_id:
            body["node_id"] = node_id
        if follow:
            body["follow"] = follow
        try:
            done = await self._call("POST", "/v1/designs/view", body, wait_s=timeout_s + 60)
        except (UnknownSandboxError, RuntimeError) as exc:
            if isinstance(exc, SandboxUnavailableError) or not any(
                f": {code} " in str(exc) for code in (404, 409)
            ):
                raise
            return None
        answer = done.get("answer")
        if isinstance(answer, dict):
            return answer
        why = "it ran past its time" if done.get("timed_out") else "it wrote no answer"
        return {"ok": False, "error": f"the design viewer failed: {why}"}

    async def release(self, workdir: Path) -> None:
        async with self._lock:
            mine = [key for key in self._sandboxes if key[0] == workdir]
            sandbox_ids = [self._sandboxes.pop(key) for key in mine]
            idle = [k for k, v in self._creating.items() if k[0] == workdir and not v.locked()]
            for key in idle:
                del self._creating[key]
        for sandbox_id in sandbox_ids:
            await self._call("DELETE", f"/v1/sandboxes/{sandbox_id}")

    async def publish_preview(self, workdir: Path, preview_id: str, route: dict[str, Any]) -> bool:
        services = []
        for service in route["services"]:
            # A service runs in the sandbox of its image; the runner routes to that container.
            sandbox_id = await self._sandbox(workdir, service.get("image"))
            services.append(
                {"name": service["name"], "sandbox_id": str(sandbox_id), "port": service["port"]}
            )
        await self._call(
            "PUT",
            f"/v1/preview-routes/{preview_id}",
            {
                "status": route["status"],
                "token_hash": route["token_hash"],
                "expires_at": route["expires_at"],
                "services": services,
                "routes": route["routes"],
            },
        )
        return True

    async def withdraw_preview(self, workdir: Path, preview_id: str) -> None:
        await self._call("DELETE", f"/v1/preview-routes/{preview_id}")
