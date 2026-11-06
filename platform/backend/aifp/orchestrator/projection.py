"""Feeds the ``.ai-factory/`` projection (14 §10, E3.12) from the database and writes it.

:func:`gather` reads what the renderer needs in the caller's tenant transaction: the project row,
current ``project_summary`` / ``architecture_summary`` / ``convention`` / ``decision`` memory,
the run's request (a build made from a plan run takes the plan run's request) and its tasks with
their status.
:func:`write` takes the project's merge lock and commits the rendering on the run branch, so
checkpoint gates validate, and checkpoint tags point at, a commit that includes it.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.projects.models import Project
from aifp.workspace.projection import PlanTask, ProjectionInput, render
from aifp.workspace.service import WorkspaceService

PROJECTED_KINDS = (
    MemoryKind.PROJECT_SUMMARY,
    MemoryKind.ARCHITECTURE_SUMMARY,
    MemoryKind.CONVENTION,
    MemoryKind.DECISION,
)


async def _request(session: AsyncSession, run: ExecutionRun) -> str | None:
    prompt = (run.params or {}).get("prompt")
    if prompt:
        return str(prompt)
    source_id = (run.params or {}).get("plan_run_id")
    if not source_id:
        return None
    source = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == UUID(str(source_id)))
    )
    found = (source.params or {}).get("prompt") if source is not None else None
    return str(found) if found else None


async def gather(session: AsyncSession, run: ExecutionRun) -> ProjectionInput:
    project = await session.scalar(select(Project).where(Project.id == run.project_id))
    if project is None:
        msg = f"project {run.project_id} not found"
        raise LookupError(msg)
    entries = await memory.current_of_kinds(session, run.project_id, PROJECTED_KINDS)
    by_kind: dict[str, list[tuple[str, str]]] = {}
    for entry in entries:
        by_kind.setdefault(entry.kind, []).append((entry.scope_key, entry.content))
    rows = list(await session.scalars(select(ExecutionTask).where(ExecutionTask.run_id == run.id)))
    status = {t.task_key: t for t in rows}
    planned = [t for t in (run.plan or {}).get("tasks", []) if t.get("key") in status]
    planned_keys = {t["key"] for t in planned}
    tasks = [
        PlanTask(
            key=t["key"],
            title=status[t["key"]].title,
            status=status[t["key"]].status,
            depends_on=tuple(t.get("depends_on") or ()),
            role=status[t["key"]].role,
            gates=tuple(status[t["key"]].gates or ()),
        )
        for t in planned
    ]
    inserted = sorted(
        (t for t in rows if t.task_key not in planned_keys),
        key=lambda t: (int((t.spec or {}).get("seq", 0)), t.task_key),
    )
    tasks += [
        PlanTask(
            key=t.task_key,
            title=t.title,
            status=t.status,
            role=t.role,
            gates=tuple(t.gates or ()),
            inserted=True,
        )
        for t in inserted
    ]
    summary = by_kind.get(MemoryKind.PROJECT_SUMMARY.value, [])
    architecture = by_kind.get(MemoryKind.ARCHITECTURE_SUMMARY.value, [])
    return ProjectionInput(
        project_name=project.name,
        run_no=run.run_no,
        created=run.created_at.date(),
        project_description=project.description,
        tech_stack=dict(project.tech_stack or {}),
        project_summary=summary[0][1] if summary else None,
        architecture_summary=architecture[0][1] if architecture else None,
        conventions=tuple(sorted(by_kind.get(MemoryKind.CONVENTION.value, []))),
        decisions=tuple(sorted(by_kind.get(MemoryKind.DECISION.value, []))),
        original_request=await _request(session, run),
        tasks=tuple(tasks),
    )


async def write(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    org: UUID,
    run: ExecutionRun,
    projection: ProjectionInput,
) -> str | None:
    """Commit the rendering on ``aif/run/<n>``; None when nothing changed."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        # The project's merge lock (08 §A15.2 step 6): no task merge interleaves with the commit.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"merge:{run.project_id}"},
        )
        return await workspace.commit_context(org, run.project_id, run.run_no, render(projection))
