"""The export-rebuild check (FR-DEL-02, E9.1, P9 slice 6): does the ZIP a person downloads build and
start on its own, from nothing but its files?

A succeeded ``source_zip`` export queues ``export_rebuild`` (:mod:`aifp.exports.service`). This
job reads the stored ZIP, unpacks it into an empty directory (relative paths only, no links, at
most ``MAX_FILES`` files and ``MAX_UNPACKED_BYTES``), and runs the gates of a fresh checkout on it
in a new sandbox: ``compile``, ``backend_start`` and ``frontend_start`` (with ``install`` first
when the runner has the egress proxy, as for any gate run). Where the sandbox can install the
project's dependencies (the egress proxy) it also runs ``build`` and ``unit_tests``
(:func:`rebuild_gates`): the ZIP then proves that it builds and that its own tests pass, not
only that it starts; without the proxy those two would fail on what is not installed, so they
are not asked for. A gate that does not apply to the stack is ``not_run``. The results are
recorded like any gate result (scope ``checkpoint``, named
``export_rebuild``, against the checkpoint's run, else the project's latest), so they carry their
evidence and the false-pass audit covers them, and summarised on the export
(``export_jobs.rebuild``):

- ``passed``: every gate that applied passed;
- ``failed``: one failed or hit an error (``gates`` says which and why);
- ``not_run``: nothing could be checked (no runner, no run to record against, no gate applied),
  with the ``reason``.

The export itself stays downloadable whatever the check finds; the check says whether it is
self-sufficient. ``export.rebuild_checked`` is emitted with the status.

The ZIP is unpacked inside the project's workspace (``<org>/<project>/_rebuild/<export>``,
removed afterwards) when the worker has one: the sandbox-runner mounts only the workspace, and a
directory outside it (the system's temporary directory, before P10 slice 16) was refused, so on
the runner the check could not run at all.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.events.service import emit
from aifp.exports.service import REBUILD_JOB
from aifp.gates.runner import GateOutcome, GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.workspace.paths import PathPolicyError, check_relative

log = get_logger(__name__)

GATES = ["compile", "backend_start", "frontend_start"]
# Asked for as well when the sandbox can install the project's own dependencies (G-17).
INSTALLED_GATES = ["build", "unit_tests"]
CHECKPOINT = "export_rebuild"
MAX_FILES = 50_000
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
CHUNK = 8 * 1024 * 1024


class UnsafeArchiveError(ValueError):
    """The ZIP holds something that is not a plain relative file."""


def unpack(archive: Path, target: Path) -> int:
    """Unpack ``archive`` into the empty directory ``target``; returns the number of files."""
    target.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive) as zipped:
        members = [m for m in zipped.infolist() if not m.is_dir()]
        if len(members) > MAX_FILES:
            msg = f"more than {MAX_FILES} files"
            raise UnsafeArchiveError(msg)
        if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
            msg = "larger than 1 GB unpacked"
            raise UnsafeArchiveError(msg)
        for member in members:
            if stat.S_ISLNK(member.external_attr >> 16):
                msg = f"{member.filename} is a link"
                raise UnsafeArchiveError(msg)
            try:
                relative = check_relative(member.filename)
            except PathPolicyError as exc:
                msg = f"{member.filename!r}: {exc}"
                raise UnsafeArchiveError(msg) from exc
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(member) as source, destination.open("wb") as out:
                shutil.copyfileobj(source, out)
    return len(members)


async def _fetch(store: ObjectStore, key: str, destination: Path) -> None:
    local = store.local_path(key)
    if local is not None:
        await asyncio.to_thread(shutil.copyfile, local, destination)
        return
    offset = 0
    with destination.open("wb") as out:
        while True:
            data, total = await store.read_range(key, offset, CHUNK)
            out.write(data)
            offset += len(data)
            if not data or offset >= total:
                return


def rebuild_gates(sandboxes: Any) -> list[str]:
    """The gates of the check on this sandbox backend: the three every backend can run, and the
    build and the unit tests where the project's dependencies can be installed first."""
    egress = bool(getattr(getattr(sandboxes, "client", None), "egress", False))
    return [*GATES, *INSTALLED_GATES] if egress else list(GATES)


def summary(outcomes: list[GateOutcome]) -> tuple[str, str | None]:
    applied = [o for o in outcomes if o.status != "not_run"]
    if not applied:
        return "not_run", "No gate applies to the project's stack"
    if any(o.status in {"fail", "error"} for o in applied):
        return "failed", None
    return "passed", None


async def _record(
    ctx: JobContext,
    org: UUID,
    project: UUID,
    export_id: UUID,
    status: str,
    *,
    gates: list[dict[str, Any]] | None = None,
    reason: str | None = None,
) -> None:
    value: dict[str, Any] = {"status": status}
    if status not in {"queued", "running"}:
        value.update(gates=gates or [], reason=reason, checked_at=datetime.now(UTC).isoformat())
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        # A result is recorded once: a delivery that finds one already there changes nothing.
        recorded = await s.execute(
            text(
                "UPDATE export_jobs SET rebuild = CAST(:r AS jsonb) WHERE id = :id "
                "AND (rebuild IS NULL OR rebuild->>'status' IN ('queued', 'running'))"
            ),
            {"r": json.dumps(value), "id": export_id},
        )
        if recorded.rowcount and status != "running":  # type: ignore[attr-defined]
            await emit(
                s,
                organization_id=org,
                project_id=project,
                type="export.rebuild_checked",
                data={"export_id": str(export_id), "status": status, "reason": reason},
            )


@contextlib.contextmanager
def _scratch(workspace: Any, org: UUID, project: UUID, export_id: UUID) -> Iterator[Path]:
    """A directory for the check: in the project's workspace, which the sandbox-runner mounts,
    when the worker has one, else the system's temporary directory (local sandboxes)."""
    if workspace is None:
        with tempfile.TemporaryDirectory(prefix="aifp-rebuild-") as tmp:
            yield Path(tmp)
        return
    path = Path(workspace.root) / str(org) / str(project) / "_rebuild" / export_id.hex
    shutil.rmtree(path, ignore_errors=True)  # what a lost worker left
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


async def export_rebuild(job: Job, ctx: JobContext) -> None:
    org = job.organization_id
    if org is None:
        msg = f"{REBUILD_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    export_id = UUID(str(job.payload["export_id"]))
    project = UUID(str(job.payload["project_id"]))
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        row = (
            await s.execute(
                text(
                    "SELECT e.kind, e.status, e.object_key, e.rebuild->>'status' AS checked, "
                    "v.commit_sha, COALESCE(v.run_id, ("
                    "SELECT r.id FROM execution_runs r WHERE r.project_id = e.project_id "
                    "ORDER BY r.run_no DESC LIMIT 1)) AS run_id FROM export_jobs e "
                    "JOIN project_versions v ON v.id = e.version_id WHERE e.id = :id"
                ),
                {"id": export_id},
            )
        ).one_or_none()
    if row is None or row.kind != "source_zip" or row.status != "succeeded" or not row.object_key:
        return  # deleted, or not a downloadable source ZIP
    if row.checked not in {None, "queued", "running"}:
        # Checked already: a delivery after a lost worker does not run the gates again (E8.4).
        log.info("export.rebuild_already_checked", export_id=str(export_id), status=row.checked)
        return
    gates: GateRunner | None = ctx.services.get("gates")
    if gates is None or gates.sandboxes is None:
        await _record(ctx, org, project, export_id, "not_run", reason="No sandbox runner")
        return
    if row.run_id is None:
        why = "The project has no run to record the gates against"
        await _record(ctx, org, project, export_id, "not_run", reason=why)
        return
    await _record(ctx, org, project, export_id, "running")
    store: ObjectStore = ctx.services["object_store"]
    with _scratch(ctx.services.get("workspace"), org, project, export_id) as tmp:
        archive = tmp / "export.zip"
        target = tmp / "app"
        try:
            await _fetch(store, row.object_key, archive)
            files = await asyncio.to_thread(unpack, archive, target)
        except (UnsafeArchiveError, zipfile.BadZipFile, OSError) as exc:
            await _record(ctx, org, project, export_id, "failed", reason=f"The ZIP: {exc}")
            return
        outcomes = await gates.run(
            organization_id=org,
            project_id=project,
            run_id=row.run_id,
            task_id=None,
            gates=rebuild_gates(gates.sandboxes),
            workdir=target,
            commit_sha=str(row.commit_sha).strip(),
            scope="checkpoint",
            checkpoint_name=CHECKPOINT,
        )
    status, reason = summary(outcomes)
    results = [{"gate_type": o.gate_type, "status": o.status, "reason": o.reason} for o in outcomes]
    await _record(ctx, org, project, export_id, status, gates=results, reason=reason)
    log.info("export.rebuild_checked", export_id=str(export_id), status=status, files=files)


HANDLERS: dict[str, Handler] = {REBUILD_JOB: export_rebuild}
