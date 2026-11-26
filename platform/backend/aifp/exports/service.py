"""Export jobs: request, read, and the worker job that builds the ZIP (13 §2.23, 09 SC-44).

An export is always of a checkpoint (``project_versions``): a commit the gates validated, with a
tag. ``version_id: null`` means the project's current checkpoint; exporting an unvalidated head is
not offered. The worker reads the commit's tree from the workspace, applies ``rules.plan`` and
either stores a ZIP (with ``SECURITY_REPORT.md``) or fails the job with the paths that hold
secrets. Nothing outside the commit is read: no environment secrets, credentials or ledger rows
(05 §4.8).

A maintainer may override the findings of a blocked export with a justification (09 SC-44
point 3, ``project:override_export_finding``, audited): a new export of the same checkpoint and
options, whose ``options.override`` names each file by the SHA-256 of the content reviewed. An
export blocked by an issued credential (a private key, a provider's key or token) has no
override.

With ``include_delivery`` the ZIP also carries a ``delivery/`` folder
(:mod:`aifp.exports.delivery`):
the phase demo and the readiness report of the run that produced the checkpoint, within the
export's size limits.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.core.ids import uuid7
from aifp.core.objectstore import ObjectStore, ObjectStoreError, project_key
from aifp.events.service import emit
from aifp.exports import delivery, rules, testreport
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.projects.service import ProjectAccess, require
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

EXPORT_JOB = "export_build"
# The export-rebuild check of a source ZIP (FR-DEL-02): a job of the orchestrator's layer
# (aifp.orchestrator.rebuild), which may run gates; queued here by its name.
REBUILD_JOB = "export_rebuild"
DOWNLOAD_TTL = timedelta(hours=24)
MAX_TOTAL_BYTES = 512 * 1024 * 1024
# P9 slice 5: the documentation and the test reports of a checkpoint, as separate downloads.
SUPPORTED_KINDS = frozenset({"source_zip", "docs_zip", "test_reports"})
# The boolean options of an export; ``options.override`` holds a maintainer's override.
OPTION_KEYS = frozenset(f.name for f in fields(rules.Options))
_COLUMNS = (
    "e.id, e.kind, e.status, e.version_id, v.version_no, v.commit_sha, e.options, e.object_key, "
    "e.size_bytes, e.sha256, e.secret_scan, e.error, e.download_expires_at, e.requested_by, "
    "e.created_at, e.completed_at, e.rebuild"
)
_FROM = "FROM export_jobs e JOIN project_versions v ON v.id = e.version_id "


@dataclass(frozen=True, slots=True)
class ExportRow:
    id: UUID
    kind: str
    status: str
    version_id: UUID
    version_no: int
    commit_sha: str
    options: dict[str, Any]
    object_key: str | None
    size_bytes: int | None
    sha256: bytes | None
    secret_scan: dict[str, Any] | None
    error: dict[str, Any] | None
    download_expires_at: datetime | None
    requested_by: UUID | None
    created_at: datetime
    completed_at: datetime | None
    rebuild: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class OverrideRequest:
    """A maintainer's override of the findings of a blocked export."""

    export_id: UUID
    justification: str


def _row(row: Any) -> ExportRow:
    return ExportRow(
        id=row.id,
        kind=row.kind,
        status=row.status,
        version_id=row.version_id,
        version_no=row.version_no,
        commit_sha=row.commit_sha,
        options=row.options,
        object_key=row.object_key,
        size_bytes=row.size_bytes,
        sha256=bytes(row.sha256) if row.sha256 is not None else None,
        secret_scan=row.secret_scan,
        error=row.error,
        download_expires_at=row.download_expires_at,
        requested_by=row.requested_by,
        created_at=row.created_at,
        completed_at=row.completed_at,
        rebuild=row.rebuild,
    )


async def _load(session: AsyncSession, project_id: UUID, export_id: UUID) -> ExportRow | None:
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} {_FROM}WHERE e.project_id = :p AND e.id = :id"),
            {"p": project_id, "id": export_id},
        )
    ).one_or_none()
    return _row(row) if row is not None else None


async def get_export(session: AsyncSession, access: ProjectAccess, export_id: UUID) -> ExportRow:
    require(access, ProjectPermission.VIEW)
    row = await _load(session, access.project.id, export_id)
    if row is None:
        raise not_found()
    return row


async def list_exports(
    session: AsyncSession, access: ProjectAccess, *, kind: str | None, limit: int
) -> list[ExportRow]:
    require(access, ProjectPermission.VIEW)
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} {_FROM}WHERE e.project_id = :p "
            "AND (CAST(:kind AS text) IS NULL OR e.kind = :kind) "
            "ORDER BY e.created_at DESC, e.id DESC LIMIT :n"
        ),
        {"p": access.project.id, "kind": kind, "n": limit},
    )
    return [_row(r) for r in rows]


async def latest_succeeded(session: AsyncSession, access: ProjectAccess) -> ExportRow:
    require(access, ProjectPermission.VIEW)
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} {_FROM}WHERE e.project_id = :p "
                "AND e.kind = 'source_zip' AND e.status = 'succeeded' "
                "ORDER BY e.completed_at DESC, e.id DESC LIMIT 1"
            ),
            {"p": access.project.id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _row(row)


async def create_export(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    kind: str,
    version_id: UUID | None,
    options: rules.Options,
    meta: RequestMeta,
    override: OverrideRequest | None = None,
) -> tuple[ExportRow, bool]:
    """Queue an export; returns the job and whether it is new (an identical one in progress is
    returned instead of a second one).

    With ``override`` a maintainer overrides the findings of a blocked export: the new export is
    of that export's checkpoint and options, and its files are exported when their content still
    has the hash the maintainer reviewed."""
    require(access, ProjectPermission.EXPORT)
    if kind not in SUPPORTED_KINDS:
        raise field_error(
            "kind", "Exports are source_zip, docs_zip or test_reports for now", "unsupported"
        )
    project = access.project
    settings: dict[str, Any] = asdict(options)
    overridden: dict[str, str] = {}
    if override is not None:
        require(access, ProjectPermission.OVERRIDE_EXPORT_FINDING)
        blocked = await _load(session, project.id, override.export_id)
        if blocked is None:
            raise field_error("override.export_id", "Unknown export", "unknown_export")
        overridden = _overridable(blocked)
        if version_id is not None and version_id != blocked.version_id:
            raise field_error(
                "version_id",
                "An override applies to the checkpoint whose findings were reviewed",
                "version_mismatch",
            )
        version_id = blocked.version_id
        settings = {k: bool(v) for k, v in blocked.options.items() if k in OPTION_KEYS}
        settings["override"] = {
            "export_id": str(blocked.id),
            "justification": override.justification,
            "files": overridden,
        }
    if version_id is None:
        version_id = await session.scalar(
            text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project.id}
        )
        if version_id is None:
            raise conflict(
                "Nothing to export yet: the project has no validated checkpoint",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
    else:
        known = await session.scalar(
            text("SELECT 1 FROM project_versions WHERE project_id = :p AND id = :v"),
            {"p": project.id, "v": version_id},
        )
        if known is None:
            raise field_error("version_id", "Unknown checkpoint", "unknown_version")
    wanted = json.dumps(settings, sort_keys=True)
    active = await session.scalar(
        text(
            "SELECT id FROM export_jobs WHERE project_id = :p AND version_id = :v AND kind = :k "
            "AND status IN ('queued', 'running') AND options = CAST(:o AS jsonb) "
            "ORDER BY created_at DESC LIMIT 1"
        ),
        {"p": project.id, "v": version_id, "k": kind, "o": wanted},
    )
    if active is not None:
        existing = await _load(session, project.id, active)
        assert existing is not None
        return existing, False
    export_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO export_jobs (id, organization_id, project_id, version_id, kind, options, "
            "requested_by) VALUES (:id, :org, :p, :v, :k, CAST(:o AS jsonb), :u)"
        ),
        {
            "id": export_id,
            "org": project.organization_id,
            "p": project.id,
            "v": version_id,
            "k": kind,
            "o": wanted,
            "u": user_id,
        },
    )
    await enqueue(
        session,
        job_type=EXPORT_JOB,
        payload={"export_id": str(export_id), "project_id": str(project.id)},
        organization_id=project.organization_id,
        queue="export",
        dedupe_key=str(export_id),
        max_attempts=3,
    )
    await _changed(session, project.organization_id, project.id, export_id, kind, None, "queued")
    await audit.record(
        session,
        action="export.create",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="export_job",
        target_id=export_id,
        details={"kind": kind, "version_id": str(version_id)},
    )
    if override is not None:
        await audit.record(
            session,
            action="export.override_findings",
            meta=meta,
            actor_id=user_id,
            organization_id=project.organization_id,
            project_id=project.id,
            target_type="export_job",
            target_id=export_id,
            details={
                "blocked_export_id": str(override.export_id),
                "justification": override.justification,
                "files": sorted(overridden)[: rules.MAX_REPORTED],
                "count": len(overridden),
            },
        )
    created = await _load(session, project.id, export_id)
    assert created is not None
    return created, True


def _overridable(blocked: ExportRow) -> dict[str, str]:
    """The files of a blocked export a maintainer may override, by the SHA-256 of the content
    the findings were in. Refused when the export was not blocked by the secret scan, when an
    issued credential blocks it, or when its summary cannot name every finding."""
    error = blocked.error or {}
    if blocked.status != "failed" or error.get("code") != ProblemCode.EXPORT_BLOCKED_SECRETS.value:
        raise conflict(
            "Only an export the secret scan blocked can be overridden",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    scan = blocked.secret_scan or {}
    findings = [f for f in scan.get("findings") or [] if isinstance(f, dict)]
    if scan.get("hard_block") or any(f.get("hard") for f in findings):
        raise conflict(
            "The export holds credentials that are never exported (a private key, or a "
            "provider's key or token): remove them from the code, then export again",
            ProblemCode.EXPORT_BLOCKED_SECRETS,
        )
    files = {
        str(f["path"]): str(f["sha256"]) for f in findings if f.get("path") and f.get("sha256")
    }
    if (
        not files
        or len(files) != len(findings)
        or int(scan.get("findings_count") or 0) > len(files)
    ):
        raise conflict(
            "The findings of this export cannot be overridden: it was scanned before overrides "
            "existed, or found too many. Export again, then review the new export's findings",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    return files


async def record_download(
    session: AsyncSession,
    access: ProjectAccess,
    export: ExportRow,
    user_id: UUID,
    meta: RequestMeta,
) -> None:
    await audit.record(
        session,
        action="export.download",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="export_job",
        target_id=export.id,
        details={"kind": export.kind, "sha256": export.sha256.hex() if export.sha256 else None},
    )


async def _changed(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    export_id: UUID,
    kind: str,
    old: str | None,
    new: str,
    size_bytes: int | None = None,
) -> None:
    await emit(
        session,
        organization_id=org_id,
        project_id=project_id,
        type="export.status_changed",
        data={
            "export_id": str(export_id),
            "kind": kind,
            "from": old,
            "to": new,
            "size_bytes": size_bytes,
        },
    )


# --- the worker job -----------------------------------------------------------------------------


def _write_zip(target: Path, files: list[tuple[str, bytes]]) -> tuple[int, bytes]:
    """Write ``files`` in order with fixed timestamps (the same commit gives the same bytes)."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files:
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, content)
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return target.stat().st_size, digest.digest()


def _summary(plan: rules.Plan) -> dict[str, Any]:
    excluded = sorted(plan.excluded)
    names = {p.lower() for p in plan.included}
    return {
        "scanner": "aifp-credential-rules",
        "files_exported": len(plan.included),
        "findings_count": len(plan.findings),
        "blocked": plan.blocked,
        # An issued credential: no override (09 SC-44 point 3).
        "hard_block": plan.hard_block,
        # Paths, lines, rule names and content hashes only; never the matched values.
        "findings": [rules.describe(f) for f in plan.findings[: rules.MAX_REPORTED]],
        "overridden_count": len(plan.overridden),
        "overridden": [rules.describe(f) for f in plan.overridden[: rules.MAX_REPORTED]],
        "excluded_count": len(excluded),
        "excluded_paths": excluded[: rules.MAX_REPORTED],
        "checks": {"readme": "readme.md" in names, "env_example": ".env.example" in names},
    }


def _override_of(export: ExportRow) -> rules.Override | None:
    """The maintainer's override an export carries (``options.override``), if any."""
    raw = export.options.get("override")
    if not isinstance(raw, dict):
        return None
    files = raw.get("files")
    return rules.Override(
        justification=str(raw.get("justification") or ""),
        at=export.created_at,
        files={str(k): str(v) for k, v in files.items()} if isinstance(files, dict) else {},
    )


async def _finish(
    ctx: JobContext,
    org_id: UUID,
    project_id: UUID,
    export: ExportRow,
    *,
    status: str,
    secret_scan: dict[str, Any] | None,
    error: dict[str, Any] | None = None,
    object_key: str | None = None,
    size_bytes: int | None = None,
    sha256: bytes | None = None,
) -> None:
    expires = datetime.now(UTC) + DOWNLOAD_TTL if status == "succeeded" else None
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        # Only the delivery that finishes it records the end (a worker that stalled and was
        # replaced may also get here, E8.4): one status event, one rebuild check.
        finished = await session.execute(
            text(
                "UPDATE export_jobs SET status = :s, secret_scan = CAST(:scan AS jsonb), "
                "error = CAST(:err AS jsonb), object_key = :key, size_bytes = :size, "
                "sha256 = :sha, download_expires_at = :exp, completed_at = now() "
                "WHERE id = :id AND status = 'running'"
            ),
            {
                "s": status,
                "scan": json.dumps(secret_scan) if secret_scan is not None else None,
                "err": json.dumps(error) if error is not None else None,
                "key": object_key,
                "size": size_bytes,
                "sha": sha256,
                "exp": expires,
                "id": export.id,
            },
        )
        if not finished.rowcount:  # type: ignore[attr-defined]
            log.info("export.already_finished", export_id=str(export.id))
            return
        await _changed(
            session, org_id, project_id, export.id, export.kind, "running", status, size_bytes
        )
        if status == "succeeded" and export.kind == "source_zip":
            await session.execute(
                text("UPDATE export_jobs SET rebuild = CAST(:r AS jsonb) WHERE id = :id"),
                {"r": json.dumps({"status": "queued"}), "id": export.id},
            )
            await enqueue(
                session,
                job_type=REBUILD_JOB,
                payload={"export_id": str(export.id), "project_id": str(project_id)},
                organization_id=org_id,
                queue="gates",
                dedupe_key=str(export.id),
                priority=40,
                max_attempts=2,
            )


async def export_build(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "export_build jobs are organization-scoped"
        raise PermanentJobError(msg)
    org_id = job.organization_id
    export_id = UUID(str(job.payload["export_id"]))
    project_id = UUID(str(job.payload["project_id"]))
    workspace: WorkspaceService = ctx.services["workspace"]
    store: ObjectStore = ctx.services["object_store"]

    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        export = await _load(session, project_id, export_id)
        if export is None or export.status not in {"queued", "running"}:
            return  # deleted with its project, or already finished by an earlier delivery
        if export.status == "queued":
            await session.execute(
                text("UPDATE export_jobs SET status = 'running' WHERE id = :id"), {"id": export_id}
            )
            await _changed(session, org_id, project_id, export_id, export.kind, "queued", "running")
    options = rules.Options(**{k: bool(v) for k, v in export.options.items() if k in OPTION_KEYS})
    override = _override_of(export)

    if export.kind == "test_reports":
        # Generated from the gates' and test runs' records of the commit, then scanned as files.
        async with (
            ctx.app_sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org_id),
        ):
            contents = await testreport.files(
                session, store, project_id, export.commit_sha, version_no=export.version_no
            )
        paths = list(contents)
    else:
        try:
            tree = await workspace.tree(org_id, project_id, export.commit_sha)
        except WorkspaceError as exc:
            await _finish(
                ctx, org_id, project_id, export, status="failed", secret_scan=None,
                error={"code": "workspace_unavailable",
                       "message": "The checkpoint could not be read"},
            )  # fmt: skip
            log.warning("export.workspace_unavailable", export_id=str(export_id), error=str(exc))
            return
        if export.kind == "docs_zip":
            tree = [f for f in tree if rules.is_doc(f.path)]
        candidates = [f for f in tree if rules.exclusion(f.path, options) is None]
        if sum(f.size for f in candidates) > MAX_TOTAL_BYTES:
            await _finish(
                ctx, org_id, project_id, export, status="failed", secret_scan=None,
                error={"code": "payload_too_large",
                       "message": "The checkpoint is too large to export"},
            )  # fmt: skip
            return
        blobs = await workspace.read_blobs(org_id, project_id, [f.blob for f in candidates])
        contents = {f.path: blobs[f.blob] for f in candidates if f.blob in blobs}
        paths = [f.path for f in tree]
    plan = rules.plan(paths, contents, options, override.files if override else None)
    summary = _summary(plan)
    if plan.blocked:
        message = (
            "The secret scan found credentials that are never exported: a private key, or a "
            "provider's key or token"
            if plan.hard_block
            else "The secret scan found possible credentials: a maintainer can review them and "
            "override, when they are examples, development defaults or test data"
        )
        await _finish(
            ctx, org_id, project_id, export, status="failed", secret_scan=summary,
            error={
                "code": ProblemCode.EXPORT_BLOCKED_SECRETS.value,
                "message": message,
                "paths": [f.path for f in plan.findings[: rules.MAX_REPORTED]],
            },
        )  # fmt: skip
        log.info(
            "export.blocked",
            export_id=str(export_id),
            findings=len(plan.findings),
            hard=plan.hard_block,
        )
        return

    report = rules.security_report(
        plan, commit=export.commit_sha, version_no=export.version_no, override=override
    )
    files = [(path, contents[path]) for path in plan.included]
    files.append(("SECURITY_REPORT.md", report.encode("utf-8")))
    if options.include_reports and export.kind != "test_reports":
        files += await _readiness_reports(ctx, org_id, project_id, export)
    if options.include_delivery:
        room = MAX_TOTAL_BYTES - sum(len(content) for _, content in files)
        added, summary["delivery"] = await _delivery(
            ctx, org_id, project_id, export, files, room=room
        )
        files += added
    key = project_key(org_id, project_id, "exports", f"{export_id}.zip")
    with tempfile.TemporaryDirectory(prefix="aifp-export-") as tmp:
        archive = Path(tmp) / "export.zip"
        size, digest = await asyncio.to_thread(_write_zip, archive, files)
        await store.put_file(key, archive, content_type="application/zip")
    await _finish(
        ctx, org_id, project_id, export, status="succeeded", secret_scan=summary,
        object_key=key, size_bytes=size, sha256=digest,
    )  # fmt: skip
    log.info("export.done", export_id=str(export_id), size_bytes=size, files=len(files))


class ReadinessReports(Protocol):
    """The worker's ``readiness_reports`` service (``aifp.scorecard.service.report_files``):
    given to this layer so it does not import the scorecard's."""

    async def __call__(
        self,
        workspace: WorkspaceService,
        store: ObjectStore,
        org_id: UUID,
        project_id: UUID,
        commit: str,
        *,
        version_no: int | None,
        target: float,
    ) -> list[tuple[str, bytes]]: ...


# The readiness target a report names when the project sets none (aifp.orchestrator.readiness).
DEFAULT_READINESS_TARGET = 8.5


async def _readiness_target(ctx: JobContext, org_id: UUID, project_id: UUID) -> float:
    """The project's readiness target (``settings.readiness.target``), else the default."""
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        settings = await session.scalar(
            text("SELECT settings FROM projects WHERE id = :p"), {"p": project_id}
        )
    raw = ((settings or {}).get("readiness") or {}).get("target")
    return (
        float(raw)
        if isinstance(raw, int | float) and not isinstance(raw, bool) and 0 < raw <= 10
        else DEFAULT_READINESS_TARGET
    )


async def _readiness_reports(
    ctx: JobContext, org_id: UUID, project_id: UUID, export: ExportRow
) -> list[tuple[str, bytes]]:
    """The readiness report and scorecard of the exported commit (04 §10.8). A report that cannot
    be built leaves the ZIP without it, never fails the export."""
    reports: ReadinessReports | None = ctx.services.get("readiness_reports")
    if reports is None:
        return []
    target = await _readiness_target(ctx, org_id, project_id)
    try:
        return await reports(
            ctx.services["workspace"],
            ctx.services["object_store"],
            org_id,
            project_id,
            export.commit_sha,
            version_no=export.version_no,
            target=target,
        )
    except (WorkspaceError, ValueError, OSError) as exc:
        log.warning("export.readiness_report_failed", export_id=str(export.id), error=str(exc))
        return []


class DeliverySources(Protocol):
    """The worker's ``delivery_sources`` service (``aifp.orchestrator.delivery.gather``): the
    demo, scorecard and readiness review of a version, from the layers above this one."""

    async def __call__(
        self,
        workspace: WorkspaceService,
        store: ObjectStore,
        org_id: UUID,
        project_id: UUID,
        commit: str,
        *,
        runs: Sequence[tuple[UUID, int]],
        target: float,
    ) -> delivery.DeliveryInputs: ...


class TransformationDocuments(Protocol):
    """The worker's ``transformation_documents`` service
    (``aifp.transform.delivery.documents``): the approved dossier's documents."""

    async def __call__(
        self, session: AsyncSession, objects: ObjectStore | None, org_id: UUID, project_id: UUID
    ) -> list[tuple[str, str]]: ...


async def _transformation(
    ctx: JobContext, org_id: UUID, project_id: UUID, store: ObjectStore
) -> list[tuple[str, str]]:
    """The approved transformation dossier's documents; none when the project has no approved
    dossier, the worker has no such service, or they cannot be rendered."""
    source: TransformationDocuments | None = ctx.services.get("transformation_documents")
    if source is None:
        return []
    try:
        async with (
            ctx.app_sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org_id),
        ):
            return await source(session, store, org_id, project_id)
    except (ObjectStoreError, ValueError, KeyError, OSError) as exc:
        log.warning("export.transformation_failed", project_id=str(project_id), error=str(exc))
        return []


# A readiness fix run's parent is the build it raised: how far back its demo is looked for.
MAX_RUN_ANCESTORS = 6


async def _producing_runs(
    ctx: JobContext, org_id: UUID, export: ExportRow
) -> list[tuple[UUID, int]]:
    """The run that produced the exported version, then the runs it came from."""
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        rows = await session.execute(
            text(
                "WITH RECURSIVE chain AS ("
                "SELECT r.id, r.run_no, r.parent_run_id, 0 AS depth FROM execution_runs r "
                "JOIN project_versions v ON v.run_id = r.id WHERE v.id = :v "
                "UNION ALL SELECT p.id, p.run_no, p.parent_run_id, c.depth + 1 "
                "FROM execution_runs p JOIN chain c ON p.id = c.parent_run_id "
                "WHERE c.depth < :n) SELECT id, run_no FROM chain ORDER BY depth"
            ),
            {"v": export.version_id, "n": MAX_RUN_ANCESTORS - 1},
        )
        return [(row.id, row.run_no) for row in rows]


async def _delivery(
    ctx: JobContext,
    org_id: UUID,
    project_id: UUID,
    export: ExportRow,
    files: list[tuple[str, bytes]],
    *,
    room: int,
) -> tuple[list[tuple[str, bytes]], dict[str, Any]]:
    """The ``delivery/`` folder (:mod:`aifp.exports.delivery`) and its summary for the export's
    record. Media past the size limits are skipped and named in the folder's README; a folder
    that cannot be built leaves the ZIP without it, never fails the export."""
    sources: DeliverySources | None = ctx.services.get("delivery_sources")
    if sources is None:
        return [], {"included": False, "reason": "not available on this worker"}
    store: ObjectStore = ctx.services["object_store"]
    root = delivery.root_for([path for path, _ in files])
    try:
        inputs = await sources(
            ctx.services["workspace"],
            store,
            org_id,
            project_id,
            export.commit_sha,
            runs=await _producing_runs(ctx, org_id, export),
            target=await _readiness_target(ctx, org_id, project_id),
        )
    except (WorkspaceError, ObjectStoreError, ValueError, OSError) as exc:
        log.warning("export.delivery_failed", export_id=str(export.id), error=str(exc))
        return [], {"included": False, "reason": "the delivery folder could not be built"}
    inputs = replace(inputs, documents=await _transformation(ctx, org_id, project_id, store))
    budget = min(delivery.MAX_DELIVERY_BYTES, max(0, room))
    used = 0
    included: list[delivery.MediaFile] = []
    media: list[tuple[str, bytes]] = []
    skipped: list[delivery.Skipped] = []
    for item in delivery.media_files(inputs, root):
        try:
            _, size = await store.read_range(item.key, 0, 0)
        except (ObjectStoreError, OSError):
            skipped.append(delivery.Skipped(item.path, "the recording is no longer stored"))
            continue
        if size > delivery.MAX_MEDIA_FILE_BYTES:
            limit = delivery.megabytes(delivery.MAX_MEDIA_FILE_BYTES)
            skipped.append(
                delivery.Skipped(
                    item.path, f"{delivery.megabytes(size)}, over the {limit} one file may add"
                )
            )
            continue
        if used + size > budget:
            skipped.append(
                delivery.Skipped(
                    item.path,
                    f"{delivery.megabytes(size)} would take the export past its size limit "
                    f"({delivery.megabytes(budget)} for the delivery folder)",
                )
            )
            continue
        try:
            content, _ = await store.read_range(item.key, 0, size)
        except (ObjectStoreError, OSError):
            skipped.append(delivery.Skipped(item.path, "the recording could not be read"))
            continue
        used += len(content)
        included.append(item)
        media.append((item.path, content))
    texts = delivery.text_files(
        inputs,
        version_no=export.version_no,
        commit=export.commit_sha,
        root=root,
        included=included,
        skipped=skipped,
    )
    added = [*texts, *media]
    return added, {
        "included": True,
        "root": root,
        "files": len(added),
        "bytes": used + sum(len(content) for _, content in texts),
        "videos": sum(1 for m in included if m.kind == "video"),
        "screenshots": sum(1 for m in included if m.kind == "screenshot"),
        "demo_run_no": inputs.demo_run_no,
        "readiness_score": (inputs.scorecard or {}).get("overall"),
        "skipped": [{"path": s.path, "reason": s.reason} for s in skipped[: rules.MAX_REPORTED]],
    }


HANDLERS: dict[str, Handler] = {EXPORT_JOB: export_build}
