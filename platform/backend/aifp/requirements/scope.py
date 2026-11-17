"""Product scope: the platform proposes the whole application, a person chooses what to build.

A PRD states part of an application. Before planning, the scope analyst
(:mod:`aifp.agents.scope`) proposes the product: its domain, roles and modules, and features in
three tiers (``prd``: the documents state it; ``standard``: what a production application of
this kind has; ``extra``: optional). A person selects features, sets their priority and release,
and approves. Approval turns the selected features into **confirmed requirements** with their
acceptance criteria and release (``project_requirements.release_no``); the rest stay in the
proposal, unbuilt.

A build of release ``n`` is planned from the confirmed requirements of releases ``1..n``
(:func:`release_brief`); release 1 is the MVP.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import ProjectAccess, require
from aifp.requirements import service

TIERS = ("prd", "standard", "extra")
SIZES = ("S", "M", "L")
MAX_RELEASE = 9
MAX_BRIEF_ITEMS = 150
# Rough effort per feature size, in tasks and dollars: shown before approval, not billed.
SIZE_TASKS = {"S": 1, "M": 2, "L": 4}
SIZE_COST_USD = {"S": 1.0, "M": 2.5, "L": 6.0}


@dataclass(frozen=True, slots=True)
class Item:
    id: UUID
    position: int
    module_key: str
    title: str
    story: str
    description: str
    roles: list[str]
    acceptance: list[str]
    tier: str
    priority: str
    size: str
    rationale: str
    source_refs: list[dict[str, Any]]
    selected: bool
    release_no: int
    requirement_id: UUID | None


@dataclass(frozen=True, slots=True)
class Scope:
    id: UUID
    version: int
    status: str
    domain: str | None
    summary: str | None
    roles: list[dict[str, Any]]
    modules: list[dict[str, Any]]
    error: str | None
    cost_usd: str | None
    approved_at: datetime | None
    created_at: datetime
    items: list[Item]


_SCOPE = (
    "id, version, status, domain, summary, roles, modules, error, cost_usd::text AS cost_usd, "
    "approved_at, "
    "created_at"
)
_ITEM = (
    "id, position, module_key, title, story, description, roles, acceptance, tier, priority, "
    "size, rationale, source_refs, selected, release_no, requirement_id"
)


async def latest(session: AsyncSession, project_id: UUID) -> Scope | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_SCOPE} FROM project_scopes WHERE project_id = :p "  # noqa: S608 - fixed columns
                "ORDER BY version DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).first()
    return None if row is None else await _with_items(session, row)


async def get(session: AsyncSession, scope_id: UUID) -> Scope | None:
    row = (
        await session.execute(
            text(f"SELECT {_SCOPE} FROM project_scopes WHERE id = :s"),  # noqa: S608
            {"s": scope_id},
        )
    ).first()
    return None if row is None else await _with_items(session, row)


async def _with_items(session: AsyncSession, row: Any) -> Scope:
    items = [
        Item(*r)
        for r in await session.execute(
            text(
                f"SELECT {_ITEM} FROM project_scope_items "  # noqa: S608 - fixed columns
                "WHERE scope_id = :s ORDER BY position"
            ),
            {"s": row[0]},
        )
    ]
    return Scope(**dict(row._mapping), items=items)


async def start(session: AsyncSession, access: ProjectAccess, *, user_id: UUID) -> Scope:
    """A new proposal (``proposing``); the caller queues the analyst. An open proposal is
    returned instead of a second one."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    await session.execute(
        text("SELECT id FROM projects WHERE id = :p FOR UPDATE"), {"p": project.id}
    )
    current = await latest(session, project.id)
    if current is not None and current.status == "proposing":
        return current
    if current is not None and current.status == "proposed":
        await session.execute(
            text("UPDATE project_scopes SET status = 'superseded' WHERE id = :s"),
            {"s": current.id},
        )
    version = (current.version + 1) if current is not None else 1
    scope_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO project_scopes (id, organization_id, project_id, version, created_by) "
            "VALUES (:id, :o, :p, :v, :u)"
        ),
        {"id": scope_id, "o": project.organization_id, "p": project.id, "v": version, "u": user_id},
    )
    await _event(session, project.organization_id, project.id, scope_id, "proposing")
    created = await get(session, scope_id)
    assert created is not None
    return created


def defaults(tier: str, priority: str) -> tuple[bool, int]:
    """Whether a feature starts selected, and its release: the PRD's own features are
    selected (must and should in the MVP); what the platform adds is offered, not chosen."""
    if tier == "prd":
        return True, 1 if priority in {"must", "should"} else 2
    if tier == "standard":
        return False, 2 if priority == "must" else 3
    return False, 3


async def store(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    scope_id: UUID,
    proposal: dict[str, Any],
    cost_usd: float,
) -> int:
    """Write the analyst's proposal; returns the number of features."""
    await session.execute(
        text(
            "UPDATE project_scopes SET status = 'proposed', domain = :d, summary = :s, "
            "roles = CAST(:r AS jsonb), modules = CAST(:m AS jsonb), cost_usd = :c, error = NULL "
            "WHERE id = :id"
        ),
        {
            "id": scope_id,
            "d": proposal["domain"][:300],
            "s": proposal["summary"][:4000],
            "r": json.dumps(proposal["roles"]),
            "m": json.dumps(proposal["modules"]),
            "c": round(cost_usd, 6),
        },
    )
    for position, f in enumerate(proposal["features"], start=1):
        selected, release = defaults(f["tier"], f["priority"])
        if isinstance(f.get("release"), int) and 1 <= f["release"] <= MAX_RELEASE:
            release = f["release"]  # the analyst planned the releases around the core journey
        await session.execute(
            text(
                "INSERT INTO project_scope_items (id, organization_id, project_id, scope_id, "
                "position, module_key, title, story, description, roles, acceptance, tier, "
                "priority, size, rationale, source_refs, selected, release_no) VALUES (:id, :o, "
                ":p, :s, :pos, :m, :t, :story, :d, CAST(:roles AS jsonb), CAST(:acc AS jsonb), "
                ":tier, :prio, :size, :why, CAST(:refs AS jsonb), :sel, :rel)"
            ),
            {
                "id": uuid7(),
                "o": organization_id,
                "p": project_id,
                "s": scope_id,
                "pos": position,
                "m": f["module"],
                "t": f["title"],
                "story": f["story"],
                "d": f["description"],
                "roles": json.dumps(f["roles"]),
                "acc": json.dumps(f["acceptance"]),
                "tier": f["tier"],
                "prio": f["priority"],
                "size": f["size"],
                "why": f["rationale"],
                "refs": json.dumps(f["sources"]),
                "sel": selected,
                "rel": release,
            },
        )
    await _event(session, organization_id, project_id, scope_id, "proposed")
    return len(proposal["features"])


async def fail(
    session: AsyncSession, *, organization_id: UUID, project_id: UUID, scope_id: UUID, error: str
) -> None:
    await session.execute(
        text("UPDATE project_scopes SET status = 'failed', error = :e WHERE id = :id"),
        {"id": scope_id, "e": error[:2000]},
    )
    await _event(session, organization_id, project_id, scope_id, "failed")


@dataclass(frozen=True, slots=True)
class Choice:
    item_id: UUID
    selected: bool
    priority: str | None = None
    release_no: int | None = None


async def approve(
    session: AsyncSession,
    access: ProjectAccess,
    scope_id: UUID,
    choices: list[Choice],
    *,
    user_id: UUID,
) -> Scope:
    """Apply the person's choices and turn the selected features into confirmed requirements
    (with their acceptance criteria and release). Only a ``proposed`` scope can be approved."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    locked = await session.scalar(
        text("SELECT id FROM project_scopes WHERE id = :s AND project_id = :p FOR UPDATE"),
        {"s": scope_id, "p": project.id},
    )
    scope = await get(session, scope_id) if locked is not None else None
    if scope is None:
        raise not_found()
    if scope.status != "proposed":
        raise conflict(f"The scope is {scope.status}", ProblemCode.INVALID_STATE_TRANSITION)
    by_id = {i.id: i for i in scope.items}
    for choice in choices:
        item = by_id.get(choice.item_id)
        if item is None:
            raise field_error("items", f"{choice.item_id} is not a feature of this scope")
        if choice.priority is not None and choice.priority not in service.PRIORITIES:
            raise field_error("items", f"unknown priority {choice.priority!r}")
        if choice.release_no is not None and not 1 <= choice.release_no <= MAX_RELEASE:
            raise field_error("items", f"a release is 1..{MAX_RELEASE}")
        await session.execute(
            text(
                "UPDATE project_scope_items SET selected = :sel, "
                "priority = COALESCE(:prio, priority), release_no = COALESCE(:rel, release_no) "
                "WHERE id = :id"
            ),
            {
                "id": item.id,
                "sel": choice.selected,
                "prio": choice.priority,
                "rel": choice.release_no,
            },
        )
    scope = await get(session, scope_id)
    assert scope is not None
    chosen = [i for i in scope.items if i.selected]
    if not chosen:
        raise field_error("items", "Select at least one feature to build")
    for item in chosen:
        description = "\n\n".join(p for p in (item.story, item.description) if p)
        if item.roles:
            description += f"\n\nRoles: {', '.join(item.roles)}"
        requirement = await service.create(
            session,
            organization_id=project.organization_id,
            project_id=project.id,
            kind="functional",
            title=item.title,
            description=description[:20_000],
            priority=item.priority,
            created_by="user",
            module_key=item.module_key,
            source_refs=[r for r in item.source_refs if isinstance(r, dict)],
        )
        await session.execute(
            text(
                "UPDATE project_requirements SET req_status = 'confirmed', release_no = :rel "
                "WHERE id = :id"
            ),
            {"id": requirement.id, "rel": item.release_no},
        )
        for criterion in item.acceptance:
            child = await service.create(
                session,
                organization_id=project.organization_id,
                project_id=project.id,
                kind="acceptance_criterion",
                title=criterion[:300],
                description="",
                priority=item.priority,
                parent_id=requirement.id,
                created_by="user",
                module_key=item.module_key,
            )
            await session.execute(
                text(
                    "UPDATE project_requirements SET req_status = 'confirmed', release_no = :rel "
                    "WHERE id = :id"
                ),
                {"id": child.id, "rel": item.release_no},
            )
        await session.execute(
            text("UPDATE project_scope_items SET requirement_id = :r WHERE id = :id"),
            {"r": requirement.id, "id": item.id},
        )
    await session.execute(
        text(
            "UPDATE project_scopes SET status = 'approved', approved_by = :u, approved_at = now() "
            "WHERE id = :s"
        ),
        {"u": user_id, "s": scope_id},
    )
    await _event(session, project.organization_id, project.id, scope_id, "approved")
    approved = await get(session, scope_id)
    assert approved is not None
    return approved


async def approved_releases(session: AsyncSession, project_id: UUID) -> list[int]:
    """The releases with confirmed requirements from an approved scope, in order."""
    rows = await session.execute(
        text(
            "SELECT DISTINCT release_no FROM project_requirements WHERE project_id = :p "
            "AND release_no IS NOT NULL AND req_status = 'confirmed' ORDER BY release_no"
        ),
        {"p": project_id},
    )
    return [int(r[0]) for r in rows]


async def release_brief(session: AsyncSession, project_id: UUID, release: int) -> str | None:
    """The approved scope of releases ``1..release`` as a build request: key, module and title
    per feature, with what earlier releases already delivered marked. None without a scope."""
    rows = (
        await session.execute(
            text(
                "SELECT req_key, module_key, title, priority, release_no FROM "
                "project_requirements WHERE project_id = :p AND kind = 'functional' "
                "AND req_status = 'confirmed' AND release_no IS NOT NULL AND release_no <= :r "
                "ORDER BY release_no, module_key, req_key"
            ),
            {"p": project_id, "r": release},
        )
    ).all()
    if not rows:
        return None
    scope = await latest_approved(session, project_id)
    current = [r for r in rows if r.release_no == release]
    earlier = len(rows) - len(current)
    lines = [
        f"Build release {release} of the approved product scope"
        + (f" ({scope.domain})" if scope is not None and scope.domain else "")
        + ". Plan every feature listed below, end to end: database, API, screens and tests. "
        "Put each feature's key (REQ-...) in the requirements of the tasks that build it. "
        "Build nothing outside this list.",
    ]
    if earlier:
        lines.append(
            f"Releases before {release} delivered {earlier} features already; keep them working."
        )
    if scope is not None and scope.roles:
        names = ", ".join(str(r.get("name", "")) for r in scope.roles if isinstance(r, dict))
        lines.append(f"Roles: {names}")
    lines.append("")
    lines.append(f"Features of release {release}:")
    lines += [
        f"- {r.req_key} [{r.module_key}] {r.title} ({r.priority})"
        for r in current[:MAX_BRIEF_ITEMS]
    ]
    if len(current) > MAX_BRIEF_ITEMS:
        lines.append(f"- and {len(current) - MAX_BRIEF_ITEMS} more in the requirements list")
    return "\n".join(lines)


async def latest_approved(session: AsyncSession, project_id: UUID) -> Scope | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_SCOPE} FROM project_scopes WHERE project_id = :p "  # noqa: S608 - fixed columns
                "AND status = 'approved' ORDER BY version DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).first()
    return None if row is None else Scope(**dict(row._mapping), items=[])


def totals(items: list[Item]) -> dict[str, Any]:
    """Selected features per release, with the rough tasks and cost they imply."""
    out: dict[int, dict[str, Any]] = {}
    for item in items:
        if not item.selected:
            continue
        entry = out.setdefault(item.release_no, {"features": 0, "tasks": 0, "cost_usd": 0.0})
        entry["features"] += 1
        entry["tasks"] += SIZE_TASKS.get(item.size, 2)
        entry["cost_usd"] += SIZE_COST_USD.get(item.size, 2.5)
    return {
        str(release): {**v, "cost_usd": round(v["cost_usd"], 2)}
        for release, v in sorted(out.items())
    }


async def _event(
    session: AsyncSession, organization_id: UUID, project_id: UUID, scope_id: UUID, status: str
) -> None:
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="project.updated",
        data={"scope_id": str(scope_id), "scope_status": status},
    )
