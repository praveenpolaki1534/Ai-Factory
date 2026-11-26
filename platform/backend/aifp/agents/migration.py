"""Planning a ``migrate`` run (15 §4 stages 1-4; P6): without a model call.

The plan job (:func:`aifp.agents.planner.run_plan`) hands a ``migrate`` run here:

1. **Analyse** the project's current commit into the AppModel (:mod:`aifp.analysis`) and map
   it to FastAPI + React (:mod:`aifp.migration.compat`). A stack without an extractor, or a
   mapping that leaves elements unclassified, fails planning with the reason (stage 3 needs 0
   unclassified elements).
2. **Store** the analysis as the run's ``source_analysis`` report.
3. **Requirements:** one confirmed requirement per element (:func:`aifp.migration.plan.
   requirements`), marked with the element id in its ``source_refs``; a retried job finds them
   and does not add them twice.
4. **Golden cases** (:mod:`aifp.migration.golden`): built from the AppModel, then sent to the
   source application running in its sandbox on a checkout of the imported commit, where its
   stack can run (:meth:`GateRunner.record_source`, :mod:`aifp.migration.recording`); what it
   answers becomes each case's expectation. Stored as the run's ``golden_cases`` artifact, which
   the final ``equivalence`` gate replays, and committed for the tasks to read. A recording that
   cannot happen leaves the static cases, with the reason in the job's equivalence summary.
5. **The run branch:** the application moves to ``source/`` and the migration's documents are
   committed under ``docs/migration/`` (:meth:`WorkspaceService.prepare_migration`).
6. **The plan** (:func:`aifp.migration.plan.build`), validated with code reviews and the
   roles' write scopes, goes the way of every plan (:func:`aifp.agents.planner.apply_plan`):
   tasks, the final checkpoint, the estimate, and the approval a migration always needs.
7. The ``migration_jobs`` row records the source stack, the mapping summary, the modules, the
   analysis report and the golden cases planned.

When the run completes, the ``migration_report`` job (:func:`write_report`) stores the final
report (15 §12, :mod:`aifp.migration.report`) as Markdown and JSON.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import analysis as analysis_run
from aifp.analysis import introspection, repository
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.gates.runner import SourceRun
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.migration import compat, dataload, golden, incremental, recording, snapshot
from aifp.migration import plan as migration_plan
from aifp.migration import report as migration_report
from aifp.migration import ui as ui_choice
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import PlanRejectedError, ValidatedPlan, validate
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.requirements import service as requirements
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)


async def _run(session: AsyncSession, run_id: UUID) -> ExecutionRun | None:
    run: ExecutionRun | None = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
    )
    return run


async def _job_row(session: AsyncSession, run_id: UUID) -> Any:
    return (
        await session.execute(
            text("SELECT id, preservation, strategy FROM migration_jobs WHERE run_id = :r"),
            {"r": run_id},
        )
    ).one_or_none()


async def _requirement_keys(
    sessions: async_sessionmaker[AsyncSession],
    org: UUID,
    project_id: UUID,
    specs: list[migration_plan.RequirementSpec],
) -> dict[str, str]:
    """Element id -> requirement key, creating the requirements that do not exist yet."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        rows = (
            await session.execute(
                text(
                    "SELECT req_key, source_refs FROM project_requirements WHERE project_id = :p "
                    "AND source_refs @> CAST(:code AS jsonb)"
                ),
                {"p": project_id, "code": json.dumps([{"kind": "code"}])},
            )
        ).all()
        keys: dict[str, str] = {}
        for req_key, refs in rows:
            for ref in refs or []:
                if ref.get("kind") == "code" and ref.get("element"):
                    keys.setdefault(str(ref["element"]), str(req_key))
        for spec in specs:
            if spec.element_id in keys:
                continue
            refs = spec.source_refs or []
            if not any(r.get("element") == spec.element_id for r in refs):
                refs = [{"kind": "code", "element": spec.element_id, "quote": spec.element_id},
                        *refs]  # fmt: skip
            created = await requirements.create(
                session,
                organization_id=org,
                project_id=project_id,
                kind="functional",
                title=spec.title,
                description=spec.description,
                priority=spec.priority,
                created_by="system",
                source_refs=refs,
                module_key=spec.module_key,
            )
            # What the source application does is not a draft: it is the specification.
            await session.execute(
                text("UPDATE project_requirements SET req_status = 'confirmed' WHERE id = :id"),
                {"id": created.id},
            )
            keys[spec.element_id] = created.req_key
    return keys


def _screen_documents(
    pictures: list[dict[str, Any]], documents: dict[str, str | bytes]
) -> dict[str, dict[str, str]]:
    """The source's pages as a browser showed them, as documents of the run branch: a PNG and
    its measured outline (JSON) per screen under ``docs/migration/screens/``, and for the plan
    their paths with the measured summary (:func:`aifp.migration.ui.measured`)."""
    shots: dict[str, dict[str, str]] = {}
    for picture in pictures:
        key = str(picture.get("key") or "")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", key):
            continue
        png, outline = f"{ui_choice.SCREENS_DIR}/{key}.png", f"{ui_choice.SCREENS_DIR}/{key}.json"
        documents[png] = picture["png"]
        documents[outline] = json.dumps(
            {"screen_id": key, "path": picture.get("path"), "status": picture.get("status"),
             "title": picture.get("title"), "outline": picture.get("outline") or []},
            indent=2,
        )  # fmt: skip
        shots[key] = {
            "png": png,
            "json": outline,
            "measured": ui_choice.measured(picture.get("outline") or []),
        }
    return shots


async def _run_source(
    ctx: JobContext,
    workspace: WorkspaceService,
    org: UUID,
    project_id: UUID,
    run_id: UUID,
    run_no: int,
    commit: str,
    model: dict[str, Any],
    cases: list[dict[str, Any]],
    pictures: list[dict[str, Any]] | None = None,
    seed: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """The source application run once in its sandbox (:meth:`GateRunner.run_source`): the
    static cases with what it answered (15 §5.8) and how the recording went, and its framework's
    route listing checked against the AppModel (15 §5.2). Running the source is evidence, never a
    reason to stop planning by itself: whatever goes wrong leaves the static cases and an
    unchecked listing, with the reasons."""
    gates = ctx.services.get("gates")
    if gates is None:
        reason = "this worker has no gate runner"
        return (
            cases,
            {"status": "not_recorded", "reason": reason},
            introspection.not_checked(reason),
        )
    try:
        tree = await workspace.checkout_source(org, project_id, commit, run_no)
    except WorkspaceError as exc:
        log.warning("migration.source_checkout_failed", run_id=str(run_id), error=str(exc))
        reason = "the source could not be checked out"
        return (
            cases,
            {"status": "not_recorded", "reason": reason},
            introspection.not_checked(reason),
        )
    try:
        ran = await gates.run_source(
            organization_id=org, project_id=project_id, run_id=run_id, workdir=tree,
            cases=cases, introspect=True, pages=analysis_run.screen_pages(model) or None,
            seed=seed is not None,
            seeded_cases=lambda tables: golden.seeded(model, tables),
            effect_tables=dataload.entity_tables(model),
        )  # fmt: skip
        if seed is not None:
            # The source's own seed data, read back after the recording (P6 slice 8).
            seed["tables"], seed["reason"] = ran.snapshot, ran.snapshot_reason
        if pictures is not None:
            # The source's pages as a browser showed them, for the UI tasks (P6 UI slice 3).
            pictures.extend(s for s in ran.shots or [] if s.get("png"))
    except Exception as exc:  # see the docstring: running the source never stops planning
        log.warning("migration.source_failed", run_id=str(run_id), error=repr(exc)[:300])
        ran = SourceRun(reason="the source failed unexpectedly",
                        routes_reason="the source failed unexpectedly")  # fmt: skip
    finally:
        await workspace.remove_worktree(org, project_id, tree)
    listing = introspection.not_checked(ran.routes_reason or "the routes were not listed")
    if ran.routes is not None:
        listing = introspection.coverage(
            model, introspection.listed_routes(ran.routes), ran.tool or "route listing"
        )
    if ran.answers is None:
        log.info("migration.not_recorded", run_id=str(run_id), reason=ran.reason)
        return cases, {"status": "not_recorded", "reason": ran.reason}, listing
    # Recorded on the seeded source when it was seeded (P6 slice 10): every case carries the
    # snapshot's id, and the cases only seed data can answer join the static ones.
    snapshot_id = snapshot.snapshot_id(ran.snapshot) if ran.snapshot is not None else None
    merged, summary = recording.merge(
        [*cases, *ran.seeded_cases], ran.answers, snapshot_id or recording.SNAPSHOT
    )
    if summary["source_errors"] and ran.source_log:
        summary["source_log"] = ran.source_log  # why the source failed, as it said
    log.info("migration.recorded", run_id=str(run_id), recorded=summary["recorded"],
             disagreed=len(summary["disagreed"]))  # fmt: skip
    return merged, {"status": "recorded", **summary}, listing


async def plan_migration(ctx: JobContext, org: UUID, run_id: UUID) -> None:
    from aifp.agents.planner import apply_plan, role_scopes

    sessions = ctx.app_sessions
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    store: ObjectStore | None = ctx.services.get("object_store")
    if workspace is None or store is None:
        msg = "this worker has no workspace or object store"
        raise PermanentJobError(msg)

    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await _run(session, run_id)
        if run is None or run.kind != "migrate" or run.status in TERMINAL_RUN:
            return
        if run.plan_version != 0:
            return  # planned by an earlier delivery of this job
        project_id, run_no = run.project_id, run.run_no
        ui = ((run.params or {}).get("migration") or {}).get("ui")  # the person's UI choice
        row = await _job_row(session, run_id)
        commit = await session.scalar(
            text(
                "SELECT v.commit_sha FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": project_id},
        )
    preservation = str(row.preservation) if row is not None else "strict"
    gradual = row is not None and str(row.strategy) == "incremental"

    async def fail(problems: list[str]) -> None:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            run = await _run(session, run_id)
            if run is not None:
                await apply_plan(session, run, None, problems)
            await session.execute(
                text("UPDATE migration_jobs SET error = CAST(:e AS jsonb) WHERE run_id = :r"),
                {"r": run_id, "e": json.dumps({"problems": problems[:20]})},
            )

    if not commit:
        await fail(["The project has no imported source to migrate."])
        return
    commit = str(commit).strip()
    try:
        result = await repository.analyse_commit(workspace, org, project_id, commit)
    except WorkspaceError as exc:
        log.warning("migration.unreadable", run_id=str(run_id), error=str(exc))
        await fail(["The source could not be read."])
        return
    model = result["app_model"]
    stack = str(result["stack"] or "")
    if model is None:
        await fail(
            [
                "No stack the migration reads was found "
                "(Laravel, ASP.NET Core, Express, Flask, Spring Boot)."
            ]
        )
        return
    matrix = compat.classify(model, stack)
    if matrix is None:
        await fail([f"There is no mapping from {stack} to FastAPI + React yet."])
        return
    if not matrix["summary"]["complete"]:
        unclassified = ", ".join(matrix["summary"]["unclassified"][:20])
        await fail([f"Elements without a mapping rule (stage 3 needs none): {unclassified}."])
        return
    model["source"]["commit"] = commit
    # The source, run once: its answers to the golden cases, and its framework's own routes.
    pictures: list[dict[str, Any]] = []
    seed: dict[str, Any] = {"tables": None, "reason": "the source was not run"}
    cases, recorded, listing = await _run_source(
        ctx, workspace, org, project_id, run_id, run_no, commit, model, golden.cases(model),
        pictures, seed,
    )  # fmt: skip
    seed_summary = snapshot.summary(seed["tables"], seed["reason"])
    summary = {
        "stack": stack,
        "source_stack": model["source"]["stack"],
        "commit": commit,
        "coverage": model["coverage"],
        "compatibility": {"pair": matrix["pair"], **matrix["summary"]},
        "introspection": introspection.summary(listing),
        "seed": seed_summary,
    }
    body = json.dumps(
        {"detected": result["detected"], "stack": stack, "commit": commit,
         "instruction_files": result.get("instruction_files") or [], "compatibility": matrix,
         "introspection": listing, "app_model": model},
        separators=(",", ":"),
    )  # fmt: skip
    artifact_id = await analysis_run.store_report(
        sessions, store, org, project_id, run_id, body, summary
    )
    if listing.get("missing"):
        # 15 §5.2: a route the framework registers that the AppModel lacks would be left out
        # of the migration without anyone noticing.
        routes = ", ".join(f"{r['method']} {r['path']}" for r in listing["missing"][:20])
        await fail([f"The application registers routes the analysis did not read ({routes}); "
                    "the migration would leave them out."])  # fmt: skip
        return
    keys = await _requirement_keys(
        sessions, org, project_id, migration_plan.requirements(model, matrix)
    )
    # The oracle the `equivalence` gate replays is the platform's copy; the tasks read the one
    # committed under docs/migration/.
    golden_summary = {**golden.summary(cases), "recording": recorded}
    if seed["tables"] is not None:
        # The seed data a migration verifies itself on (15 §5.6); a run artifact only.
        await analysis_run.store_report(
            sessions, store, org, project_id, run_id, snapshot.to_json(seed["tables"]),
            # the tables the target is loaded with: the entities' (P6 slice 9)
            {**seed_summary, "entity_tables": dataload.entity_tables(model)},
            kind=snapshot.ARTIFACT_KIND, name=snapshot.ARTIFACT_NAME,
        )  # fmt: skip
    await analysis_run.store_report(
        sessions, store, org, project_id, run_id, golden.to_jsonl(cases), golden_summary,
        kind="golden_cases", name="golden-cases.jsonl", media_type="application/x-ndjson",
    )  # fmt: skip
    documents: dict[str, str | bytes] = dict(migration_plan.documents(model, matrix, stack))
    documents[f"{migration_plan.DOCS}/golden_cases.jsonl"] = golden.to_jsonl(cases)
    cutover = incremental.cutover_order(model) if gradual else None
    if cutover:
        # The routing layer and the cut-over runbook, generated with the plan (15 §10).
        documents.update(
            incremental.routing_documents(model, migration_plan.STACK_NAMES.get(stack, stack))
        )
    shots = _screen_documents(pictures, documents)
    try:
        await workspace.prepare_migration(
            org,
            project_id,
            run_no,
            {k: v if isinstance(v, bytes) else v.encode("utf-8") for k, v in documents.items()},
        )
    except WorkspaceError as exc:
        log.warning("migration.prepare_failed", run_id=str(run_id), error=str(exc))
        await fail(["The run branch could not be prepared for the migration."])
        return
    raw = migration_plan.build(
        model, matrix, keys, source_stack=stack, preservation=preservation, ui=ui, shots=shots,
        cutover=cutover,
    )  # fmt: skip
    validated: ValidatedPlan | None
    try:
        validated, problems = validate(raw, reviews=True, write_scopes=role_scopes()), []
    except PlanRejectedError as exc:
        validated, problems = None, [f"the migration plan is invalid: {p}" for p in exc.problems]
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await _run(session, run_id)
        if run is None:
            return
        # The job first: the plan's approval shows how its golden cases were made.
        await session.execute(
            text(
                "UPDATE migration_jobs SET source_stack = CAST(:source AS jsonb), stage = "
                "'planning', app_model_artifact_id = :artifact, app_model_revision = 1, "
                "mapping_summary = CAST(:mapping AS jsonb), modules_total = :modules, "
                "equivalence_summary = CAST(:golden AS jsonb) WHERE run_id = :r"
            ),
            {
                "r": run_id,
                "source": json.dumps({"backend": model["source"]["stack"]}),
                "artifact": artifact_id,
                "mapping": json.dumps(
                    {
                        "pair": matrix["pair"],
                        **matrix["summary"],
                        **({"cutover": incremental.summary(model)} if cutover else {}),
                    }
                ),
                "modules": len(model.get("modules") or []),
                "golden": json.dumps({"status": "planned", "golden": golden_summary}),
            },
        )
        await apply_plan(session, run, validated, problems)
    log.info("migration.planned", run_id=str(run_id), requirements=len(keys),
             tasks=len(validated.tasks) if validated else 0)  # fmt: skip


async def store_report(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    org: UUID,
    migration_job_id: UUID,
    kind: str = "final",
) -> UUID | None:
    """The migration report (15 §12) as Markdown and JSON in the object store, one
    ``migration_reports`` row per format; returns the report's id. A ``final`` report is
    written once."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        if kind == "final" and await session.scalar(
            text(
                "SELECT 1 FROM migration_reports WHERE migration_job_id = :j AND kind = 'final' "
                "LIMIT 1"
            ),
            {"j": migration_job_id},
        ):
            return None
        inputs = await migration_report.gather(session, migration_job_id, store)
    if inputs is None:
        return None
    body, markdown = migration_report.build(inputs)
    project_id = inputs.job["project_id"]
    report_id = uuid7()
    rows = []
    with tempfile.TemporaryDirectory(prefix="aifp-migration-report-") as tmp:
        for fmt, content, media in (
            ("md", markdown, "text/markdown"),
            ("json", json.dumps(body, indent=1, default=str), "application/json"),
        ):
            key = project_key(org, project_id, "migration", f"{report_id}.{fmt}")
            path = Path(tmp) / f"report.{fmt}"
            path.write_text(content, encoding="utf-8")
            await store.put_file(key, path, content_type=media)
            rows.append((fmt, key))
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        for fmt, key in rows:
            await session.execute(
                text(
                    "INSERT INTO migration_reports (id, organization_id, project_id, "
                    "migration_job_id, kind, format, object_key, summary) VALUES (:id, :org, :p, "
                    ":j, :kind, :fmt, :key, CAST(:summary AS jsonb))"
                ),
                {
                    "id": report_id if fmt == "md" else uuid7(),
                    "org": org,
                    "p": project_id,
                    "j": migration_job_id,
                    "kind": kind,
                    "fmt": fmt,
                    "key": key,
                    "summary": json.dumps(
                        {**body["summary"], "report_id": str(report_id)}, default=str
                    ),
                },
            )
    log.info("migration.report_stored", migration_job_id=str(migration_job_id), kind=kind)
    return report_id


async def write_report(job: Job, ctx: JobContext) -> None:
    """``migration_report``: the final report of a migration whose run completed."""
    store: ObjectStore | None = ctx.services.get("object_store")
    if job.organization_id is None or store is None:
        msg = "migration_report jobs are organization-scoped and need the object store"
        raise PermanentJobError(msg)
    await store_report(
        ctx.app_sessions,
        store,
        job.organization_id,
        UUID(str(job.payload["migration_job_id"])),
        str(job.payload.get("kind", "final")),
    )


HANDLERS: dict[str, Handler] = {migration_report.REPORT_JOB: write_report}
