"""Agents and agent executions (13 §2.12). Read-only.

- **Agent monitor** ``GET /projects/{id}/agents`` (``project:view``): one row per role that has
  tasks in the run (``run_id``; the project's latest run by default). ``status`` is derived from
  the role's current task and is never stored (04 §2). Tokens and cost are the sums of the role's
  attempts in that run.
- **Attempts** ``GET /agent-executions`` (``project:view``): newest first; filters ``run_id``,
  ``task_id``, ``role``, ``status``. ``GET /agent-executions/{id}`` adds the routing decision, the
  context manifest (what the agent was given, per layer) and the validated output.
- **Transcript** ``GET /agent-executions/{id}/messages`` (``project:view_code``): the stored
  messages by ``seq``. Contents are stored after redaction and bounded to 64 KiB each (a longer
  one is ``{truncated, sha256, head}``), so they are returned inline. The ``system`` entry holds
  only the playbook role and prefix hash, never the prompt text.
- **Calls** ``GET /agent-executions/{id}/usage`` (``project:view_costs``): one row per model call
  from the usage ledger.
- **Catalogue** ``GET /agents/definitions`` (any signed-in user): the platform's roles with their
  description, default tier and allowed tools.

Not served yet: ``GET /agent-executions/{id}/playbook`` (the rendered playbook is not stored).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import Page
from aifp.core.db import tenant_transaction
from aifp.core.errors import not_found
from aifp.core.pagination import DEFAULT_LIMIT, decode_cursor, encode_cursor, invalid_cursor
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require
from aifp.tools.specs import implemented

router = APIRouter(tags=["agents"])

MAX_PAGE = 200
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
RoleQuery = Annotated[str | None, Query(pattern=r"^[a-z_]{1,40}$")]
ExecutionStatus = Literal[
    "running",
    "reported",
    "needs_human_input",
    "failed",
    "cancelled",
    "budget_denied",
    "interrupted",
]
AgentStatus = Literal[
    "pending", "running", "waiting", "retrying", "completed", "failed", "cancelled"
]

# The role's current task: the one being worked on, else the one that needs attention, else the
# next to start, else the last finished.
_TASK_ORDER = (
    "running", "retrying", "waiting", "blocked", "failed", "ready", "pending",
    "completed", "skipped", "cancelled",
)  # fmt: skip
_AGENT_STATUS: dict[str, AgentStatus] = {
    "running": "running",
    "retrying": "retrying",
    "waiting": "waiting",
    "blocked": "failed",
    "failed": "failed",
    "ready": "pending",
    "pending": "pending",
    "completed": "completed",
    "skipped": "cancelled",
    "cancelled": "cancelled",
}
_ACTIVE = frozenset({"running", "retrying", "waiting", "ready", "pending"})


class TaskRef(BaseModel):
    id: UUID
    title: str
    task_key: str


class Tokens(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_write: int


class AgentRowOut(BaseModel):
    role: str
    name: str
    responsibility: str
    current_task: TaskRef | None
    status: AgentStatus
    model: str | None
    tier: str | None
    tokens: Tokens
    cost_usd: Decimal
    started_at: datetime | None
    completed_at: datetime | None
    retry_count: int
    executions: int
    tasks_total: int
    tasks_completed: int


class AgentListOut(BaseModel):
    run_id: UUID | None
    items: list[AgentRowOut]


class ExecutionUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_write_input_tokens: int
    cost_usd: Decimal


class AgentExecutionOut(BaseModel):
    id: UUID
    run_id: UUID
    task_id: UUID
    task_key: str
    task_title: str
    role: str
    execution_no: int
    attempt_no: int
    attempt_kind: Literal["initial", "retry", "continuation"]
    status: ExecutionStatus
    error_class: str | None
    model: str | None
    provider: str | None
    tier: str | None
    effort: str | None
    escalated: bool
    tool_turns: int
    tool_calls: int
    usage: ExecutionUsage
    started_at: datetime
    completed_at: datetime | None
    error: dict[str, Any] | None


class AgentExecutionDetailOut(AgentExecutionOut):
    continues_agent_execution_id: UUID | None
    definition_version: int
    manifest_version: str
    route_decision: dict[str, Any] | None
    context_manifest: dict[str, Any]
    output: dict[str, Any] | None
    attempt_commit: str | None


class AgentMessageOut(BaseModel):
    seq: int
    type: str
    tool_name: str | None
    tool_call_id: str | None
    content: Any
    content_tokens: int | None
    is_error: bool
    duration_ms: int | None
    created_at: datetime


class ModelCallOut(BaseModel):
    id: UUID
    model: str
    provider: str
    tier: str
    effort: str | None
    call_kind: str
    routing_reason: str
    served_by_fallback: bool
    retry_no: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_write_input_tokens: int
    cost_usd: Decimal | None  # null: unknown (a served model with no registry price)
    latency_ms: int | None
    status: str
    error_code: str | None
    stop_reason: str | None
    created_at: datetime


class AgentDefinitionOut(BaseModel):
    role: str
    name: str
    description: str
    role_kind: str
    default_tier: str
    default_effort: str | None
    allowed_tools: list[str]
    max_tool_turns: int


class AgentDefinitionsOut(BaseModel):
    items: list[AgentDefinitionOut]


_EXECUTION_COLUMNS = (
    "e.id, e.run_id, e.task_id, t.task_key, t.title, e.role, e.execution_no, e.attempt_no, "
    "e.attempt_kind, e.status, e.error_class, m.model_id, p.kind AS provider, e.tier, e.effort, "
    "e.escalated, e.tool_turns, e.tool_calls, e.input_tokens, e.output_tokens, "
    "e.cache_read_input_tokens, e.cache_write_input_tokens, e.cost_usd, e.started_at, "
    "e.completed_at, e.error"
)
_EXECUTION_FROM = (
    "FROM agent_executions e JOIN execution_tasks t ON t.id = e.task_id "
    "LEFT JOIN model_configurations m ON m.id = e.model_config_id "
    "LEFT JOIN model_providers p ON p.id = m.provider_id "
)
# The newest enabled definition per role: an organization's own overrides the platform's.
_DEFINITIONS = (
    "SELECT DISTINCT ON (role) role, name, description, role_kind, default_tier, default_effort, "
    "allowed_tools, max_tool_turns FROM agent_definitions WHERE enabled "
    "ORDER BY role, (organization_id IS NULL), version DESC"
)


def _execution_fields(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "task_id": row.task_id,
        "task_key": row.task_key,
        "task_title": row.title,
        "role": row.role,
        "execution_no": row.execution_no,
        "attempt_no": row.attempt_no,
        "attempt_kind": row.attempt_kind,
        "status": row.status,
        "error_class": row.error_class,
        "model": row.model_id,
        "provider": row.provider,
        "tier": row.tier,
        "effort": row.effort,
        "escalated": row.escalated,
        "tool_turns": row.tool_turns,
        "tool_calls": row.tool_calls,
        "usage": ExecutionUsage(
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cache_read_input_tokens=row.cache_read_input_tokens,
            cache_write_input_tokens=row.cache_write_input_tokens,
            cost_usd=row.cost_usd,
        ),
        "started_at": row.started_at,
        "completed_at": row.completed_at,
        "error": row.error,
    }


async def _view(db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission) -> None:
    require(await load_access(db, user_id=user_id, project_id=project_id), permission)


async def _known_execution(db: DbDep, project_id: UUID, execution_id: UUID) -> None:
    known = await db.scalar(
        text("SELECT 1 FROM agent_executions WHERE project_id = :p AND id = :id"),
        {"p": project_id, "id": execution_id},
    )
    if known is None:
        raise not_found()


@router.get("/agents/definitions", response_model=AgentDefinitionsOut)
async def agent_definitions(db: DbDep, principal: PrincipalDep) -> AgentDefinitionsOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        rows = (await db.execute(text(_DEFINITIONS))).all()
    return AgentDefinitionsOut(
        items=[
            AgentDefinitionOut(
                role=r.role,
                name=r.name,
                description=r.description,
                role_kind=r.role_kind,
                default_tier=r.default_tier,
                default_effort=r.default_effort,
                allowed_tools=implemented(r.allowed_tools),
                max_tool_turns=r.max_tool_turns,
            )
            for r in rows
        ]
    )


@router.get("/projects/{project_id}/agents", response_model=AgentListOut)
async def agent_monitor(
    project_id: UUID, db: DbDep, principal: PrincipalDep, run_id: UUID | None = None
) -> AgentListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        if run_id is None:
            run_id = await db.scalar(
                text(
                    "SELECT id FROM execution_runs WHERE project_id = :p "
                    "ORDER BY run_no DESC LIMIT 1"
                ),
                {"p": project_id},
            )
        if run_id is None:
            return AgentListOut(run_id=None, items=[])
        tasks = (
            await db.execute(
                text(
                    "SELECT id, role, title, task_key, status, attempt_count, updated_at "
                    "FROM execution_tasks WHERE project_id = :p AND run_id = :r"
                ),
                {"p": project_id, "r": run_id},
            )
        ).all()
        totals = {
            r.role: r
            for r in await db.execute(
                text(
                    "SELECT role, count(*) AS executions, "
                    "COALESCE(sum(input_tokens), 0) AS input, "
                    "COALESCE(sum(output_tokens), 0) AS output, "
                    "COALESCE(sum(cache_read_input_tokens), 0) AS cache_read, "
                    "COALESCE(sum(cache_write_input_tokens), 0) AS cache_write, "
                    "COALESCE(sum(cost_usd), 0) AS cost, min(started_at) AS started, "
                    "max(completed_at) AS completed FROM agent_executions "
                    "WHERE project_id = :p AND run_id = :r GROUP BY role"
                ),
                {"p": project_id, "r": run_id},
            )
        }
        latest = {
            r.role: r
            for r in await db.execute(
                text(
                    "SELECT DISTINCT ON (e.role) e.role, e.tier, m.model_id "
                    "FROM agent_executions e "
                    "LEFT JOIN model_configurations m ON m.id = e.model_config_id "
                    "WHERE e.project_id = :p AND e.run_id = :r "
                    "ORDER BY e.role, e.started_at DESC, e.id DESC"
                ),
                {"p": project_id, "r": run_id},
            )
        }
        definitions = {r.role: r for r in await db.execute(text(_DEFINITIONS))}

    by_role: dict[str, list[Any]] = {}
    for task in tasks:
        by_role.setdefault(task.role, []).append(task)
    items: list[AgentRowOut] = []
    for role in sorted(by_role):
        mine = by_role[role]
        current = min(mine, key=lambda t: (_TASK_ORDER.index(t.status), -t.updated_at.timestamp()))
        total = totals.get(role)
        last = latest.get(role)
        definition = definitions.get(role)
        active = any(t.status in _ACTIVE for t in mine)
        items.append(
            AgentRowOut(
                role=role,
                name=definition.name if definition else role,
                responsibility=definition.description if definition else "",
                current_task=TaskRef(id=current.id, title=current.title, task_key=current.task_key),
                status=_AGENT_STATUS[current.status],
                model=last.model_id if last else None,
                tier=last.tier if last else None,
                tokens=Tokens(
                    input=total.input if total else 0,
                    output=total.output if total else 0,
                    cache_read=total.cache_read if total else 0,
                    cache_write=total.cache_write if total else 0,
                ),
                cost_usd=total.cost if total else Decimal(0),
                started_at=total.started if total else None,
                completed_at=None if active or total is None else total.completed,
                retry_count=sum(max(t.attempt_count - 1, 0) for t in mine),
                executions=total.executions if total else 0,
                tasks_total=len(mine),
                tasks_completed=sum(1 for t in mine if t.status == "completed"),
            )
        )
    return AgentListOut(run_id=run_id, items=items)


@router.get("/projects/{project_id}/agent-executions", response_model=Page[AgentExecutionOut])
async def list_executions(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    task_id: UUID | None = None,
    role: RoleQuery = None,
    status: ExecutionStatus | None = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[AgentExecutionOut]:
    before: UUID | None = None
    if cursor is not None:
        try:  # ids are UUIDv7, so they order attempts by start time
            before = UUID(str(decode_cursor(cursor).get("before")))
        except ValueError as exc:
            raise invalid_cursor() from exc
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        rows = (
            await db.execute(
                text(
                    f"SELECT {_EXECUTION_COLUMNS} {_EXECUTION_FROM}"
                    "WHERE e.project_id = :p "
                    "AND (CAST(:r AS uuid) IS NULL OR e.run_id = CAST(:r AS uuid)) "
                    "AND (CAST(:t AS uuid) IS NULL OR e.task_id = CAST(:t AS uuid)) "
                    "AND (CAST(:role AS text) IS NULL OR e.role = :role) "
                    "AND (CAST(:status AS text) IS NULL OR e.status = :status) "
                    "AND (CAST(:before AS uuid) IS NULL OR e.id < CAST(:before AS uuid)) "
                    "ORDER BY e.id DESC LIMIT :n"
                ),
                {
                    "p": project_id,
                    "r": run_id,
                    "t": task_id,
                    "role": role,
                    "status": status,
                    "before": before,
                    "n": limit + 1,
                },
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page(
        items=[AgentExecutionOut(**_execution_fields(r)) for r in rows],
        next_cursor=encode_cursor({"before": str(rows[-1].id)}) if more else None,
    )


@router.get(
    "/projects/{project_id}/agent-executions/{execution_id}",
    response_model=AgentExecutionDetailOut,
)
async def get_execution(
    project_id: UUID, execution_id: UUID, db: DbDep, principal: PrincipalDep
) -> AgentExecutionDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    f"SELECT {_EXECUTION_COLUMNS}, e.continues_agent_execution_id, "
                    "e.definition_version, e.manifest_version, e.route_decision, "
                    f"e.context_manifest, e.output, e.attempt_commit {_EXECUTION_FROM}"
                    "WHERE e.project_id = :p AND e.id = :id"
                ),
                {"p": project_id, "id": execution_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    return AgentExecutionDetailOut(
        **_execution_fields(row),
        continues_agent_execution_id=row.continues_agent_execution_id,
        definition_version=row.definition_version,
        manifest_version=row.manifest_version,
        route_decision=row.route_decision,
        context_manifest=row.context_manifest,
        output=row.output,
        attempt_commit=row.attempt_commit,
    )


@router.get(
    "/projects/{project_id}/agent-executions/{execution_id}/messages",
    response_model=Page[AgentMessageOut],
)
async def list_messages(
    project_id: UUID,
    execution_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[AgentMessageOut]:
    after = -1
    if cursor is not None:
        value = decode_cursor(cursor).get("after")
        if not isinstance(value, int):
            raise invalid_cursor()
        after = value
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        await _known_execution(db, project_id, execution_id)
        rows = (
            await db.execute(
                text(
                    "SELECT seq, type, tool_name, tool_call_id, content, content_tokens, "
                    "is_error, duration_ms, created_at FROM agent_messages "
                    "WHERE project_id = :p AND agent_execution_id = :e AND seq > :after "
                    "ORDER BY seq LIMIT :n"
                ),
                {"p": project_id, "e": execution_id, "after": after, "n": limit + 1},
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page(
        items=[
            AgentMessageOut(
                seq=r.seq,
                type=r.type,
                tool_name=r.tool_name,
                tool_call_id=r.tool_call_id,
                content=r.content,
                content_tokens=r.content_tokens,
                is_error=r.is_error,
                duration_ms=r.duration_ms,
                created_at=r.created_at,
            )
            for r in rows
        ],
        next_cursor=encode_cursor({"after": rows[-1].seq}) if more else None,
    )


@router.get(
    "/projects/{project_id}/agent-executions/{execution_id}/usage",
    response_model=Page[ModelCallOut],
)
async def list_calls(
    project_id: UUID, execution_id: UUID, db: DbDep, principal: PrincipalDep
) -> Page[ModelCallOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_COSTS)
        await _known_execution(db, project_id, execution_id)
        rows = (
            await db.execute(
                text(
                    "SELECT id, model, provider, tier, effort, call_kind, routing_reason, "
                    "served_by_fallback, retry_no, input_tokens, output_tokens, "
                    "cache_read_input_tokens, cache_write_input_tokens, cost_usd, latency_ms, "
                    "status, error_code, stop_reason, created_at FROM model_usage "
                    "WHERE project_id = :p AND agent_execution_id = :e "
                    "ORDER BY created_at, id LIMIT 500"
                ),
                {"p": project_id, "e": execution_id},
            )
        ).all()
    return Page(items=[ModelCallOut(**r._mapping) for r in rows])
