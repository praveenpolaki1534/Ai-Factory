"""The background worker: ``python -m app.worker`` runs the jobs of ``app/modules/*/jobs.py``.

Run as many as the work needs (``docker compose up --scale worker=3``); they share the queue.
SIGTERM finishes the job in hand, then stops.
"""

from __future__ import annotations

import logging
import signal
import threading

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.logs import configure_logging
from app.db.registry import load_all_models
from app.db.session import SessionLocal
from app.modules.jobs.queue import load_job_handlers, requeue_stale, run_once

log = logging.getLogger("app.worker")


def main() -> None:
    configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
    load_all_models()
    modules = load_job_handlers()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with SessionLocal() as db:
        requeue_stale(db)
    log.info("worker started", extra={"modules_with_jobs": modules})
    while not stop.is_set():
        try:
            worked = run_once(SessionLocal)
        except SQLAlchemyError:
            log.exception("the job queue is unreachable; retrying")
            stop.wait(5)
            continue
        if not worked:
            stop.wait(settings.JOBS_POLL_INTERVAL_S)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
