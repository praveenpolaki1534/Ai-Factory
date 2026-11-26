"""Dossiers and their items in PostgreSQL (18 §4.3, §6.1).

**Versions.** A project's dossiers are numbered. A ``transform`` run makes one; a later run names
the version it started from (``parent_version``) and carries its items forward for the sections
it does not write again (:func:`copy_forward`).

**Revisions.** Within a dossier an item is identified by its key. Writing a section again
(:func:`write_section`) compares each new draft with the current item of that key:

- the same content: the item stays, with its decision; its evidence and position are refreshed;
- other content: the current revision is retired and a new one becomes current, ``proposed``
  again, because a person decided on something else;
- an item a person edited is never replaced by a writer (its revision's origin is ``person``);
- an item the writer no longer proposes is retired (kept as history), unless a person edited it.

A person's :func:`edit` is a new revision too; the earlier one is kept.

**Staleness.** Editing an item, or rejecting one (or taking a rejection back), marks every
section written from its section as stale, with their items: what they say may no longer follow.
Approving or deferring changes nothing other sections were written from.

Every function runs in the caller's tenant transaction (row-level security does the scoping).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.transform import model
from aifp.transform.model import Draft

DOSSIER_COLUMNS = (
    "id, organization_id, project_id, run_id, version, parent_version, status, depth, "
    "commit_sha, context, sections, selected_strategy, approval_id, approved_by, approved_at, "
    "created_by, created_at, updated_at"
)
ITEM_COLUMNS = (
    "id, dossier_id, item_key, revision, is_current, section, kind, class AS item_class, title, "
    "body_md, data, evidence, confidence, origin, status, stale, depends_on, position, note, "
    "edited_by, decided_by, decided_at, created_at, updated_at"
)
OPEN_STATUSES = frozenset({"draft", "in_review"})


@dataclass(frozen=True, slots=True)
class Dossier:
    id: UUID
    organization_id: UUID
    project_id: UUID
    run_id: UUID
    version: int
    parent_version: int | None
    status: str
    depth: str
    commit_sha: str
    context: dict[str, Any]
    sections: dict[str, dict[str, Any]]
    selected_strategy: str | None
    approval_id: UUID | None
    approved_by: UUID | None
    approved_at: datetime | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime

    @property
    def open(self) -> bool:
        """Whether a person may still decide on and edit its items."""
        return self.status in OPEN_STATUSES


@dataclass(frozen=True, slots=True)
class Item:
    id: UUID
    dossier_id: UUID
    key: str
    revision: int
    is_current: bool
    section: str
    kind: str
    item_class: str
    title: str
    body_md: str
    data: dict[str, Any]
    evidence: list[dict[str, Any]]
    confidence: float | None
    origin: str
    status: str
    stale: bool
    depends_on: list[str]
    position: int
    note: str | None
    edited_by: UUID | None
    decided_by: UUID | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @property
    def basis(self) -> str:
        return model.capped_basis(self.evidence, self.data)

    def content_hash(self) -> str:
        return model.content_hash(self.kind, self.title, self.body_md, self.data, self.item_class)


def _dossier(row: Any) -> Dossier:
    return Dossier(
        id=row.id,
        organization_id=row.organization_id,
        project_id=row.project_id,
        run_id=row.run_id,
        version=row.version,
        parent_version=row.parent_version,
        status=row.status,
        depth=row.depth,
        commit_sha=row.commit_sha.strip(),
        context=dict(row.context or {}),
        sections={k: dict(v) for k, v in (row.sections or {}).items()},
        selected_strategy=row.selected_strategy,
        approval_id=row.approval_id,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _item(row: Any) -> Item:
    return Item(
        id=row.id,
        dossier_id=row.dossier_id,
        key=row.item_key,
        revision=row.revision,
        is_current=row.is_current,
        section=row.section,
        kind=row.kind,
        item_class=row.item_class,
        title=row.title,
        body_md=row.body_md,
        data=dict(row.data or {}),
        evidence=list(row.evidence or []),
        confidence=float(row.confidence) if row.confidence is not None else None,
        origin=row.origin,
        status=row.status,
        stale=row.stale,
        depends_on=list(row.depends_on or []),
        position=row.position,
        note=row.note,
        edited_by=row.edited_by,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


# --- dossiers ----------------------------------------------------------------------------------


async def create(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    run_id: UUID,
    depth: str,
    commit_sha: str,
    context: dict[str, Any],
    created_by: UUID | None,
    parent_version: int | None = None,
    sections: Sequence[str] | None = None,
) -> Dossier:
    """The dossier of a ``transform`` run: the project's next version, with ``sections`` (the
    ones the platform can write at this depth; every section of the depth when not given).
    Called once per run (the run is unique in the table); a second call returns the first
    one's dossier."""
    existing = await by_run(session, run_id)
    if existing is not None:
        return existing
    # One dossier is made at a time per project: the project's row is the lock.
    await session.execute(
        text("SELECT id FROM projects WHERE id = :p FOR UPDATE"), {"p": project_id}
    )
    version = int(
        await session.scalar(
            text(
                "SELECT coalesce(max(version), 0) + 1 FROM transformation_dossiers "
                "WHERE project_id = :p"
            ),
            {"p": project_id},
        )
        or 1
    )
    chosen = model.sections_for(depth, sections)
    section_states = {s.key: {"status": "pending"} for s in chosen}
    row = (
        await session.execute(
            text(
                "INSERT INTO transformation_dossiers "  # noqa: S608 - constant column list
                "(id, organization_id, project_id, run_id, "
                "version, parent_version, status, depth, commit_sha, context, sections, "
                "created_by) VALUES (:id, :o, :p, :r, :v, :pv, 'draft', :d, :c, "
                "CAST(:ctx AS jsonb), CAST(:s AS jsonb), :u) "
                f"RETURNING {DOSSIER_COLUMNS}"
            ),
            {
                "id": uuid7(), "o": organization_id, "p": project_id, "r": run_id, "v": version,
                "pv": parent_version, "d": depth, "c": commit_sha, "ctx": _json(context),
                "s": _json(section_states), "u": created_by,
            },
        )
    ).one()  # fmt: skip
    return _dossier(row)


async def _one(session: AsyncSession, where: str, params: dict[str, Any], *, lock: bool = False
               ) -> Dossier | None:  # fmt: skip
    row = (
        await session.execute(
            text(
                f"SELECT {DOSSIER_COLUMNS} FROM transformation_dossiers WHERE {where}"  # noqa: S608
                + (" FOR UPDATE" if lock else "")
            ),
            params,
        )
    ).one_or_none()
    return _dossier(row) if row is not None else None


async def by_run(session: AsyncSession, run_id: UUID) -> Dossier | None:
    return await _one(session, "run_id = :r", {"r": run_id})


async def by_id(session: AsyncSession, dossier_id: UUID, *, lock: bool = False) -> Dossier | None:
    return await _one(session, "id = :d", {"d": dossier_id}, lock=lock)


async def get(
    session: AsyncSession, project_id: UUID, version: int, *, lock: bool = False
) -> Dossier | None:
    return await _one(
        session, "project_id = :p AND version = :v", {"p": project_id, "v": version}, lock=lock
    )


async def latest(session: AsyncSession, project_id: UUID) -> Dossier | None:
    return await _one(
        session,
        "project_id = :p AND version = (SELECT max(version) FROM transformation_dossiers "
        "WHERE project_id = :p)",
        {"p": project_id},
    )


async def approved(session: AsyncSession, project_id: UUID) -> Dossier | None:
    """The project's approved dossier (the newest, when a later one was approved after)."""
    return await _one(
        session,
        "project_id = :p AND status = 'approved' AND version = (SELECT max(version) FROM "
        "transformation_dossiers WHERE project_id = :p AND status = 'approved')",
        {"p": project_id},
    )


async def listing(session: AsyncSession, project_id: UUID) -> list[tuple[Dossier, dict[str, int]]]:
    """Every dossier of the project, newest first, with its items counted by status."""
    rows = (
        await session.execute(
            text(
                f"SELECT {DOSSIER_COLUMNS} FROM transformation_dossiers "  # noqa: S608
                "WHERE project_id = :p ORDER BY version DESC"
            ),
            {"p": project_id},
        )
    ).all()
    counted = (
        await session.execute(
            text(
                "SELECT dossier_id, status, count(*) AS n FROM dossier_items "
                "WHERE project_id = :p AND is_current GROUP BY dossier_id, status"
            ),
            {"p": project_id},
        )
    ).all()
    by_dossier: dict[UUID, dict[str, int]] = {}
    for c in counted:
        by_dossier.setdefault(c.dossier_id, {})[c.status] = int(c.n)
    return [(_dossier(r), by_dossier.get(r.id, {})) for r in rows]


async def set_status(session: AsyncSession, dossier_id: UUID, status: str) -> None:
    await session.execute(
        text("UPDATE transformation_dossiers SET status = :s WHERE id = :d"),
        {"s": status, "d": dossier_id},
    )


async def set_section(session: AsyncSession, dossier_id: UUID, section: str, **state: Any) -> None:
    """Merge ``state`` into the section's entry of ``sections`` (status, input hash, cost…)."""
    await session.execute(
        text(
            "UPDATE transformation_dossiers SET sections = jsonb_set(sections, "
            "CAST(:path AS text[]), coalesce(sections -> :s, '{}'::jsonb) "
            "|| CAST(:state AS jsonb)) WHERE id = :d"
        ),
        {"path": [section], "s": section, "state": _json(state), "d": dossier_id},
    )


async def set_context(session: AsyncSession, dossier_id: UUID, context: dict[str, Any]) -> None:
    await session.execute(
        text("UPDATE transformation_dossiers SET context = CAST(:c AS jsonb) WHERE id = :d"),
        {"c": _json(context), "d": dossier_id},
    )


# --- items -------------------------------------------------------------------------------------


async def items(
    session: AsyncSession, dossier_id: UUID, *, section: str | None = None
) -> list[Item]:
    """The dossier's current items, in the sections' order then their own."""
    rows = (
        await session.execute(
            text(
                f"SELECT {ITEM_COLUMNS} FROM dossier_items WHERE dossier_id = :d "  # noqa: S608
                "AND is_current AND (CAST(:s AS text) IS NULL OR section = :s) "
                "ORDER BY position, item_key"
            ),
            {"d": dossier_id, "s": section},
        )
    ).all()
    order = {key: n for n, key in enumerate(model.ORDER)}
    return sorted((_item(r) for r in rows), key=lambda i: (order.get(i.section, 99), i.position))


async def item(
    session: AsyncSession, dossier_id: UUID, key: str, *, lock: bool = False
) -> Item | None:
    row = (
        await session.execute(
            text(
                f"SELECT {ITEM_COLUMNS} FROM dossier_items WHERE dossier_id = :d "  # noqa: S608
                "AND item_key = :k AND is_current" + (" FOR UPDATE" if lock else "")
            ),
            {"d": dossier_id, "k": key},
        )
    ).one_or_none()
    return _item(row) if row is not None else None


async def history(session: AsyncSession, dossier_id: UUID, key: str) -> list[Item]:
    """Every revision of an item, newest first."""
    rows = (
        await session.execute(
            text(
                f"SELECT {ITEM_COLUMNS} FROM dossier_items WHERE dossier_id = :d "  # noqa: S608
                "AND item_key = :k ORDER BY revision DESC"
            ),
            {"d": dossier_id, "k": key},
        )
    ).all()
    return [_item(r) for r in rows]


async def _insert(
    session: AsyncSession,
    dossier: Dossier,
    section: str,
    draft: Draft,
    *,
    revision: int,
    position: int,
    status: str = "proposed",
    note: str | None = None,
    edited_by: UUID | None = None,
    decided_by: UUID | None = None,
    decided_at: datetime | None = None,
    stale: bool = False,
) -> Item:
    row = (
        await session.execute(
            text(
                "INSERT INTO dossier_items "  # noqa: S608 - constant column list
                "(id, organization_id, project_id, dossier_id, item_key, "
                "revision, is_current, section, kind, class, title, body_md, data, evidence, "
                "confidence, origin, status, stale, depends_on, position, note, edited_by, "
                "decided_by, decided_at) VALUES (:id, :o, :p, :d, :k, :rev, true, :s, :kind, "
                ":cls, :title, :body, CAST(:data AS jsonb), CAST(:ev AS jsonb), :conf, :origin, "
                ":status, :stale, CAST(:deps AS text[]), :pos, :note, :eb, :db, :da) "
                f"RETURNING {ITEM_COLUMNS}"
            ),
            {
                "id": uuid7(), "o": dossier.organization_id, "p": dossier.project_id,
                "d": dossier.id, "k": draft.key, "rev": revision, "s": section,
                "kind": draft.kind[:40], "cls": draft.item_class,
                "title": draft.title[: model.MAX_TITLE], "body": draft.body_md[: model.MAX_BODY],
                "data": _json(draft.data), "ev": _json(draft.evidence),
                "conf": draft.confidence, "origin": draft.origin, "status": status,
                "stale": stale, "deps": list(draft.depends_on), "pos": position, "note": note,
                "eb": edited_by, "db": decided_by, "da": decided_at,
            },
        )
    ).one()  # fmt: skip
    return _item(row)


async def _retire(session: AsyncSession, item_id: UUID) -> None:
    await session.execute(
        text("UPDATE dossier_items SET is_current = false WHERE id = :i"), {"i": item_id}
    )


@dataclass(frozen=True, slots=True)
class Written:
    added: int = 0
    changed: int = 0
    kept: int = 0
    removed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"added": self.added, "changed": self.changed, "kept": self.kept,
                "removed": self.removed}  # fmt: skip


async def write_section(
    session: AsyncSession, dossier: Dossier, section: str, drafts: Sequence[Draft]
) -> Written:
    """Store what a section's writer proposes (see the module's revision rules)."""
    current = {i.key: i for i in await items(session, dossier.id, section=section)}
    added = changed = kept = removed = 0
    seen: set[str] = set()
    for position, draft in enumerate(drafts):
        if draft.key in seen or not model.KEY.match(draft.key):
            continue  # a writer's duplicate or malformed key never reaches the table
        seen.add(draft.key)
        before = current.get(draft.key)
        if before is None:
            await _insert(session, dossier, section, draft, revision=1, position=position)
            added += 1
        elif before.origin == "person":
            # A person's wording stands; only its place and freshness follow the writer.
            await session.execute(
                text("UPDATE dossier_items SET position = :pos, stale = false WHERE id = :i"),
                {"pos": position, "i": before.id},
            )
            kept += 1
        elif before.content_hash() == draft.content_hash():
            await session.execute(
                text(
                    "UPDATE dossier_items SET position = :pos, stale = false, "
                    "evidence = CAST(:ev AS jsonb), confidence = :conf, "
                    "depends_on = CAST(:deps AS text[]) WHERE id = :i"
                ),
                {"pos": position, "ev": _json(draft.evidence), "conf": draft.confidence,
                 "deps": list(draft.depends_on), "i": before.id},
            )  # fmt: skip
            kept += 1
        else:
            await _retire(session, before.id)
            decided = before.status != "proposed"
            await _insert(
                session, dossier, section, draft, revision=before.revision + 1, position=position,
                note=(
                    f"Changed since revision {before.revision}, which was {before.status}."
                    if decided
                    else None
                ),
            )  # fmt: skip
            changed += 1
    for key, before in current.items():
        if key in seen:
            continue
        if before.origin == "person":
            await session.execute(
                text("UPDATE dossier_items SET stale = false WHERE id = :i"), {"i": before.id}
            )
            kept += 1
        else:
            await _retire(session, before.id)
            removed += 1
    return Written(added, changed, kept, removed)


async def mark_stale(session: AsyncSession, dossier: Dossier, sections: Iterable[str]) -> list[str]:
    """Mark ``sections`` and their items stale; returns the sections marked."""
    wanted = [s for s in sections if s in dossier.sections]
    if not wanted:
        return []
    await session.execute(
        text(
            "UPDATE dossier_items SET stale = true WHERE dossier_id = :d AND is_current "
            "AND section = ANY(CAST(:s AS text[]))"
        ),
        {"d": dossier.id, "s": wanted},
    )
    for section in wanted:
        await set_section(session, dossier.id, section, stale=True)
    return wanted


async def _stale_dependants(session: AsyncSession, dossier: Dossier, section: str) -> list[str]:
    return await mark_stale(session, dossier, model.dependants(section, dossier.sections))


async def decide(
    session: AsyncSession,
    dossier: Dossier,
    key: str,
    *,
    status: str,
    note: str | None,
    user_id: UUID,
) -> tuple[Item, list[str]] | None:
    """A person's decision on an item; returns it and the sections it made stale. None when the
    dossier has no current item of that key."""
    before = await item(session, dossier.id, key, lock=True)
    if before is None:
        return None
    row = (
        await session.execute(
            text(
                "UPDATE dossier_items SET status = :s, note = :n, decided_by = :u, "  # noqa: S608
                f"decided_at = now() WHERE id = :i RETURNING {ITEM_COLUMNS}"
            ),
            {"s": status, "n": note, "u": user_id, "i": before.id},
        )
    ).one()
    stale: list[str] = []
    if (before.status == "rejected") != (status == "rejected"):
        stale = await _stale_dependants(session, dossier, before.section)
    return _item(row), stale


async def edit(
    session: AsyncSession,
    dossier: Dossier,
    key: str,
    *,
    user_id: UUID,
    title: str | None = None,
    body_md: str | None = None,
    data: dict[str, Any] | None = None,
    item_class: str | None = None,
    rewrites: bool = True,
) -> tuple[Item, list[str]] | None:
    """A person's edit: a new revision (origin ``person``) that keeps the item's decision; the
    earlier revision stays as history. ``data`` is merged into the item's. An edit that changes
    nothing returns the item as it is. ``rewrites`` is False for a statement nothing else is
    written from (the endpoints a known difference covers): no section becomes stale."""
    before = await item(session, dossier.id, key, lock=True)
    if before is None:
        return None
    merged = before.data if data is None else {**before.data, **data}
    if title is not None and title != before.title:
        # The titles it had: a writer that proposes the old wording again finds this item.
        earlier = [*(before.data.get("was_titled") or []), before.title]
        merged = {**merged, "was_titled": list(dict.fromkeys(earlier))[-5:]}
    draft = Draft(
        key=before.key,
        kind=before.kind,
        title=before.title if title is None else title,
        body_md=before.body_md if body_md is None else body_md,
        data=merged,
        # The evidence stays: an edit changes what is proposed, not what was found. A person's
        # own statement is recorded as theirs.
        evidence=[*before.evidence, {"class": "client", "ref": f"edit:{key}"}]
        if not any(e.get("ref") == f"edit:{key}" for e in before.evidence)
        else before.evidence,
        confidence=before.confidence,
        item_class=before.item_class if item_class is None else item_class,  # type: ignore[arg-type]
        origin="person",
        depends_on=before.depends_on,
    )
    if draft.content_hash() == before.content_hash():
        return before, []
    await _retire(session, before.id)
    after = await _insert(
        session, dossier, before.section, draft, revision=before.revision + 1,
        position=before.position, status=before.status, note=before.note, edited_by=user_id,
        decided_by=before.decided_by, decided_at=before.decided_at,
    )  # fmt: skip
    return after, await _stale_dependants(session, dossier, before.section) if rewrites else []


async def add(
    session: AsyncSession, dossier: Dossier, section: str, draft: Draft, *, user_id: UUID
) -> Item:
    """An item a person adds to a section (their own recommendation or requirement)."""
    last = await session.scalar(
        text(
            "SELECT coalesce(max(position), -1) FROM dossier_items WHERE dossier_id = :d "
            "AND section = :s AND is_current"
        ),
        {"d": dossier.id, "s": section},
    )
    draft.origin = "person"
    created = await _insert(
        session, dossier, section, draft, revision=1, position=int(last or 0) + 1,
        edited_by=user_id,
    )  # fmt: skip
    await _stale_dependants(session, dossier, section)
    return created


async def select_strategy(session: AsyncSession, dossier: Dossier, decided: Item) -> str | None:
    """Keep the dossier's selected strategy in step with a decision on a strategy item:
    approving one selects it and returns the other approved strategies to ``proposed`` (one is
    chosen); any other decision on the selected one clears the selection. Returns the selected
    strategy's id, or None."""
    chosen = str(decided.data.get("strategy") or "")
    if decided.status == "approved" and chosen:
        await session.execute(
            text(
                "UPDATE dossier_items SET status = 'proposed', decided_by = NULL, "
                "decided_at = NULL WHERE dossier_id = :d AND is_current AND kind = 'strategy' "
                "AND status = 'approved' AND item_key <> :k"
            ),
            {"d": dossier.id, "k": decided.key},
        )
        selected: str | None = chosen
    elif dossier.selected_strategy == chosen:
        selected = None
    else:
        return dossier.selected_strategy
    await session.execute(
        text("UPDATE transformation_dossiers SET selected_strategy = :s WHERE id = :d"),
        {"s": selected, "d": dossier.id},
    )
    return selected


async def keys(session: AsyncSession, dossier_id: UUID) -> set[str]:
    """Every key the dossier ever used (current or retired): a new item never reuses one."""
    rows = await session.execute(
        text("SELECT DISTINCT item_key FROM dossier_items WHERE dossier_id = :d"),
        {"d": dossier_id},
    )
    return {r[0] for r in rows}


async def copy_forward(
    session: AsyncSession, source: Dossier, target: Dossier, sections: Iterable[str]
) -> int:
    """The current items of ``sections`` copied from ``source`` into ``target`` with their
    decisions (a later version starts from what was already reviewed); returns how many."""
    copied = 0
    for section in sections:
        if section not in target.sections:
            continue
        for position, before in enumerate(await items(session, source.id, section=section)):
            draft = Draft(
                key=before.key, kind=before.kind, title=before.title, body_md=before.body_md,
                data=before.data, evidence=before.evidence, confidence=before.confidence,
                item_class=before.item_class,  # type: ignore[arg-type]
                origin=before.origin,  # type: ignore[arg-type]
                depends_on=before.depends_on,
            )  # fmt: skip
            await _insert(
                session, target, section, draft, revision=1, position=position,
                status=before.status, note=before.note, edited_by=before.edited_by,
                decided_by=before.decided_by, decided_at=before.decided_at,
            )  # fmt: skip
            copied += 1
        await set_section(
            session, target.id, section,
            **{**source.sections.get(section, {}), "carried_from": source.version},
        )  # fmt: skip
    return copied


# --- comparing versions ------------------------------------------------------------------------

DIFF_FIELDS = ("title", "body_md", "item_class", "status", "kind")


def diff(before: Sequence[Item], after: Sequence[Item]) -> dict[str, list[dict[str, Any]]]:
    """What changed between two versions' current items, by key: ``added``, ``removed`` and
    ``changed`` (with the names of the fields that differ; ``data`` counts as one field)."""
    old = {i.key: i for i in before}
    new = {i.key: i for i in after}

    def brief(i: Item) -> dict[str, Any]:
        return {"key": i.key, "section": i.section, "title": i.title, "status": i.status}

    changed: list[dict[str, Any]] = []
    for key in new.keys() & old.keys():
        a, b = old[key], new[key]
        fields = [f for f in DIFF_FIELDS if getattr(a, f) != getattr(b, f)]
        if a.data != b.data:
            fields.append("data")
        if fields:
            changed.append(
                {**brief(b), "fields": fields, "before": {f: getattr(a, f) for f in fields
                                                          if f != "data"}}
            )  # fmt: skip
    order = {key: n for n, key in enumerate(model.ORDER)}

    def by_place(entry: dict[str, Any]) -> tuple[int, str]:
        return (order.get(entry["section"], 99), entry["key"])

    return {
        "added": sorted((brief(new[k]) for k in new.keys() - old.keys()), key=by_place),
        "removed": sorted((brief(old[k]) for k in old.keys() - new.keys()), key=by_place),
        "changed": sorted(changed, key=by_place),
    }


def counts(listed: Sequence[Item]) -> dict[str, Any]:
    """Items counted by status, class and evidence basis, and how many are stale."""
    out: dict[str, Any] = {
        "total": len(listed),
        "by_status": {},
        "by_class": {},
        "by_basis": {},
        "stale": sum(1 for i in listed if i.stale),
    }
    for i in listed:
        out["by_status"][i.status] = out["by_status"].get(i.status, 0) + 1
        out["by_class"][i.item_class] = out["by_class"].get(i.item_class, 0) + 1
        out["by_basis"][i.basis] = out["by_basis"].get(i.basis, 0) + 1
    return out


# --- approval ----------------------------------------------------------------------------------


async def by_approval(session: AsyncSession, approval_id: UUID) -> Dossier | None:
    return await _one(session, "approval_id = :a", {"a": approval_id}, lock=True)


async def set_approval(session: AsyncSession, dossier_id: UUID, approval_id: UUID | None) -> None:
    """The approval a version waits on (None: withdrawn)."""
    await session.execute(
        text("UPDATE transformation_dossiers SET approval_id = :a WHERE id = :d"),
        {"a": approval_id, "d": dossier_id},
    )


async def approval_status(session: AsyncSession, dossier: Dossier) -> str | None:
    """The status of the approval the version was last submitted with, or None."""
    if dossier.approval_id is None:
        return None
    found = await session.scalar(
        text("SELECT status FROM approvals WHERE id = :a"), {"a": dossier.approval_id}
    )
    return str(found) if found is not None else None


async def approve(session: AsyncSession, dossier: Dossier, user_id: UUID | None) -> None:
    """The version is approved: it becomes read-only, and the project's earlier approved
    version is superseded (one approved dossier drives the migration)."""
    await session.execute(
        text(
            "UPDATE transformation_dossiers SET status = 'superseded' "
            "WHERE project_id = :p AND status = 'approved' AND id <> :d"
        ),
        {"p": dossier.project_id, "d": dossier.id},
    )
    await session.execute(
        text(
            "UPDATE transformation_dossiers SET status = 'approved', approved_by = :u, "
            "approved_at = now() WHERE id = :d"
        ),
        {"u": user_id, "d": dossier.id},
    )
