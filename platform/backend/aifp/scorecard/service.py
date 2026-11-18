"""Scorecards are computed by a worker job, once per commit, and kept in the object store.

The api asks for the scorecard of a project's current checkpoint: the stored one when it exists,
else it queues :func:`scorecard_assess` and answers that it is being computed. A commit's code
never changes, so its scorecard is computed once per version of the checks (``assess.VERSION``).
Nothing outside the commit is read.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore, project_key
from aifp.exports import rules
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.scorecard import assess
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

SCORECARD_JOB = "scorecard_assess"
MAX_FILES = 5000
MAX_TOTAL_BYTES = 48 * 1024 * 1024
MAX_STORED_BYTES = 4 * 1024 * 1024


def key_for(org_id: UUID, project_id: UUID, commit: str) -> str:
    return project_key(org_id, project_id, "scorecards", f"v{assess.VERSION}", f"{commit}.json")


async def stored(
    store: ObjectStore, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, Any] | None:
    """The scorecard computed for ``commit``, or None while there is none."""
    key = key_for(org_id, project_id, commit)
    if not await store.exists(key):
        return None
    try:
        data = json.loads(await store.read_head(key, MAX_STORED_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def request(session: AsyncSession, org_id: UUID, project_id: UUID, commit: str) -> None:
    """Queue the scorecard of ``commit`` (once: an identical job in progress is kept)."""
    await enqueue(
        session,
        job_type=SCORECARD_JOB,
        payload={"project_id": str(project_id), "commit": commit},
        organization_id=org_id,
        queue="default",
        dedupe_key=f"scorecard:{project_id}:{commit}:v{assess.VERSION}",
        priority=40,
        max_attempts=2,
    )


async def compute(
    workspace: WorkspaceService,
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    commit: str,
) -> dict[str, Any]:
    """The scorecard of ``commit``: the stored one, else computed now and stored. Raises
    :class:`WorkspaceError` when the commit cannot be read."""
    existing = await stored(store, org_id, project_id, commit)
    if existing is not None:
        return existing
    tree = await workspace.tree(org_id, project_id, commit)
    chosen = []
    total = 0
    for entry in tree:
        if rules.exclusion(entry.path, rules.Options()) is not None:
            continue
        if entry.size > assess.MAX_FILE_BYTES or total + entry.size > MAX_TOTAL_BYTES:
            continue
        chosen.append(entry)
        total += entry.size
        if len(chosen) >= MAX_FILES:
            break
    blobs = await workspace.read_blobs(org_id, project_id, [e.blob for e in chosen])
    files = {e.path: blobs[e.blob] for e in chosen if e.blob in blobs}
    card = await asyncio.to_thread(assess.assess, files)
    card.update(commit=commit, computed_at=datetime.now(UTC).isoformat())
    with tempfile.TemporaryDirectory(prefix="aifp-scorecard-") as tmp:
        path = Path(tmp) / "scorecard.json"
        path.write_text(json.dumps(card), encoding="utf-8")
        await store.put_file(
            key_for(org_id, project_id, commit), path, content_type="application/json"
        )
    log.info(
        "scorecard.done",
        project_id=str(project_id),
        commit=commit,
        overall=card["overall"],
        files=card["files_assessed"],
    )
    return card


REPORT_PLACES = 8


def report_markdown(card: dict[str, Any], *, version_no: int | None, target: float) -> str:
    """The scorecard as a readable report: the score, each area, and what to fix where."""
    commit = str(card.get("commit") or "")[:12]
    version = f"version {version_no}" if version_no is not None else "this version"
    lines = [
        "# Production readiness",
        "",
        f"The automatic production review of {version} (commit `{commit}`), scored "
        f"{str(card.get('computed_at') or '')[:16].replace('T', ' ')} UTC: "
        f"**{card.get('overall')} / 10** (the target before delivery is {target}).",
        "",
        "| Area | Score | To fix |",
        "|---|---|---|",
    ]
    areas = [a for a in card.get("areas") or [] if isinstance(a, dict)]
    for area in areas:
        open_ = [c for c in area.get("checks") or [] if c.get("status") != "pass"]
        lines.append(f"| {area.get('label')} | {area.get('score')} | {len(open_)} |")
    lines += ["", "## What to fix", ""]
    found = False
    for area in areas:
        for check in area.get("checks") or []:
            if check.get("status") == "pass":
                continue
            found = True
            status = "failing" if check.get("status") == "fail" else "to improve"
            lines.append(f"### {area.get('label')}: {check.get('label')} ({status})")
            lines += ["", str(check.get("detail") or "")]
            if check.get("fix"):
                lines += ["", f"Fix: {check['fix']}"]
            evidence = [e for e in check.get("evidence") or [] if isinstance(e, dict)]
            if evidence:
                places = [
                    f"`{e.get('file')}:{e.get('line')}`" if e.get("line") else f"`{e.get('file')}`"
                    for e in evidence[:REPORT_PLACES]
                ]
                more = len(evidence) - len(places)
                lines += [
                    "",
                    "Where: " + ", ".join(places) + (f", and {more} more" if more else ""),
                ]
            lines.append("")
    if not found:
        lines.append("Every check passed.")
    return "\n".join(lines).rstrip() + "\n"


async def report_files(
    workspace: WorkspaceService,
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    *,
    version_no: int | None,
    target: float,
) -> list[tuple[str, bytes]]:
    """What an export adds for the readiness of its commit: the report and the raw scorecard."""
    card = await compute(workspace, store, org_id, project_id, commit)
    return [
        (
            "READINESS_REPORT.md",
            report_markdown(card, version_no=version_no, target=target).encode("utf-8"),
        ),
        ("reports/readiness-scorecard.json", json.dumps(card, indent=2).encode("utf-8")),
    ]


async def scorecard_assess(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = f"{SCORECARD_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    workspace: WorkspaceService = ctx.services["workspace"]
    store: ObjectStore = ctx.services["object_store"]
    try:
        await compute(
            workspace,
            store,
            job.organization_id,
            UUID(str(job.payload["project_id"])),
            str(job.payload["commit"]),
        )
    except WorkspaceError as exc:
        msg = f"the commit could not be read: {exc}"
        raise PermanentJobError(msg) from exc


HANDLERS: dict[str, Handler] = {SCORECARD_JOB: scorecard_assess}
