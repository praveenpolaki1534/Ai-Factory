"""Product scope: the platform proposes the whole application, a person chooses what to build.

A PRD states part of an application. Before planning, the scope analyst
(:mod:`aifp.agents.scope`) proposes the product: its domain, roles and modules, and features in
three tiers (``prd``: the documents state it; ``standard``: what a production application of
this kind has; ``extra``: optional). A person selects features, sets their priority and release,
and approves. Approval turns the selected features into **confirmed requirements** with their
acceptance criteria and release (``project_requirements.release_no``); the rest stay in the
proposal, unbuilt. Approval never waits for the clarifying questions about the requirements
(:mod:`aifp.requirements.questions`): the open ones become recorded assumptions. It also stores
the specification's deterministic quality checks (:mod:`aifp.requirements.quality`); the caller
queues the scoring.

A proposed release (phase) holds at most :data:`aifp.requirements.phases.MAX_PHASE_FEATURES`
features: a larger one is split into consecutive phases in build order when the proposal is
stored (:func:`capped`), the foundation first and the later phases renumbered.

A build of release ``n`` is planned from the confirmed requirements of releases ``1..n``
(:func:`release_brief`); release 1 is the MVP. After approval, the releases no build has started
yet can still be planned (:func:`plan_releases`): a complex feature moved into the next phase or
out of it, or a feature that was left out added.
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
from aifp.projects.models import Project
from aifp.projects.service import ProjectAccess, require
from aifp.requirements import phases, quality, questions, service

TIERS = ("prd", "standard", "extra")
SIZES = ("S", "M", "L")
MAX_RELEASE = phases.MAX_RELEASE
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
    sprint_no: int | None = None  # a person's choice; None: the platform plans it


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
    sprint_points: int | None = None  # a person's choice; None: sized to the phase
    # The approved specification's checks and scores (aifp.requirements.quality), or None.
    quality: dict[str, Any] | None = None


_SCOPE = (
    "id, version, status, domain, summary, roles, modules, error, cost_usd::text AS cost_usd, "
    "approved_at, "
    "created_at, sprint_points, quality"
)
_ITEM = (
    "id, position, module_key, title, story, description, roles, acceptance, tier, priority, "
    "size, rationale, source_refs, selected, release_no, requirement_id, sprint_no"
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


def defaults(tier: str, priority: str, *, essential: bool = False) -> tuple[bool, int]:
    """Whether a feature starts selected, and its release: the PRD's own features are
    selected (must and should in the MVP), and so are the few standard essentials the analyst
    ranked (:func:`aifp.agents.scope.choose_essentials`); everything else the platform adds is
    offered, not chosen."""
    if tier == "prd":
        return True, 1 if priority in {"must", "should"} else 2
    if tier == "standard":
        return essential, 2 if priority == "must" or essential else 3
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
    """Write the analyst's proposal; returns the number of features. A phase over the cap is
    split into consecutive phases (:func:`capped`)."""
    features, modules = capped(proposal["features"], proposal["modules"])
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
            "m": json.dumps(modules),
            "c": round(cost_usd, 6),
        },
    )
    for position, (f, selected, release) in enumerate(features, start=1):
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


def capped(
    features: list[dict[str, Any]], modules: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], bool, int]], list[dict[str, Any]]]:
    """Each feature with whether it starts selected and its phase, no phase holding more than
    :data:`aifp.requirements.phases.MAX_PHASE_FEATURES` (:func:`aifp.requirements.phases.split`),
    and the modules with the phase each now starts in."""
    chosen: list[tuple[bool, int]] = []
    for f in features:
        selected, release = defaults(f["tier"], f["priority"], essential=bool(f.get("essential")))
        if isinstance(f.get("release"), int) and 1 <= f["release"] <= MAX_RELEASE:
            release = f["release"]  # the analyst planned the releases around the core journey
        chosen.append((selected, release))
    split = phases.split(
        [
            phases.PhaseFeature(
                index=i,
                release=release,
                module_key=str(f.get("module") or ""),
                priority=str(f.get("priority") or ""),
                selected=selected,
            )
            for i, (f, (selected, release)) in enumerate(zip(features, chosen, strict=True))
        ],
        modules,
    )
    moved = [
        {**m, "release": split.start_of(m["release"])}
        if isinstance(m.get("release"), int) and not isinstance(m.get("release"), bool)
        else m
        for m in modules
    ]
    return [
        (f, selected, split.release_of[i])
        for i, (f, (selected, _)) in enumerate(zip(features, chosen, strict=True))
    ], moved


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
        await _confirm(session, project, item, item.release_no)
    await session.execute(
        text(
            "UPDATE project_scopes SET status = 'approved', approved_by = :u, approved_at = now() "
            "WHERE id = :s"
        ),
        {"u": user_id, "s": scope_id},
    )
    # Questions nobody answered never hold the approval: they become recorded assumptions.
    await questions.assume_open(session, project_id=project.id, scope_id=scope_id)
    confirmed = await get(session, scope_id)
    assert confirmed is not None
    await quality.record_checks(session, confirmed)
    await _event(session, project.organization_id, project.id, scope_id, "approved")
    approved = await get(session, scope_id)
    assert approved is not None
    return approved


async def _confirm(session: AsyncSession, project: Project, item: Item, release: int) -> UUID:
    """Turn a feature into a confirmed requirement with its acceptance criteria, in ``release``;
    returns the requirement's id and links the feature to it."""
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
    ids = [requirement.id]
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
        ids.append(child.id)
    await session.execute(
        text(
            "UPDATE project_requirements SET req_status = 'confirmed', release_no = :rel "
            "WHERE id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": ids, "rel": release},
    )
    await session.execute(
        text("UPDATE project_scope_items SET requirement_id = :r WHERE id = :id"),
        {"r": requirement.id, "id": item.id},
    )
    return requirement.id


# A build of release n delivers releases 1..n; one that failed or was cancelled delivered nothing
# that a rebuild would not deliver again.
_ENDED_BUILDS = ["failed", "cancelled"]


async def built_through(session: AsyncSession, project_id: UUID) -> int:
    """The highest release a build has delivered or is delivering (0: none). Releases up to it
    are fixed: their features stay where they are."""
    value = await session.scalar(
        text(
            "SELECT max((params ->> 'release')::int) FROM execution_runs WHERE project_id = :p "
            "AND kind = 'build' AND jsonb_typeof(params -> 'release') = 'number' "
            "AND status <> ALL(CAST(:ended AS text[]))"
        ),
        {"p": project_id, "ended": _ENDED_BUILDS},
    )
    return int(value or 0)


@dataclass(frozen=True, slots=True)
class Move:
    item_id: UUID
    release_no: int


async def plan_releases(
    session: AsyncSession, access: ProjectAccess, scope_id: UUID, moves: list[Move]
) -> Scope:
    """Plan the releases no build has started yet, after approval: move a feature to another such
    release (complex features into the next phase, or out of it), or add a feature that was left
    out, which becomes a confirmed requirement. Built releases stay as they are."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    locked = await session.scalar(
        text("SELECT id FROM project_scopes WHERE id = :s AND project_id = :p FOR UPDATE"),
        {"s": scope_id, "p": project.id},
    )
    scope = await get(session, scope_id) if locked is not None else None
    if scope is None:
        raise not_found()
    if scope.status != "approved":
        raise conflict(f"The scope is {scope.status}", ProblemCode.INVALID_STATE_TRANSITION)
    current = await latest_approved(session, project.id)
    if current is None or current.id != scope.id:
        raise conflict(
            "A newer version of the scope is approved; plan the releases there",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    built = await built_through(session, project.id)
    by_id = {i.id: i for i in scope.items}
    for move in moves:
        item = by_id.get(move.item_id)
        if item is None:
            raise field_error("items", f"{move.item_id} is not a feature of this scope")
        if move.release_no > MAX_RELEASE:
            raise field_error("items", f"a release is 1..{MAX_RELEASE}")
        if move.release_no <= built:
            raise field_error(
                "items",
                f"Release {move.release_no} is built or being built: choose a release after "
                f"{built}",
            )
        if item.selected and item.requirement_id is not None:
            if item.release_no <= built:
                raise field_error(
                    "items",
                    f"{item.title} is in release {item.release_no}, which is built or being built",
                )
            if item.release_no == move.release_no:
                continue
            await session.execute(
                text(
                    "UPDATE project_requirements SET release_no = :rel "
                    "WHERE project_id = :p AND (id = :r OR parent_id = :r)"
                ),
                {"rel": move.release_no, "p": project.id, "r": item.requirement_id},
            )
        else:
            await _confirm(session, project, item, move.release_no)
        # Its sprint belonged to the release it leaves: the new release's plan places it.
        await session.execute(
            text(
                "UPDATE project_scope_items SET selected = true, release_no = :rel, "
                "sprint_no = NULL WHERE id = :id"
            ),
            {"rel": move.release_no, "id": item.id},
        )
    await _event(session, project.organization_id, project.id, scope_id, "approved")
    planned = await get(session, scope_id)
    assert planned is not None
    return planned


# --- a person's feature request (aifp.agents.scope_requests) ------------------------------------

OPEN_TO_REQUESTS = frozenset({"proposed", "approved"})
MAX_ACCEPTANCE = 12


async def lock_open(session: AsyncSession, project_id: UUID, scope_id: UUID) -> Scope | None:
    """The scope, locked, when it is still the project's latest and open to requests."""
    locked = await session.scalar(
        text("SELECT id FROM project_scopes WHERE id = :s AND project_id = :p FOR UPDATE"),
        {"s": scope_id, "p": project_id},
    )
    if locked is None:
        return None
    scope = await get(session, scope_id)
    current = await latest(session, project_id)
    if scope is None or current is None or current.id != scope.id:
        return None
    return scope if scope.status in OPEN_TO_REQUESTS else None


def is_built(item: Item, built: int) -> bool:
    """A feature a build has delivered or is delivering: its code exists, its card is fixed."""
    return item.selected and item.requirement_id is not None and item.release_no <= built


def request_release(scope: Scope, built: int, wanted: int | None, module_release: int) -> int:
    """The release a requested feature goes to: the person's choice when it is not built yet,
    else the module's own release before approval, or the next release to build after it."""
    floor = built + 1 if scope.status == "approved" else 1
    if wanted is not None and floor <= wanted <= MAX_RELEASE:
        return wanted
    if scope.status == "approved":
        return min(max(floor, 1), MAX_RELEASE)
    return min(max(module_release, floor), MAX_RELEASE)


async def ensure_module(
    session: AsyncSession, scope: Scope, key: str, name: str, purpose: str, release: int
) -> None:
    """Add a module to the scope's list when the request needs a new one."""
    if any(isinstance(m, dict) and m.get("key") == key for m in scope.modules):
        return
    modules = [*scope.modules, {"key": key, "name": name, "purpose": purpose, "release": release}]
    await session.execute(
        text("UPDATE project_scopes SET modules = CAST(:m AS jsonb) WHERE id = :s"),
        {"m": json.dumps(modules), "s": scope.id},
    )


async def select(
    session: AsyncSession, project: Project, scope: Scope, item: Item, release: int
) -> bool:
    """Choose a feature that was left out; after approval it becomes a confirmed requirement.
    Returns False when it was chosen already."""
    if item.selected:
        return False
    if scope.status == "approved" and item.requirement_id is None:
        await _confirm(session, project, item, release)
    await session.execute(
        text(
            "UPDATE project_scope_items SET selected = true, release_no = :rel, sprint_no = NULL "
            "WHERE id = :id"
        ),
        {"rel": release, "id": item.id},
    )
    return True


async def add_item(
    session: AsyncSession,
    project: Project,
    scope: Scope,
    feature: dict[str, Any],
    *,
    release: int,
) -> UUID:
    """A new feature from a person's request: chosen, in ``release``; after approval also a
    confirmed requirement. ``feature`` has the analyst's fields (module, title, story,
    description, roles, acceptance, priority, size, rationale)."""
    position = await session.scalar(
        text("SELECT COALESCE(max(position), 0) + 1 FROM project_scope_items WHERE scope_id = :s"),
        {"s": scope.id},
    )
    item_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO project_scope_items (id, organization_id, project_id, scope_id, "
            "position, module_key, title, story, description, roles, acceptance, tier, "
            "priority, size, rationale, source_refs, selected, release_no) VALUES (:id, :o, "
            ":p, :s, :pos, :m, :t, :story, :d, CAST(:roles AS jsonb), CAST(:acc AS jsonb), "
            "'prd', :prio, :size, :why, '[]'::jsonb, true, :rel)"
        ),
        {
            "id": item_id,
            "o": project.organization_id,
            "p": project.id,
            "s": scope.id,
            "pos": int(position or 1),
            "m": feature["module"],
            "t": feature["title"],
            "story": feature["story"],
            "d": feature["description"],
            "roles": json.dumps(feature["roles"]),
            "acc": json.dumps(feature["acceptance"][:MAX_ACCEPTANCE]),
            "prio": feature["priority"],
            "size": feature["size"],
            "why": feature["rationale"],
            "rel": release,
        },
    )
    if scope.status == "approved":
        added = await get(session, scope.id)
        assert added is not None
        [item] = [i for i in added.items if i.id == item_id]
        await _confirm(session, project, item, release)
    return item_id


async def extend_item(
    session: AsyncSession,
    project: Project,
    scope: Scope,
    item: Item,
    *,
    addition: str,
    acceptance: list[str],
    size: str,
) -> list[str]:
    """Add a requested capability to a feature no build has delivered: its description grows,
    the new acceptance criteria join its own (and its confirmed requirement's), and its size
    grows when the change does. Returns the criteria that were new."""
    known = {a.casefold() for a in item.acceptance}
    new = [a for a in acceptance if a.casefold() not in known][
        : max(0, MAX_ACCEPTANCE - len(known))
    ]
    description = f"{item.description}\n\nAdded on request: {addition}".strip()[:8000]
    bigger = size if SIZES.index(size) > SIZES.index(item.size) else item.size
    await session.execute(
        text(
            "UPDATE project_scope_items SET description = :d, acceptance = CAST(:acc AS jsonb), "
            "size = :size WHERE id = :id"
        ),
        {
            "id": item.id,
            "d": description,
            "acc": json.dumps([*item.acceptance, *new]),
            "size": bigger,
        },
    )
    if item.requirement_id is not None:
        await session.execute(
            text(
                "UPDATE project_requirements SET description = left(description || :add, 20000) "
                "WHERE id = :r"
            ),
            {"add": f"\n\nAdded on request: {addition}", "r": item.requirement_id},
        )
        for criterion in new:
            child = await service.create(
                session,
                organization_id=project.organization_id,
                project_id=project.id,
                kind="acceptance_criterion",
                title=criterion[:300],
                description="",
                priority=item.priority,
                parent_id=item.requirement_id,
                created_by="user",
                module_key=item.module_key,
            )
            await session.execute(
                text(
                    "UPDATE project_requirements SET req_status = 'confirmed', release_no = :rel "
                    "WHERE id = :id"
                ),
                {"rel": item.release_no, "id": child.id},
            )
    return new


async def note_extension(session: AsyncSession, item: Item, release: int, title: str) -> None:
    """On a built feature's card: the change a later release makes to it."""
    note = f"\n\nExtended in release {release}: {title}"
    await session.execute(
        text(
            "UPDATE project_scope_items SET description = left(description || :n, 8000) "
            "WHERE id = :id"
        ),
        {"n": note, "id": item.id},
    )


async def changed(session: AsyncSession, project: Project, scope: Scope) -> None:
    """Tell the pages the scope changed (they read it again)."""
    await _event(session, project.organization_id, project.id, scope.id, scope.status)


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


async def project_of(session: AsyncSession, scope_id: UUID) -> UUID:
    project_id: UUID = await session.scalar(
        text("SELECT project_id FROM project_scopes WHERE id = :s"), {"s": scope_id}
    )
    return project_id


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
