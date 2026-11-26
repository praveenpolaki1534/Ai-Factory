"""Stack migration (13 §2.17; 15; P6).

- ``POST /projects/{project_id}/migrate`` (``project:start_run``, ``Idempotency-Key``): starts a
  ``migrate`` run and its ``migration_jobs`` row → ``202`` with the run and
  ``migration_job_id``. The project needs an imported source; the target is FastAPI + React.
  The planning job reads the source into the AppModel, maps it, writes a requirement per
  element and plans the migration without a model; the plan always waits for approval.
  ``ui`` is the person's UI choice (:mod:`aifp.migration.ui`): ``{"mode": "same"}`` (the
  default) rebuilds the source's pages as they are; ``{"mode": "modernize", "layout": <id>}``
  redesigns them in a layout of ``GET /migration/ui-layouts``, with ``preservation`` then
  ``rewrite_ui`` (the backend stays strict).
  ``strategy``: ``complete`` (the default) rebuilds the whole application and checks it at
  the end; ``incremental`` (:mod:`aifp.migration.incremental`, 15 §10) moves it module by
  module: the routing layer and the cut-over runbook are committed with the plan, and each
  module has a cut-over checkpoint that replays its recorded answers before the next starts.
  ``dossier_version``: the approved transformation dossier the migration follows (18 §4.9);
  required once the project has a dossier, and its strategy then decides ``strategy`` and
  what is preserved.
  Not built yet, and answered ``422`` (type ``unsupported``) rather than half done:
  ``schema_and_sample`` data migration, a partial ``scope`` and other target stacks.
- ``GET /migration/ui-layouts`` (any signed-in user): the layouts a modernized UI can take.
- ``GET /projects/{project_id}/migrations`` and ``…/migrations/{migration_job_id}``
  (``project:view``): the jobs with their stage, source stack, mapping summary and modules.
- ``GET …/migrations/{migration_job_id}/app-model``: the AppModel the migration was planned
  from (15 §6), from the run's ``source_analysis`` report.
- ``GET …/migrations/{migration_job_id}/golden-cases``: the golden cases the final
  ``equivalence`` gate replays (15 §5.8), each with the latest replay's verdict.
- ``GET …/migrations/{migration_job_id}/report``: the migration report (15 §12) built from what
  the run recorded, ``progress`` while it runs and ``final`` once it ended, as JSON sections and
  Markdown; ``GET …/reports/{report_id}`` downloads a stored snapshot (the final report the
  worker writes when the run completes).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.runs import IdempotencyKey, RunOut, run_out
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found, problem
from aifp.core.ids import uuid7
from aifp.core.objectstore import ObjectStore
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.migration import golden
from aifp.migration import report as migration_report
from aifp.migration import ui as ui_choice
from aifp.orchestrator import budgets, service
from aifp.projects.service import load_access, require
from aifp.transform import approval as dossier_approval
from aifp.transform import store as dossiers

router = APIRouter(tags=["migrations"])

TARGET = {
    "backend": {"framework": "fastapi", "language": "python"},
    "frontend": {"framework": "react", "language": "typescript"},
    "database": {"engine": "postgresql"},
}
TARGET_LABEL = "FastAPI + React + PostgreSQL"
MAX_CONTENT_BYTES = 16 * 1024 * 1024


class UiChoiceIn(RequestModel):
    mode: Literal["same", "modernize"] = "same"
    layout: str | None = Field(default=None, max_length=40)


class UiLayoutOut(BaseModel):
    id: str
    name: str
    summary: str


class UiLayoutListOut(BaseModel):
    items: list[UiLayoutOut]


class MigrationTargetOut(BaseModel):
    id: str
    label: str
    backend: dict[str, Any] | None
    frontend: dict[str, Any] | None
    database: dict[str, Any] | None


class MigrationTargetListOut(BaseModel):
    items: list[MigrationTargetOut]


class MigrateIn(RequestModel):
    # What the person said the source is; the planning job reads the code and records what it
    # actually is in the job's source_stack.
    source: dict[str, Any] | None = None
    target: dict[str, Any] | None = None
    source_database: str | None = Field(default=None, max_length=40)
    target_database: str | None = Field(default=None, max_length=40)
    strategy: Literal["incremental", "complete"] = "complete"
    scope: Any = "all"
    preservation: Literal["strict", "contract", "rewrite_ui"] = "strict"
    data_migration: Literal["none", "schema_only", "schema_and_sample"] = "none"
    test_requirements: dict[str, Any] = Field(default_factory=dict)
    ui: UiChoiceIn | None = None
    dossier_version: int | None = Field(
        default=None,
        ge=1,
        description="The approved transformation dossier this migration follows: its strategy "
        "sets the preservation, and its known differences reach the equivalence gate. Required "
        "when the project has a dossier (18 §4.9)",
    )


class MigrateRunOut(RunOut):
    migration_job_id: UUID


class MigrationJobOut(BaseModel):
    id: UUID
    run_id: UUID
    run_no: int
    run_status: str
    source_stack: dict[str, Any]
    target_stack: dict[str, Any]
    strategy: str
    preservation: str
    # The UI choice: {"mode": "same"} or {"mode": "modernize", "layout": <id>}.
    ui: dict[str, Any]
    data_migration: str
    stage: str
    mapping_summary: dict[str, Any]
    modules_total: int
    modules_done: int
    app_model_report_id: str | None
    # The golden cases planned (`golden`) and, once the final checkpoint replayed them, the
    # latest result: status, reason and the 15 §5.9 counts.
    equivalence_summary: dict[str, Any]
    error: dict[str, Any] | None
    created_at: datetime
    completed_at: datetime | None


class MigrationJobListOut(BaseModel):
    items: list[MigrationJobOut]


class GoldenVerdictOut(BaseModel):
    equal: bool | None
    status: int | None
    difference: str | None


class GoldenCaseOut(BaseModel):
    case_id: str
    endpoint_id: str
    kind: str
    class_: str = Field(alias="class", serialization_alias="class")
    origin: str
    module: str | None
    statement: str
    request: dict[str, Any]
    expected: dict[str, Any]
    source_refs: list[str]
    # The latest replay's verdict on this case; None before the equivalence gate ran.
    verdict: GoldenVerdictOut | None

    model_config = {"populate_by_name": True}


class GoldenReplayOut(BaseModel):
    status: str
    reason: str | None
    commit_sha: str
    checked_at: datetime


class GoldenCasesOut(BaseModel):
    summary: dict[str, Any]
    replay: GoldenReplayOut | None
    items: list[GoldenCaseOut]


class StoredReportOut(BaseModel):
    id: UUID
    kind: str
    format: str
    created_at: datetime


class MigrationReportOut(BaseModel):
    # `progress` while the run is active, `final` once it ended; built on request from what
    # the run recorded (15 §12). `stored` lists the snapshots kept (the final report).
    kind: Literal["progress", "final"]
    generated_at: datetime
    body: dict[str, Any]
    markdown: str
    stored: list[StoredReportOut]


def _framework(stack: dict[str, Any] | None, part: str) -> str | None:
    value = (stack or {}).get(part)
    return (
        str(value.get("framework")) if isinstance(value, dict) and value.get("framework") else None
    )


def _check(body: MigrateIn) -> None:
    """What P6 builds; anything else is refused with what is missing (never half done)."""
    if _framework(body.target, "backend") not in {None, "fastapi"}:
        raise field_error("target", "The migration target is FastAPI (Python)", "unsupported")
    if _framework(body.target, "frontend") not in {None, "react"}:
        raise field_error("target", "The migration target's frontend is React", "unsupported")
    if body.target_database not in {None, "postgresql"}:
        raise field_error("target_database", "The target database is PostgreSQL", "unsupported")
    modernize = body.ui is not None and body.ui.mode == "modernize"
    if modernize and (body.ui is None or body.ui.layout not in ui_choice.LAYOUTS):
        known = ", ".join(ui_choice.LAYOUTS)
        raise field_error("ui", f"Choose one of the layouts: {known}", "invalid_value")
    if body.preservation == "rewrite_ui" and not modernize:
        raise field_error(
            "preservation", "A redesigned UI needs a layout: ui.mode modernize", "invalid_value"
        )
    if body.data_migration == "schema_and_sample":
        raise field_error(
            "data_migration", "Migrating sample data is not available yet", "unsupported"
        )
    if body.scope != "all":
        raise field_error("scope", "Migrating part of the application is not available yet",
                          "unsupported")  # fmt: skip


async def _dossier(db: DbDep, project_id: UUID, body: MigrateIn) -> dict[str, Any] | None:
    """What the approved dossier asks of this migration, or None for a project that has none.
    A project with a dossier migrates only from its approved version (FR-TRN-12): a study that
    is still being reviewed, or one nobody approved, starts nothing."""
    newest = await dossiers.latest(db, project_id)
    approved = await dossiers.approved(db, project_id)
    if body.dossier_version is None:
        if approved is not None:
            raise field_error(
                "dossier_version",
                f"This project has an approved transformation dossier: start the migration "
                f"from it (dossier_version {approved.version})",
                "required",
            )
        if newest is not None and newest.status in {"draft", "in_review"}:
            raise conflict(
                f"The transformation dossier (v{newest.version}) is not approved yet: submit it "
                "and have it approved before the migration starts",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        return None
    if approved is None or approved.version != body.dossier_version:
        raise field_error(
            "dossier_version",
            "That is not the project's approved transformation dossier"
            + (f" (v{approved.version} is)" if approved is not None else ""),
            "invalid_value",
        )
    return dossier_approval.migration(approved, await dossiers.items(db, approved.id))


@router.post(
    "/projects/{project_id}/migrate",
    response_model=MigrateRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_migration(
    project_id: UUID,
    body: MigrateIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKey = None,
) -> MigrateRunOut:
    _check(body)
    ui = ui_choice.choice(body.ui.model_dump() if body.ui is not None else None)
    preservation = "rewrite_ui" if ui["mode"] == "modernize" else body.preservation
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        imported = await db.scalar(
            text(
                "SELECT count(*) FROM project_sources WHERE project_id = :p AND status = 'imported'"
            ),
            {"p": project_id},
        )
        if not imported:
            raise conflict(
                "Import the application's source first", ProblemCode.INVALID_STATE_TRANSITION
            )
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        followed = await _dossier(db, project_id, body)
        if followed is not None:
            # The approved strategy decides how much is preserved. A strategy that redesigns
            # the UI needs the layout the person chose; without one the UI stays as it is.
            if followed["ui_mode"] == "modernize" and ui["mode"] != "modernize":
                raise field_error(
                    "ui", "The approved strategy modernizes the UI: choose a layout "
                    "(ui.mode modernize)", "invalid_value",
                )  # fmt: skip
            if followed["ui_mode"] == "same" and ui["mode"] == "modernize":
                raise field_error(
                    "ui", "The approved strategy keeps the UI as it is", "invalid_value"
                )
            if followed["ui_mode"] == "same":
                preservation = "strict"  # what a strategy that keeps the UI preserves
        # The approved strategy also decides how the application moves: at once, or module
        # by module behind a routing layer (15 §10).
        strategy = str(followed["strategy"]) if followed is not None else body.strategy
        params = {
            "migration": {
                "strategy": strategy,
                "preservation": preservation,
                "ui": ui,
                "data_migration": body.data_migration,
                "scope": "all",
            }
        }
        if followed is not None:
            params["migration"]["dossier"] = followed["dossier"]
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="migrate",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        await db.execute(
            text(
                "INSERT INTO migration_jobs (id, organization_id, project_id, run_id, "
                "source_stack, target_stack, source_database, target_database, strategy, "
                "preservation, data_migration, test_requirements, created_by) VALUES (:id, :o, "
                ":p, :run, CAST(:source AS jsonb), CAST(:target AS jsonb), :sdb, 'postgresql', "
                ":strategy, :preservation, :data, CAST(:tests AS jsonb), :u) "
                "ON CONFLICT (run_id) DO NOTHING"
            ),
            {
                "id": uuid7(),
                "o": access.project.organization_id,
                "p": project_id,
                "run": run.id,
                "source": json.dumps({"declared": body.source or {}}),
                "target": json.dumps(TARGET),
                "sdb": body.source_database,
                "strategy": strategy,
                "preservation": preservation,
                "data": body.data_migration,
                "tests": json.dumps(body.test_requirements),
                "u": principal.user_id,
            },
        )
        job_id = await db.scalar(
            text("SELECT id FROM migration_jobs WHERE run_id = :r"), {"r": run.id}
        )
        await audit.record(
            db,
            action="migration.start",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="migration_job",
            target_id=job_id,
            details={"run_no": run.run_no, "strategy": strategy,
                     "preservation": preservation, "ui": ui},
        )  # fmt: skip
        out = await run_out(db, run)
    return MigrateRunOut(**out.model_dump(), migration_job_id=job_id)


@router.get("/migration/ui-layouts", response_model=UiLayoutListOut)
async def ui_layouts(principal: PrincipalDep) -> UiLayoutListOut:
    """The layouts a modernized UI can take (:mod:`aifp.migration.ui`)."""
    return UiLayoutListOut(items=[UiLayoutOut(**x) for x in ui_choice.catalog()])


@router.get("/migration/targets", response_model=MigrationTargetListOut)
async def migration_targets(principal: PrincipalDep) -> MigrationTargetListOut:
    """The stacks a migration can be built to (18 T0): what :func:`_check` accepts. A stack
    outside this list can be recommended by a transformation, never built here."""
    return MigrationTargetListOut(
        items=[MigrationTargetOut(id="fastapi-react", label=TARGET_LABEL, **TARGET)]
    )


_JOB_COLUMNS = (
    "j.id, j.run_id, r.run_no, r.status AS run_status, j.source_stack, j.target_stack, "
    "j.strategy, j.preservation, r.params -> 'migration' -> 'ui' AS ui, j.data_migration, "
    "j.stage, j.mapping_summary, j.modules_total, "
    "j.modules_done, j.app_model_artifact_id, j.equivalence_summary, j.error, j.created_at, "
    "j.completed_at"
)


def _job(row: Any) -> MigrationJobOut:
    return MigrationJobOut(
        id=row.id,
        run_id=row.run_id,
        run_no=row.run_no,
        run_status=row.run_status,
        source_stack=row.source_stack or {},
        target_stack=row.target_stack or {},
        strategy=row.strategy,
        preservation=row.preservation,
        ui=row.ui or {"mode": "same"},
        data_migration=row.data_migration,
        stage=row.stage,
        mapping_summary=row.mapping_summary or {},
        modules_total=row.modules_total,
        modules_done=row.modules_done,
        app_model_report_id=f"ta_{row.app_model_artifact_id}"
        if row.app_model_artifact_id
        else None,
        equivalence_summary=row.equivalence_summary or {},
        error=row.error,
        created_at=row.created_at,
        completed_at=row.completed_at,
    )


@router.get("/projects/{project_id}/migrations", response_model=MigrationJobListOut)
async def list_migrations(
    project_id: UUID, db: DbDep, principal: PrincipalDep
) -> MigrationJobListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        rows = (
            await db.execute(
                text(
                    f"SELECT {_JOB_COLUMNS} FROM migration_jobs j "  # noqa: S608 - fixed columns
                    "JOIN execution_runs r ON r.id = j.run_id WHERE j.project_id = :p "
                    "ORDER BY j.created_at DESC LIMIT 50"
                ),
                {"p": project_id},
            )
        ).all()
    return MigrationJobListOut(items=[_job(r) for r in rows])


async def _get(db: DbDep, project_id: UUID, job_id: UUID) -> Any:
    row = (
        await db.execute(
            text(
                f"SELECT {_JOB_COLUMNS} FROM migration_jobs j "  # noqa: S608 - fixed columns
                "JOIN execution_runs r ON r.id = j.run_id WHERE j.project_id = :p AND j.id = :id"
            ),
            {"p": project_id, "id": job_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return row


@router.get("/projects/{project_id}/migrations/{migration_job_id}", response_model=MigrationJobOut)
async def get_migration(
    project_id: UUID, migration_job_id: UUID, db: DbDep, principal: PrincipalDep
) -> MigrationJobOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return _job(await _get(db, project_id, migration_job_id))


@router.get("/projects/{project_id}/migrations/{migration_job_id}/app-model")
async def get_app_model(
    project_id: UUID, migration_job_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> dict[str, Any]:
    """The AppModel the migration was planned from (15 §6)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        job = await _get(db, project_id, migration_job_id)
        if job.app_model_artifact_id is None:
            raise conflict("The migration has not read the source yet",
                           ProblemCode.INVALID_STATE_TRANSITION)  # fmt: skip
        artifact = (
            await db.execute(
                text(
                    "SELECT inline_content, object_key, size_bytes FROM task_artifacts "
                    "WHERE id = :id AND project_id = :p"
                ),
                {"id": job.app_model_artifact_id, "p": project_id},
            )
        ).one()
    if artifact.inline_content is not None:
        body = str(artifact.inline_content)
    else:
        if artifact.size_bytes > MAX_CONTENT_BYTES:
            raise problem(ProblemCode.PAYLOAD_TOO_LARGE, 413, "The AppModel is too large")
        store: ObjectStore = request.app.state.object_store
        body = (await store.read_head(artifact.object_key, MAX_CONTENT_BYTES)).decode("utf-8")
    model: dict[str, Any] = json.loads(body)["app_model"]
    return model


@router.get(
    "/projects/{project_id}/migrations/{migration_job_id}/golden-cases",
    response_model=GoldenCasesOut,
    response_model_by_alias=True,
)
async def get_golden_cases(
    project_id: UUID, migration_job_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> GoldenCasesOut:
    """The migration's golden cases (15 §5.8), each with the latest replay's verdict (15 §5.9)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        job = await _get(db, project_id, migration_job_id)
        artifact = (
            await db.execute(
                text(
                    "SELECT inline_content, object_key, size_bytes, metadata FROM task_artifacts "
                    "WHERE run_id = :r AND project_id = :p AND type = 'golden_cases' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"r": job.run_id, "p": project_id},
            )
        ).one_or_none()
        if artifact is None:
            raise conflict("The migration has not planned its golden cases yet",
                           ProblemCode.INVALID_STATE_TRANSITION)  # fmt: skip
        gate = (
            await db.execute(
                text(
                    "SELECT status, result, commit_sha, created_at FROM quality_gate_results "
                    "WHERE run_id = :r AND gate_type = 'equivalence' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"r": job.run_id},
            )
        ).one_or_none()
    if artifact.inline_content is not None:
        content = str(artifact.inline_content)
    else:
        if artifact.size_bytes > MAX_CONTENT_BYTES:
            raise problem(ProblemCode.PAYLOAD_TOO_LARGE, 413, "The golden cases are too large")
        store: ObjectStore = request.app.state.object_store
        content = (await store.read_head(artifact.object_key, MAX_CONTENT_BYTES)).decode("utf-8")
    verdicts: dict[str, GoldenVerdictOut] = {}
    replay = None
    if gate is not None:
        result = gate.result or {}
        for entry in (result.get("metrics") or {}).get("cases") or []:
            verdicts[str(entry.get("case_id"))] = GoldenVerdictOut(
                equal=entry.get("equal"),
                status=entry.get("status"),
                difference=entry.get("difference"),
            )
        replay = GoldenReplayOut(
            status=gate.status,
            reason=result.get("reason"),
            commit_sha=gate.commit_sha,
            checked_at=gate.created_at,
        )
    items = [
        GoldenCaseOut(
            case_id=c["case_id"],
            endpoint_id=c["endpoint_id"],
            kind=c["kind"],
            class_=c["class"],
            origin=c.get("origin", "static"),
            module=c.get("module"),
            statement=c["statement"],
            request=c["request"],
            expected=c["expected"],
            source_refs=c.get("source_refs") or [],
            verdict=verdicts.get(c["case_id"]),
        )
        for c in golden.from_jsonl(content)
    ]
    return GoldenCasesOut(summary=artifact.metadata or {}, replay=replay, items=items)


@router.get(
    "/projects/{project_id}/migrations/{migration_job_id}/report",
    response_model=MigrationReportOut,
)
async def get_report(
    project_id: UUID, migration_job_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> MigrationReportOut:
    """The migration report (15 §12) as it stands: JSON sections and Markdown."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        await _get(db, project_id, migration_job_id)
        inputs = await migration_report.gather(db, migration_job_id, request.app.state.object_store)
        stored = (
            await db.execute(
                text(
                    "SELECT id, kind, format, created_at FROM migration_reports "
                    "WHERE migration_job_id = :j ORDER BY created_at DESC, format"
                ),
                {"j": migration_job_id},
            )
        ).all()
    if inputs is None:
        raise not_found()
    body, markdown = migration_report.build(inputs)
    return MigrationReportOut(
        kind=body["kind"],
        generated_at=inputs.generated_at,
        body=body,
        markdown=markdown,
        stored=[
            StoredReportOut(id=r.id, kind=r.kind, format=r.format, created_at=r.created_at)
            for r in stored
        ],
    )


@router.get(
    "/projects/{project_id}/migrations/{migration_job_id}/reports/{report_id}",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}, "application/json": {}}}},
)
async def download_report(
    project_id: UUID,
    migration_job_id: UUID,
    report_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
) -> Response:
    """A stored report snapshot, as the file it was written as."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    "SELECT kind, format, object_key FROM migration_reports WHERE id = :id "
                    "AND migration_job_id = :j AND project_id = :p"
                ),
                {"id": report_id, "j": migration_job_id, "p": project_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    store: ObjectStore = request.app.state.object_store
    content = await store.read_head(row.object_key, MAX_CONTENT_BYTES)
    media = "text/markdown" if row.format == "md" else "application/json"
    name = f"migration-report-{row.kind}.{row.format}"
    return Response(
        content=content,
        media_type=f"{media}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
