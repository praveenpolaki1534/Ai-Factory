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
   then one model call over the pairs that may contradict each other in different words, and
   the clarifying questions the requirements raise (:mod:`aifp.agents.contradictions`); neither
   can fail the run;
4a. with ``include_repository`` (Mode B/C, P5): read the project's current commit into the
   AppModel (:mod:`aifp.analysis`), stored as the run's ``source_analysis`` artifact, with its
   summary in ``summary.analysis.repository``. Documents are then optional;
5. record the outcome in ``run.summary["analysis"]`` and wake the orchestrator, which completes
   or fails the run.

Every step is idempotent, so a retried job continues where it stopped: stored prompts and
ingested or extracted documents are skipped. The run fails only when nothing could be analysed:
no usable document, or every model extraction failed and no requirement exists.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import analyst, contradictions
from aifp.analysis import introspection, repository
from aifp.context import ingest as ingestion
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.documents import service as documents
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.knowledge import service as knowledge
from aifp.llm.gateway import LLMGateway
from aifp.migration import compat
from aifp.orchestrator import service as runs
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.service import ANALYZE_JOB
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.requirements import structured, unify
from aifp.workspace.service import WorkspaceError, WorkspaceService

if TYPE_CHECKING:
    from aifp.gates.runner import GateRunner

log = get_logger(__name__)

MAX_DOCUMENTS = 200
INLINE_MAX = 65_536  # task_artifacts.inline_content; larger analyses go to the object store


async def _prepare(
    sessions: async_sessionmaker[AsyncSession], store: ObjectStore, org: UUID, run_id: UUID
) -> tuple[UUID, UUID | None, list[UUID], bool] | None:
    """Store the prompt and select the documents: (project, prompt document, documents, whether
    the repository is analysed too)."""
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
        return (
            run.project_id,
            prompt_document,
            [r[0] for r in rows],
            bool(params.get("include_repository")),
        )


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


async def _repository(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    workspace: WorkspaceService | None,
    org: UUID,
    run_id: UUID,
    project_id: UUID,
    gates: GateRunner | None = None,
) -> dict[str, Any]:
    """The source analysis of the project's current commit (P5, 15 §5.1-5.2): the AppModel read
    statically, and, where a gate runner can install the source in its sandbox, the framework's
    own route listing checked against it (:mod:`aifp.analysis.introspection`)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        commit = await session.scalar(
            text(
                "SELECT v.commit_sha FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": project_id},
        )
        stored = (
            await session.execute(
                text(
                    "SELECT id, metadata FROM task_artifacts WHERE run_id = :r "
                    "AND type = 'source_analysis' ORDER BY created_at DESC LIMIT 1"
                ),
                {"r": run_id},
            )
        ).one_or_none()
    if stored is not None:  # a retried job: the analysis is already stored
        return {"status": "completed", "artifact_id": str(stored[0]), **(stored[1] or {})}
    if workspace is None:
        return {"status": "failed", "problem": "This worker has no workspace to read from."}
    if not commit:
        return {"status": "failed", "problem": "The project has no imported source to analyse."}
    commit = str(commit).strip()
    try:
        result = await repository.analyse_commit(workspace, org, project_id, commit)
    except WorkspaceError as exc:
        log.warning("analysis.repository_unreadable", run_id=str(run_id), error=str(exc))
        return {"status": "failed", "commit": commit, "problem": "The source could not be read."}
    detected = [
        {k: d.get(k) for k in ("stack", "language", "version", "package_manager", "evidence")}
        for d in result["detected"]
    ]
    model = result["app_model"]
    instructions = result.get("instruction_files") or []
    if model is None:
        return {
            "status": "unsupported",
            "commit": commit,
            "files": result["files"],
            "detected": detected,
            "instruction_files": instructions,
            "problem": (
                "No stack the analysis reads was found "
                "(Laravel, ASP.NET Core, Express, Flask, Spring Boot)."
            ),
        }
    summary = {
        "stack": result["stack"],
        "source_stack": model["source"]["stack"],
        "commit": commit,
        "files": result["files"],
        "detected": detected,
        "coverage": model["coverage"],
        "modules": [m["name"] for m in model["modules"]][:50],
        # Files written for AI tools, read by the agents as data only (P5 E5.6).
        "instruction_files": instructions,
    }
    # How each element maps to FastAPI + React (15 §5.3), when the pair has a catalogue.
    matrix = compat.classify(model, str(result["stack"]))
    if matrix is not None:
        summary["compatibility"] = {"pair": matrix["pair"], **matrix["summary"]}
    model["source"]["commit"] = commit
    listing, shots = await _source_session(
        sessions, store, workspace, gates, org, run_id, project_id, commit, model
    )
    summary["introspection"] = introspection.summary(listing)
    summary["screenshots"] = {
        "status": shots["status"],
        "taken": sum(1 for s in shots.get("pages") or [] if s.get("artifact_id")),
    }
    body = json.dumps(
        {
            "detected": detected,
            "stack": result["stack"],
            "commit": commit,
            "instruction_files": instructions,
            "compatibility": matrix,
            "introspection": listing,
            "screenshots": shots,
            "app_model": model,
        },
        separators=(",", ":"),
    )
    # The analysis reports (15 §15) before the source analysis, which marks the step done: a
    # retried job finds them all, and stores only what a crash left out.
    summary["reports"] = await _store_reports(
        sessions, store, org, project_id, run_id, commit, result.get("reports") or {}, listing
    )
    artifact_id = await store_report(sessions, store, org, project_id, run_id, body, summary)
    return {"status": "completed", "artifact_id": str(artifact_id), **summary}


async def _store_reports(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    org: UUID,
    project_id: UUID,
    run_id: UUID,
    commit: str,
    built: dict[str, dict[str, Any]],
    listing: dict[str, Any],
) -> dict[str, str]:
    """Each report of 15 §15 as a ``task_artifacts`` row of its type; returns their IDs by type.
    The API inventory gains the framework's own route listing when the source ran."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        rows = (
            await session.execute(
                text("SELECT type, id FROM task_artifacts WHERE run_id = :r AND type = ANY(:t)"),
                {"r": run_id, "t": list(built)},
            )
        ).all()
    stored = {str(row[0]): str(row[1]) for row in rows}
    for kind, report in built.items():
        if kind in stored:
            continue
        if kind == "api_inventory":
            report = {**report, "runtime_listing": listing}
            if listing.get("status") == "checked":
                report["not_checked"] = []
            else:
                why = listing.get("reason") or "the source did not run"
                report["not_checked"] = [{"what": "the framework's own route listing", "why": why}]
        meta = {"summary": report.get("summary") or {}, "commit": commit}
        stored[kind] = str(
            await store_report(
                sessions, store, org, project_id, run_id,
                json.dumps(report, separators=(",", ":")), meta,
                kind=kind, name=f"{kind.replace('_', '-')}.json",
            )
        )  # fmt: skip
    return stored


def screen_pages(model: dict[str, Any]) -> list[dict[str, str]]:
    """The source's pages a browser can open as they are: every screen whose endpoint is a GET
    without path parameters (a page that shows one record needs data, which an empty database
    does not have)."""
    endpoints = {e["id"]: e for e in model.get("endpoints") or []}
    pages: list[dict[str, str]] = []
    for screen in model.get("screens") or []:
        endpoint = endpoints.get(screen["endpoint_id"]) or {}
        path = str(endpoint.get("path") or "")
        if str(endpoint.get("method")) == "GET" and path.startswith("/") and "{" not in path:
            pages.append({"key": screen["id"], "path": path})
    return pages[:30]


async def _source_session(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    workspace: WorkspaceService,
    gates: GateRunner | None,
    org: UUID,
    run_id: UUID,
    project_id: UUID,
    commit: str,
    model: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The source at ``commit`` run once in its sandbox: its framework's route listing checked
    against ``model`` (15 §5.2), and screenshots of its pages (P6 UI slice 2), each stored as a
    ``screenshot`` artifact. Either part says why it did not happen; neither fails the analysis."""
    pages = screen_pages(model)

    def none(reason: str) -> tuple[dict[str, Any], dict[str, Any]]:
        shots = {"status": "not_taken", "reason": "the source has no page to open" if not pages
                 else reason}  # fmt: skip
        return introspection.not_checked(reason), shots

    if gates is None:
        return none("this worker has no gate runner")
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run_no = await session.scalar(
            text("SELECT run_no FROM execution_runs WHERE id = :r"), {"r": run_id}
        )
    try:
        tree = await workspace.checkout_source(org, project_id, commit, int(run_no or 0))
    except WorkspaceError as exc:
        log.warning("analysis.source_checkout_failed", run_id=str(run_id), error=str(exc))
        return none("the source could not be checked out")
    try:
        ran = await gates.run_source(
            organization_id=org, project_id=project_id, run_id=run_id, workdir=tree,
            introspect=True, pages=pages or None,
        )  # fmt: skip
    except Exception as exc:  # the static analysis stands on its own
        log.warning("analysis.source_session_failed", run_id=str(run_id), error=repr(exc)[:300])
        return none("running the source failed unexpectedly")
    finally:
        await workspace.remove_worktree(org, project_id, tree)
    listing = (
        introspection.coverage(
            model, introspection.listed_routes(ran.routes), ran.tool or "route listing"
        )
        if ran.routes is not None
        else introspection.not_checked(ran.routes_reason or "the routes were not listed")
    )
    if not pages:
        return listing, {"status": "not_taken", "reason": "the source has no page to open"}
    if ran.shots is None:
        return listing, {"status": "not_taken", "reason": ran.shots_reason or "not taken"}
    stored: list[dict[str, Any]] = []
    for shot in ran.shots:
        entry = {k: shot.get(k) for k in ("key", "path", "status", "title", "error",
                                          "console_errors")}  # fmt: skip
        if shot.get("png"):
            meta = {"screen_id": shot.get("key"), "path": shot.get("path"),
                    "status": shot.get("status")}  # fmt: skip
            entry["artifact_id"] = str(
                await store_report(
                    sessions,
                    store,
                    org,
                    project_id,
                    run_id,
                    shot["png"],
                    meta,
                    kind="screenshot",
                    name=f"{shot.get('key')}.png",
                    media_type="image/png",
                )
            )
        stored.append(entry)
    return listing, {"status": "taken", "pages": stored}


async def store_report(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    org: UUID,
    project_id: UUID,
    run_id: UUID,
    body: str | bytes,
    summary: dict[str, Any],
    *,
    kind: str = "source_analysis",
    name: str = "source-analysis.json",
    media_type: str = "application/json",
) -> UUID:
    """A run's report (by default its ``source_analysis``): inline up to :data:`INLINE_MAX`
    characters, else in the object store; ``summary`` is its metadata. Bytes (a screenshot) always
    go to the object store. Used by the analyze run and the migrate run (which also stores its
    ``golden_cases``)."""
    binary = isinstance(body, bytes)
    data = body if isinstance(body, bytes) else body.encode("utf-8")
    artifact_id = uuid7()
    object_key = None
    if binary or len(body) > INLINE_MAX:
        suffix = Path(name).suffix or ".json"
        object_key = project_key(org, project_id, "analysis", f"{artifact_id}{suffix}")
        with tempfile.TemporaryDirectory(prefix="aifp-analysis-out-") as tmp:
            path = Path(tmp) / f"artifact{suffix}"
            path.write_bytes(data)
            await store.put_file(object_key, path, content_type=media_type)
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        await session.execute(
            text(
                "INSERT INTO task_artifacts (id, organization_id, project_id, run_id, type, name, "
                "media_type, inline_content, object_key, size_bytes, sha256, metadata) VALUES "
                "(:id, :org, :p, :run, :kind, :name, :media, :inline, :key, :size, :sha, "
                "CAST(:meta AS jsonb))"
            ),
            {
                "id": artifact_id,
                "org": org,
                "p": project_id,
                "run": run_id,
                "kind": kind,
                "name": name,
                "media": media_type,
                "inline": None if object_key or binary else body,
                "key": object_key,
                "size": len(data),
                "sha": hashlib.sha256(data).digest(),
                "meta": json.dumps(summary),
            },
        )
    return artifact_id


async def analyze(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    gateway: LLMGateway,
    org: UUID,
    run_id: UUID,
    workspace: WorkspaceService | None = None,
    gates: GateRunner | None = None,
) -> dict[str, Any] | None:
    """Run the analysis for one run; returns what was recorded, or None when there is no work."""
    prepared = await _prepare(sessions, store, org, run_id)
    if prepared is None:
        return None
    project_id, prompt_document, selected, include_repository = prepared
    source = (
        await _repository(sessions, store, workspace, org, run_id, project_id, gates)
        if include_repository
        else None
    )
    if source is not None and source.get("commit"):
        # 18 T0: the knowledge base of the analysed commit, queued now so a transformation or a
        # migration finds it ready (it reads any stack, also one without an AppModel).
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            await knowledge.request(session, org, project_id, str(source["commit"]))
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
    reviewed = await contradictions.review(sessions, gateway, org, project_id)
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        totals = await _totals(session, project_id)
        problems: list[str] = []
        source_ok = source is not None and source["status"] == "completed"
        if source is not None and not source_ok and not analysed:
            problems.append(str(source.get("problem") or "The source could not be analysed."))
        elif not selected and source is None:
            problems.append("There is no document to analyse.")
        elif selected and not analysed and totals["requirements"] == 0 and not source_ok:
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
            **reviewed,
            **totals,
            "problems": problems,
            "at": datetime.now(UTC).isoformat(),
        }
        if source is not None:
            outcome["repository"] = source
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
            repository=(source or {}).get("status"),
            stack=(source or {}).get("stack"),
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
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    gates: GateRunner | None = ctx.services.get("gates")
    await analyze(ctx.app_sessions, store, gateway, job.organization_id, run_id, workspace, gates)


HANDLERS: dict[str, Handler] = {ANALYZE_JOB: run_analyze}
