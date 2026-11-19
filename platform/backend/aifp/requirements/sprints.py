"""Sprints of a phase: the approved features of one release, grouped in the order a team builds
them. No model call: the plan is a rule over what each feature already has.

- **Points.** A feature's size is its story points: S = 1, M = 2, L = 4 (the scope's estimate of
  tasks). A sprint holds up to the capacity a person set (``project_scopes.sprint_points``) or,
  by default, one sized to the phase: about :data:`TARGET_SPRINTS` sprints, at least
  :data:`DEFAULT_CAPACITY` points each. Every sprint ends at a checkpoint that builds and checks
  the application, so a phase is a handful of sprints, not one per two stories. A feature larger
  than the capacity gets a sprint of its own.
- **Order.** The foundation first: the features of modules that others stand on (accounts,
  sign-in, roles, organisations, profiles), whatever their priority. Then by priority (must,
  should, could), the core modules before the ones that read across them (dashboards, reports,
  notifications, audit, administration), each in the analyst's module order, then the feature's
  own position.
- **A person's choice.** A feature moved to a sprint (``project_scope_items.sprint_no``) stays
  there; the others fill the sprints around it in order, a sprint at a time (next fit), so the
  order never goes back.

The build of the release (:mod:`aifp.orchestrator.sprints`) plans each sprint's features in that
sprint, builds the sprints one after the other and validates each at a checkpoint.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import ProjectAccess, require
from aifp.requirements import scope as scopes

POINTS = {"S": 1, "M": 2, "L": 4}
DEFAULT_POINTS = 2
DEFAULT_CAPACITY = 8
TARGET_SPRINTS = 6
MIN_CAPACITY = 2
MAX_CAPACITY = 40
MAX_SPRINTS = 20
PRIORITY_RANK = {"must": 0, "should": 1, "could": 2, "wont": 3}
FOUNDATION_MODULES = re.compile(
    r"auth|account|user|identity|login|sign.?in|role|permission|access|tenant|organi[sz]ation|"
    r"team|member|profile|onboard"
)
CROSS_MODULES = re.compile(
    r"report|analytic|dashboard|insight|audit|notif|export|admin|setting|search|integration"
)


def points(size: str | None) -> int:
    return POINTS.get(size or "", DEFAULT_POINTS)


def capacity_for(total_points: int, chosen: int | None) -> int:
    """The points a sprint holds: a person's choice, else sized to the phase."""
    if chosen is not None:
        return chosen
    sized = -(-total_points // TARGET_SPRINTS)  # ceiling
    return min(MAX_CAPACITY, max(DEFAULT_CAPACITY, sized))


def module_rank(key: str, name: str = "") -> int:
    """0: a foundation module; 1: a core module; 2: one that reads across the others."""
    words = f"{key} {name}".lower()
    if FOUNDATION_MODULES.search(words):
        return 0
    if CROSS_MODULES.search(words):
        return 2
    return 1


@dataclass(frozen=True, slots=True)
class Planned:
    """What the plan needs of a feature."""

    id: UUID
    module_key: str
    priority: str
    size: str
    position: int
    pinned: int | None = None


def order(features: Iterable[Planned], modules: Sequence[Mapping[str, Any]]) -> list[Planned]:
    """The order the features are built in (see the module's docstring)."""
    index = {str(m.get("key")): i for i, m in enumerate(modules) if isinstance(m, Mapping)}
    names = {str(m.get("key")): str(m.get("name") or "") for m in modules if isinstance(m, Mapping)}

    def key(f: Planned) -> tuple[int, int, int, int, int]:
        rank = module_rank(f.module_key, names.get(f.module_key, ""))
        return (
            0 if rank == 0 else 1,
            PRIORITY_RANK.get(f.priority, 1),
            rank,
            index.get(f.module_key, len(index)),
            f.position,
        )

    return sorted(features, key=key)


def assign(ordered: Sequence[Planned], capacity: int) -> dict[UUID, int]:
    """Each feature's sprint: the pinned ones where a person put them, the others next fit."""
    sprint_of = {f.id: f.pinned for f in ordered if f.pinned is not None}
    load: Counter[int] = Counter()
    for f in ordered:
        if f.pinned is not None:
            load[f.pinned] += points(f.size)
    current = 1
    for f in ordered:
        if f.pinned is not None:
            continue
        size = points(f.size)
        while current < MAX_SPRINTS and load[current] > 0 and load[current] + size > capacity:
            current += 1
        sprint_of[f.id] = current
        load[current] += size
    return sprint_of


# --- a release's sprints, as the pages and the planner read them ------------------------------


@dataclass(frozen=True, slots=True)
class Story:
    item_id: UUID
    requirement_id: UUID | None
    requirement_key: str | None
    title: str
    story: str
    module_key: str
    module_name: str
    size: str
    points: int
    priority: str
    acceptance: list[str]
    roles: list[str]
    pinned: bool


@dataclass(frozen=True, slots=True)
class Sprint:
    number: int
    points: int
    stories: list[Story]


@dataclass(frozen=True, slots=True)
class SprintPlan:
    scope_id: UUID
    release: int
    capacity: int
    capacity_chosen: bool  # a person set it; else sized to the phase
    editable: bool  # no build of this release has started
    sprints: list[Sprint]

    def sprint_of_keys(self) -> dict[str, int]:
        """Each feature's requirement key and its sprint."""
        return {
            s.requirement_key: sprint.number
            for sprint in self.sprints
            for s in sprint.stories
            if s.requirement_key
        }


def _plan(scope: scopes.Scope, release: int, keys: Mapping[UUID, str]) -> tuple[int, list[Sprint]]:
    items = [i for i in scope.items if i.selected and i.release_no == release]
    planned = order(
        (Planned(i.id, i.module_key, i.priority, i.size, i.position, i.sprint_no) for i in items),
        scope.modules,
    )
    capacity = capacity_for(sum(points(i.size) for i in items), scope.sprint_points)
    sprint_of = assign(planned, capacity)
    by_id = {i.id: i for i in items}
    names = {
        str(m.get("key")): str(m.get("name") or m.get("key") or "")
        for m in scope.modules
        if isinstance(m, Mapping)
    }
    grouped: dict[int, list[Story]] = {}
    for f in planned:
        item = by_id[f.id]
        grouped.setdefault(sprint_of[f.id], []).append(
            Story(
                item_id=item.id,
                requirement_id=item.requirement_id,
                requirement_key=keys.get(item.requirement_id) if item.requirement_id else None,
                title=item.title,
                story=item.story,
                module_key=item.module_key,
                module_name=names.get(item.module_key, item.module_key),
                size=item.size,
                points=points(item.size),
                priority=item.priority,
                acceptance=[str(a) for a in item.acceptance],
                roles=[str(r) for r in item.roles],
                pinned=item.sprint_no is not None,
            )
        )
    return capacity, [
        Sprint(number, sum(s.points for s in stories), stories)
        for number, stories in sorted(grouped.items())
    ]


async def for_release(session: AsyncSession, project_id: UUID, release: int) -> SprintPlan | None:
    """The sprints of ``release`` in the latest approved scope; None without one."""
    approved = await scopes.latest_approved(session, project_id)
    scope = await scopes.get(session, approved.id) if approved is not None else None
    if scope is None:
        return None
    ids = [i.requirement_id for i in scope.items if i.requirement_id is not None]
    keys = {
        r[0]: r[1]
        for r in await session.execute(
            text("SELECT id, req_key FROM project_requirements WHERE id = ANY(:ids)"),
            {"ids": ids},
        )
    }
    built = await scopes.built_through(session, project_id)
    capacity, planned = _plan(scope, release, keys)
    return SprintPlan(
        scope_id=scope.id,
        release=release,
        capacity=capacity,
        capacity_chosen=scope.sprint_points is not None,
        editable=release > built,
        sprints=planned,
    )


@dataclass(frozen=True, slots=True)
class Move:
    item_id: UUID
    sprint_no: int | None  # None: back to the platform's plan


async def save(
    session: AsyncSession,
    access: ProjectAccess,
    scope_id: UUID,
    release: int,
    *,
    capacity: int | None = None,
    moves: Sequence[Move] = (),
    reset: bool = False,
) -> SprintPlan:
    """A person's sprint plan for a release no build has started: features moved to a sprint
    (or back to the platform's plan), the capacity, or everything planned again (``reset``: the
    platform's order and a capacity sized to the phase, unless one is given)."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    locked = await session.scalar(
        text("SELECT id FROM project_scopes WHERE id = :s AND project_id = :p FOR UPDATE"),
        {"s": scope_id, "p": project.id},
    )
    scope = await scopes.get(session, scope_id) if locked is not None else None
    if scope is None:
        raise not_found()
    current = await scopes.latest_approved(session, project.id)
    if scope.status != "approved" or current is None or current.id != scope.id:
        raise conflict(
            "Sprints are planned on the latest approved scope",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    if release <= await scopes.built_through(session, project.id):
        raise field_error(
            "release", f"Release {release} is built or being built; its sprints are fixed"
        )
    in_release = {i.id: i for i in scope.items if i.selected and i.release_no == release}
    for move in moves:
        if move.item_id not in in_release:
            raise field_error("moves", f"{move.item_id} is not a feature of release {release}")
        if move.sprint_no is not None and not 1 <= move.sprint_no <= MAX_SPRINTS:
            raise field_error("moves", f"a sprint is 1..{MAX_SPRINTS}")
    if capacity is not None:
        if not MIN_CAPACITY <= capacity <= MAX_CAPACITY:
            raise field_error("capacity", f"a sprint holds {MIN_CAPACITY}..{MAX_CAPACITY} points")
        await session.execute(
            text("UPDATE project_scopes SET sprint_points = :c WHERE id = :s"),
            {"c": capacity, "s": scope_id},
        )
    if reset:
        await session.execute(
            text(
                "UPDATE project_scope_items SET sprint_no = NULL "
                "WHERE scope_id = :s AND release_no = :r"
            ),
            {"s": scope_id, "r": release},
        )
        if capacity is None:
            await session.execute(
                text("UPDATE project_scopes SET sprint_points = NULL WHERE id = :s"),
                {"s": scope_id},
            )
    for move in moves:
        await session.execute(
            text("UPDATE project_scope_items SET sprint_no = :n WHERE id = :id"),
            {"n": move.sprint_no, "id": move.item_id},
        )
    await scopes.changed(session, project, scope)
    planned = await for_release(session, project.id, release)
    assert planned is not None
    return planned
