"""Background jobs: enqueued in a transaction, run by the worker, retried with backoff, and dead
after their attempts run out."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.db.base import utcnow
from app.modules.jobs.models import Job
from app.modules.jobs.queue import _HANDLERS, enqueue, job, requeue_stale, run_once
from app.modules.users.models import User


@job("tests.rename_user")
def rename_user(payload: dict[str, Any], db: Session) -> None:
    user = db.get(User, uuid.UUID(payload["user_id"]))
    assert user is not None
    user.full_name = payload["name"]


@job("tests.always_fails")
def always_fails(payload: dict[str, Any], db: Session) -> None:
    raise RuntimeError("the remote service answered 503")


def test_a_job_runs_after_its_transaction_commits(
    sessions: sessionmaker[Session], make_user: Callable[..., User]
) -> None:
    user = make_user(role="admin")
    with sessions() as db:
        enqueue(db, "tests.rename_user", {"user_id": str(user.id), "name": "Renamed"})
        db.rollback()  # the request failed: its job never existed
    assert run_once(sessions) is False

    with sessions() as db:
        queued = enqueue(db, "tests.rename_user", {"user_id": str(user.id), "name": "Renamed"})
        db.commit()
        job_id = queued.id
    assert run_once(sessions) is True
    assert run_once(sessions) is False  # nothing left
    with sessions() as db:
        row = db.get(Job, job_id)
        assert row is not None
        assert (row.status, row.attempts, row.last_error) == ("succeeded", 1, None)
        renamed = db.get(User, user.id)
        assert renamed is not None
        assert renamed.full_name == "Renamed"


def test_a_failing_job_is_retried_later_then_dead(sessions: sessionmaker[Session]) -> None:
    with sessions() as db:
        job_id = enqueue(db, "tests.always_fails", {}, max_attempts=2).id
        db.commit()
    assert run_once(sessions) is True
    with sessions() as db:
        row = db.get(Job, job_id)
        assert row is not None
        assert (row.status, row.attempts) == ("queued", 1)
        assert "503" in (row.last_error or "")
        assert run_once(sessions) is False  # its retry waits for the backoff
        row.run_after = utcnow() - timedelta(seconds=1)
        db.commit()
    assert run_once(sessions) is True
    with sessions() as db:
        row = db.get(Job, job_id)
        assert row is not None
        assert (row.status, row.attempts) == ("dead", 2)


def test_an_unknown_kind_is_dead_at_once(sessions: sessionmaker[Session]) -> None:
    with sessions() as db:
        job_id = enqueue(db, "tests.nobody_handles_this", {}).id
        db.commit()
    assert "tests.nobody_handles_this" not in _HANDLERS
    run_once(sessions)
    with sessions() as db:
        row = db.get(Job, job_id)
        assert row is not None
        assert row.status == "dead"


def test_the_jobs_of_a_dead_worker_run_again(sessions: sessionmaker[Session]) -> None:
    with sessions() as db:
        row = enqueue(db, "tests.rename_user", {})
        row.status, row.locked_at = "running", utcnow() - timedelta(hours=2)
        fresh = enqueue(db, "tests.rename_user", {})
        fresh.status, fresh.locked_at = "running", utcnow()
        db.commit()
        assert requeue_stale(db) == 1
        assert {r.status for r in db.query(Job).all()} == {"queued", "running"}
