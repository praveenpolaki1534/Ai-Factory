"""Declaring, enqueuing and running jobs (see ``app/modules/jobs/__init__.py``)."""

from __future__ import annotations

import importlib
import logging
import pkgutil
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

import app.modules
from app.core.config import settings
from app.core.logs import request_id_var
from app.db.base import as_utc, utcnow
from app.modules.jobs.models import Job

log = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any], Session], None]
_HANDLERS: dict[str, Handler] = {}
# A running job not finished after this long belonged to a worker that died: it runs again.
STALE_AFTER = timedelta(minutes=30)
MAX_BACKOFF_S = 3600


class UnknownJobKind(LookupError):
    """No handler is registered for the job's kind: retrying cannot help."""


def job(kind: str) -> Callable[[Handler], Handler]:
    """Register ``fn(payload, db)`` as the handler of ``kind`` (e.g. ``"documents.extract_text"``)."""

    def register(fn: Handler) -> Handler:
        if _HANDLERS.get(kind, fn) is not fn:
            msg = f"two handlers for job kind {kind!r}"
            raise ValueError(msg)
        _HANDLERS[kind] = fn
        return fn

    return register


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    delay_s: float = 0,
    max_attempts: int | None = None,
) -> Job:
    """Add a job in the caller's transaction: it runs once that commits, and never if it rolls
    back. ``payload`` must be JSON: ids and small values, never ORM objects."""
    row = Job(
        kind=kind,
        payload=payload or {},
        status="queued",
        attempts=0,
        max_attempts=max_attempts or settings.JOBS_MAX_ATTEMPTS,
        run_after=utcnow() + timedelta(seconds=delay_s),
    )
    db.add(row)
    db.flush()
    return row


def load_job_handlers() -> list[str]:
    """Import ``app/modules/<name>/jobs.py`` of every module, which registers its handlers."""
    loaded: list[str] = []
    for info in sorted(pkgutil.iter_modules(app.modules.__path__), key=lambda m: m.name):
        if not info.ispkg:
            continue
        name = f"app.modules.{info.name}.jobs"
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name == name:  # the module has no jobs
                continue
            raise
        loaded.append(info.name)
    return loaded


def _claim(db: Session) -> Job | None:
    stmt = (
        select(Job)
        .where(Job.status == "queued", Job.run_after <= utcnow())
        .order_by(Job.run_after)
        .limit(1)
    )
    if db.get_bind().dialect.name == "postgresql":
        # Several workers poll at once: each takes a different row, none waits for another.
        stmt = stmt.with_for_update(skip_locked=True)
    row = db.scalar(stmt)
    if row is None:
        db.rollback()
        return None
    row.status = "running"
    row.locked_at = utcnow()
    row.attempts += 1
    db.commit()
    return row


def _backoff_s(attempts: int) -> float:
    return float(min(MAX_BACKOFF_S, 5 * 2 ** max(0, attempts - 1)))


def run_once(sessions: sessionmaker[Session]) -> bool:
    """Run the next due job, if any; returns whether there was one."""
    with sessions() as db:
        claimed = _claim(db)
        if claimed is None:
            return False
        job_id, kind, payload = claimed.id, claimed.kind, dict(claimed.payload)
        attempts, max_attempts = claimed.attempts, claimed.max_attempts
    token = request_id_var.set(f"job-{job_id.hex[:12]}")
    started = time.perf_counter()
    details = {"job_id": str(job_id), "kind": kind, "attempt": attempts}
    try:
        handler = _HANDLERS.get(kind)
        if handler is None:
            raise UnknownJobKind(f"no handler for job kind {kind!r}")
        with sessions() as db:
            handler(payload, db)
            db.commit()
    except Exception as exc:  # noqa: BLE001 - a job's failure is recorded, never kills the worker
        final = attempts >= max_attempts or isinstance(exc, UnknownJobKind)
        log.exception("job failed", extra={**details, "final": final})
        with sessions() as db:
            row = db.get(Job, job_id)
            if row is not None:
                row.last_error = f"{type(exc).__name__}: {exc}"[:4000]
                row.locked_at = None
                row.status = "dead" if final else "queued"
                if not final:
                    row.run_after = utcnow() + timedelta(seconds=_backoff_s(attempts))
                db.commit()
    else:
        with sessions() as db:
            db.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(status="succeeded", locked_at=None, last_error=None)
            )
            db.commit()
        log.info(
            "job done",
            extra={**details, "duration_ms": round((time.perf_counter() - started) * 1000, 1)},
        )
    finally:
        request_id_var.reset(token)
    return True


def requeue_stale(db: Session, older_than: timedelta = STALE_AFTER) -> int:
    """Put back the running jobs of workers that died (crash, deploy): they run again."""
    cutoff = utcnow() - older_than
    stale = [
        row
        for row in db.scalars(select(Job).where(Job.status == "running"))
        if row.locked_at is None or (as_utc(row.locked_at) or cutoff) < cutoff
    ]
    for row in stale:
        row.status, row.locked_at = "queued", None
    db.commit()
    if stale:
        log.warning("requeued stale jobs", extra={"count": len(stale)})
    return len(stale)
