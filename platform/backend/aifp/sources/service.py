"""Importing a project's sources from an uploaded ZIP (13 §2.8, 09 SC-25).

- :func:`create_upload` (the api): the archive is inspected with the same checks as an uploaded
  document archive (entry count, declared size, compression ratio, unsafe paths, links,
  encryption), stored in the object store, recorded as a ``project_sources`` row and handed to
  the ``source_import`` job.
- :func:`source_import` (the worker): the archive is extracted into the project's empty
  repository, committed as ``Import sources``, tagged ``aif/baseline`` and recorded as the
  ``baseline`` version, which becomes the project's current version: files, tests, exports and
  feature runs then work on the imported code. The code index is queued.

Only a project with nothing in it takes an import: no earlier source, run or checkpoint.

**Credentials in imported code** (09 T-K2). The baseline is scanned with the export's rules
(:mod:`aifp.exports.rules`). Findings do not stop the import, since the code is the tenant's
own, but they are recorded with the baseline version (``stats.secret_scan``) and shown on the
source: paths and rule names, never values. An export of the same files is still blocked.

What is left out of the archive, counted in ``error``-free ``skipped`` details of the event:
``.git/`` (the platform keeps its own history) and ``.ai-factory/`` (the platform writes that
directory; agents treat it as instructions, so it is never taken from an upload). A single
top-level folder, the usual shape of a downloaded repository, is unwrapped. Files the
repository's own ``.gitignore`` excludes are not committed.

Git import (``POST /repository``) is not built: it needs a sandbox with the ``git-import``
egress profile (08 §C8).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, problem
from aifp.core.ids import uuid7
from aifp.core.objectstore import ObjectStore, project_key
from aifp.documents import sniff
from aifp.documents.service import ReceivedFile
from aifp.documents.sniff import ArchiveLimits
from aifp.events.service import emit
from aifp.exports import rules
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.indexing import jobs as indexing_jobs
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.projects.service import ProjectAccess, require
from aifp.workspace.service import PROTECTED_TAG, WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

IMPORT_JOB = "source_import"
SKIPPED_ROOTS = frozenset({".git", ".ai-factory"})
CHUNK = 1024 * 1024
_COLUMNS = (
    "s.id, s.kind, s.provider, s.repo_url, s.requested_ref, s.resolved_commit_sha, "
    "s.auth_kind, s.size_bytes, s.file_count, s.status, s.error, s.baseline_version_id, "
    "s.imported_at, s.created_by, s.created_at, s.object_key, "
    "v.stats -> 'secret_scan' AS secret_scan"
)
_FROM = "project_sources s LEFT JOIN project_versions v ON v.id = s.baseline_version_id"
MAX_SCAN_TOTAL = 256 * 1024 * 1024  # bytes of text read for one import's scan


@dataclass(frozen=True, slots=True)
class SourceRow:
    id: UUID
    kind: str
    provider: str | None
    repo_url: str | None
    requested_ref: str | None
    resolved_commit_sha: str | None
    auth_kind: str
    size_bytes: int | None
    file_count: int | None
    status: str
    error: dict[str, Any] | None
    baseline_version_id: UUID | None
    imported_at: datetime | None
    created_by: UUID | None
    created_at: datetime
    object_key: str | None
    secret_scan: dict[str, Any] | None


def _row(row: Any) -> SourceRow:
    fields = {name: getattr(row, name) for name in SourceRow.__slots__}
    sha = fields["resolved_commit_sha"]
    fields["resolved_commit_sha"] = sha.strip() if isinstance(sha, str) else None
    return SourceRow(**fields)


async def list_sources(session: AsyncSession, project_id: UUID) -> list[SourceRow]:
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM {_FROM} WHERE s.project_id = :p "  # noqa: S608
            "AND s.deleted_at IS NULL ORDER BY s.created_at DESC, s.id DESC"
        ),
        {"p": project_id},
    )
    return [_row(row) for row in rows]


async def get_source(session: AsyncSession, project_id: UUID, source_id: UUID) -> SourceRow | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM {_FROM} WHERE s.project_id = :p "  # noqa: S608
                "AND s.id = :id AND s.deleted_at IS NULL"
            ),
            {"p": project_id, "id": source_id},
        )
    ).one_or_none()
    return _row(row) if row is not None else None


async def _occupied(session: AsyncSession, project_id: UUID) -> str | None:
    """Why the project cannot take an import, or None when it is empty."""
    row = (
        await session.execute(
            text(
                "SELECT p.current_version_id IS NOT NULL AS built, "
                "EXISTS (SELECT 1 FROM execution_runs r WHERE r.project_id = p.id) AS ran, "
                "EXISTS (SELECT 1 FROM project_sources s WHERE s.project_id = p.id "
                "        AND s.deleted_at IS NULL AND s.status IN ('pending','importing',"
                "'imported')) AS sourced FROM projects p WHERE p.id = :p FOR UPDATE"
            ),
            {"p": project_id},
        )
    ).one()
    if row.sourced:
        return "The project already has imported sources, or an import is in progress"
    if row.built or row.ran:
        return "The project already has runs or a checkpoint; sources go into a new project"
    return None


async def create_upload(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    received: ReceivedFile,
    store: ObjectStore,
    limits: ArchiveLimits,
    meta: RequestMeta,
) -> SourceRow:
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    reason = await _occupied(session, project.id)
    if reason is not None:
        raise conflict(reason)
    if received.too_large:
        raise problem(
            ProblemCode.PAYLOAD_TOO_LARGE,
            413,
            f"Source archives are limited to {limits.max_compressed // sniff.MIB} MiB",
        )
    filename = sniff.sanitize_filename(received.raw_filename)
    found = await asyncio.to_thread(sniff.identify, received.path, filename, limits)
    if isinstance(found, sniff.Rejection):
        raise problem(ProblemCode.UPLOAD_REJECTED, 422, found.message)
    if found.category is not sniff.Category.ARCHIVE:
        raise problem(ProblemCode.UPLOAD_REJECTED, 422, "The sources must be a ZIP archive")
    source_id = uuid7()
    key = project_key(project.organization_id, project.id, "sources", f"{source_id}.zip")
    await store.put_file(key, received.path, content_type="application/zip")
    await session.execute(
        text(
            "INSERT INTO project_sources (id, organization_id, project_id, kind, object_key, "
            "size_bytes, file_count, status, created_by) VALUES (:id, :org, :p, 'zip', :key, "
            ":size, :files, 'importing', :u)"
        ),
        {
            "id": source_id,
            "org": project.organization_id,
            "p": project.id,
            "key": key,
            "size": received.size_bytes,
            "files": int(found.metadata.get("entries", 0)),
            "u": user_id,
        },
    )
    await enqueue(
        session,
        job_type=IMPORT_JOB,
        payload={"source_id": str(source_id), "project_id": str(project.id)},
        organization_id=project.organization_id,
        queue="ingestion",
        dedupe_key=str(source_id),
        max_attempts=3,
    )
    await emit(
        session,
        organization_id=project.organization_id,
        project_id=project.id,
        type="project.source_importing",
        data={"source_id": str(source_id), "kind": "zip"},
    )
    await audit.record(
        session,
        action="source.upload",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project_source",
        target_id=source_id,
        details={"filename": filename, "size_bytes": received.size_bytes},
    )
    created = await get_source(session, project.id, source_id)
    assert created is not None
    return created


class ImportRejectedError(Exception):
    """The archive cannot be imported as it is; the message is shown to the tenant."""


def _members(infos: list[zipfile.ZipInfo]) -> tuple[list[tuple[zipfile.ZipInfo, str]], int]:
    """The files to write with their repository paths, and how many entries are left out.

    A single top-level folder is unwrapped. Entry names were checked when the archive was
    uploaded (no absolute paths, ``..`` or backslashes); they are checked again here because
    the archive came back from storage."""
    files = [info for info in infos if not info.is_dir()]
    paths = [PurePosixPath(info.filename) for info in files]
    for path in paths:
        if path.is_absolute() or ".." in path.parts or "\\" in str(path) or ":" in path.parts[0]:
            msg = "The archive has an unsafe entry path"
            raise ImportRejectedError(msg)
    roots = {path.parts[0] for path in paths if path.parts}
    unwrap = len(roots) == 1 and all(len(path.parts) > 1 for path in paths)
    members: list[tuple[zipfile.ZipInfo, str]] = []
    skipped = 0
    for info, path in zip(files, paths, strict=True):
        parts = path.parts[1:] if unwrap else path.parts
        if not parts or parts[0].lower() in SKIPPED_ROOTS:
            skipped += 1
            continue
        members.append((info, "/".join(parts)))
    return members, skipped


def extract(archive: Path, target: Path, limits: ArchiveLimits) -> tuple[int, int]:
    """Write the archive's files under ``target``; returns (files written, entries left out).
    The bytes actually produced are counted: a declared size is not trusted."""
    root = target.resolve()
    written = 0
    total = 0
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        if len(infos) > limits.max_entries:
            msg = "The archive has too many entries"
            raise ImportRejectedError(msg)
        members, skipped = _members(infos)
        for info, relative in members:
            destination = (root / relative).resolve()
            if not destination.is_relative_to(root):
                msg = "The archive has an unsafe entry path"
                raise ImportRejectedError(msg)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, destination.open("wb") as out:
                while chunk := source.read(CHUNK):
                    total += len(chunk)
                    if total > limits.max_uncompressed:
                        msg = "The archive is larger than allowed once unpacked"
                        raise ImportRejectedError(msg)
                    out.write(chunk)
            written += 1
    return written, skipped


async def scan_baseline(
    workspace: WorkspaceService, org: UUID, project: UUID, commit: str
) -> dict[str, Any]:
    """Look for credentials in the imported files with the export's rules. Paths and rule
    names only; the matched values are never kept."""
    tree = await workspace.tree(org, project, commit)
    options = rules.Options()
    readable = []
    total = 0
    for item in tree:
        if rules.exclusion(item.path, options) is not None or item.size > rules.MAX_SCANNED_BYTES:
            continue
        if total + item.size > MAX_SCAN_TOTAL:
            continue
        total += item.size
        readable.append(item)
    blobs = await workspace.read_blobs(org, project, [item.blob for item in readable])
    contents = {item.path: blobs[item.blob] for item in readable if item.blob in blobs}
    plan = await asyncio.to_thread(rules.plan, [item.path for item in tree], contents, options)
    secret_files = sorted(p for p, reason in plan.excluded.items() if reason == "secret_file")
    not_scanned = sorted(
        p for p, reason in plan.excluded.items() if reason in {"unreadable", "too_large_to_scan"}
    )
    return {
        "scanner": "aifp-credential-rules",
        "files_scanned": len(contents),
        "findings_count": len(plan.findings),
        "findings": [
            {"path": f.path, "rules": list(f.rules)} for f in plan.findings[: rules.MAX_REPORTED]
        ],
        # Files that are secrets by their name (.env, key files): never exported.
        "secret_files": secret_files[: rules.MAX_REPORTED],
        "not_scanned_count": len(not_scanned),
    }


async def _fetch(store: ObjectStore, key: str, target: Path) -> None:
    local = store.local_path(key)
    if local is not None:
        await asyncio.to_thread(shutil.copyfile, local, target)
        return
    offset = 0
    with target.open("wb") as out:
        while True:
            data, size = await store.read_range(key, offset, 8 * CHUNK)
            out.write(data)
            offset += len(data)
            if not data or offset >= size:
                return


async def _fail(
    ctx: JobContext, org: UUID, project: UUID, source: UUID, status: str, message: str
) -> None:
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await s.execute(
            text(
                "UPDATE project_sources SET status = :status, error = jsonb_build_object("
                "'message', CAST(:message AS text)), updated_at = now() "
                "WHERE id = :id AND status = 'importing'"
            ),
            {"id": source, "status": status, "message": message},
        )
        await emit(
            s,
            organization_id=org,
            project_id=project,
            type="project.source_import_failed",
            data={"source_id": str(source), "status": status, "message": message},
        )


async def source_import(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "source_import jobs are organization-scoped"
        raise PermanentJobError(msg)
    org = job.organization_id
    source_id = UUID(str(job.payload["source_id"]))
    project_id = UUID(str(job.payload["project_id"]))
    workspace: WorkspaceService = ctx.services["workspace"]
    store: ObjectStore = ctx.services["object_store"]
    settings = ctx.services.get("settings")
    limits = (
        ArchiveLimits(
            max_entries=settings.archive_max_entries,
            max_uncompressed=settings.archive_max_uncompressed_mb * sniff.MIB,
            max_ratio=settings.archive_max_ratio,
            max_compressed=settings.archive_max_mb * sniff.MIB,
        )
        if settings is not None
        else ArchiveLimits()
    )
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        source = await get_source(s, project_id, source_id)
    if source is None or source.status != "importing" or source.object_key is None:
        return  # deleted with its project, or finished by an earlier delivery

    skipped = 0

    def unpack(target: Path) -> int:
        nonlocal skipped
        written, skipped = extract(archive, target, limits)
        return written

    with tempfile.TemporaryDirectory(prefix="aifp-import-") as tmp:
        archive = Path(tmp) / "source.zip"
        await _fetch(store, source.object_key, archive)
        try:
            commit, files = await workspace.import_baseline(org, project_id, unpack)
        except (ImportRejectedError, zipfile.BadZipFile) as exc:
            message = str(exc) if isinstance(exc, ImportRejectedError) else "Not a readable ZIP"
            await _fail(ctx, org, project_id, source_id, "rejected", message)
            return
        except WorkspaceError as exc:
            log.warning("source_import.workspace", source_id=str(source_id), error=str(exc))
            await _fail(ctx, org, project_id, source_id, "failed", str(exc))
            return

    try:
        scan = await scan_baseline(workspace, org, project_id, commit)
    except WorkspaceError as exc:  # the import stands; the scan is reported as not done
        log.warning("source_import.scan_failed", source_id=str(source_id), error=str(exc))
        scan = None

    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        number = await s.scalar(
            text(
                "SELECT COALESCE(max(version_no), 0) + 1 FROM project_versions "
                "WHERE project_id = :p"
            ),
            {"p": project_id},
        )
        version_id = uuid7()
        await s.execute(
            text(
                "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
                "git_ref, commit_sha, label, stats) VALUES (:id, :org, :p, :no, 'baseline', "
                ":ref, :sha, 'Imported sources', CAST(:stats AS jsonb))"
            ),
            {
                "id": version_id,
                "org": org,
                "p": project_id,
                "no": int(number or 1),
                "ref": PROTECTED_TAG,
                "sha": commit,
                "stats": json.dumps({"files": files, "secret_scan": scan}),
            },
        )
        await s.execute(
            text("UPDATE projects SET current_version_id = :v WHERE id = :p"),
            {"v": version_id, "p": project_id},
        )
        await s.execute(
            text(
                "UPDATE project_sources SET status = 'imported', resolved_commit_sha = :sha, "
                "file_count = :files, baseline_version_id = :v, imported_at = now(), "
                "error = NULL, updated_at = now() WHERE id = :id"
            ),
            {"id": source_id, "sha": commit, "files": files, "v": version_id},
        )
        await emit(
            s,
            organization_id=org,
            project_id=project_id,
            type="project.source_imported",
            data={
                "source_id": str(source_id),
                "version_id": str(version_id),
                "commit": commit,
                "files": files,
                "skipped": skipped,
                "secret_findings": scan["findings_count"] if scan else None,
                "secret_files": len(scan["secret_files"]) if scan else None,
            },
        )
        await emit(
            s,
            organization_id=org,
            project_id=project_id,
            type="project.checkpoint_created",
            data={
                "version_id": str(version_id),
                "tag": PROTECTED_TAG,
                "commit": commit,
                "kind": "baseline",
            },
        )
        await indexing_jobs.request_update(  # 14 §7.3: the imported code is searchable
            s, organization_id=org, project_id=project_id, ref="main"
        )


HANDLERS: dict[str, Handler] = {IMPORT_JOB: source_import}
