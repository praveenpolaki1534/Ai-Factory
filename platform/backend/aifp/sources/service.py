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
repository's own ``.gitignore`` excludes are not committed. Directories that are always
regenerated (``node_modules/``, ``__pycache__/``, ``.next/``, tool caches) and system files
(``.DS_Store``) are left out at any depth even without a ``.gitignore``, and named in the
event's ``left_out`` with their file counts (17 §4).

**Git import** (P5, :mod:`aifp.sources.git`): :func:`create_git_import` (the api) checks the
URL (09 SC-29) and seals a token for the worker into the job; :func:`git_import` (the worker)
checks the host's addresses, clones in a one-off ``import`` sandbox through the egress proxy's
git port (SC-30), deletes the sealed token from the job (SC-31) and commits the clone, without
``.git/``, ``.ai-factory/`` and symbolic links, as the baseline. The source's
``resolved_commit_sha`` is the upstream commit that was cloned.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core import sealing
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
from aifp.sandbox.client import ExecResult, SandboxUnavailableError
from aifp.sources import git
from aifp.workspace.service import PROTECTED_TAG, WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

IMPORT_JOB = "source_import"
SKIPPED_ROOTS = frozenset({".git", ".ai-factory"})
# Never source, always rebuilt by a package manager or a tool: left out of an uploaded ZIP at
# any depth, with or without a .gitignore. Directories that may be meant (dist, build, vendor,
# bin, .venv) are left to the repository's own .gitignore.
REGENERATED_DIRS = frozenset(
    {
        "node_modules",
        "bower_components",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".next",
        ".nuxt",
        ".turbo",
        ".parcel-cache",
        ".svelte-kit",
        ".angular",
        ".gradle",
    }
)
JUNK_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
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


def _members(
    infos: list[zipfile.ZipInfo], left_out: Counter[str] | None = None
) -> tuple[list[tuple[zipfile.ZipInfo, str]], int]:
    """The files to write with their repository paths, and how many entries are left out.

    A single top-level folder is unwrapped. Entry names were checked when the archive was
    uploaded (no absolute paths, ``..`` or backslashes); they are checked again here because
    the archive came back from storage. Directories that are always regenerated (installed
    dependencies, caches, build caches: :data:`REGENERATED_DIRS`) and operating-system files are
    left out at any depth, counted in ``left_out`` by name (17 §4, a ZIP of a working copy)."""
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
        regenerated = next((p for p in parts[:-1] if p in REGENERATED_DIRS), None)
        junk = parts[-1] if parts[-1] in JUNK_FILES else None
        if regenerated or junk:
            skipped += 1
            if left_out is not None:
                left_out[f"{regenerated}/" if regenerated else str(junk)] += 1
            continue
        members.append((info, "/".join(parts)))
    return members, skipped


def extract(
    archive: Path, target: Path, limits: ArchiveLimits, left_out: Counter[str] | None = None
) -> tuple[int, int]:
    """Write the archive's files under ``target``; returns (files written, entries left out).
    The bytes actually produced are counted: a declared size is not trusted. ``left_out``
    counts the regenerated directories and system files that were left out, by name."""
    root = target.resolve()
    written = 0
    total = 0
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        if len(infos) > limits.max_entries:
            msg = "The archive has too many entries"
            raise ImportRejectedError(msg)
        members, skipped = _members(infos, left_out)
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
    if source is None or source.status != "importing":
        return  # deleted with its project, or finished by an earlier delivery
    if source.kind == "git":
        await git_import(job, ctx, org, project_id, source, workspace, settings)
        return
    if source.object_key is None:
        return

    skipped = 0
    left_out: Counter[str] = Counter()

    def unpack(target: Path) -> int:
        nonlocal skipped
        left_out.clear()
        written, skipped = extract(archive, target, limits, left_out)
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

    await _finish(
        ctx,
        workspace,
        org,
        project_id,
        source_id,
        commit,
        files,
        skipped,
        resolved=commit,
        extra={"left_out": dict(left_out.most_common())} if left_out else None,
    )


async def _finish(
    ctx: JobContext,
    workspace: WorkspaceService,
    org: UUID,
    project_id: UUID,
    source_id: UUID,
    commit: str,
    files: int,
    skipped: int,
    resolved: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """The imported tree is the baseline: scanned for credentials, recorded as version 1 of
    kind ``baseline`` (the project's current version), the source marked imported, and the
    code index queued. Shared by ZIP and Git imports."""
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
                "UPDATE project_sources SET status = 'imported', resolved_commit_sha = :resolved, "
                "file_count = :files, baseline_version_id = :v, imported_at = now(), "
                "error = NULL, updated_at = now() WHERE id = :id"
            ),
            {"id": source_id, "resolved": resolved, "files": files, "v": version_id},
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
                **(extra or {}),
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


# --- Git import (P5, 09 SC-29..SC-31) ----------------------------------------------------------

TOKEN_PURPOSE = "git_import_token"  # noqa: S105 - an AAD label, not a secret


def _token_aad(org: UUID, source_id: UUID) -> bytes:
    return sealing.aad(
        organization_id=org, table="project_sources", record_id=source_id, purpose=TOKEN_PURPOSE
    )


async def create_git_import(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    url: str,
    ref: str | None,
    username: str | None,
    token: str | None,
    sealer: sealing.Sealer | None,
    allowed_hosts: list[str],
    meta: RequestMeta,
) -> SourceRow:
    """Record a Git source and queue its clone. A token is sealed for the worker (only it holds
    the private key) into the job, never into the source row; the job deletes it once used."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    reason = await _occupied(session, project.id)
    if reason is not None:
        raise conflict(reason)
    try:
        repo = git.validate_url(url, allowed_hosts)
        branch = git.validate_ref(ref)
    except git.GitUrlRejectedError as exc:
        raise problem(ProblemCode.GIT_URL_REJECTED, 422, str(exc)) from exc
    source_id = uuid7()
    payload: dict[str, Any] = {"source_id": str(source_id), "project_id": str(project.id)}
    if token:
        if sealer is None:
            raise problem(
                ProblemCode.GIT_URL_REJECTED,
                422,
                "Private repositories need credential sealing, which this platform has not "
                "configured (AIFP_MASTER_PUBLIC_KEY)",
            )
        secret = json.dumps({"user": (username or "x-access-token").strip(), "token": token})
        sealed = sealer.seal(secret, _token_aad(project.organization_id, source_id))
        payload["token"] = {
            "ciphertext": base64.b64encode(sealed.ciphertext).decode(),
            "nonce": base64.b64encode(sealed.nonce).decode(),
            "wrapped_dek": base64.b64encode(sealed.wrapped_dek).decode(),
            "kek_id": sealed.kek_id,
        }
        del secret
    await session.execute(
        text(
            "INSERT INTO project_sources (id, organization_id, project_id, kind, provider, "
            "repo_url, requested_ref, auth_kind, status, created_by) VALUES (:id, :org, :p, "
            "'git', :provider, :url, :ref, :auth, 'importing', :u)"
        ),
        {
            "id": source_id,
            "org": project.organization_id,
            "p": project.id,
            "provider": repo.provider,
            "url": repo.url,
            "ref": branch,
            "auth": "token_transient" if token else "none",
            "u": user_id,
        },
    )
    await enqueue(
        session,
        job_type=IMPORT_JOB,
        payload=payload,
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
        data={"source_id": str(source_id), "kind": "git", "host": repo.host},
    )
    await audit.record(
        session,
        action="source.git_import",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project_source",
        target_id=source_id,
        # The URL and ref only: whether a token was given, never the token.
        details={"repo_url": repo.url, "ref": branch, "auth_kind": "token_transient" if token
                 else "none"},
    )  # fmt: skip
    created = await get_source(session, project.id, source_id)
    assert created is not None
    return created


class GitImporter(Protocol):
    async def import_exec(
        self, workdir: Path, argv: list[str], *, stdin: str | None, timeout_s: int
    ) -> ExecResult: ...


def _clone_error(result: ExecResult, timeout_s: int, max_mb: int) -> tuple[str, str]:
    """(status, message) for a clone that did not succeed: what the tenant can act on, from git's
    own words, never more than its last line."""
    if result.status == "timed_out":
        return "failed", f"The clone took longer than {timeout_s} s"
    if result.exit_code == 90:
        return "rejected", f"The repository is larger than {max_mb} MB"
    said = (result.stderr or "").strip().splitlines()
    last = said[-1].strip() if said else ""
    lowered = (result.stderr or "").lower()
    if "not found" in lowered and "remote branch" in lowered:
        return "rejected", "The branch or tag was not found in the repository"
    if any(k in lowered for k in ("repository not found", "authentication failed",
                                  "could not read username", "403", "401")):  # fmt: skip
        return "rejected", (
            "The repository was not found, or it is private and the token cannot read it"
        )
    if "proxy" in lowered or "could not resolve" in lowered or "connect" in lowered:
        return "failed", "The Git host could not be reached through the platform's egress proxy"
    return "failed", f"git clone failed: {last[:300]}" if last else "git clone failed"


def _copy_clone(clone: Path, target: Path) -> tuple[int, int]:
    """The clone's files into the repository, without ``.git/`` and ``.ai-factory/``; symbolic
    links are left out (counted as skipped) so nothing can point outside the project.

    An entry the system cannot even inspect is skipped the same way. A symbolic link the clone
    made on Linux, through a Windows workspace mounted in the sandbox, is one: Windows refuses it
    (WinError 1920) instead of reporting a link. Found importing full-stack-fastapi-template,
    whose ``.agents/skills/`` holds such links; on Linux they are reported as links."""
    written = skipped = 0
    for path in sorted(clone.rglob("*")):
        rel = path.relative_to(clone)
        if rel.parts and rel.parts[0] in SKIPPED_ROOTS:
            continue
        try:
            link, folder, regular = path.is_symlink(), path.is_dir(), path.is_file()
        except OSError:
            skipped += 1
            continue
        if link:
            skipped += 1
            continue
        if folder:
            continue
        if not regular:
            skipped += 1
            continue
        destination = target.joinpath(*rel.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        written += 1
    return written, skipped


async def _forget_token(ctx: JobContext, job: Job) -> None:
    """Delete the sealed token from the job's payload once it is no longer needed (SC-31)."""
    if "token" not in job.payload or ctx.system_sessions is None:
        return
    async with ctx.system_sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE jobs SET payload = payload - 'token' WHERE id = :id "
                "AND organization_id = :org"
            ),
            {"id": job.id, "org": job.organization_id},
        )


async def git_import(
    job: Job,
    ctx: JobContext,
    org: UUID,
    project_id: UUID,
    source: SourceRow,
    workspace: WorkspaceService,
    settings: Any,
) -> None:
    """Clone a Git source in an import sandbox (09 SC-30) and commit it as the baseline."""
    source_id = source.id
    last_attempt = job.attempts + 1 >= job.max_attempts
    allowed = list(getattr(settings, "git_allowed_hosts", git.DEFAULT_HOSTS))
    depth = int(getattr(settings, "git_clone_depth", 50))
    timeout_s = int(getattr(settings, "git_clone_timeout_s", 600))
    max_mb = int(getattr(settings, "git_max_repo_mb", 2048))

    async def fail(status: str, message: str) -> None:
        await _forget_token(ctx, job)
        await _fail(ctx, org, project_id, source_id, status, message)

    # Only the sandbox-runner can clone: an import sandbox behind the egress proxy's git port.
    client = getattr(ctx.services.get("sandboxes"), "client", None)
    if client is None or not hasattr(client, "import_exec") or not getattr(client, "egress", False):
        await fail("failed", "Git import needs the sandbox-runner with its egress proxy")
        return
    importer: GitImporter = client
    try:
        repo = git.validate_url(source.repo_url or "", allowed)
        ref = git.validate_ref(source.requested_ref)
        await git.check_resolution(repo.host)
    except git.GitUrlRejectedError as exc:
        await fail("rejected", str(exc))
        return

    stdin = None
    sealed = job.payload.get("token")
    if sealed:
        keyring: sealing.KeyRing | None = ctx.services.get("keyring")
        if keyring is None:
            await fail("failed", "This worker cannot read the token (no master key)")
            return
        try:
            secret = json.loads(
                keyring.unseal(
                    ciphertext=base64.b64decode(sealed["ciphertext"]),
                    nonce=base64.b64decode(sealed["nonce"]),
                    wrapped_dek=base64.b64decode(sealed["wrapped_dek"]),
                    kek_id=int(sealed["kek_id"]),
                    associated_data=_token_aad(org, source_id),
                )
            )
        except (sealing.UnsealError, ValueError, KeyError):
            await fail("failed", "The token could not be read")
            return
        stdin = f"{secret['user']}\n{secret['token']}\n"
        del secret
    elif source.auth_kind == "token_transient":
        # A token was given but is gone: a retry after it was used. Ask for a new import.
        await fail("failed", "The token was already used; start the import again with a token")
        return

    work = workspace.project_dir(org, project_id) / "imports" / str(source_id)
    await asyncio.to_thread(shutil.rmtree, work, True)
    await asyncio.to_thread(work.mkdir, 0o755, True, True)
    argv = ["sh", "-c", git.CLONE_SCRIPT, "aifp-import", "token" if stdin else "none",
            str(depth), str(max_mb), repo.url, *([ref] if ref else [])]  # fmt: skip
    try:
        result = await importer.import_exec(work, argv, stdin=stdin, timeout_s=timeout_s)
    except SandboxUnavailableError as exc:
        log.warning("source_import.git_sandbox", source_id=str(source_id), error=str(exc))
        if last_attempt:
            await fail("failed", "No sandbox was available for the clone; try again later")
            await asyncio.to_thread(shutil.rmtree, work, True)
            return
        raise  # the queue retries; the token stays sealed in the job until then
    finally:
        stdin = None
    await _forget_token(ctx, job)
    try:
        if result.status != "exited" or result.exit_code != 0:
            status, message = _clone_error(result, timeout_s, max_mb)
            log.info("source_import.git_failed", source_id=str(source_id), status=status,
                     exit_code=result.exit_code)  # fmt: skip
            await _fail(ctx, org, project_id, source_id, status, message)
            return
        upstream = (result.stdout or "").strip().splitlines()[-1:] or [""]
        upstream_sha = upstream[0].strip()
        if len(upstream_sha) != 40:
            await _fail(ctx, org, project_id, source_id, "failed", "The clone has no commit")
            return
        clone = work / "import"
        skipped = 0

        def unpack(target: Path) -> int:
            nonlocal skipped
            written, skipped = _copy_clone(clone, target)
            return written

        try:
            commit, files = await workspace.import_baseline(org, project_id, unpack)
        except WorkspaceError as exc:
            await _fail(ctx, org, project_id, source_id, "failed", str(exc))
            return
        await _finish(ctx, workspace, org, project_id, source_id, commit, files, skipped,
                      resolved=upstream_sha,
                      extra={"repo_url": repo.url, "upstream_commit": upstream_sha})  # fmt: skip
    finally:
        await asyncio.to_thread(shutil.rmtree, work, True)


HANDLERS: dict[str, Handler] = {IMPORT_JOB: source_import}
