"""PostgreSQL job queue (ADR-003, 05 §4.9 and §5.1, 08 §A7).

- :func:`enqueue` runs in a tenant transaction as ``aifp_app`` (policy ``tenant_enqueue``), usually
  in the same transaction as the state change that needs the job.
- Everything else runs as ``aifp_system`` (BYPASSRLS): claim, heartbeat, finish, reap. Handlers then
  open their own tenant transaction with the job's ``organization_id``.

Leases: a claimed job holds ``lease_expires_at = now() + lease``; the worker extends it with
heartbeats. An expired lease means the worker died: the reaper re-queues the job (``lost_count``+1),
or marks it ``dead`` once attempts are exhausted.

Infrastructure trouble (:func:`defer`: a sandbox backend unreachable, at capacity or that lost a
sandbox) does not count a delivery: the job goes back to the queue after 30 s, doubling up to
5 minutes (jittered), and only ``give_up_s`` (an hour by default) of such deliveries in a row
make it ``dead`` (``last_error.code = infra_timeout``). Ten builds on one laptop made gate jobs
die "on each of 5 deliveries" within a few minutes of a busy sandbox host.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

QUEUES = (
    "default",
    "orchestrator",
    "agents",
    "gates",
    "ingestion",
    "indexing",
    "sandbox",
    "export",
    "llm_batch",
    "maintenance",
)
RETRY_BASE_S = 5.0
# Workers LISTEN here; a NOTIFY makes them look at the queue now instead of at their next poll.
# For jobs a person is waiting on (the api's file reads).
JOB_WAKEUP_CHANNEL = "job_wakeup"
JOB_WAKEUP_KEY = "jobs"
RETRY_CAP_S = 15 * 60.0
INFRA_RETRY_BASE_S = 30.0  # the first wait after infrastructure trouble, doubling...
INFRA_RETRY_CAP_S = 5 * 60.0  # ...up to this
INFRA_RETRY = "infra_retry"  # last_error.code of a job waiting out infrastructure trouble
INFRA_TIMEOUT = "infra_timeout"  # ... and of one that gave up after give_up_s of it


@dataclass(frozen=True, slots=True)
class Job:
    id: int
    organization_id: UUID | None
    queue: str
    job_type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    lost_count: int


async def enqueue(
    session: AsyncSession,
    *,
    job_type: str,
    payload: dict[str, Any],
    organization_id: UUID | None,
    queue: str = "default",
    dedupe_key: str | None = None,
    priority: int = 50,
    max_attempts: int = 5,
    delay_s: float = 0,
) -> bool:
    """Insert a job; returns False if an identical (job_type, dedupe_key) job is already active."""
    if queue not in QUEUES:
        msg = f"unknown queue {queue!r}"
        raise ValueError(msg)
    result = await session.execute(
        text(
            "INSERT INTO jobs (organization_id, queue, job_type, payload, dedupe_key, priority, "
            "max_attempts, run_after) VALUES (:org, :queue, :job_type, CAST(:payload AS jsonb), "
            ":dedupe_key, :priority, :max_attempts, now() + make_interval(secs => :delay)) "
            "ON CONFLICT (job_type, dedupe_key) "
            "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running') DO NOTHING"
        ),
        {
            "org": organization_id,
            "queue": queue,
            "job_type": job_type,
            "payload": json.dumps(payload, default=str),
            "dedupe_key": dedupe_key,
            "priority": priority,
            "max_attempts": max_attempts,
            "delay": delay_s,
        },
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


_ENQUEUE_OR_ACTIVE = text(
    """
    WITH inserted AS (
      INSERT INTO jobs (organization_id, queue, job_type, payload, dedupe_key, priority,
                        max_attempts)
      VALUES (:org, :queue, :job_type, CAST(:payload AS jsonb), :dedupe_key, :priority,
              :max_attempts)
      ON CONFLICT (job_type, dedupe_key)
        WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running') DO NOTHING
      RETURNING id
    )
    SELECT id FROM inserted
    UNION ALL
    SELECT id FROM jobs
    WHERE job_type = :job_type AND dedupe_key = :dedupe_key AND status IN ('queued', 'running')
    LIMIT 1
    """
)


async def notify_workers(session: AsyncSession) -> None:
    """Wake the workers when this transaction commits (``JOB_WAKEUP_CHANNEL``)."""
    await session.execute(
        text("SELECT pg_notify(:channel, :key)"),
        {"channel": JOB_WAKEUP_CHANNEL, "key": JOB_WAKEUP_KEY},
    )


async def enqueue_or_active(
    session: AsyncSession,
    *,
    job_type: str,
    payload: dict[str, Any],
    organization_id: UUID,
    dedupe_key: str,
    queue: str = "default",
    priority: int = 50,
    max_attempts: int = 5,
) -> int | None:
    """Enqueue a tenant job, or find the active one with the same key. Returns its id.

    Callers wait on the id (e.g. a credential test answered synchronously). ``None`` only when a
    concurrent transaction holds the key and has not committed yet.
    """
    if queue not in QUEUES:
        msg = f"unknown queue {queue!r}"
        raise ValueError(msg)
    job_id = await session.scalar(
        _ENQUEUE_OR_ACTIVE,
        {
            "org": organization_id,
            "queue": queue,
            "job_type": job_type,
            "payload": json.dumps(payload, default=str),
            "dedupe_key": dedupe_key,
            "priority": priority,
            "max_attempts": max_attempts,
        },
    )
    return int(job_id) if job_id is not None else None


@dataclass(frozen=True, slots=True)
class JobState:
    status: str
    last_error: dict[str, Any] | None


async def job_state(session: AsyncSession, job_id: int) -> JobState | None:
    """A job's status as its tenant sees it (policy ``tenant_read``); None if invisible."""
    row = (
        await session.execute(
            text("SELECT status, last_error FROM jobs WHERE id = :id"), {"id": job_id}
        )
    ).one_or_none()
    return JobState(status=row.status, last_error=row.last_error) if row is not None else None


# Fair across organizations (E10.1, P10 slice 1): after priority, a job's turn is how many task
# attempts its organization already runs plus its place among that organization's ready jobs
# (1st, 2nd, ...). So one claim takes each organization's first job before anyone's second, and an
# organization that queued many jobs first does not hold back another's one; ties go by age.
# Only each organization's first ``limit`` ready jobs are ranked, read in order from
# ix_jobs__queued_org (migration 0035), so the cost follows organizations, not the queue's length.
_CLAIM = text(
    """
    WITH active AS (
      SELECT COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid) AS org,
             count(*) AS n FROM jobs
      WHERE status = 'running' AND job_type = 'task_execute' GROUP BY 1
    ),
    orgs AS (
      SELECT DISTINCT COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid) AS org
      FROM jobs
      WHERE status = 'queued' AND queue = ANY(:queues) AND job_type = ANY(:job_types)
        AND run_after <= now()
    ),
    ready AS (
      SELECT x.id, x.priority, x.run_after, COALESCE(a.n, 0) + x.place AS turn
      FROM orgs o
      LEFT JOIN active a ON a.org = o.org
      CROSS JOIN LATERAL (
        SELECT j.id, j.priority, j.run_after,
               row_number() OVER (ORDER BY j.priority DESC, j.run_after, j.id) AS place
        FROM jobs j
        WHERE COALESCE(j.organization_id, '00000000-0000-0000-0000-000000000000'::uuid) = o.org
          AND j.status = 'queued' AND j.queue = ANY(:queues) AND j.job_type = ANY(:job_types)
          AND j.run_after <= now()
        ORDER BY j.priority DESC, j.run_after, j.id
        LIMIT :limit
      ) x
    ),
    next AS (
      SELECT j.id FROM jobs j JOIN ready r ON r.id = j.id
      WHERE j.status = 'queued'
      ORDER BY r.priority DESC, r.turn, r.run_after, r.id
      FOR UPDATE OF j SKIP LOCKED
      LIMIT :limit
    )
    UPDATE jobs SET status = 'running', attempts = jobs.attempts + 1, locked_by = :worker,
                    lease_expires_at = now() + make_interval(secs => :lease),
                    heartbeat_at = now(), updated_at = now()
    FROM next WHERE jobs.id = next.id
    RETURNING jobs.id, jobs.organization_id, jobs.queue, jobs.job_type, jobs.payload,
              jobs.attempts, jobs.max_attempts, jobs.lost_count
    """
)


async def claim(
    session: AsyncSession,
    *,
    worker_id: str,
    job_types: list[str],
    limit: int,
    lease_s: int,
    queues: tuple[str, ...] = QUEUES,
) -> list[Job]:
    """Claim up to ``limit`` ready jobs of the given types (aifp_system)."""
    if limit <= 0 or not job_types:
        return []
    rows = await session.execute(
        _CLAIM,
        {
            "queues": list(queues),
            "job_types": job_types,
            "limit": limit,
            "worker": worker_id,
            "lease": lease_s,
        },
    )
    return [
        Job(
            id=row.id,
            organization_id=row.organization_id,
            queue=row.queue,
            job_type=row.job_type,
            payload=row.payload,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            lost_count=row.lost_count,
        )
        for row in rows
    ]


async def heartbeat(session: AsyncSession, *, job_id: int, worker_id: str, lease_s: int) -> bool:
    """Extend the lease; False means the lease was lost (reaped or taken over)."""
    result = await session.execute(
        text(
            "UPDATE jobs SET heartbeat_at = now(), updated_at = now(), "
            "lease_expires_at = now() + make_interval(secs => :lease) "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {"id": job_id, "worker": worker_id, "lease": lease_s},
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def complete(session: AsyncSession, *, job_id: int, worker_id: str) -> bool:
    result = await session.execute(
        text(
            "UPDATE jobs SET status = 'succeeded', finished_at = now(), updated_at = now(), "
            "locked_by = NULL, lease_expires_at = NULL "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {"id": job_id, "worker": worker_id},
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


def retry_delay_s(attempts: int, rng: random.Random | None = None) -> float:
    """Exponential backoff with +/-50% jitter, capped at 15 minutes."""
    base = min(RETRY_BASE_S * (2 ** max(attempts - 1, 0)), RETRY_CAP_S)
    generator: random.Random = rng or random.SystemRandom()
    return float(base * (0.5 + generator.random()))


async def fail(
    session: AsyncSession,
    *,
    job: Job,
    worker_id: str,
    error: dict[str, Any],
    retryable: bool = True,
) -> str:
    """Record a failure. Returns the new status: ``queued`` (retry later) or ``dead``."""
    retry = retryable and job.attempts < job.max_attempts
    result = await session.execute(
        text(
            "UPDATE jobs SET status = :status, last_error = CAST(:error AS jsonb), "
            "locked_by = NULL, lease_expires_at = NULL, updated_at = now(), "
            "run_after = CASE WHEN :retry THEN now() + make_interval(secs => :delay) "
            "ELSE run_after END, "
            "finished_at = CASE WHEN :retry THEN NULL ELSE now() END "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {
            "status": "queued" if retry else "dead",
            "error": json.dumps(error, default=str),
            "retry": retry,
            "delay": retry_delay_s(job.attempts) if retry else 0,
            "id": job.id,
            "worker": worker_id,
        },
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        return "lost"
    return "queued" if retry else "dead"


def infra_retry_delay_s(retries: int, rng: random.Random | None = None) -> float:
    """The wait before delivery ``retries + 1`` after infrastructure trouble: 30 s, 60 s, 2 min,
    4 min, then 5 min, each +/-25%."""
    base = min(INFRA_RETRY_BASE_S * (2 ** max(retries, 0)), INFRA_RETRY_CAP_S)
    generator: random.Random = rng or random.SystemRandom()
    return float(base * (0.75 + generator.random() * 0.5))


@dataclass(frozen=True, slots=True)
class Deferred:
    """What :func:`defer` did: ``queued`` (with the wait) or ``dead``; ``lost`` when the job was
    no longer this worker's."""

    status: str
    delay_s: float = 0.0
    retries: int = 0
    since: datetime | None = None


async def defer(
    session: AsyncSession,
    *,
    job: Job,
    worker_id: str,
    error: dict[str, Any],
    give_up_s: float,
    rng: random.Random | None = None,
) -> Deferred:
    """Infrastructure trouble: the job goes back to the queue after :func:`infra_retry_delay_s`
    without counting the delivery. ``last_error`` keeps since when the trouble has lasted
    (``infra_since``) and how many deliveries it took (``infra_retries``); once it has lasted
    ``give_up_s`` the job is ``dead`` with ``code = infra_timeout`` instead (aifp_system)."""
    row = (
        await session.execute(
            text(
                "SELECT last_error, now() AS now FROM jobs "
                "WHERE id = :id AND locked_by = :worker AND status = 'running' FOR UPDATE"
            ),
            {"id": job.id, "worker": worker_id},
        )
    ).one_or_none()
    if row is None:
        return Deferred("lost")
    previous = row.last_error if isinstance(row.last_error, dict) else {}
    now: datetime = row.now
    since = now
    retries = 0
    if previous.get("code") == INFRA_RETRY:
        try:
            since = datetime.fromisoformat(str(previous["infra_since"]))
            retries = int(previous.get("infra_retries", 0))
        except (KeyError, TypeError, ValueError):
            since, retries = now, 0
    lasted = (now - since).total_seconds()
    dead = lasted >= give_up_s
    delay = 0.0 if dead else infra_retry_delay_s(retries, rng)
    recorded = {
        **error,
        "code": INFRA_TIMEOUT if dead else INFRA_RETRY,
        "infra_since": since.isoformat(),
        "infra_retries": retries + 1,
    }
    await session.execute(
        text(
            "UPDATE jobs SET status = :status, last_error = CAST(:error AS jsonb), "
            "attempts = CASE WHEN :dead THEN attempts ELSE GREATEST(attempts - 1, 0) END, "
            "locked_by = NULL, lease_expires_at = NULL, updated_at = now(), "
            "run_after = now() + make_interval(secs => :delay), "
            "finished_at = CASE WHEN :dead THEN now() ELSE NULL END "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {
            "status": "dead" if dead else "queued",
            "error": json.dumps(recorded, default=str),
            "dead": dead,
            "delay": delay,
            "id": job.id,
            "worker": worker_id,
        },
    )
    return Deferred("dead" if dead else "queued", delay, retries + 1, since)


async def release(session: AsyncSession, *, job_id: int, worker_id: str) -> None:
    """Graceful shutdown: hand an unfinished job back without counting the attempt."""
    await session.execute(
        text(
            "UPDATE jobs SET status = 'queued', attempts = GREATEST(attempts - 1, 0), "
            "locked_by = NULL, lease_expires_at = NULL, run_after = now(), updated_at = now() "
            "WHERE id = :id AND locked_by = :worker AND status = 'running'"
        ),
        {"id": job_id, "worker": worker_id},
    )


async def reap_expired(session: AsyncSession) -> int:
    """Re-queue (or kill) jobs whose lease expired. Returns the number of jobs reaped."""
    result = await session.execute(
        text(
            "UPDATE jobs SET lost_count = lost_count + 1, locked_by = NULL, "
            "lease_expires_at = NULL, updated_at = now(), run_after = now(), "
            "status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END, "
            "finished_at = CASE WHEN attempts >= max_attempts THEN now() ELSE NULL END, "
            "last_error = jsonb_build_object('code', 'lease_expired', 'worker', locked_by) "
            "WHERE status = 'running' AND lease_expires_at < now()"
        )
    )
    return int(result.rowcount)  # type: ignore[attr-defined]


@dataclass(frozen=True, slots=True)
class DeadJob:
    """A job whose deliveries ran out (08 §A14)."""

    attempts: int
    last_error: dict[str, Any] | None

    @property
    def lease_lost(self) -> bool:
        """Its worker was lost on the last delivery (the reaper killed it)."""
        return (self.last_error or {}).get("code") == "lease_expired"

    @property
    def infra_timeout(self) -> bool:
        """It gave up after an hour (``give_up_s``) of infrastructure trouble."""
        return (self.last_error or {}).get("code") == INFRA_TIMEOUT

    def describe(self) -> str:
        error = self.last_error or {}
        if self.lease_lost:
            return f"its worker was lost on each of {self.attempts} deliveries"
        if self.infra_timeout:
            retries = error.get("infra_retries", "several")
            detail = f"{error.get('type', 'error')}: {error.get('message', '')}".strip(": ")
            return (
                f"infrastructure trouble on each of its last {retries} deliveries, for over an "
                f"hour; the last: {detail}"
            )[:500]
        detail = f"{error.get('type', 'error')}: {error.get('message', '')}".strip(": ")
        return f"it failed on each of {self.attempts} deliveries ({detail})"[:500]


async def dead_jobs(session: AsyncSession, *, job_type: str, keys: list[str]) -> dict[str, DeadJob]:
    """The ``dead`` jobs of ``job_type`` among ``keys`` that no active job has replaced.

    Runs in a tenant transaction (policy ``tenant_read``) or as ``aifp_system``."""
    if not keys:
        return {}
    rows = await session.execute(
        text(
            "SELECT DISTINCT ON (d.dedupe_key) d.dedupe_key, d.attempts, d.last_error "
            "FROM jobs d WHERE d.job_type = :t AND d.dedupe_key = ANY(:keys) "
            "AND d.status = 'dead' AND NOT EXISTS (SELECT 1 FROM jobs a WHERE "
            "a.job_type = d.job_type AND a.dedupe_key = d.dedupe_key "
            "AND a.status IN ('queued', 'running')) ORDER BY d.dedupe_key, d.id DESC"
        ),
        {"t": job_type, "keys": keys},
    )
    return {row.dedupe_key: DeadJob(row.attempts, row.last_error) for row in rows}


async def ensure_event_partitions(session: AsyncSession, months_ahead: int = 2) -> int:
    """Create missing ``run_events`` and ``agent_messages`` partitions (05 §6).

    Returns how many were created.
    """
    created = 0
    for function in ("aifp_ensure_run_event_partitions", "aifp_ensure_agent_message_partitions"):
        if await session.scalar(text("SELECT to_regproc(:f) IS NOT NULL"), {"f": function}):
            created += int(
                await session.scalar(text(f"SELECT {function}(:n)"), {"n": months_ahead}) or 0
            )
    return created


async def try_lock(session: AsyncSession, key: int) -> bool:
    """Transaction-scoped advisory lock so one worker runs each periodic task."""
    return bool(await session.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}))


def parse_time(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None
