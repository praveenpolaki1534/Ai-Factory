"""Sandbox lifecycle, execs and services (08 §C2-C3, §C7, §C10).

State lives in memory. After a runner restart its sandboxes are unknown (404): the worker
treats them as lost and opens new ones, and the reaper removes the old containers when their
``aifp.expires_at`` label says so.

- **Create** is idempotent on the client's ``sandbox_id``. **Admission** (08 §C11): at most
  :meth:`SandboxManager.capacity` sandboxes live at once (``sandbox_max_active``, or what the
  engine's memory holds); a create beyond it waits in line, first asked first admitted, for up to
  ``sandbox_admission_wait_s`` and then answers :class:`Capacity` (429) while keeping its place
  for the same ``sandbox_id``'s next try. Docker on a loaded laptop thrashed (database sidecars
  that never became ready) instead of refusing; a queue spreads the load out. ``/healthz``
  shows the live sandboxes, the capacity and the line.
- **Exec** runs ``argv`` directly (no shell on the host). Inside the sandbox the command gets its
  own session and process group (``setsid``) under ``timeout``, so a timeout or a kill reaches
  every process it started. Output is kept up to 1 MiB per stream with a truncation flag. At
  most ``sandbox_max_execs`` run at once per sandbox. When Docker answers that the container is
  gone (``No such container``, ``is not running``) the command never ran: it is ``lost``, not
  an exit code, and the sandbox is destroyed, so its polls answer 404 "no such sandbox" and the
  worker starts over in a new one.
- **Egress** (08 §C8): an exec with an ``egress_profile`` gets the sandbox attached to the
  proxy's internal network and ``HTTP(S)_PROXY`` set, for that exec only. A sandbox created
  with no network leaves ``none`` for the duration and returns to it afterwards. The proxy
  decides which hosts are reachable (09 SC-32); the runner never opens direct egress.
- **Services** are detached commands in the same container, with their output in a log file and
  their exit code recorded; probes run ``curl`` inside the sandbox, so no port leaves it.
- **Databases** (08 §C5): the first request starts a PostgreSQL sidecar for the sandbox on a
  network of its own (alias ``db``), moves the sandbox onto that network, and waits until the
  server answers. Each request then creates one empty database and returns its URL. The data
  lives in memory and goes with the sandbox.
- **Dependency caches**: a sandbox that installs mounts its organisation's package download cache
  (:func:`~sandbox_runner.spec.cache_volume`). The first sandbox of an organisation since the
  runner started creates the volume and hands its root to the sandbox user; when that fails the
  sandbox starts without a cache, never not at all.
- **The reaper** destroys sandboxes past their ``expires_at`` and containers labelled ``aifp.*``
  that this runner does not know and whose label says they expired, or that stopped (``exited``,
  ``dead``; a ``created`` one is still starting). A container labelled with another runner's id
  is that runner's: only an expired one goes (runners share a laptop's engine, and one removed
  another's container a second after creating it). With ``sandbox_runner_id``
  set, it also removes this runner's containers that an earlier process of it started
  (``aifp.runner`` is this runner, ``aifp.boot`` another process), running or not: after a
  restart their sandboxes are lost to the worker, which has opened new ones. It also logs the
  holder of the manager's lock, with where it waits, when one holder has kept it too long.
- **Destroying a sandbox this process does not know** (the worker cleaning up after a restart)
  removes its container, its database sidecar and its network by their names.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Literal
from uuid import UUID

from sandbox_runner import snapshot
from sandbox_runner.audit import AXE_FILE, AuditRequest, audit_args, axe_source
from sandbox_runner.browser import BrowserRequest, browser_args
from sandbox_runner.design import DESIGN_VIEWS_AT_ONCE, DesignRequest, design_args
from sandbox_runner.e2e import E2ERequest, e2e_args
from sandbox_runner.engine import Completed, Engine, EngineError, container_gone
from sandbox_runner.settings import Settings
from sandbox_runner.spec import (
    POSTGRES_USER,
    BrowseRequest,
    CreateSandbox,
    DatabaseRequest,
    ExecRequest,
    ServiceRequest,
    SnapshotRequest,
    browse_args,
    cache_init_args,
    cache_volume,
    container_args,
    container_name,
    database_args,
    database_container,
    filter_config_env,
    filter_env,
    network_name,
    sandbox_network,
)

log = logging.getLogger("sandbox_runner")
STATE_DIR = "/tmp/.aifp"  # noqa: S108 - inside the sandbox's tmpfs
KILL_GRACE_S = 10
SANDBOX_NETWORK_PREFIX = "aifp-s-"  # spec.sandbox_network
IDLE_EVICT_S = 20 * 60  # at capacity, a sandbox unused this long gives way to a new one
ROOM_CHECK_S = 10.0  # at capacity, the containers are listed (gone, idle) at most this often
DEFAULT_MAX_ACTIVE = 10  # admitted sandboxes when neither the setting nor the memory says
WAITER_GRACE_S = 30.0  # a create in line keeps its place this long after its last try
ADMISSION_RETRY_AFTER_S = 2  # the Retry-After of a create that waited in line
CACHE_INIT_S = 60  # handing a new cache volume to the sandbox user (one chown)
EXEC_STOP_WAIT_S = 15.0  # a destroy outside the lock waits this long for its commands to end
LOCK_HELD_WARN_S = 120.0  # the reaper reports the lock's holder past this (it never takes it)
ExecStatus = Literal["running", "exited", "timed_out", "killed", "lost"]
# Runs the command as a session and group leader under `timeout`, recording its pid.
_EXEC = (
    f'mkdir -p {STATE_DIR}; echo $$ > "$1"; t="$2"; shift 2; '
    f'exec timeout -k {KILL_GRACE_S} "$t" "$@"'
)
_SERVICE = (
    f'mkdir -p {STATE_DIR}; echo $$ > "$1"; log="$2"; code="$3"; shift 3; '
    '"$@" > "$log" 2>&1; echo $? > "$code"'
)
_KILL = 'kill -"$2" -- "-$(cat "$1")" 2>/dev/null || true'


class NotFound(Exception):  # noqa: N818 - maps to 404
    pass


class Conflict(Exception):  # noqa: N818 - maps to 409
    pass


class Capacity(Exception):  # noqa: N818 - maps to 429
    """No room now; ask again after ``retry_after_s`` (the 429's Retry-After)."""

    def __init__(self, message: str, retry_after_s: int = 15) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


@dataclass
class ExecState:
    id: UUID
    started: float
    timeout_s: int
    status: ExecStatus = "running"
    exit_code: int | None = None
    duration_ms: int | None = None
    stdout: bytes = b""
    stderr: bytes = b""
    stdout_bytes: int = 0
    stderr_bytes: int = 0
    truncated: bool = False
    dropped_env: list[str] = field(default_factory=list)
    kill_requested: bool = False
    done: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None


@dataclass
class ServiceState:
    id: UUID
    name: str
    port: int
    stopped: bool = False
    exit_code: int | None = None


@dataclass
class DatabaseState:
    container: str
    network: str
    password: str
    names: dict[UUID, str] = field(default_factory=dict)  # database_id -> database name
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ready: bool = False  # PostgreSQL answers; until then a request waits for the start

    def url(self, name: str) -> str:
        return f"postgresql://{POSTGRES_USER}:{self.password}@db:5432/{name}"


@dataclass
class Sandbox:
    spec: CreateSandbox
    created_at: float
    expires_at: float
    status: Literal["provisioning", "ready", "failed", "destroyed"] = "provisioning"
    execs: dict[UUID, ExecState] = field(default_factory=dict)
    services: dict[UUID, ServiceState] = field(default_factory=dict)
    egress_users: int = 0  # running execs that asked for egress
    database: DatabaseState | None = None
    database_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Internal networks the sandbox was moved onto (its own, for a database sidecar or a
    # preview route). While there is one, it is not on ``none``.
    networks: set[str] = field(default_factory=set)
    used_at: float = field(default_factory=time.time)  # the last request that named it

    @property
    def name(self) -> str:
        return container_name(self.spec.sandbox_id)

    @property
    def destroyed(self) -> bool:
        """Read afresh at each use: a destroy can happen while a caller waits for the lock."""
        return self.status == "destroyed"

    @property
    def busy(self) -> bool:
        """A command is running in it or a service of it has not been stopped."""
        return any(e.status == "running" for e in self.execs.values()) or any(
            not s.stopped for s in self.services.values()
        )


@dataclass
class _Waiter:
    """A create waiting for a slot: since when (its place in line) and when it last asked."""

    first: float
    seen: float


class TrackedLock:
    """An ``asyncio.Lock`` that knows which task holds it and since when.

    Every create, network change and egress switch goes through the manager's lock: one holder
    that never lets go stops the runner from creating sandboxes while ``/healthz`` still
    answers. That happened (a create waiting on a command whose end waited on the lock), and
    nothing said so. The reaper reports a lock held too long with the holder's await chain."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.holder: asyncio.Task[Any] | None = None
        self.since: float | None = None

    def locked(self) -> bool:
        return self._lock.locked()

    def held_for(self, now: float | None = None) -> float | None:
        """Seconds the current holder has had the lock; None when it is free."""
        if self.since is None:
            return None
        return (time.monotonic() if now is None else now) - self.since

    async def __aenter__(self) -> None:
        await self._lock.acquire()
        self.holder = asyncio.current_task()
        self.since = time.monotonic()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.holder = self.since = None
        self._lock.release()


def await_chain(task: asyncio.Task[Any], depth: int = 3) -> list[str]:
    """Where ``task`` is suspended: each coroutine down its ``await`` chain (file:line in
    function), then what the innermost one waits on. A task it waits on is followed in turn,
    ``depth`` tasks deep. ``Task.get_stack`` shows only the outermost frame of a suspended
    coroutine, which says nothing about what it waits for."""
    lines: list[str] = [repr(task)[:200]]
    awaited: Any = task.get_coro()
    while awaited is not None:
        frame = getattr(awaited, "cr_frame", None) or getattr(awaited, "gi_frame", None)
        if frame is None and not hasattr(awaited, "cr_await"):
            break
        if frame is not None:
            code = frame.f_code
            lines.append(f"  {code.co_filename}:{frame.f_lineno} in {code.co_name}")
        awaited = getattr(awaited, "cr_await", None) or getattr(awaited, "gi_yieldfrom", None)
    # The innermost await is an iterator over a future; the task itself knows the future (its
    # ``_fut_waiter``, asyncio's own record of what a task is blocked on).
    waiter = getattr(task, "_fut_waiter", None) or awaited
    if waiter is not None:
        lines.append(f"  waiting on {repr(waiter)[:200]}")
        if isinstance(waiter, asyncio.Task) and depth > 1:
            lines += ["  " + line for line in await_chain(waiter, depth - 1)]
    return lines


class SandboxManager:
    def __init__(self, engine: Engine, settings: Settings) -> None:
        self.engine = engine
        self.settings = settings
        self.sandboxes: dict[UUID, Sandbox] = {}
        # Never held across a wait on a command (an exec ending takes it to switch egress off).
        self._lock = TrackedLock()
        self._caches: set[str] = set()  # cache volumes this process made ready
        self._cache_lock = asyncio.Lock()
        # Admission (08 §C11): the creates waiting for a slot, by sandbox id, and an event set
        # (and replaced) whenever a slot may have freed up.
        self._capacity: int | None = None
        self._waiting: dict[UUID, _Waiter] = {}
        self._freed = asyncio.Event()
        self._room_checked = -ROOM_CHECK_S
        self.boot = secrets.token_hex(8)  # this process: what an earlier one started is not it
        # Figma views render with a software GPU: two at a time, the others wait their turn.
        self._designs = asyncio.Semaphore(DESIGN_VIEWS_AT_ONCE)

    def _owned(self, args: list[str]) -> list[str]:
        """``docker run`` arguments with this runner's and this process's labels."""
        runner_id = self.settings.sandbox_runner_id
        if runner_id is None:
            return args
        return [args[0], "--label", f"aifp.runner={runner_id}", "--label",
                f"aifp.boot={self.boot}", *args[1:]]  # fmt: skip

    def _foreign(self, labels: dict[str, str]) -> bool:
        """A container another runner started: its ``aifp.runner`` label names another runner
        (or this runner has no id, and the container names one)."""
        owner = labels.get("aifp.runner")
        return owner is not None and owner != self.settings.sandbox_runner_id

    def _earlier_process(self, labels: dict[str, str]) -> bool:
        """A container this runner's earlier process started."""
        runner_id = self.settings.sandbox_runner_id
        return (
            runner_id is not None
            and labels.get("aifp.runner") == runner_id
            and labels.get("aifp.boot") not in (None, self.boot)
        )

    # --- admission ------------------------------------------------------------------------------

    async def capacity(self) -> int:
        """The live sandboxes this host admits at once: ``sandbox_max_active``, or the engine's
        memory over ``sandbox_memory_budget_mb``; never more than ``sandbox_max_per_host``.
        Worked out once (the engine is asked for its memory on the first create)."""
        if self._capacity is None:
            wanted = self.settings.sandbox_max_active
            memory: int | None = None
            if wanted is None:
                probe = getattr(self.engine, "memory_mb", None)
                if probe is not None:
                    with contextlib.suppress(Exception):
                        memory = await probe()
                wanted = (
                    max(2, memory // self.settings.sandbox_memory_budget_mb)
                    if memory
                    else DEFAULT_MAX_ACTIVE
                )
            self._capacity = max(1, min(wanted, self.settings.sandbox_max_per_host))
            log.info("admission capacity=%s memory_mb=%s", self._capacity, memory)
        return self._capacity

    def usage(self) -> dict[str, float | int]:
        """Live sandboxes, the capacity, the creates waiting in line and the longest wait."""
        now = time.monotonic()
        waiting = [w for w in self._waiting.values() if not self._stale(w, now)]
        capacity = self._capacity or max(
            1,
            min(self.settings.sandbox_max_active or DEFAULT_MAX_ACTIVE,
                self.settings.sandbox_max_per_host),
        )  # fmt: skip
        return {
            "sandboxes": self._live(),
            "capacity": capacity,
            "waiting": len(waiting),
            "oldest_wait_s": round(max((now - w.first for w in waiting), default=0.0), 1),
        }

    def _stale(self, waiter: _Waiter, now: float) -> bool:
        """A caller that stopped asking (it gave up) loses its place."""
        return now - waiter.seen > self.settings.sandbox_admission_wait_s + WAITER_GRACE_S

    def _queue(self, sandbox_id: UUID) -> None:
        now = time.monotonic()
        for key, other in list(self._waiting.items()):
            if key != sandbox_id and self._stale(other, now):
                del self._waiting[key]
        waiter = self._waiting.get(sandbox_id)
        if waiter is None:
            self._waiting[sandbox_id] = _Waiter(now, now)
        else:
            waiter.seen = now

    def _admitted(self, sandbox_id: UUID, capacity: int) -> bool:
        """Whether the create is among the first in line that the free slots can take."""
        free = capacity - self._live()
        if free <= 0:
            return False
        line = sorted(self._waiting, key=lambda k: (self._waiting[k].first, str(k)))
        return line.index(sandbox_id) < free

    def _slot_freed(self) -> None:
        freed, self._freed = self._freed, asyncio.Event()
        freed.set()

    # --- sandboxes ------------------------------------------------------------------------------

    async def create(self, spec: CreateSandbox) -> tuple[Sandbox, bool]:
        """The sandbox and whether this call created it. At capacity the call waits in line
        (first asked, first admitted) for up to ``sandbox_admission_wait_s``, then raises
        :class:`Capacity`; the same ``sandbox_id`` asked again keeps its place."""
        # An unknown image or a runner without a workspace is refused before it waits or counts.
        container_args(spec, self.settings, expires_at=0)
        capacity = await self.capacity()
        deadline = time.monotonic() + self.settings.sandbox_admission_wait_s
        tries = 0
        while True:
            tries += 1
            async with self._lock:
                existing = self.sandboxes.get(spec.sandbox_id)
                if existing is not None and existing.status != "destroyed":
                    self._waiting.pop(spec.sandbox_id, None)
                    if existing.spec != spec:
                        raise Conflict("this sandbox_id exists with a different specification")
                    return existing, False
                self._queue(spec.sandbox_id)
                # Once per call, then at most every ROOM_CHECK_S: the creates waiting in line
                # would otherwise list the containers on every wake-up.
                recheck = time.monotonic() - self._room_checked >= ROOM_CHECK_S
                if self._live() >= capacity and (tries == 1 or recheck):
                    await self._make_room(capacity)
                if self._admitted(spec.sandbox_id, capacity):
                    del self._waiting[spec.sandbox_id]
                    now = time.time()
                    ttl = min(spec.ttl_s, self.settings.sandbox_max_ttl_s)
                    sandbox = Sandbox(spec, now, now + ttl)
                    self.sandboxes[spec.sandbox_id] = sandbox
                    break
                freed = self._freed
                live, waiting = self._live(), len(self._waiting)
            left = deadline - time.monotonic()
            if left <= 0:
                if self.settings.sandbox_admission_wait_s <= 0:
                    # No line (admission does not wait): a refused create keeps no place.
                    self._waiting.pop(spec.sandbox_id, None)
                # The create waited in line already and keeps its place: ask again soon.
                raise Capacity(
                    f"the sandbox host is at capacity ({live} of {capacity} sandboxes live, "
                    f"{waiting} waiting)",
                    retry_after_s=ADMISSION_RETRY_AFTER_S,
                )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(freed.wait(), left)
        try:
            cache = await self._cache(spec)
            args = container_args(
                spec, self.settings, expires_at=int(sandbox.expires_at), cache=cache
            )
            if spec.network == "project":
                await self.engine.ensure_network(network_name(spec.project_id))
            try:
                await self.engine.run(self._owned(args))
            except EngineError as exc:
                if not spec.dependency_dirs:
                    raise
                # The workspace mount could not take the in-memory dependency directories (Docker
                # Desktop failed to create a mount point in a re-created worktree): start without
                # them. Installs are slower there, but the sandbox works.
                log.warning("sandbox %s: no dependency dirs (%s)", spec.sandbox_id, exc)
                with contextlib.suppress(EngineError):
                    await self.engine.remove(sandbox.name)
                plain = spec.model_copy(update={"dependency_dirs": []})
                await self.engine.run(
                    self._owned(
                        container_args(
                            plain, self.settings, expires_at=int(sandbox.expires_at), cache=cache
                        )
                    )
                )
        except BaseException:
            # A failed start (or a caller that went away meanwhile) gives its slot back.
            sandbox.status = "failed"
            self._slot_freed()
            with contextlib.suppress(EngineError):
                await self.engine.remove(sandbox.name)
            raise
        sandbox.status = "ready"
        return sandbox, True

    async def _cache(self, spec: CreateSandbox) -> str | None:
        """The organisation's dependency cache volume, ready for the sandbox user; None when
        the sandbox gets none or the volume could not be made ready (the sandbox then starts
        without it: a cache only saves time)."""
        volume = cache_volume(spec, self.settings)
        if volume is None or volume in self._caches:
            return volume
        async with self._cache_lock:
            if volume in self._caches:
                return volume
            labels = {"aifp.org": str(spec.org_id), "aifp.cache": "dependencies"}
            args = cache_init_args(
                spec,
                self.settings,
                volume,
                name=f"aifp-cache-init-{spec.sandbox_id}",
                expires_at=int(time.time()) + CACHE_INIT_S * 2,
            )
            try:
                await self.engine.ensure_volume(volume, labels)
                done = await self.engine.run_once(self._owned(args), timeout_s=CACHE_INIT_S)
            except EngineError as exc:
                log.warning("cache %s: not prepared (%s)", volume, exc.detail or exc)
                return None
            if done.exit_code != 0:
                reason = done.stderr.decode("utf-8", "replace")[-300:]
                log.warning("cache %s: not prepared (%s)", volume, reason)
                return None
            self._caches.add(volume)
        return volume

    def _live(self) -> int:
        return sum(1 for s in self.sandboxes.values() if s.status in {"provisioning", "ready"})

    async def _make_room(self, capacity: int) -> None:
        """At capacity: stop counting what is no longer in use, before refusing a new sandbox.

        A worker that restarts forgets its sandboxes and opens new ones; the old ones stayed
        counted until their TTL (two hours), and after a few restarts every new sandbox was
        refused with "at capacity". First the sandboxes whose container is gone (removed by
        hand, or lost with the engine) are dropped. Then, while still full, the sandboxes
        nobody has used for ``IDLE_EVICT_S`` are destroyed, longest idle first; one with a
        running command or a service (a preview) is never taken. A worker that still wanted
        an evicted sandbox gets ``404`` and creates it again.

        It runs under the lock, so it never waits for a destroyed sandbox's commands to end:
        a command that ends switches its egress off, and a create once waited here on a
        command whose last step waited for this lock, until the runner was restarted."""
        self._room_checked = time.monotonic()
        # Only a sandbox that was ready before the containers are listed can be judged by the
        # list. One that became ready during it (the listing takes seconds on a busy host) was
        # listed while its container was still starting, "created" and not running: it was
        # taken for gone and removed just as its first command started.
        ready_before = {sid for sid, s in self.sandboxes.items() if s.status == "ready"}
        with contextlib.suppress(EngineError):
            running = {c.name for c in await self.engine.containers() if c.running}
            for sandbox_id, sandbox in list(self.sandboxes.items()):
                if (
                    sandbox_id in ready_before
                    and sandbox.status == "ready"
                    and sandbox.name not in running
                ):
                    log.warning("sandbox %s: its container is gone", sandbox_id)
                    with contextlib.suppress(EngineError):
                        await self.destroy(sandbox_id, wait=False)
        now = time.time()
        idle = sorted(
            (
                (s.used_at, sandbox_id)
                for sandbox_id, s in self.sandboxes.items()
                if s.status == "ready" and not s.busy and now - s.used_at >= IDLE_EVICT_S
            ),
        )
        for _, sandbox_id in idle:
            if self._live() < capacity:
                break
            log.warning("sandbox %s: idle, destroyed to make room", sandbox_id)
            with contextlib.suppress(EngineError):
                await self.destroy(sandbox_id, wait=False)

    def get(self, sandbox_id: UUID) -> Sandbox:
        sandbox = self.sandboxes.get(sandbox_id)
        if sandbox is None or sandbox.status == "destroyed":
            raise NotFound("no such sandbox")
        sandbox.used_at = time.time()
        return sandbox

    async def destroy(self, sandbox_id: UUID, *, wait: bool = True) -> None:
        """Remove the sandbox, its database sidecar and its networks. With ``wait`` its running
        commands get up to :data:`EXEC_STOP_WAIT_S` to end (their container is gone, so they
        end soon). Under the lock, ``wait=False``: the commands end on their own."""
        sandbox = self.sandboxes.get(sandbox_id)
        if sandbox is not None:
            sandbox.status = "destroyed"
            self._slot_freed()  # the next create in line may go
            for state in sandbox.execs.values():
                if state.status == "running":
                    state.kill_requested = True
        if sandbox is not None and sandbox.database is not None:
            with contextlib.suppress(EngineError):
                await self.engine.remove(sandbox.database.container)
        if sandbox is None:  # an earlier process's (or none): what it may have left, by name
            with contextlib.suppress(EngineError):
                await self.engine.remove(database_container(sandbox_id))
        await self.engine.remove(container_name(sandbox_id))
        for network in sorted(sandbox.networks) if sandbox is not None else []:
            await self._drop_network(network)
        if sandbox is None:
            with contextlib.suppress(EngineError):
                await self._drop_network(sandbox_network(sandbox_id))
        if sandbox is not None and wait:
            for state in sandbox.execs.values():
                if state.task is not None:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await asyncio.wait_for(state.task, EXEC_STOP_WAIT_S)

    # --- execs ----------------------------------------------------------------------------------

    def _ready(self, sandbox_id: UUID) -> Sandbox:
        sandbox = self.get(sandbox_id)
        if sandbox.status != "ready":
            raise Conflict(f"the sandbox is {sandbox.status}")
        return sandbox

    def start_exec(self, sandbox_id: UUID, request: ExecRequest) -> ExecState:
        sandbox = self._ready(sandbox_id)
        existing = sandbox.execs.get(request.exec_id)
        if existing is not None:
            return existing
        running = sum(1 for e in sandbox.execs.values() if e.status == "running")
        if running >= self.settings.sandbox_max_execs:
            raise Capacity("too many commands are running in this sandbox", retry_after_s=5)
        if request.egress_profile is not None:
            if self.settings.egress_network is None:
                raise ValueError("egress is not configured on this runner")
            if request.egress_profile == "git-import" and sandbox.spec.kind != "import":
                raise ValueError("the git-import profile is only for import sandboxes")
        env, dropped = filter_env(request.env, self.settings)
        if request.egress_profile is not None:
            proxy = (
                self.settings.egress_git_proxy_url
                if request.egress_profile == "git-import"
                else self.settings.egress_proxy_url
            )
            env |= {
                "HTTP_PROXY": proxy,
                "HTTPS_PROXY": proxy,
                "http_proxy": proxy,
                "https_proxy": proxy,
                "NO_PROXY": "localhost,127.0.0.1",
                "no_proxy": "localhost,127.0.0.1",
            }
        state = ExecState(request.exec_id, time.monotonic(), request.timeout_s, dropped_env=dropped)
        sandbox.execs[request.exec_id] = state
        state.task = asyncio.create_task(self._run_exec(sandbox, state, request, env))
        return state

    async def _run_exec(
        self, sandbox: Sandbox, state: ExecState, request: ExecRequest, env: dict[str, str]
    ) -> None:
        pidfile = f"{STATE_DIR}/{state.id}.pid"
        argv = ["setsid", "-w", "sh", "-c", _EXEC, "aifp", pidfile, str(request.timeout_s)]
        done: Completed | None = None
        egress = request.egress_profile is not None
        gone = False
        try:
            if egress:
                await self._egress_on(sandbox)
            done = await self.engine.exec(
                sandbox.name,
                [*argv, *request.argv],
                workdir=_workdir(request.cwd),
                env=env,
                stdin=request.stdin.encode("utf-8") if request.stdin is not None else None,
                timeout_s=request.timeout_s + KILL_GRACE_S + 20,
            )
        except EngineError as exc:
            gone = container_gone(exc.detail)
        except OSError:
            pass
        finally:
            if egress:
                await self._egress_off(sandbox)
        state.duration_ms = round((time.monotonic() - state.started) * 1000)
        if done is not None and done.exit_code not in (None, 0) and container_gone(done.stderr):
            # The Docker CLI's error, not the command's exit: the command never ran. Reported
            # as an exit code it failed a build's gates on evidence ("compile" exit 1, "No such
            # container") and sent working code to debugging.
            gone, done = True, None
        if gone:
            await self._gone(sandbox)
        if done is None or done.exit_code is None:
            state.status = "lost"
        else:
            state.stdout, state.stderr = done.stdout, done.stderr
            state.stdout_bytes, state.stderr_bytes = done.stdout_bytes, done.stderr_bytes
            state.truncated = done.truncated
            over = state.duration_ms >= request.timeout_s * 1000
            if state.kill_requested:
                state.status = "killed"
            elif done.exit_code in {124, 137} and over:
                state.status = "timed_out"  # `timeout` ended it (TERM, or KILL after the grace)
            else:
                state.status, state.exit_code = "exited", done.exit_code
        state.done.set()

    async def _gone(self, sandbox: Sandbox) -> None:
        """A command found the sandbox's container gone (removed, or it stopped): the sandbox is
        destroyed, so the worker's next request about it gets 404 "no such sandbox" and starts
        over in a new one, as after a restart, instead of using an empty name."""
        if sandbox.status == "destroyed":
            return
        log.warning("sandbox %s: its container is gone under a command", sandbox.spec.sandbox_id)
        with contextlib.suppress(EngineError):
            await self.destroy(sandbox.spec.sandbox_id, wait=False)

    async def _egress_on(self, sandbox: Sandbox) -> None:
        network = self.settings.egress_network or ""
        if sandbox.destroyed:
            raise EngineError("the sandbox was destroyed")
        async with self._lock:
            if sandbox.destroyed:  # while this waited for the lock
                raise EngineError("the sandbox was destroyed")
            sandbox.egress_users += 1
            if sandbox.egress_users > 1:
                return
            try:
                if sandbox.spec.network == "none" and not sandbox.networks:
                    await self.engine.network_disconnect("none", sandbox.name)
                await self.engine.network_connect(network, sandbox.name)
            except EngineError:
                sandbox.egress_users -= 1
                raise

    async def _egress_off(self, sandbox: Sandbox) -> None:
        network = self.settings.egress_network or ""
        if sandbox.destroyed:
            # Its container is going: no network to switch back, so no lock either. A destroy
            # may be waiting for this command to end, and a lock held by whoever called it
            # would then never be let go.
            sandbox.egress_users = max(0, sandbox.egress_users - 1)
            return
        async with self._lock:
            if sandbox.egress_users == 0:
                return
            sandbox.egress_users -= 1
            if sandbox.egress_users > 0 or sandbox.status == "destroyed":
                return
            with contextlib.suppress(EngineError):
                await self.engine.network_disconnect(network, sandbox.name)
            if sandbox.spec.network == "none" and not sandbox.networks:
                with contextlib.suppress(EngineError):
                    await self.engine.network_connect("none", sandbox.name)

    def exec_state(self, sandbox_id: UUID, exec_id: UUID) -> ExecState:
        state = self.get(sandbox_id).execs.get(exec_id)
        if state is None:
            raise NotFound("no such exec")
        return state

    async def kill_exec(self, sandbox_id: UUID, exec_id: UUID) -> ExecState:
        sandbox = self.get(sandbox_id)
        state = self.exec_state(sandbox_id, exec_id)
        if state.status != "running":
            return state
        state.kill_requested = True
        pidfile = f"{STATE_DIR}/{state.id}.pid"
        await self._signal(sandbox, pidfile, "TERM")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(state.done.wait(), KILL_GRACE_S)
        if not state.done.is_set():
            await self._signal(sandbox, pidfile, "KILL")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(state.done.wait(), KILL_GRACE_S)
        return state

    async def _signal(self, sandbox: Sandbox, pidfile: str, signal: str) -> None:
        with contextlib.suppress(EngineError, OSError):
            await self.engine.exec(
                sandbox.name,
                ["sh", "-c", _KILL, "aifp", pidfile, signal],
                workdir="/workspace",
                env={},
                timeout_s=15,
            )

    # --- services -------------------------------------------------------------------------------

    async def start_service(self, sandbox_id: UUID, request: ServiceRequest) -> ServiceState:
        sandbox = self._ready(sandbox_id)
        existing = sandbox.services.get(request.service_id)
        if existing is not None:
            return existing
        config, _ = filter_config_env(request.config_env)
        env, _ = filter_env(request.env, self.settings)
        env = {**config, **env}  # the platform's values win over the example file's
        base = f"{STATE_DIR}/svc-{request.service_id}"
        argv = [
            "setsid",
            "sh",
            "-c",
            _SERVICE,
            "aifp",
            f"{base}.pid",
            f"{base}.log",
            f"{base}.code",
        ]
        done = await self.engine.exec(
            sandbox.name,
            [*argv, *request.argv],
            workdir=_workdir(request.cwd),
            env=env,
            timeout_s=30,
            detach=True,
        )
        if done.exit_code != 0:
            raise EngineError(
                "the service could not be started", done.stderr.decode("utf-8", "replace")
            )
        state = ServiceState(request.service_id, request.name, request.port)
        sandbox.services[request.service_id] = state
        return state

    def _service(self, sandbox_id: UUID, service_id: UUID) -> tuple[Sandbox, ServiceState]:
        sandbox = self.get(sandbox_id)
        state = sandbox.services.get(service_id)
        if state is None:
            raise NotFound("no such service")
        return sandbox, state

    async def _quick(self, sandbox: Sandbox, argv: list[str], timeout_s: float = 15) -> Completed:
        return await self.engine.exec(
            sandbox.name, argv, workdir="/workspace", env={}, timeout_s=timeout_s
        )

    async def service_status(self, sandbox_id: UUID, service_id: UUID) -> tuple[ServiceState, str]:
        """The service's state (exit code once it ended) and the tail of its output."""
        sandbox, state = self._service(sandbox_id, service_id)
        base = f"{STATE_DIR}/svc-{service_id}"
        code = await self._quick(
            sandbox, ["sh", "-c", 'cat "$1" 2>/dev/null', "aifp", f"{base}.code"]
        )
        text = code.stdout.decode("utf-8", "replace").strip()
        if text.lstrip("-").isdigit():
            state.exit_code = int(text)
        log = await self._quick(
            sandbox, ["sh", "-c", 'tail -c 16384 "$1" 2>/dev/null', "aifp", f"{base}.log"]
        )
        return state, log.stdout.decode("utf-8", "replace")

    async def probe(
        self, sandbox_id: UUID, service_id: UUID, path: str, timeout_s: int
    ) -> int | None:
        """The HTTP status the service answers inside the sandbox; None when unreachable."""
        sandbox, state = self._service(sandbox_id, service_id)
        url = f"http://127.0.0.1:{state.port}{path}"
        done = await self._quick(
            sandbox,
            [
                "curl",
                "-s",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                "--max-time",
                str(timeout_s),
                url,
            ],
            timeout_s=timeout_s + 10,
        )
        text = done.stdout.decode("utf-8", "replace").strip()
        return int(text) if done.exit_code == 0 and text.isdigit() and text != "000" else None

    async def stop_service(self, sandbox_id: UUID, service_id: UUID) -> tuple[ServiceState, str]:
        sandbox, state = self._service(sandbox_id, service_id)
        if not state.stopped:
            pidfile = f"{STATE_DIR}/svc-{service_id}.pid"
            await self._signal(sandbox, pidfile, "TERM")
            await asyncio.sleep(0.2)
            await self._signal(sandbox, pidfile, "KILL")
            state.stopped = True
        return await self.service_status(sandbox_id, service_id)

    # --- databases ------------------------------------------------------------------------------

    async def _start_database(self, sandbox: Sandbox) -> DatabaseState:
        state = DatabaseState(
            database_container(sandbox.spec.sandbox_id),
            sandbox_network(sandbox.spec.sandbox_id),
            secrets.token_hex(16),
        )
        args = database_args(
            sandbox.spec, self.settings, password=state.password, expires_at=int(sandbox.expires_at)
        )
        try:
            await self.engine.ensure_network(state.network)
            await self.engine.run(self._owned(args))
            async with self._lock:  # network changes are serialised with egress
                if state.network not in sandbox.networks:  # a preview may have done it
                    if sandbox.spec.network == "none" and sandbox.egress_users == 0:
                        await self.engine.network_disconnect("none", sandbox.name)
                    await self.engine.network_connect(state.network, sandbox.name)
                    sandbox.networks.add(state.network)
                # Known to the sandbox at once (its removal and the reaper need it), but not
                # ready: see create_database.
                sandbox.database = state
            ready = ["pg_isready", "-h", "127.0.0.1", "-U", POSTGRES_USER, "-d", POSTGRES_USER]
            # A deadline, not a count of tries: on a loaded host each try itself takes seconds.
            deadline = time.monotonic() + self.settings.database_ready_s
            while True:
                done = await self.engine.exec(
                    state.container, ready, workdir="/", env={}, timeout_s=10
                )
                if done.exit_code == 0:
                    state.ready = True
                    return state
                if time.monotonic() >= deadline:
                    raise EngineError(
                        "the database did not become ready",
                        f"no answer within {self.settings.database_ready_s} s",
                    )
                await asyncio.sleep(1)
        except (EngineError, asyncio.CancelledError):
            # Forgotten and removed, so that the next request starts a new one.
            sandbox.database = None
            with contextlib.suppress(EngineError):
                await self.engine.remove(state.container)
            raise

    async def browse(self, sandbox_id: UUID, request: BrowseRequest) -> Completed:
        """Screenshots of the sandbox's own service (:class:`BrowseRequest`): a browser companion
        in the sandbox's network namespace, run once and removed. The pictures and a
        ``results.json`` land in ``out_dir`` in the workspace; the companion's exit and output
        come back."""
        sandbox = self._ready(sandbox_id)
        expires_at = int(time.time()) + request.timeout_s + 60
        args = browse_args(
            sandbox.spec, self.settings, request, sandbox.name, expires_at=expires_at
        )
        sandbox.used_at = time.time()
        return await self.engine.run_once(self._owned(args), timeout_s=request.timeout_s)

    async def e2e(self, sandbox_id: UUID, request: E2ERequest) -> Completed:
        """The project's end-to-end tests against the sandbox's own service
        (:class:`E2ERequest`), recorded when asked: a browser companion run once and removed;
        ``results.json`` and the clips land in ``out_dir`` in the workspace."""
        sandbox = self._ready(sandbox_id)
        expires_at = int(time.time()) + request.timeout_s + 60
        args = e2e_args(sandbox.spec, self.settings, request, sandbox.name, expires_at=expires_at)
        sandbox.used_at = time.time()
        return await self.engine.run_once(self._owned(args), timeout_s=request.timeout_s)

    async def browser(self, sandbox_id: UUID, request: BrowserRequest) -> Completed:
        """One look at the sandbox's own application for an agent (:class:`BrowserRequest`,
        ``browser.check``): a browser companion run once and removed, carrying out the
        request's steps with the runner's script; ``result.json`` and at most one picture land
        in ``out_dir`` in the workspace."""
        sandbox = self._ready(sandbox_id)
        expires_at = int(time.time()) + request.timeout_s + 60
        args = browser_args(
            sandbox.spec, self.settings, request, sandbox.name, expires_at=expires_at
        )
        sandbox.used_at = time.time()
        return await self.engine.run_once(self._owned(args), timeout_s=request.timeout_s)

    async def design(self, request: DesignRequest) -> Completed:
        """A person's public Figma prototype (:class:`DesignRequest`): a design companion on the
        egress network, run once and removed; its answer is the last line of its output
        (:func:`sandbox_runner.design.parse`). It belongs to no sandbox."""
        async with self._designs:
            expires_at = int(time.time()) + request.timeout_s + 60
            args = design_args(self.settings, request, expires_at=expires_at)
            return await self.engine.run_once(self._owned(args), timeout_s=request.timeout_s)

    async def audit(self, sandbox_id: UUID, request: AuditRequest) -> Completed:
        """Accessibility and performance of the sandbox's own web app (:class:`AuditRequest`):
        the vendored axe-core written into ``out_dir`` through the sandbox (the companion fetches
        nothing), then a browser companion run once and removed; ``results.json`` lands in
        ``out_dir``. When the file cannot be written the companion is not started: the answer is
        that exit, with why."""
        sandbox = self._ready(sandbox_id)
        target = f"{request.out_dir}/{AXE_FILE}"
        written = await self.engine.exec(
            sandbox.name,
            ["sh", "-c", 'cat > "$1"', "aifp", target],
            workdir="/workspace",
            env={},
            stdin=axe_source(),
            timeout_s=60,
        )
        if written.exit_code != 0:
            reason = written.stderr.decode("utf-8", "replace")[-500:]
            return Completed(
                written.exit_code,
                b"",
                f"axe-core could not be written to the workspace: {reason}".encode(),
                0,
                0,
                False,
            )
        expires_at = int(time.time()) + request.timeout_s + 60
        args = audit_args(sandbox.spec, self.settings, request, sandbox.name, expires_at=expires_at)
        sandbox.used_at = time.time()
        return await self.engine.run_once(self._owned(args), timeout_s=request.timeout_s)

    async def create_database(
        self, sandbox_id: UUID, request: DatabaseRequest
    ) -> tuple[DatabaseState, str, bool]:
        """A new empty database for the sandbox: (sidecar, database name, whether it is new)."""
        sandbox = self._ready(sandbox_id)
        state = sandbox.database
        if state is None or not state.ready:
            # A request that comes in while the sidecar starts waits for that start here,
            # instead of creating a database on a server that is not up yet (a 502 to the
            # worker, whose own call for the start had timed out). Inside the lock the sidecar
            # is either ready or gone: a failed start forgets it.
            async with sandbox.database_lock:
                state = sandbox.database
                if state is None or not state.ready:
                    state = await self._start_database(sandbox)
        async with state.lock:
            known = state.names.get(request.database_id)
            if known is not None:
                return state, known, False
            name = f"d_{request.database_id.hex}"  # hex only: safe as an identifier
            done = await self.engine.exec(
                state.container,
                [
                    "psql",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    POSTGRES_USER,
                    "-d",
                    POSTGRES_USER,
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    f'CREATE DATABASE "{name}"',
                ],
                workdir="/",
                env={},
                timeout_s=60,
            )
            if done.exit_code != 0 and b"already exists" not in done.stderr:
                raise EngineError(
                    "the database could not be created", done.stderr.decode("utf-8", "replace")
                )
            state.names[request.database_id] = name
            return state, name, True

    async def snapshot_database(
        self, sandbox_id: UUID, database_id: UUID, request: SnapshotRequest
    ) -> list[dict[str, object]]:
        """The rows of one of the sandbox's databases (:mod:`sandbox_runner.snapshot`): per
        ``public`` table its columns, primary key, row count and at most ``max_rows`` rows,
        read in read-only transactions."""
        sandbox = self._ready(sandbox_id)
        state = sandbox.database
        name = state.names.get(database_id) if state is not None else None
        if state is None or name is None or not state.ready:
            raise NotFound("no such database in this sandbox")

        async def run(sql: str) -> str:
            done = await self.engine.exec(
                state.container,
                snapshot.psql(name, POSTGRES_USER, sql),
                workdir="/",
                env={"PGOPTIONS": snapshot.PGOPTIONS},
                timeout_s=snapshot.STATEMENT_TIMEOUT_MS / 1000 + 30,
            )
            if done.exit_code != 0:
                raise EngineError(
                    "the database could not be read", done.stderr.decode("utf-8", "replace")
                )
            if done.stdout_bytes > len(done.stdout):
                raise ValueError("the database holds more than a snapshot can carry")
            return done.stdout.decode("utf-8", "replace")

        tables: list[dict[str, object]] = json.loads((await run(snapshot.CATALOG)).strip() or "[]")
        if len(tables) > snapshot.MAX_TABLES:
            raise ValueError(f"the database has more than {snapshot.MAX_TABLES} tables")
        if not tables:
            return []
        read = {}
        for line in (await run(snapshot.rows_sql(tables, request.max_rows))).splitlines():
            if line.strip():
                entry = json.loads(line)
                read[entry["table"]] = entry
        return [
            {
                "table": t["table"],
                "columns": t["columns"],
                "key": t["key"],
                "total": read[str(t["table"])]["total"],
                "rows": read[str(t["table"])]["rows"],
                "truncated": read[str(t["table"])]["total"] > request.max_rows,
            }
            for t in tables
        ]

    async def _drop_network(self, network: str) -> None:
        """Remove a sandbox's own network. The preview gateway may still be attached to it (a
        preview whose sandbox went away without its route being withdrawn), and a network with
        a container on it cannot be removed: such networks piled up until the engine had no
        address pool left for a new one."""
        gateway = self.settings.preview_gateway_container
        if gateway is not None:
            with contextlib.suppress(EngineError):
                await self.engine.network_disconnect(network, gateway)
        with contextlib.suppress(EngineError):
            await self.engine.remove_network(network)

    async def _reap_networks(self) -> list[str]:
        """Remove sandbox networks (``aifp-s-...``) no sandbox container belongs to any more:
        what a runner restart or a container removed by hand leaves behind."""
        removed: list[str] = []
        with contextlib.suppress(EngineError):
            names = [c.name.replace("-", "") for c in await self.engine.containers()]
            mine = {
                n for s in self.sandboxes.values() if s.status != "destroyed" for n in s.networks
            }
            for network in await self.engine.list_networks():
                if not network.startswith(SANDBOX_NETWORK_PREFIX) or network in mine:
                    continue
                owner = network.removeprefix(SANDBOX_NETWORK_PREFIX)
                if any(owner in name for name in names):
                    continue  # its sandbox, possibly another runner's, still exists
                await self._drop_network(network)
                removed.append(network)
        return removed

    # --- reaper ---------------------------------------------------------------------------------

    async def reap(self, now: float | None = None) -> list[str]:
        """Destroy expired sandboxes and unknown expired containers; returns what was removed."""
        now = time.time() if now is None else now
        removed: list[str] = []
        for sandbox_id, sandbox in list(self.sandboxes.items()):
            if sandbox.status == "destroyed":
                if now - sandbox.expires_at > 600:
                    del self.sandboxes[sandbox_id]
                continue
            if sandbox.expires_at <= now or sandbox.status == "failed":
                with contextlib.suppress(EngineError):
                    await self.destroy(sandbox_id)
                    removed.append(sandbox.name)
        with contextlib.suppress(EngineError):
            # The containers first, then what this runner knows. A sandbox is recorded before
            # its container starts, so every container in the list is either known by then or
            # not this runner's. Read the other way round, a sandbox created while the list was
            # being made (seconds on a busy host) was missing from what was known, and its
            # container, still starting, was listed as not running: it was removed as an orphan
            # and the build lost its sandbox ("its container is gone"), installs and all.
            containers = await self.engine.containers()
            live = [s for s in self.sandboxes.values() if s.status != "destroyed"]
            # A sandbox's database is known by its name: the database container starts before
            # the sandbox records it (``_start_database``).
            known = (
                {s.name for s in live}
                | {database_container(s.spec.sandbox_id) for s in live}
                | {s.database.container for s in live if s.database is not None}
            )
            for container in containers:
                expires = container.labels.get("aifp.expires_at", "0")
                expired = not expires.isdigit() or int(expires) <= now
                if container.name in known:
                    continue
                if self._foreign(container.labels):
                    # Another runner's (runners share a laptop's engine): it reaps its own. Only
                    # its expired leftovers go. A container it had just created is "created",
                    # not running, for a moment, and was removed here as an orphan a second
                    # after its runner made it (the 10-build load test lost two installs so).
                    stale = expired
                else:
                    stale = expired or container.stopped
                    stale = stale or self._earlier_process(container.labels)
                if stale:
                    with contextlib.suppress(EngineError):
                        await self.engine.remove(container.name)
                        removed.append(container.name)
        removed += await self._reap_networks()
        return removed

    def held_lock_report(self, now: float | None = None) -> str | None:
        """The lock's holder and where it waits, when it has held the lock longer than
        :data:`LOCK_HELD_WARN_S`; None otherwise. Only a report: the lock is never taken back."""
        held = self._lock.held_for(now)
        holder = self._lock.holder
        if held is None or held < LOCK_HELD_WARN_S or holder is None:
            return None
        chain = "\n".join(await_chain(holder))
        return f"the sandbox lock has been held for {held:.0f}s by:\n{chain}"

    async def reap_forever(self, interval_s: float = 60.0) -> None:
        # Once at start-up too: what the previous runner process left behind.
        while True:
            # Before reaping, which may itself wait: a stuck lock is reported every pass.
            with contextlib.suppress(Exception):
                report = self.held_lock_report()
                if report is not None:
                    log.warning("%s", report)
            with contextlib.suppress(Exception):
                await self.reap()
            await asyncio.sleep(interval_s)


def _workdir(cwd: str) -> str:
    return "/workspace" if cwd == "." else f"/workspace/{cwd}"
