"""The screens of a person's public Figma prototype, mapped once per project (``design_map``).

Figma's REST API answers no request without a token, even for a file anyone with the link may
view. The runner's design companion opens the prototype viewer instead, with no sign-in, and
reads each screen as its screen-reader mirror: the frame's name, its text and a link for every
hotspot (``sandbox_runner.design``). Following every link from the prototype's start and from
each flow's start takes minutes, longer than a tool call may wait, so it is this job's:

- queued (:func:`queue`) when a run's starter kit is applied on a project whose references hold a
  Figma link, and by ``design.view`` when an agent asks for the screens before a map exists;
- run once per project and file (``dedupe_key``), its answer kept in the project's objects
  (:func:`key`): ``{file_key, start, flows, frames: [{node_id, name, text, links}], complete,
  built_at}``, or ``{error}`` when the prototype could not be opened.

The map's names and text are the design's, untrusted: ``design.view`` marks and scans them.
"""

from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore, ObjectStoreError, project_key
from aifp.documents import design_references
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import JobContext, PermanentJobError

log = structlog.get_logger(__name__)

MAP_JOB = "design_map"
QUEUE = "ingestion"
MAP_TIMEOUT_S = 1500
MAX_FRAMES = 40
MAX_MAP_BYTES = 2 * 1024 * 1024


def key(org_id: UUID, project_id: UUID, file_key: str) -> str:
    return project_key(org_id, project_id, "design", f"figma-{file_key}.json")


async def queue(
    session: AsyncSession,
    *,
    org_id: UUID,
    project_id: UUID,
    file_key: str,
    node_id: str | None,
) -> bool:
    """Queue the map of ``file_key`` for the project (in the caller's transaction); False when
    one is already queued or running."""
    return await enqueue(
        session,
        job_type=MAP_JOB,
        payload={"project_id": str(project_id), "file_key": file_key, "node_id": node_id},
        organization_id=org_id,
        queue=QUEUE,
        dedupe_key=f"design-map:{project_id}:{file_key}",
        max_attempts=2,
    )


async def queue_for(
    session: AsyncSession, *, org_id: UUID, project_id: UUID, description: str | None
) -> int:
    """Queue the map of every Figma link of a project description (a new project, a changed
    description), so the screens are known before the plan is made. Returns how many were
    queued."""
    queued = 0
    for url in design_references.links(description):
        ref = design_references.figma_ref(url)
        if ref is None:
            continue
        queued += await queue(
            session,
            org_id=org_id,
            project_id=project_id,
            file_key=ref.file_key,
            node_id=ref.start_id or ref.node_id,
        )
    return queued


def plan_screens(found: Any) -> list[dict[str, Any]]:
    """A stored map's screens for the planner: node id (``39:439``), name, where its links
    lead and a little of its own text: the words most screens share (the sidebar, the top bar)
    are left out, so each screen's text is what sets it apart. Empty for a map that failed."""
    if not isinstance(found, dict) or found.get("error"):
        return []
    frames = [f for f in found.get("frames") or [] if isinstance(f, dict) and f.get("node_id")]
    words = [
        [w.strip() for w in str(f.get("text") or "").split(" · ") if w.strip()] for f in frames
    ]
    seen: dict[str, int] = {}
    for own in words:
        for word in set(own):
            seen[word] = seen.get(word, 0) + 1
    shared = {w for w, n in seen.items() if len(frames) > 2 and n > len(frames) / 2}
    return [
        {
            "node_id": str(frame["node_id"]).replace("-", ":"),
            "name": str(frame.get("name") or ""),
            "links": sorted(
                {
                    f"{link['label']} -> {str(link['to']).replace('-', ':')}"
                    for link in frame.get("links") or []
                    if link.get("label")
                }
            )[:30],
            "text": " · ".join(w for w in own if w not in shared)[:300],
        }
        for frame, own in zip(frames, words, strict=True)
    ]


async def read(store: ObjectStore, org_id: UUID, project_id: UUID, file_key: str) -> Any:
    """The stored map (or its error), or None when there is none yet."""
    name = key(org_id, project_id, file_key)
    try:
        if not await store.exists(name):
            return None
        return json.loads(await store.read_head(name, MAX_MAP_BYTES))
    except (ObjectStoreError, ValueError):
        return None


async def write(
    store: ObjectStore, org_id: UUID, project_id: UUID, file_key: str, found: dict[str, Any]
) -> None:
    body = json.dumps(found, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="aifp-design-") as folder:
        path = Path(folder) / "map.json"
        path.write_bytes(body[:MAX_MAP_BYTES])
        await store.put_file(
            key(org_id, project_id, file_key), path, content_type="application/json"
        )


def _frames(answer: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for frame in answer.get("frames") or []:
        if not isinstance(frame, dict) or not frame.get("node_id"):
            continue
        links = [
            {"label": str(link.get("label") or "")[:120], "to": str(link.get("to") or "")}
            for link in frame.get("links") or []
            if isinstance(link, dict) and link.get("to")
        ]
        out.append(
            {
                "node_id": str(frame["node_id"]),
                "name": str(frame.get("name") or "")[:160],
                "text": str(frame.get("text") or "")[:700],
                "links": links[:80],
            }
        )
    return out


async def design_map(job: Job, ctx: JobContext) -> None:
    """Map the prototype through the runner and keep the answer in the project's objects."""
    try:
        project_id = UUID(str(job.payload["project_id"]))
        file_key = str(job.payload["file_key"])
        node_id = job.payload.get("node_id")
    except (KeyError, ValueError, TypeError) as exc:
        raise PermanentJobError("design_map needs project_id and file_key") from exc
    if job.organization_id is None:
        raise PermanentJobError("design_map needs the job's organization")
    store: ObjectStore | None = ctx.services.get("object_store")
    if store is None:
        raise PermanentJobError("this worker has no object store")
    sandboxes = ctx.services.get("sandboxes")
    # The planner waits for a map (planner.py): it always gets one, an error at worst.
    answer: dict[str, Any] | None = None
    if sandboxes is not None:
        try:
            answer = await sandboxes.client.design_view(
                file_key=file_key,
                mode="map",
                node_id=str(node_id) if node_id else None,
                max_frames=MAX_FRAMES,
                timeout_s=MAP_TIMEOUT_S,
            )
        except Exception as exc:  # kept as the map's error, never retried
            answer = {"ok": False, "error": f"the design viewer failed: {type(exc).__name__}"}
    built_at = datetime.now(UTC).isoformat()
    if answer is None:
        found: dict[str, Any] = {
            "file_key": file_key,
            "error": "the platform's sandbox runner cannot open designs",
            "built_at": built_at,
        }
    elif not answer.get("ok"):
        found = {
            "file_key": file_key,
            "error": str(answer.get("error") or "the prototype could not be opened")[:300],
            "built_at": built_at,
        }
    else:
        found = {
            "file_key": file_key,
            "start": answer.get("start"),
            "flows": [
                {"name": str(f.get("name") or "")[:120], "node_id": f.get("node_id")}
                for f in answer.get("flows") or []
                if isinstance(f, dict)
            ],
            "frames": _frames(answer),
            "complete": bool(answer.get("complete")),
            "built_at": built_at,
        }
    await write(store, job.organization_id, project_id, file_key, found)
    log.info(
        "design.map_built",
        project_id=str(project_id),
        file_key=file_key,
        frames=len(found.get("frames") or []),
        error=found.get("error"),
    )


HANDLERS = {MAP_JOB: design_map}

__all__ = [
    "HANDLERS",
    "MAP_JOB",
    "design_map",
    "key",
    "plan_screens",
    "queue",
    "queue_for",
    "read",
    "write",
]
