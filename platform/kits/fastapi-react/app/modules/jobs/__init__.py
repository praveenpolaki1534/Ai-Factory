"""Background jobs: durable work outside the request, run by ``python -m app.worker``.

Anything slow or failure-prone runs as a job, never inside a request or a FastAPI
``BackgroundTasks``: calls to an AI model or another service, emails, file processing, reports,
imports. A job survives a restart, retries with backoff, and as many workers as needed share the
queue (PostgreSQL ``FOR UPDATE SKIP LOCKED``).

Declare a handler in ``app/modules/<name>/jobs.py`` (found by itself, like routers) and enqueue in
the request's transaction:

    # app/modules/documents/jobs.py
    from app.modules.jobs.queue import job

    @job("documents.extract_text")
    def extract_text(payload: dict, db: Session) -> None:
        document = db.get(Document, uuid.UUID(payload["document_id"]))
        ...                                  # committed by the worker when this returns

    # in the route: the job exists only if the request's transaction commits
    enqueue(db, "documents.extract_text", {"document_id": str(document.id)})
    db.commit()

A handler must be safe to run twice (a retry after a crash); its payload holds ids, not objects.
"""
