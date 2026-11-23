"""An extend project's feature as stories and acceptance criteria (17 §5.1 step 4, FR-EXT-09; E4).

:func:`prepare` runs in the planner job of an extend project's feature run, before the planner:

1. the request is kept as a project document (``prompt-<n>.md``, as an ``analyze`` run keeps
   its prompt), so every story traces to a stored input;
2. it is ingested, and the requirements analyst reads it (one structured model call through the
   gateway: routing, budgets, ledger), writing requirements, user stories and their acceptance
   criteria into the project's requirements (the Requirements page shows them);
3. ``run.summary["stories"]`` lists them by key; the planner's brief gives them, each task names
   the keys it implements, and the plan approval shows them.

Stories that cannot be written (no gateway, a provider error, a request with nothing to extract)
never stop the feature: the run records why and plans from the request as before.

A feature built from items pulled from a project-management tool (``params.external_items``, 17
§6; any project's feature) already has its stories: the items' requirements and their criteria
are listed as they are, with no model call.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, text

from aifp.agents import analyst
from aifp.context import ingest as ingestion
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.documents import service as documents
from aifp.jobs.worker import JobContext
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.states import TERMINAL_RUN

log = get_logger(__name__)

MAX_STORIES = 40


async def prepare(ctx: JobContext, org: UUID, run_id: UUID) -> dict[str, Any] | None:
    """Write the feature's stories; returns what was recorded, or None when the run needs none
    (not an extend project's feature) or has them already."""
    store: ObjectStore | None = ctx.services.get("object_store")
    gateway = ctx.services.get("llm_gateway")
    sessions = ctx.app_sessions
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        if run is None or run.status in TERMINAL_RUN or run.plan_version != 0:
            return None
        external = list((run.params or {}).get("external_items") or [])
        if run.kind != "feature" or not (external or (run.params or {}).get("extend")):
            return None
        if (run.summary or {}).get("stories"):
            return None
        prompt = str((run.params or {}).get("prompt") or "").strip()
        project_id, requested_by = run.project_id, run.requested_by

    async def record(outcome: dict[str, Any]) -> dict[str, Any]:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            current = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
            )
            if current is not None and current.status not in TERMINAL_RUN:
                current.summary = {**(current.summary or {}), "stories": outcome}
        return outcome

    if external:
        ids = [UUID(str(i["requirement_id"])) for i in external if i.get("requirement_id")]
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            listed = await stories_by_ids(session, ids)
        return await record({"status": "ready", "source": "integration", "items": listed})
    if not prompt or store is None or gateway is None:
        why = "no request" if not prompt else "this worker has no model gateway or store"
        return await record({"status": "unavailable", "reason": why, "items": []})
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        document_id = await documents.store_prompt(
            session,
            organization_id=org,
            project_id=project_id,
            prompt=prompt,
            store=store,
            user_id=requested_by,
        )
    status = await ingestion.ingest(sessions, store, org, document_id)
    if status != "ingested":
        return await record(
            {"status": "failed", "reason": f"the request was not read ({status})", "items": []}
        )
    result = await analyst.extract(sessions, gateway, org, document_id)
    if result.get("status") == "failed":
        return await record(
            {
                "status": "failed",
                "reason": str(result.get("error") or "the analyst could not run")[:300],
                "document_id": str(document_id),
                "items": [],
            }
        )
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        items = await stories_of(session, document_id)
    log.info("feature_stories.ready", run_id=str(run_id), stories=len(items))
    return await record({"status": "ready", "document_id": str(document_id), "items": items})


async def stories_of(session: Any, document_id: UUID) -> list[dict[str, Any]]:
    """The requirements derived from a document, with their acceptance criteria."""
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT r.id, r.req_key, r.kind, r.title, r.priority FROM "
                "project_requirements r JOIN requirement_links l ON l.requirement_id = r.id "
                "WHERE l.relation = 'derived_from' AND l.target_kind = 'document_chunk' "
                "AND l.target_id IN (SELECT id FROM document_chunks WHERE document_id = :d) "
                "AND r.parent_id IS NULL ORDER BY r.req_key LIMIT :n"
            ),
            {"d": document_id, "n": MAX_STORIES},
        )
    ).all()
    return await _with_criteria(session, rows)


async def stories_by_ids(session: Any, ids: list[UUID]) -> list[dict[str, Any]]:
    """Requirements by id (pulled items' requirements), with their acceptance criteria."""
    if not ids:
        return []
    rows = (
        await session.execute(
            text(
                "SELECT id, req_key, kind, title, priority FROM project_requirements "
                "WHERE id = ANY(CAST(:ids AS uuid[])) ORDER BY req_key LIMIT :n"
            ),
            {"ids": [str(i) for i in ids], "n": MAX_STORIES},
        )
    ).all()
    return await _with_criteria(session, rows)


async def _with_criteria(session: Any, rows: Any) -> list[dict[str, Any]]:
    if not rows:
        return []
    criteria = (
        await session.execute(
            text(
                "SELECT parent_id, req_key, title FROM project_requirements "
                "WHERE parent_id = ANY(CAST(:ids AS uuid[])) ORDER BY req_key"
            ),
            {"ids": [str(r.id) for r in rows]},
        )
    ).all()
    by_parent: dict[Any, list[dict[str, str]]] = {}
    for c in criteria:
        by_parent.setdefault(c.parent_id, []).append({"key": c.req_key, "title": c.title})
    return [
        {
            "key": r.req_key,
            "kind": r.kind,
            "title": r.title,
            "priority": r.priority,
            "criteria": by_parent.get(r.id, []),
        }
        for r in rows
    ]


def brief_text(stories: dict[str, Any] | None) -> str:
    """The stories for the planner's brief; empty when there are none."""
    items = (stories or {}).get("items") or []
    if not items:
        return ""
    lines = [
        "Stories and acceptance criteria of this feature (from the request; each task lists the "
        "keys it implements in `requirements`, and the tests name them):"
    ]
    for item in items:
        lines.append(f"- {item['key']} ({item['kind']}, {item.get('priority') or 'should'}): "
                     f"{item['title']}")  # fmt: skip
        lines += [f"  - {c['key']}: {c['title']}" for c in item.get("criteria") or []]
    return "\n".join(lines)
