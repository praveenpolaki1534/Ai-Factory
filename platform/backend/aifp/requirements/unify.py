"""Unifying requirements from several documents, without a model (14 §6.1 steps 5, 7 and 8).

Extraction writes one requirement per statement it finds, so two documents that say the same
thing, or disagree, leave two rows. :func:`unify` compares the live top-level requirements of a
project (``draft``, ``confirmed``, ``conflicting``) pairwise on their words:

- **Duplicates.** The same words (Jaccard similarity ≥ 0.9, numbers ignored) and the same
  numbers: one requirement is kept and the others become ``duplicate`` with a ``duplicates``
  link to it. The kept one takes over their source links, so no source is lost.
- **Conflicts.** The same subject (similarity ≥ 0.8) with different numbers, e.g. a password
  minimum of 8 in one document and 12 in another: the requirements share a
  ``conflict_group_id``.
- **Resolution** by precedence: a requirement a person confirmed wins, then one a person wrote,
  then the document kind (``prd > srs > brd > tech_spec > api_spec > db_schema > reference``,
  the rest last). A single winner stays and the others become ``superseded`` (a ``supersedes``
  link). With no single winner the requirements become ``conflicting`` with ``conflicts_with``
  links and ``impl_status = needs_human_input``: a person decides (13 §2.14).

Pairs between 0.75 and 0.9 with the same numbers are only counted (``borderline``): confirming
them needs a model: :mod:`aifp.requirements.contradictions` chooses those pairs and the
``check_contradictions`` job asks about them. Acceptance criteria follow their parent. The pass
is idempotent.

``unify_requirements`` (queue ``ingestion``) runs it for a project, then asks the clarifying
questions the requirements raise (:mod:`aifp.requirements.questions`) and queues the
contradiction check when there are pairs for it (:func:`follow_up`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.events.service import emit
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.requirements import service

log = get_logger(__name__)

UNIFY_JOB = "unify_requirements"
DUPLICATE = 0.9
CONFLICT = 0.8
BORDERLINE = 0.75
MIN_WORDS = 3
MAX_REQUIREMENTS = 1500
MAX_GROUP = 12
PRECEDENCE = ("prd", "srs", "brd", "tech_spec", "api_spec", "db_schema", "reference")
_USER, _UNKNOWN = -1, len(PRECEDENCE)
_TOKEN = re.compile(r"[a-z]+|[0-9]+(?:\.[0-9]+)?")
_STOP = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it", "its"}
    | {"of", "on", "or", "shall", "should", "that", "the", "their", "this", "to", "will", "with"}
    | {"must", "can", "may"}
)


@dataclass(frozen=True, slots=True)
class Item:
    id: UUID
    key: str
    status: str
    words: frozenset[str]
    numbers: tuple[str, ...]
    rank: int = _UNKNOWN
    group: UUID | None = None

    @property
    def order(self) -> tuple[int, int, str]:
        """Best first: confirmed by a person, then precedence, then the older key."""
        return (0 if self.status == "confirmed" else 1, self.rank, self.key)


@dataclass(slots=True)
class Result:
    compared: int = 0
    duplicates: list[tuple[str, str]] = field(default_factory=list)  # (duplicate, kept)
    superseded: list[tuple[str, str]] = field(default_factory=list)  # (superseded, winner)
    conflicts: list[list[str]] = field(default_factory=list)  # groups left for a person
    borderline: int = 0

    def summary(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "duplicates": len(self.duplicates),
            "superseded": len(self.superseded),
            "conflict_groups": len(self.conflicts),
            "borderline": self.borderline,
        }


def tokens(value: str) -> tuple[frozenset[str], tuple[str, ...]]:
    """The words of a statement (without stop words) and its numbers, in order."""
    words: set[str] = set()
    numbers: list[str] = []
    for token in _TOKEN.findall(value.lower()):
        if token[0].isdigit():
            numbers.append(token.rstrip("0").rstrip(".") if "." in token else token)
        elif token not in _STOP and len(token) > 1:
            words.add(token)
    return frozenset(words), tuple(sorted(numbers))


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def relation(a: Item, b: Item) -> str | None:
    """``duplicate``, ``conflict``, ``borderline`` or nothing for one pair."""
    small, large = sorted((len(a.words), len(b.words)))
    if small < MIN_WORDS or small / large < BORDERLINE:
        return None
    score = similarity(a.words, b.words)
    if a.numbers == b.numbers:
        if score >= DUPLICATE:
            return "duplicate"
        return "borderline" if score >= BORDERLINE else None
    if score >= CONFLICT and a.numbers and b.numbers:
        return "conflict"
    return None


def _clusters(pairs: list[tuple[int, int]], size: int) -> list[list[int]]:
    parent = list(range(size))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairs:
        parent[find(a)] = find(b)
    groups: dict[int, list[int]] = {}
    for i in range(size):
        groups.setdefault(find(i), []).append(i)
    return [g for g in groups.values() if len(g) > 1]


def plan(items: list[Item]) -> tuple[list[list[Item]], list[list[Item]], int]:
    """Duplicate clusters and conflict clusters (each best first), and the borderline count."""
    duplicate_pairs: list[tuple[int, int]] = []
    conflict_pairs: list[tuple[int, int]] = []
    borderline = 0
    for i, a in enumerate(items):
        for j in range(i + 1, len(items)):
            kind = relation(a, items[j])
            if kind == "duplicate":
                duplicate_pairs.append((i, j))
            elif kind == "conflict":
                conflict_pairs.append((i, j))
            elif kind == "borderline":
                borderline += 1
    duplicates = [
        sorted((items[i] for i in group), key=lambda x: x.order)
        for group in _clusters(duplicate_pairs, len(items))
    ]
    dropped = {item.id for cluster in duplicates for item in cluster[1:]}
    live = [(a, b) for a, b in conflict_pairs if not {items[a].id, items[b].id} & dropped]
    conflicts = [
        sorted((items[i] for i in group), key=lambda x: x.order)[:MAX_GROUP]
        for group in _clusters(live, len(items))
    ]
    return duplicates, conflicts, borderline


async def _load(session: AsyncSession, project_id: UUID) -> list[Item]:
    rows = (
        await session.execute(
            text(
                "SELECT id, req_key, req_status, title, description, created_by, "
                "conflict_group_id FROM project_requirements WHERE project_id = :p "
                "AND parent_id IS NULL AND kind <> 'acceptance_criterion' "
                "AND req_status IN ('draft', 'confirmed', 'conflicting') "
                "ORDER BY req_key LIMIT :n"
            ),
            {"p": project_id, "n": MAX_REQUIREMENTS},
        )
    ).all()
    kinds: dict[UUID, set[str]] = {}
    for requirement_id, doc_kind in await session.execute(
        text(
            "SELECT DISTINCT l.requirement_id, d.doc_kind FROM requirement_links l "
            "JOIN document_chunks c ON c.id = l.target_id "
            "JOIN project_documents d ON d.id = c.document_id "
            "WHERE l.project_id = :p AND l.relation = 'derived_from' "
            "AND l.target_kind = 'document_chunk'"
        ),
        {"p": project_id},
    ):
        kinds.setdefault(requirement_id, set()).add(doc_kind)
    items: list[Item] = []
    for requirement_id, key, status, title, description, created_by, group in rows:
        words, numbers = tokens(f"{title} {description}")
        sources = kinds.get(requirement_id, set())
        if sources:
            rank = min((PRECEDENCE.index(k) if k in PRECEDENCE else _UNKNOWN) for k in sources)
        else:
            rank = _USER if created_by == "user" else _UNKNOWN
        items.append(Item(requirement_id, key, status, words, numbers, rank, group))
    return items


async def _set_status(
    session: AsyncSession, requirement_id: UUID, status: str, *, group: UUID | None = None
) -> int:
    """Change a requirement and its acceptance criteria; a no-op when nothing differs."""
    changed = await session.execute(
        text(
            "UPDATE project_requirements SET req_status = :s, version = version + 1, "
            "conflict_group_id = COALESCE(:g, conflict_group_id), "
            "impl_status = CASE WHEN :s = 'conflicting' THEN 'needs_human_input' "
            "  WHEN impl_status = 'needs_human_input' THEN 'not_implemented' "
            "  ELSE impl_status END "
            "WHERE (id = :id OR (parent_id = :id AND :s IN ('duplicate', 'superseded'))) "
            "AND (req_status <> :s OR conflict_group_id IS DISTINCT FROM "
            "     COALESCE(:g, conflict_group_id))"
        ),
        {"s": status, "id": requirement_id, "g": group},
    )
    return int(changed.rowcount or 0)  # type: ignore[attr-defined]


async def _merge_sources(session: AsyncSession, kept: UUID, duplicate: UUID) -> None:
    """The kept requirement takes over the duplicate's document sources."""
    await session.execute(
        text(
            "INSERT INTO requirement_links (id, organization_id, project_id, requirement_id, "
            "relation, target_kind, target_id, target_ref, confidence, created_by) "
            "SELECT gen_random_uuid(), l.organization_id, l.project_id, :kept, l.relation, "
            "l.target_kind, l.target_id, l.target_ref, l.confidence, 'system' "
            "FROM requirement_links l WHERE l.requirement_id = :dup "
            "AND l.relation = 'derived_from' AND NOT EXISTS (SELECT 1 FROM requirement_links k "
            "  WHERE k.requirement_id = :kept AND k.relation = 'derived_from' "
            "  AND k.target_kind = l.target_kind AND k.target_id IS NOT DISTINCT FROM l.target_id "
            "  AND k.target_ref IS NOT DISTINCT FROM l.target_ref)"
        ),
        {"kept": kept, "dup": duplicate},
    )
    refs = (
        await session.execute(
            text("SELECT id, source_refs FROM project_requirements WHERE id IN (:kept, :dup)"),
            {"kept": kept, "dup": duplicate},
        )
    ).all()
    by_id = {row[0]: list(row[1] or []) for row in refs}
    merged = list(by_id.get(kept, []))
    seen = {json.dumps(r, sort_keys=True) for r in merged}
    for ref in by_id.get(duplicate, []):
        if json.dumps(ref, sort_keys=True) not in seen:
            merged.append(ref)
    if len(merged) != len(by_id.get(kept, [])):
        await session.execute(
            text("UPDATE project_requirements SET source_refs = CAST(:r AS jsonb) WHERE id = :id"),
            {"r": json.dumps(merged[:50]), "id": kept},
        )


async def unify(session: AsyncSession, *, organization_id: UUID, project_id: UUID) -> Result:
    """One pass over the project's requirements, inside the caller's transaction."""
    await service._lock(session, project_id)
    items = await _load(session, project_id)
    duplicates, conflicts, borderline = plan(items)
    result = Result(compared=len(items), borderline=borderline)
    opened = 0  # requirements that became conflicting in this pass

    async def link(source: UUID, relation_: str, target: UUID) -> None:
        await service.add_link(
            session,
            organization_id=organization_id,
            project_id=project_id,
            requirement_id=source,
            relation=relation_,
            target_kind="requirement",
            target_id=target,
            created_by="system",
        )

    for cluster in duplicates:
        kept = cluster[0]
        for other in cluster[1:]:
            await _merge_sources(session, kept.id, other.id)
            await _set_status(session, other.id, "duplicate")
            await link(other.id, "duplicates", kept.id)
            result.duplicates.append((other.key, kept.key))
    for cluster in conflicts:
        group = next((i.group for i in cluster if i.group is not None), None) or uuid7()
        best, second = cluster[0], cluster[1]
        if best.order[:2] < second.order[:2]:  # a single winner by precedence
            kept_status = "draft" if best.status == "conflicting" else best.status
            await _set_status(session, best.id, kept_status, group=group)
            for other in cluster[1:]:
                await _set_status(session, other.id, "superseded", group=group)
                await link(best.id, "supersedes", other.id)
                result.superseded.append((other.key, best.key))
            continue
        for item in cluster:
            opened += await _set_status(session, item.id, "conflicting", group=group)
            for other in cluster:
                if other.id != item.id:
                    await link(item.id, "conflicts_with", other.id)
        result.conflicts.append([i.key for i in cluster])
    if result.duplicates or result.superseded or opened:
        await emit(
            session,
            organization_id=organization_id,
            project_id=project_id,
            type="requirements.unified",
            data={
                **result.summary(),
                "duplicate_keys": [d for d, _ in result.duplicates][:100],
                "superseded_keys": [s for s, _ in result.superseded][:100],
                "conflicting_keys": [k for group in result.conflicts for k in group][:100],
            },
        )
    return result


async def request(session: AsyncSession, *, organization_id: UUID, project_id: UUID) -> bool:
    return await queue.enqueue(
        session,
        job_type=UNIFY_JOB,
        queue="ingestion",
        organization_id=organization_id,
        dedupe_key=str(project_id),
        payload={"project_id": str(project_id)},
    )


async def request_for_document(
    sessions: async_sessionmaker[AsyncSession], org_id: UUID, document_id: UUID
) -> bool:
    """Queue a pass for the project of a document whose extraction added requirements."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        project_id = await session.scalar(
            text("SELECT project_id FROM project_documents WHERE id = :d"), {"d": document_id}
        )
        if project_id is None:
            return False
        return await request(session, organization_id=org_id, project_id=project_id)


async def run(sessions: async_sessionmaker[AsyncSession], org_id: UUID, project_id: UUID) -> Result:
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        return await unify(session, organization_id=org_id, project_id=project_id)


async def unify_requirements(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "unify_requirements jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        project_id = UUID(str(job.payload["project_id"]))
    except (KeyError, ValueError) as exc:
        msg = "payload field 'project_id' is missing or not a UUID"
        raise PermanentJobError(msg) from exc
    result = await run(ctx.app_sessions, job.organization_id, project_id)
    log.info("requirements.unified", job_id=job.id, project_id=str(project_id), **result.summary())
    await follow_up(ctx.app_sessions, job.organization_id, project_id)


async def follow_up(
    sessions: async_sessionmaker[AsyncSession], org_id: UUID, project_id: UUID
) -> tuple[int, bool]:
    """After a pass: ask the questions the requirements raise now, and queue the model check of
    the pairs the lexical rule cannot decide. Returns (questions asked, check queued)."""
    # Both modules build on this one, so they are imported here.
    from aifp.requirements import contradictions, questions

    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        asked = await questions.refresh(session, organization_id=org_id, project_id=project_id)
        pairs, _ = await contradictions.candidates(session, project_id)
        queued = bool(pairs) and await contradictions.request(
            session, organization_id=org_id, project_id=project_id
        )
    return asked, queued


HANDLERS: dict[str, Handler] = {UNIFY_JOB: unify_requirements}
