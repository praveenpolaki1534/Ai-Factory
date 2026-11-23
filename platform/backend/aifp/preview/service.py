"""Preview sessions: starting, restarting and stopping a project's application (08 Part D).

**The api** records what is asked and queues a job (:func:`request_start`,
:func:`request_stop`, :func:`request_restart`); it never touches a workspace or a sandbox.

**The worker** (:class:`PreviewManager`) does the work:

- ``preview_start``: checks out the session's commit in a detached worktree, opens a ``preview``
  sandbox, installs dependencies where the sandbox has the egress proxy, then starts the stack's
  dev servers (the backend, then the frontend) and waits for each health path to answer ``200``.
  The session becomes ``ready`` when every service answered, ``error`` otherwise, with the end
  of the failing service's output.
- ``preview_restart``: stops and starts the session's services again in the same sandbox, or in
  a new one with a new database when the runner no longer knows it (the runner restarted).
  A start or restart that fails unexpectedly ends the session in ``error``: the job runs once.
- ``preview_stop``: stops the services, closes the sandbox and removes the worktree.

Each started service is a ``sandbox_execs`` row with origin ``preview``; its output goes to the
log view when it stops.

Limits (08 §D1): one active preview per project (a second start returns the running one), three
per organization. A session lives at most four hours; :func:`expire` ends the ones past that.

Reaching the application from a browser is the preview gateway's job; the signed exchange URL
(09 SC-35) is issued by :mod:`aifp.api.v1.preview_access`, so a session's ``url`` stays
``null``. Not here: the idle timeout (it needs the gateway's activity reports) and seeding.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import secrets
import socket
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp import adapters
from aifp.adapters.base import TechnologyAdapter, uses_database_service
from aifp.adapters.config_env import example_env, sign_in
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict
from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.iam.policy import ProjectPermission
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.preview import progress as run_progress
from aifp.projects.service import ProjectAccess, require
from aifp.sandbox.client import ExecResult, SandboxUnavailableError, ServiceHandle
from aifp.sandbox.runner import UnknownSandboxError
from aifp.sandbox.service import SandboxRef, SandboxService
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

START_JOB = "preview_start"
STOP_JOB = "preview_stop"
RESTART_JOB = "preview_restart"
ACTIVE = ("starting", "ready", "error")
MAX_PER_ORG = 3
MAX_LIFETIME = timedelta(hours=4)
PROBE_TIMEOUT_S = 90.0
INSTALL_TIMEOUT_S = 1200
MIGRATION_TIMEOUT_S = 600
SQLITE_FILE = ".aifp-preview.sqlite3"  # in the preview worktree; never committed (.aifp-*)
TAIL_CHARS = 4000
# A start or restart that failed on something unforeseen; the worker's log has the details.
UNEXPECTED = "The preview stopped on an unexpected error"
# The sandbox runner did not answer or had no room: infrastructure, worth another try.
SANDBOX_UNAVAILABLE = "The sandbox is not available"
_BASE32 = "abcdefghijklmnopqrstuvwxyz234567"
_COLUMNS = (
    "id, public_id, sandbox_id, commit_sha, source_ref, services, routes, status, stop_reason, "
    "error, expires_at, stopped_at, created_by, created_at"
)


@dataclass(frozen=True, slots=True)
class PreviewRow:
    id: UUID
    public_id: str
    sandbox_id: UUID | None
    commit_sha: str
    source_ref: str
    services: list[dict[str, Any]]
    routes: list[dict[str, Any]]
    status: str
    stop_reason: str | None
    error: dict[str, Any] | None
    expires_at: datetime
    stopped_at: datetime | None
    created_by: UUID | None
    created_at: datetime


def _row(row: Any) -> PreviewRow:
    fields = {name: getattr(row, name) for name in PreviewRow.__slots__}
    fields["commit_sha"] = str(fields["commit_sha"]).strip()
    return PreviewRow(**fields)


def new_public_id() -> str:
    """26 characters of random base32: 130 random bits, unrelated to any other id (08 §D3)."""
    return "".join(secrets.choice(_BASE32) for _ in range(26))


async def current(session: AsyncSession, project_id: UUID) -> PreviewRow | None:
    """The project's active preview, else its most recent one."""
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM preview_sessions WHERE project_id = :p "  # noqa: S608
                "ORDER BY (status IN ('starting','ready','error')) DESC, created_at DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    return _row(row) if row is not None else None


async def _load(session: AsyncSession, preview_id: UUID) -> PreviewRow | None:
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM preview_sessions WHERE id = :id FOR UPDATE"),  # noqa: S608
            {"id": preview_id},
        )
    ).one_or_none()
    return _row(row) if row is not None else None


async def request_start(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, ref: str = "head"
) -> tuple[PreviewRow, bool]:
    """Queue a preview; returns it and whether it is new (a preview that is already starting or
    running is returned instead of a second one).

    ``head`` previews the project's current checkpoint. ``run`` previews the code the active run
    has merged so far (:mod:`aifp.preview.progress`), with an overlay of what is still being
    built; without an active run that has merged something it falls back to the checkpoint."""
    require(access, ProjectPermission.CONTROL_PREVIEW)
    project = access.project
    await session.execute(
        text("SELECT id FROM projects WHERE id = :p FOR UPDATE"), {"p": project.id}
    )
    existing = await current(session, project.id)
    if existing is not None and existing.status in {"starting", "ready"}:
        return existing, False
    if existing is not None and existing.status == "error":
        # A failed preview is replaced: end it, then start again.
        await _queue(session, project.organization_id, STOP_JOB, existing.id, reason="error")
        await session.execute(
            text(
                "UPDATE preview_sessions SET status = 'stopped', stop_reason = 'error', "
                "stopped_at = now(), updated_at = now() WHERE id = :id"
            ),
            {"id": existing.id},
        )
    source = "checkpoint"
    commit = None
    if ref == "run":
        head = await run_progress.active_run_head(session, project.id)
        if head is not None:
            source, commit = "run_head", head[1]
    if commit is None:
        commit = await session.scalar(
            text(
                "SELECT v.commit_sha FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": project.id},
        )
    if commit is None:
        # No validated version yet (a build's final checkpoint sets it): the newest version a
        # sprint's checkpoint validated, else what the latest build merged, even one that stopped.
        # Half an application is still worth looking at.
        commit = await session.scalar(
            text(
                "SELECT commit_sha FROM project_versions WHERE project_id = :p "
                "ORDER BY version_no DESC LIMIT 1"
            ),
            {"p": project.id},
        )
    if commit is None:
        latest = await session.scalar(
            text(
                "SELECT t.merged_commit FROM execution_tasks t JOIN execution_runs r "
                "ON r.id = t.run_id WHERE r.project_id = :p AND t.merged_commit IS NOT NULL "
                "ORDER BY r.run_no DESC, t.completed_at DESC NULLS LAST LIMIT 1"
            ),
            {"p": project.id},
        )
        if latest is not None:
            source, commit = "run_head", str(latest).strip()
    if commit is None:
        raise conflict(
            "Nothing to preview yet: the project has no checkpoint and its build has not "
            "merged any work",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    running = await session.scalar(
        text(
            "SELECT count(*) FROM preview_sessions WHERE organization_id = :o "
            "AND status IN ('starting','ready','error')"
        ),
        {"o": project.organization_id},
    )
    if int(running or 0) >= MAX_PER_ORG:
        raise conflict(
            f"The organization already runs {MAX_PER_ORG} previews; stop one first",
            ProblemCode.SANDBOX_BUSY,
        )
    preview_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO preview_sessions (id, organization_id, project_id, public_id, "
            "commit_sha, source_ref, token_hash, expires_at, created_by) VALUES (:id, :org, :p, "
            ":public, :sha, :source, :hash, now() + make_interval(secs => :ttl), :u)"
        ),
        {
            "id": preview_id,
            "org": project.organization_id,
            "p": project.id,
            "public": new_public_id(),
            "sha": str(commit).strip(),
            "source": source,
            "hash": hashlib.sha256(secrets.token_bytes(32)).digest(),
            "ttl": MAX_LIFETIME.total_seconds(),
            "u": user_id,
        },
    )
    await _queue(session, project.organization_id, START_JOB, preview_id)
    await _event(session, project.organization_id, project.id, preview_id, "preview.starting")
    created = await _load(session, preview_id)
    assert created is not None
    return created, True


async def request_stop(
    session: AsyncSession, access: ProjectAccess, *, reason: str = "user"
) -> PreviewRow | None:
    """Mark the active preview stopped and queue the cleanup; None when nothing is active."""
    require(access, ProjectPermission.CONTROL_PREVIEW)
    project = access.project
    existing = await current(session, project.id)
    if existing is None or existing.status not in ACTIVE:
        return existing
    await session.execute(
        text(
            "UPDATE preview_sessions SET status = 'stopped', stop_reason = :reason, "
            "stopped_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"id": existing.id, "reason": reason},
    )
    await _queue(session, project.organization_id, STOP_JOB, existing.id, reason=reason)
    await _event(
        session, project.organization_id, project.id, existing.id, "preview.stopped", reason=reason
    )
    return await current(session, project.id)


async def request_restart(
    session: AsyncSession, access: ProjectAccess, *, service: str | None
) -> PreviewRow:
    require(access, ProjectPermission.CONTROL_PREVIEW)
    project = access.project
    existing = await current(session, project.id)
    if existing is None or existing.status not in {"ready", "error"}:
        raise conflict("There is no running preview to restart", ProblemCode.PREVIEW_NOT_RUNNING)
    names = {str(s.get("name")) for s in existing.services}
    if service is not None and service not in names:
        raise conflict(f"The preview has no service {service!r}", ProblemCode.PREVIEW_NOT_RUNNING)
    services = [
        {**s, "status": "starting", "error": None}
        if service is None or s.get("name") == service
        else s
        for s in existing.services
    ]
    await session.execute(
        text(
            "UPDATE preview_sessions SET status = 'starting', error = NULL, "
            "services = CAST(:services AS jsonb), token_hash = :hash, updated_at = now() "
            "WHERE id = :id"
        ),
        {
            "id": existing.id,
            "services": json.dumps(services),
            # A restart invalidates the cookies bound to the old hash (09 SC-35).
            "hash": hashlib.sha256(secrets.token_bytes(32)).digest(),
        },
    )
    await _queue(session, project.organization_id, RESTART_JOB, existing.id, service=service or "")
    await _event(session, project.organization_id, project.id, existing.id, "preview.starting")
    restarted = await _load(session, existing.id)
    assert restarted is not None
    return restarted


async def _queue(
    session: AsyncSession, org: UUID, job: str, preview_id: UUID, **extra: str
) -> None:
    await enqueue(
        session,
        job_type=job,
        payload={"preview_id": str(preview_id), **extra},
        organization_id=org,
        queue="sandbox",
        priority=70,
        max_attempts=1,  # starting twice would start the servers twice
    )


async def _event(
    session: AsyncSession, org: UUID, project: UUID, preview_id: UUID, type_: str, **data: Any
) -> None:
    await emit(
        session,
        organization_id=org,
        project_id=project,
        type=type_,
        data={"preview_id": str(preview_id), **data},
    )


async def expire(session: AsyncSession) -> int:
    """End the previews past their lifetime (a system-session maintenance task, 08 §D2)."""
    rows = (
        await session.execute(
            text(
                "UPDATE preview_sessions SET status = 'expired', stop_reason = 'max_lifetime', "
                "stopped_at = now(), updated_at = now() WHERE status IN ('starting','ready',"
                "'error') AND expires_at <= now() RETURNING id, organization_id, project_id"
            )
        )
    ).all()
    for row in rows:
        await _queue(session, row.organization_id, STOP_JOB, row.id, reason="max_lifetime")
        await _event(
            session, row.organization_id, row.project_id, row.id, "preview.stopped",
            reason="max_lifetime",
        )  # fmt: skip
    return len(rows)


# --- the worker --------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# The loopback host as a host, not as part of another address or name.
_LOOPBACK = re.compile(r"(?<![\w.])127\.0\.0\.1(?![\w.])")


def bind_to(argv: list[str], host: str) -> list[str]:
    """A server's command listening on ``host`` instead of the loopback address, wherever the
    stack names it: an argument of its own (``--host 127.0.0.1``), with its port (Laravel's
    ``php -S 127.0.0.1:8000``) or inside a URL (ASP.NET Core's ``--urls http://127.0.0.1:5000``).
    In a container a server must listen on every interface, or the preview gateway, in another
    container, cannot reach it."""
    return [_LOOPBACK.sub(host, arg) for arg in argv]


@dataclass(slots=True)
class _Running:
    """A started service this process holds: its handle, its exec record and its output."""

    handle: ServiceHandle
    exec_id: UUID
    tail: deque[str] = field(default_factory=lambda: deque(maxlen=200))
    drain: asyncio.Task[None] | None = None


@dataclass
class PreviewManager:
    """Starts and stops preview services. One per worker process: it remembers the services it
    started, so the same worker can stop the ones that have no runner reference (the local
    development backend's processes)."""

    sessions: async_sessionmaker[AsyncSession]
    sandboxes: SandboxService
    workspace: WorkspaceService
    probe_timeout_s: float = PROBE_TIMEOUT_S
    # The address a preview is opened at, from its public id (``<scheme>://<id>.<domain>``).
    # The frontend gets it as its API base: the gateway sends ``/api`` on that host to the
    # backend, so the browser never has to reach the backend another way.
    public_origin: Callable[[str], str] | None = None
    _running: dict[UUID, dict[str, _Running]] = field(default_factory=dict)
    # Each preview's database environment, so a restart keeps its data. It holds the sandbox
    # database's password, so it stays in memory and is never written to the session row.
    _databases: dict[UUID, dict[str, str]] = field(default_factory=dict)

    # --- jobs ---------------------------------------------------------------------------------

    async def start(self, org: UUID, preview_id: UUID) -> None:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            preview = await _load(s, preview_id)
            if preview is None or preview.status != "starting":
                return
            project = await s.scalar(
                text("SELECT project_id FROM preview_sessions WHERE id = :id"), {"id": preview_id}
            )
            assert isinstance(project, UUID)
            building = (
                await run_progress.snapshot(s, project)
                if preview.source_ref == "run_head"
                else None
            )
        assert isinstance(project, UUID)
        try:
            workdir = await self.workspace.checkout_preview(
                org, project, preview.commit_sha, preview.public_id
            )
        except WorkspaceError as exc:
            log.warning("preview.checkout_failed", preview_id=str(preview_id), error=str(exc))
            await self._finish(
                org, project, preview_id, [], None, "The code could not be checked out"
            )
            return
        backend = await asyncio.to_thread(adapters.detect, workdir)
        front = await asyncio.to_thread(adapters.frontend, workdir)
        stacks: list[tuple[str, TechnologyAdapter, str]] = []
        if backend is not None:
            stacks.append(("backend", backend, "."))
        if front is not None:
            stacks.append(("frontend", front.adapter, front.root))
            if building is not None:  # a build in progress: say what is still being made
                directory = workdir if front.root in {"", "."} else workdir / front.root
                await asyncio.to_thread(run_progress.inject, directory, building)
        if not stacks:
            await self._finish(
                org, project, preview_id, [], None, "The project has no application to start"
            )
            return
        ref = await self.sandboxes.open(
            organization_id=org, project_id=project, workdir=workdir, kind="preview"
        )
        services: list[dict[str, Any]] = []
        failure: str | None = None
        try:
            for name, adapter, root in stacks:
                problem = await self._install(ref, adapter, root)
                env: dict[str, str] = {}
                if problem is None and name == "backend":
                    env, problem = await self._database(preview_id, ref, adapter, root)
                if name == "frontend":
                    env = self._api_env(preview.public_id, services)
                state = (
                    {"name": name, "root": root, "port": 0, "status": "error", "error": problem}
                    if problem is not None
                    else await self._start_service(preview_id, ref, name, adapter, root, env)
                )
                services.append(state)
                if state["status"] != "ready":
                    failure = f"The {name} did not start"
        except SandboxUnavailableError as exc:
            log.warning("preview.sandbox_unavailable", preview_id=str(preview_id), error=str(exc))
            failure = SANDBOX_UNAVAILABLE
        except Exception:
            # The job runs once (twice would start the servers twice): the preview must end in
            # an error a person can act on, not stay starting for ever. The services it did not
            # reach are recorded, so a restart starts them. The job still fails.
            reached = {str(s["name"]) for s in services}
            services += [
                {"name": name, "root": root, "port": 0, "status": "error", "error": UNEXPECTED}
                for name, _, root in stacks
                if name not in reached
            ]
            await self._finish(org, project, preview_id, services, ref, UNEXPECTED)
            raise
        await self._finish(org, project, preview_id, services, ref, failure)

    async def restart(self, org: UUID, preview_id: UUID, service: str | None) -> None:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            preview = await _load(s, preview_id)
            if preview is None or preview.status != "starting" or preview.sandbox_id is None:
                return
            project = await s.scalar(
                text("SELECT project_id FROM preview_sessions WHERE id = :id"), {"id": preview_id}
            )
        assert isinstance(project, UUID)
        workdir = self.workspace.preview_worktree(org, project, preview.public_id)
        ref = SandboxRef(preview.sandbox_id, org, project, None, None, workdir)
        backend = await asyncio.to_thread(adapters.detect, workdir)
        front = await asyncio.to_thread(adapters.frontend, workdir)
        found: dict[str, tuple[TechnologyAdapter, str]] = {}
        if backend is not None:
            found["backend"] = (backend, ".")
        if front is not None:
            found["frontend"] = (front.adapter, front.root)
        services: list[dict[str, Any]] = []
        failure: str | None = None
        restarting: str | None = None
        try:
            for state in preview.services:
                name = str(state.get("name"))
                if (service is not None and name != service) or name not in found:
                    services.append(state)
                else:
                    restarting = name
                    await self._stop_service(preview_id, ref, state)
                    adapter, root = found[name]
                    env, problem = (
                        await self._database(preview_id, ref, adapter, root)
                        if name == "backend"
                        else ({}, None)
                    )
                    if name == "frontend":
                        # The newest state of each service: restarted ones first, then the rest.
                        restarted = {str(s.get("name")) for s in services}
                        current = [
                            *services,
                            *(s for s in preview.services if s.get("name") not in restarted),
                        ]
                        env = self._api_env(preview.public_id, current)
                    state = (
                        {"name": name, "root": root, "port": 0, "status": "error", "error": problem}
                        if problem is not None
                        else await self._start_service(preview_id, ref, name, adapter, root, env)
                    )
                    services.append(state)
                    restarting = None
                if services[-1].get("status") != "ready":
                    failure = f"The {name} did not start"
        except SandboxUnavailableError as exc:
            # The runner did not answer in time (a loaded host): an error to try again, as a
            # start says, not "unexpected". A live restart during a build's checkpoint gates got
            # a ReadTimeout and ended as an unexpected error.
            log.warning("preview.sandbox_unavailable", preview_id=str(preview_id), error=str(exc))
            kept = _interrupted(services, preview.services, restarting, SANDBOX_UNAVAILABLE)
            await self._finish(org, project, preview_id, kept, ref, SANDBOX_UNAVAILABLE)
            return
        except Exception:
            # As in a start: an error, not starting for ever.
            kept = _interrupted(services, preview.services, restarting, UNEXPECTED)
            await self._finish(org, project, preview_id, kept, ref, UNEXPECTED)
            raise
        await self._finish(org, project, preview_id, services, ref, failure)

    async def stop(self, org: UUID, preview_id: UUID) -> None:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            row = (
                await s.execute(
                    text(
                        "SELECT project_id, sandbox_id, services, status, public_id "
                        "FROM preview_sessions WHERE id = :id"
                    ),
                    {"id": preview_id},
                )
            ).one_or_none()
        if row is None or row.status not in {"stopped", "expired"}:
            return  # restarted meanwhile, or gone with its project
        workdir = self.workspace.preview_worktree(org, row.project_id, row.public_id)
        if row.sandbox_id is not None:
            ref = SandboxRef(row.sandbox_id, org, row.project_id, None, None, workdir)
            with contextlib.suppress(SandboxUnavailableError, RuntimeError):
                await self.sandboxes.client.withdraw_preview(workdir, row.public_id)
            for state in row.services:
                await self._stop_service(preview_id, ref, state)
            await self.sandboxes.close(ref)
        self._running.pop(preview_id, None)
        self._databases.pop(preview_id, None)
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await s.execute(
                text(
                    "UPDATE preview_sessions SET services = CAST(:services AS jsonb), "
                    "routes = '[]', updated_at = now() WHERE id = :id"
                ),
                {
                    "id": preview_id,
                    "services": json.dumps(
                        [{**s_, "status": "stopped", "ref": None} for s_ in row.services]
                    ),
                },
            )
        # The directory is this preview's alone. While its start is still running (no sandbox
        # recorded yet), the start's own ending removes it instead.
        if row.sandbox_id is not None:
            with contextlib.suppress(WorkspaceError):
                await self.workspace.remove_worktree(org, row.project_id, workdir)

    # --- services -----------------------------------------------------------------------------

    async def _install(self, ref: SandboxRef, adapter: TechnologyAdapter, root: str) -> str | None:
        """Install the stack's dependencies where the sandbox can reach a registry; returns
        the end of the output when the install failed. Without the egress proxy (the local
        development backend) nothing is installed: the stack must run as it is."""
        if not self.sandboxes.client.egress:
            return None
        directory = ref.workdir if root == "." else ref.workdir / root
        argv = await asyncio.to_thread(adapter.install_cmd, directory)
        if argv is None:
            return None
        _, result = await self.sandboxes.exec(
            ref,
            argv,
            origin="preview",
            timeout_s=INSTALL_TIMEOUT_S,
            cwd=root,
            egress=adapter.egress_profile,
            image=adapter.image,
        )
        if result.status == "exited" and result.exit_code == 0:
            return None
        return result.output_tail[-TAIL_CHARS:] or f"the install {result.status}"

    def _api_env(self, public_id: str, states: list[dict[str, Any]]) -> dict[str, str]:
        """Where the previewed frontend finds its backend: the preview's own origin, when a
        backend is running. Vite exposes ``VITE_*`` variables to the application as
        ``import.meta.env``, so a client that reads ``VITE_API_URL`` needs no change."""
        backend = next((s for s in states if s.get("name") == "backend"), None)
        if self.public_origin is None or backend is None or backend.get("status") != "ready":
            return {}
        return {"VITE_API_URL": self.public_origin(public_id)}

    async def _database(
        self, preview_id: UUID, ref: SandboxRef, adapter: TechnologyAdapter, root: str
    ) -> tuple[dict[str, str], str | None]:
        """The backend's database for this preview, with the project's migrations applied
        (08 §D2): its environment, and the end of the migration's output when it failed.

        Where the sandbox has a database service (the container runner), the preview gets its
        own empty PostgreSQL database, unless the stack cannot use one (.NET: EF Core names its
        provider in code). Elsewhere, and for such a stack, a project with migrations gets a
        SQLite file in the preview worktree, when its migration tool can use one. A project
        without migrations on a backend without a database service gets nothing. The same
        database is kept across restarts of the preview by this worker; it goes with the
        sandbox and the worktree, so it needs no cleanup of its own."""
        env = self._databases.get(preview_id)
        if env is None:
            # The database joins the network of the stack's own sandbox (its image), where the
            # backend runs: a Laravel app reaches it as host "db" from the PHP image's sandbox.
            server = (
                await self.sandboxes.client.database(ref.workdir, image=adapter.image)
                if uses_database_service(adapter)
                else None
            )
            env = adapter.database_env(server) if server is not None else {}
        directory = ref.workdir if root == "." else ref.workdir / root
        plan = await asyncio.to_thread(adapter.migration, directory)
        if plan is not None and not env and plan.sqlite:
            # In the form the stack names a file: SQLAlchemy's URL, or .NET's connection string
            # (by its absolute path in the sandbox).
            env = {plan.env_key: plan.sqlite_url.format(name=SQLITE_FILE)}
        self._databases[preview_id] = env
        if plan is None or not env:
            return env, None
        _, result = await self.sandboxes.exec(
            ref,
            plan.up,
            origin="preview",
            timeout_s=MIGRATION_TIMEOUT_S,
            env=env,
            cwd=root,
            image=adapter.image,
        )
        if result.status == "exited" and result.exit_code == 0:
            return env, None
        tail = result.output_tail[-TAIL_CHARS:] or f"the migrations {result.status}"
        return env, f"the database migrations failed\n{tail}"

    async def _start_service(
        self,
        preview_id: UUID,
        ref: SandboxRef,
        name: str,
        adapter: TechnologyAdapter,
        root: str,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        client = self.sandboxes.client
        port = _free_port()
        # In a container the gateway reaches the service from another container on the
        # sandbox's network, so it listens on every interface there; on the host it stays local.
        bind = "0.0.0.0" if client.isolated else "127.0.0.1"  # noqa: S104 - inside the sandbox
        argv = bind_to(adapter.dev_cmd(port), bind)
        env = {
            **(extra_env or {}),
            **{
                key: (bind if key == "HOST" else value)
                for key, value in adapter.service_env(port, "dev").items()
            },
        }
        exec_id = await self.sandboxes.record_start(
            ref, argv, origin="preview", timeout_s=int(MAX_LIFETIME.total_seconds()), cwd=root
        )
        # The app's example settings, e.g. the admin it seeds, so a person can log in.
        config = await asyncio.to_thread(
            example_env, ref.workdir if root in {"", "."} else ref.workdir / root
        )
        handle = await client.start_service(
            ref.workdir,
            name,
            argv,
            port=port,
            env=env or None,
            cwd=root,
            image=adapter.image,
            config_env=config,
        )
        running = _Running(handle, exec_id)
        process = handle.process
        if process is not None and process.stderr is not None:
            # A local process writes to a pipe: read it, or a long-running server blocks on it.
            running.drain = asyncio.create_task(_drain(process.stderr, running.tail))
        self._running.setdefault(preview_id, {})[name] = running
        state: dict[str, Any] = {
            "name": name,
            "root": root,
            "port": port,
            "ref": handle.ref,
            "exec_id": str(exec_id),
            "image": adapter.image,
            "health_path": adapter.health_path,
            # Where a browser lands when this backend is all there is to show (FastAPI: /docs).
            "docs_path": getattr(adapter, "docs_path", None),
            "status": "starting",
            "error": None,
        }
        account = sign_in(config)
        if account is not None:
            # Shown on the Live Preview page: the account the app seeds from its own example
            # settings (placeholder values of the repository, not a person's credentials).
            state["sign_in"] = {"email": account[0], "password": account[1]}
        deadline = time.monotonic() + self.probe_timeout_s
        last = "the service did not answer"
        while time.monotonic() < deadline:
            exit_code = await client.service_exit(handle)
            if exit_code is not None:
                last = f"the service exited with code {exit_code}"
                break
            code = await client.probe(handle, adapter.health_path)
            if code == 200:
                state["status"] = "ready"
                return state
            if code is not None:
                last = f"{adapter.health_path} answered {code}"
            await asyncio.sleep(0.5)
        output = await self._stop_service(preview_id, ref, state)
        state.update(status="error", ref=None, error=f"{last}\n{output[-TAIL_CHARS:]}".strip())
        return state

    async def _stop_service(self, preview_id: UUID, ref: SandboxRef, state: dict[str, Any]) -> str:
        """Stop one service and close its exec record; returns the end of its output."""
        name = str(state.get("name"))
        running = self._running.get(preview_id, {}).pop(name, None)
        handle = running.handle if running is not None else None
        if handle is None and state.get("ref"):
            handle = ServiceHandle(
                name=name, port=int(state.get("port") or 0), ref=str(state["ref"])
            )
        if handle is None:
            return ""  # a local process of another worker process: nothing this one can stop
        if running is not None and running.drain is not None:
            # The drain reads the local process's pipe, and the client reads what is left when
            # it stops the process: both waiting on the pipe at once, asyncio refuses the second.
            # What the drain had not read stays in the pipe for the client.
            running.drain.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await running.drain
        output = ""
        try:
            with contextlib.suppress(SandboxUnavailableError):
                output = await self.sandboxes.client.stop_service(handle)
        except UnknownSandboxError:
            # The runner no longer knows the sandbox: it was restarted, or reaped the container.
            # The service went with it, and so did the preview's database: the next start asks
            # for a new one (the runner client creates the sandbox again on its first use).
            log.info("preview.sandbox_lost", preview_id=str(preview_id), service=name)
            self._databases.pop(preview_id, None)
        if running is not None:
            output = ("".join(running.tail) + output)[-8000:]
        exec_id = state.get("exec_id")
        if exec_id:
            await self.sandboxes.record_end(
                ref,
                UUID(str(exec_id)),
                ExecResult(
                    status="killed", exit_code=None, stdout="", stderr=output, duration_ms=0
                ),
            )
        return output

    async def _finish(
        self,
        org: UUID,
        project: UUID,
        preview_id: UUID,
        services: list[dict[str, Any]],
        ref: SandboxRef | None,
        failure: str | None,
    ) -> None:
        ready = {str(s["name"]): s for s in services if s.get("status") == "ready"}
        # Requests go to the frontend when there is one, with `/api` going straight to the
        # backend (the two run in different sandboxes and cannot reach each other); without a
        # frontend everything goes to the backend.
        wanted = (
            [("/api", "backend"), ("/", "frontend")] if "frontend" in ready else [("/", "backend")]
        )
        routes = [
            {
                "path_prefix": prefix,
                "service": name,
                # On the host the service is at this address; in a container the runner knows.
                "upstream_host": None if ready[name].get("ref") else "127.0.0.1",
                "upstream_port": ready[name]["port"],
            }
            for prefix, name in wanted
            if name in ready
        ]
        status = "error" if failure is not None else "ready"
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            changed = await s.execute(
                text(
                    "UPDATE preview_sessions SET status = :status, sandbox_id = :sandbox, "
                    "services = CAST(:services AS jsonb), routes = CAST(:routes AS jsonb), "
                    "error = CAST(:error AS jsonb), updated_at = now() "
                    "WHERE id = :id AND status = 'starting' "
                    "RETURNING public_id, token_hash, expires_at"
                ),
                {
                    "id": preview_id,
                    "status": status,
                    "sandbox": ref.id if ref is not None else None,
                    "services": json.dumps(services),
                    "routes": json.dumps(routes),
                    "error": json.dumps({"message": failure}) if failure is not None else None,
                },
            )
            saved = changed.one_or_none()
            kept = saved is not None
            if kept:
                await _event(
                    s,
                    org,
                    project,
                    preview_id,
                    "preview.ready" if status == "ready" else "preview.error",
                    services=[{"name": x["name"], "status": x["status"]} for x in services],
                    **({"message": failure} if failure is not None else {}),
                )
        if saved is not None and ref is not None and ready:
            # Where the sandbox backend keeps routes (the container runner), tell it: the
            # gateway asks it, not the api.
            with contextlib.suppress(SandboxUnavailableError):
                await self.sandboxes.client.publish_preview(
                    ref.workdir,
                    saved.public_id,
                    {
                        "status": status,
                        "token_hash": bytes(saved.token_hash).hex(),
                        "expires_at": saved.expires_at.isoformat(),
                        "services": [
                            {"name": name, "port": s["port"], "image": s.get("image")}
                            for name, s in ready.items()
                        ],
                        "routes": [
                            {"path_prefix": r["path_prefix"], "service": r["service"]}
                            for r in routes
                        ],
                    },
                )
        if not kept and ref is not None:
            # Stopped while it was starting: what was started must not stay behind.
            for state in services:
                await self._stop_service(preview_id, ref, state)
            await self.sandboxes.close(ref)
            self._running.pop(preview_id, None)
            self._databases.pop(preview_id, None)
            with contextlib.suppress(WorkspaceError):
                await self.workspace.remove_worktree(org, project, ref.workdir)


def _interrupted(
    done: list[dict[str, Any]],
    before: list[dict[str, Any]],
    restarting: str | None,
    error: str,
) -> list[dict[str, Any]]:
    """The services of a restart that stopped part-way: those it got through, the one it was
    restarting in ``error``, and the ones not reached yet as they were (still running, so a
    stop still ends them)."""
    return [
        *done,
        *(
            {**s, "status": "error", "error": error} if s.get("name") == restarting else s
            for s in before[len(done) :]
        ),
    ]


async def _drain(stream: asyncio.StreamReader, tail: deque[str]) -> None:
    while line := await stream.readline():
        tail.append(line.decode("utf-8", "replace"))


def _manager(ctx: JobContext) -> PreviewManager:
    manager = ctx.services.get("previews")
    if not isinstance(manager, PreviewManager):
        msg = "this worker has no sandbox for previews"
        raise PermanentJobError(msg)
    return manager


def _ids(job: Job) -> tuple[UUID, UUID]:
    if job.organization_id is None:
        msg = f"{job.job_type} jobs are organization-scoped"
        raise PermanentJobError(msg)
    return job.organization_id, UUID(str(job.payload["preview_id"]))


async def preview_start(job: Job, ctx: JobContext) -> None:
    org, preview_id = _ids(job)
    await _manager(ctx).start(org, preview_id)


async def preview_restart(job: Job, ctx: JobContext) -> None:
    org, preview_id = _ids(job)
    service = str(job.payload.get("service") or "") or None
    await _manager(ctx).restart(org, preview_id, service)


async def preview_stop(job: Job, ctx: JobContext) -> None:
    org, preview_id = _ids(job)
    await _manager(ctx).stop(org, preview_id)


HANDLERS: dict[str, Handler] = {
    START_JOB: preview_start,
    RESTART_JOB: preview_restart,
    STOP_JOB: preview_stop,
}
