"""The ``analyze`` run (13 §2.9, 03 §8.1 step 4): from inputs to a unified specification.

``run_analyze`` is queued by the orchestrator tick for a run of kind ``analyze`` and does, in
order:

1. store the run's prompt as a project document (``prompt-<n>.md``, a PRD), so its requirements
   trace to a stored input;
2. ingest the selected documents that are not ingested yet (the run's ``document_ids``, or every
   document of the project);
3. extract requirements: deterministically from OpenAPI and SQL chunks, and with the
   requirements analyst (a model) from prose;
4. unify them: duplicates merged, conflicts grouped and resolved by precedence (14 §6.1);
5. record the outcome in ``run.summary["analysis"]`` and wake the orchestrator, which completes
   or fails the run.

Every step is idempotent, so a retried job continues where it stopped: stored prompts and
ingested or extracted documents are skipped. The run fails only when nothing could be analysed:
no usable document, or every model extraction failed and no requirement exists.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import analyst
from aifp.context import ingest as ingestion
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.documents import service as documents
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.gateway import LLMGateway
from aifp.orchestrator import service as runs
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.service import ANALYZE_JOB
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.requirements import structured, unify

log = get_logger(__name__)

MAX_DOCUMENTS = 200


async def _prepare(
    sessions: async_sessionmaker[AsyncSession], store: ObjectStore, org: UUID, run_id: UUID
) -> tuple[UUID, UUID | None, list[UUID]] | None:
    """Store the prompt and select the documents: (project, prompt document, documents)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(
            select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
        )
        if (
            run is None
            or run.kind != "analyze"
            or run.status in TERMINAL_RUN
            or (run.summary or {}).get("analysis")
        ):
            return None
        params = dict(run.params or {})
        prompt_document: UUID | None = None
        prompt = str(params.get("prompt") or "").strip()
        if prompt:
            prompt_document = await documents.store_prompt(
                session,
                organization_id=org,
                project_id=run.project_id,
                prompt=prompt,
                store=store,
                user_id=run.requested_by,
            )
        chosen = params.get("document_ids")
        rows = await session.execute(
            text(
                "SELECT id FROM project_documents WHERE project_id = :p AND deleted_at IS NULL "
                "AND duplicate_of_id IS NULL AND status NOT IN ('failed', 'rejected') "
                "AND (CAST(:ids AS uuid[]) IS NULL OR id = ANY(CAST(:ids AS uuid[]))) "
                "ORDER BY created_at, id LIMIT :n"
            ),
            {
                "p": run.project_id,
                "ids": [*chosen, *([str(prompt_document)] if prompt_document else [])]
                if chosen is not None
                else None,
                "n": MAX_DOCUMENTS,
            },
        )
        return run.project_id, prompt_document, [r[0] for r in rows]


async def _totals(session: AsyncSession, project_id: UUID) -> dict[str, int]:
    row = (
        await session.execute(
            text(
                "SELECT count(*) FILTER (WHERE req_status IN ('draft', 'confirmed')), "
                "count(DISTINCT conflict_group_id) FILTER (WHERE req_status = 'conflicting'), "
                "count(*) FILTER (WHERE ambiguity_notes IS NOT NULL "
                "  AND req_status IN ('draft', 'confirmed')) "
                "FROM project_requirements WHERE project_id = :p"
            ),
            {"p": project_id},
        )
    ).one()
    return {"requirements": int(row[0]), "open_conflicts": int(row[1]), "ambiguities": int(row[2])}


async def analyze(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    gateway: LLMGateway,
    org: UUID,
    run_id: UUID,
) -> dict[str, Any] | None:
    """Run the analysis for one run; returns what was recorded, or None when there is no work."""
    prepared = await _prepare(sessions, store, org, run_id)
    if prepared is None:
        return None
    project_id, prompt_document, selected = prepared
    created = linked = 0
    analysed: list[str] = []
    failures: list[dict[str, str]] = []
    for document_id in selected:
        status = await ingestion.ingest(sessions, store, org, document_id)
        if status != "ingested":
            # Images and other formats without an extractor stay uploaded: nothing to read.
            if status == "failed":
                failures.append({"document_id": str(document_id), "error": "ingestion_failed"})
            continue
        made, joined = await structured.extract(sessions, org, document_id)
        created += made
        linked += joined
        result = await analyst.extract(sessions, gateway, org, document_id)
        if result.get("status") == "failed":
            failures.append(
                {"document_id": str(document_id), "error": str(result.get("error") or "failed")}
            )
            created += int(result.get("created") or 0)
            linked += int(result.get("linked") or 0)
            continue
        analysed.append(str(document_id))
        if not result.get("skipped"):
            created += int(result.get("created") or 0)
            linked += int(result.get("linked") or 0)
    unified = await unify.run(sessions, org, project_id)
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        totals = await _totals(session, project_id)
        problems: list[str] = []
        if not selected:
            problems.append("There is no document to analyse.")
        elif not analysed and totals["requirements"] == 0:
            reasons = sorted({f["error"] for f in failures}) or ["no readable text"]
            problems.append(f"No document could be analysed: {', '.join(reasons)}.")
        outcome: dict[str, Any] = {
            "status": "failed" if problems else "completed",
            "documents": len(selected),
            "analysed": len(analysed),
            "prompt_document_id": str(prompt_document) if prompt_document else None,
            "created": created,
            "linked": linked,
            "failures": failures[:50],
            "unify": unified.summary(),
            **totals,
            "problems": problems,
            "at": datetime.now(UTC).isoformat(),
        }
        run = await session.scalar(
            select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
        )
        if run is None or run.status in TERMINAL_RUN:
            return None
        run.summary = {**(run.summary or {}), "analysis": outcome}
        await runs.emit_run(
            session,
            run,
            "run.analysis_ready",
            status=outcome["status"],
            requirements=totals["requirements"],
            open_conflicts=totals["open_conflicts"],
            ambiguities=totals["ambiguities"],
        )
        await runs.ensure_orchestrator(session, run)
    log.info("analysis.done", run_id=str(run_id), **{k: outcome[k] for k in ("status", "created")})
    return outcome


async def run_analyze(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "run_analyze jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        run_id = UUID(str(job.payload["run_id"]))
    except (KeyError, ValueError) as exc:
        msg = "payload field 'run_id' is missing or not a UUID"
        raise PermanentJobError(msg) from exc
    store: ObjectStore | None = ctx.services.get("object_store")
    gateway: LLMGateway | None = ctx.services.get("llm_gateway")
    if store is None or gateway is None:
        msg = "this worker has no object store or no LLM gateway"
        raise PermanentJobError(msg)
    await analyze(ctx.app_sessions, store, gateway, job.organization_id, run_id)


HANDLERS: dict[str, Handler] = {ANALYZE_JOB: run_analyze}
