"""SandboxService: commands with their evidence rows (05 §4.7, 08 §C2).

Every command gets a ``sandbox_execs`` row written at start and updated once at exit with the
status, exit code, byte counts, duration and a bounded output excerpt. Results that cite a
command (gate results, self-checks) point at these ids; exit codes are read from here, never from
model text (08 §B3).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger, redact_text
from aifp.events import service as events
from aifp.sandbox.client import ExecResult, SandboxClient, SandboxUnavailableError
from aifp.sandbox.runner import UnknownSandboxError

SANDBOX_TTL = timedelta(hours=4)
log = get_logger(__name__)
EXCERPT_CHARS = 16_000


@dataclass(frozen=True, slots=True)
class SandboxRef:
    id: UUID
    organization_id: UUID
    project_id: UUID
    run_id: UUID | None
    task_id: UUID | None
    workdir: Path


# A checkpoint's gates (the longest: build, start and the stories in a browser) finish well within
# this; an open gate sandbox older than it belongs to a worker that stopped.
GATE_SANDBOX_MAX_S = 90 * 60


class SandboxService:
    """Opens sandboxes with their records. With ``max_per_org`` (the worker passes SC-21's
    ``org_max_concurrent_sandboxes``, P8 slice 3), at most that many sandboxes of an organisation
    run at once: an ``open`` beyond it waits for one to close, checking every ``poll_s`` under a
    per-organisation transaction lock, and after ``wait_s`` raises :class:`SandboxUnavailableError`
    with the reason (the transient error every caller already handles). A sandbox counts while
    its record is open (``provisioning``, ``ready`` or ``running``) and has not expired, so one
    a crashed worker never closed stops counting at its ``expires_at``."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        client: SandboxClient,
        *,
        max_per_org: int | None = None,
        wait_s: float = 600.0,
        poll_s: float = 2.0,
    ) -> None:
        self.sessions = sessions
        self.client = client
        self.max_per_org = max_per_org
        self.wait_s = wait_s
        self.poll_s = poll_s

    async def open(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        workdir: Path,
        kind: str,
        run_id: UUID | None = None,
        task_id: UUID | None = None,
        agent_execution_id: UUID | None = None,
    ) -> SandboxRef:
        sandbox_id = uuid7()
        deadline = time.monotonic() + self.wait_s
        waited = False
        while True:
            now = datetime.now(UTC)
            async with (
                self.sessions() as session,
                tenant_transaction(session, user_id=None, org_id=organization_id),
            ):
                running = await self._running(session, organization_id)
                if running is None or self.max_per_org is None or running < self.max_per_org:
                    await self._record(session, sandbox_id, organization_id, project_id, run_id,
                                       task_id, agent_execution_id, kind, workdir, now)  # fmt: skip
                    if waited:
                        log.info("sandbox.quota_slot", organization_id=str(organization_id),
                                 running=running, limit=self.max_per_org)  # fmt: skip
                    return SandboxRef(
                        sandbox_id, organization_id, project_id, run_id, task_id, workdir
                    )
            if time.monotonic() >= deadline:
                msg = (
                    f"the organization already has {running} sandboxes running (the limit is "
                    f"{self.max_per_org}) and none closed within {round(self.wait_s)} s"
                )
                raise SandboxUnavailableError(msg)
            if not waited:
                log.info("sandbox.quota_wait", organization_id=str(organization_id),
                         running=running, limit=self.max_per_org)  # fmt: skip
                waited = True
            await asyncio.sleep(self.poll_s)

    async def _running(self, session: AsyncSession, organization_id: UUID) -> int | None:
        """The organisation's open sandboxes, counted under its lock; None without a quota."""
        if self.max_per_org is None:
            return None
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"aifp:sandboxes:{organization_id}"},
        )
        # A worker that stops in the middle of a task or a gate never closes its sandbox: such a
        # record stops counting once its task is no longer running, or, for a gate, once it is
        # older than any gate takes, instead of holding the organisation's slots for hours.
        count = await session.scalar(
            text(
                "SELECT count(*) FROM sandbox_environments s WHERE s.organization_id = :org "
                "AND s.status IN ('provisioning', 'ready', 'running') AND s.expires_at > now() "
                "AND NOT (s.kind = 'task' AND s.task_id IS NOT NULL AND NOT EXISTS ("
                "  SELECT 1 FROM execution_tasks t WHERE t.id = s.task_id "
                "  AND t.status = 'running')) "
                "AND NOT (s.kind = 'gate' AND s.created_at < now() - make_interval("
                "  secs => :gate_s))"
            ),
            {"org": organization_id, "gate_s": GATE_SANDBOX_MAX_S},
        )
        return int(count or 0)

    async def _record(
        self,
        session: AsyncSession,
        sandbox_id: UUID,
        organization_id: UUID,
        project_id: UUID,
        run_id: UUID | None,
        task_id: UUID | None,
        agent_execution_id: UUID | None,
        kind: str,
        workdir: Path,
        now: datetime,
    ) -> None:
        await session.execute(
            text(
                "INSERT INTO sandbox_environments (id, organization_id, project_id, run_id, "
                "task_id, agent_execution_id, kind, image, runner_host, status, "
                "workspace_path, started_at, expires_at) VALUES (:id, :org, :project, :run, "
                ":task, :exec, :kind, :image, :host, 'ready', :path, :now, :expires)"
            ),
            {
                "id": sandbox_id,
                "org": organization_id,
                "project": project_id,
                "run": run_id,
                "task": task_id,
                "exec": agent_execution_id,
                "kind": kind,
                "image": "local-process" if not self.client.isolated else "aifp/sbx-python312",
                "host": self.client.host,
                "path": str(workdir),
                "now": now,
                "expires": now + SANDBOX_TTL,
            },
        )

    async def close(self, ref: SandboxRef) -> None:
        # An unreachable runner's reaper removes the sandbox; one the runner no longer knows (it
        # restarted, or reaped it) is already gone. Either way the record is closed.
        with contextlib.suppress(SandboxUnavailableError, UnknownSandboxError):
            await self.client.release(ref.workdir)
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ref.organization_id),
        ):
            await session.execute(
                text(
                    "UPDATE sandbox_environments SET status = 'destroyed', stopped_at = now(), "
                    "destroyed_at = now() WHERE id = :id"
                ),
                {"id": ref.id},
            )

    async def record_start(
        self,
        ref: SandboxRef,
        argv: list[str],
        *,
        origin: str,
        timeout_s: int,
        gate_type: str | None = None,
        gate_scope: str | None = None,
        cwd: str = ".",
        agent_execution_id: UUID | None = None,
    ) -> UUID:
        exec_id = uuid7()
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ref.organization_id),
        ):
            await session.execute(
                text(
                    "INSERT INTO sandbox_execs (id, organization_id, project_id, sandbox_id, "
                    "run_id, task_id, agent_execution_id, origin, gate_type, gate_scope, argv, "
                    "cwd, timeout_s) VALUES (:id, :org, :project, :sandbox, :run, :task, :agent, "
                    ":origin, :gate, :scope, :argv, :cwd, :timeout)"
                ),
                {
                    "id": exec_id,
                    "org": ref.organization_id,
                    "project": ref.project_id,
                    "sandbox": ref.id,
                    "run": ref.run_id,
                    "task": ref.task_id,
                    "agent": agent_execution_id,
                    "origin": origin,
                    "gate": gate_type,
                    "scope": gate_scope,
                    "argv": argv,
                    "cwd": cwd,
                    "timeout": timeout_s,
                },
            )
        return exec_id

    async def set_log_ref(self, ref: SandboxRef, exec_id: UUID, log_ref: str) -> None:
        """Point the exec at its archived full output (08 §C7)."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ref.organization_id),
        ):
            await session.execute(
                text("UPDATE sandbox_execs SET log_ref = :log WHERE id = :id"),
                {"id": exec_id, "log": log_ref},
            )

    async def record_end(self, ref: SandboxRef, exec_id: UUID, result: ExecResult) -> None:
        excerpt = result.output_tail[-EXCERPT_CHARS:]
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ref.organization_id),
        ):
            ended = await session.execute(
                text(
                    "UPDATE sandbox_execs SET status = :status, exit_code = :code, "
                    "timed_out = :timed_out, output_truncated = :cut, stdout_bytes = :out, "
                    "stderr_bytes = :err, output_excerpt = :excerpt, ended_at = now(), "
                    "duration_ms = :ms WHERE id = :id AND status = 'running' "
                    "RETURNING gate_type"
                ),
                {
                    "id": exec_id,
                    "status": result.status,
                    "code": result.exit_code,
                    "timed_out": result.status == "timed_out",
                    "cut": result.output_truncated,
                    "out": result.stdout_bytes,
                    "err": result.stderr_bytes,
                    "excerpt": excerpt,
                    "ms": result.duration_ms,
                },
            )
            # The log view gets the output when the command ends (13 §2.19): the same redacted
            # lines `GET /logs` serves, so a client that has both shows each line once. Output
            # is not streamed while the command runs.
            lines = redact_text(excerpt).splitlines()
            row = ended.one_or_none()  # None when the command had already been ended
            if lines and row is not None:
                await events.emit(
                    session,
                    organization_id=ref.organization_id,
                    project_id=ref.project_id,
                    run_id=ref.run_id,
                    task_id=ref.task_id,
                    type="log.lines",
                    data={
                        "source": "sandbox",
                        "sandbox_id": str(ref.id),
                        "exec_id": str(exec_id),
                        "stream": "combined",
                        "gate_type": row.gate_type,
                        "first_seq": 0,
                        "lines": lines,
                        "status": result.status,
                        "exit_code": result.exit_code,
                    },
                )

    async def exec(
        self,
        ref: SandboxRef,
        argv: list[str],
        *,
        origin: str,
        timeout_s: int = 900,
        gate_type: str | None = None,
        gate_scope: str | None = None,
        env: dict[str, str] | None = None,
        cwd: str = ".",
        agent_execution_id: UUID | None = None,
        egress: str | None = None,
        image: str | None = None,
    ) -> tuple[UUID, ExecResult]:
        exec_id = await self.record_start(
            ref,
            argv,
            origin=origin,
            timeout_s=timeout_s,
            gate_type=gate_type,
            gate_scope=gate_scope,
            cwd=cwd,
            agent_execution_id=agent_execution_id,
        )
        result = await self.client.exec(
            ref.workdir, argv, cwd=cwd, env=env, timeout_s=timeout_s, egress=egress, image=image
        )
        await self.record_end(ref, exec_id, result)
        return exec_id, result
