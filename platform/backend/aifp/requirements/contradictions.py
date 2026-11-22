"""Pairs of requirements that may contradict each other in different words (G-10).

The unifier (:mod:`aifp.requirements.unify`) finds a conflict only when two statements use the
same words with different numbers. Two things escape it, and a model is asked about them
(:mod:`aifp.agents.contradictions`), one call for the whole batch:

- the **borderline** pairs the unifier only counts: nearly the same words (0.75 to 0.9) and
  the same numbers, which is either a duplicate said differently or a rule changed by one word;
- pairs about the same thing with a different **constraint**: they share words
  (:data:`MIN_SHARED`, similarity :data:`MIN_SIMILARITY`) and differ in a number, in a negation
  or in a pair of opposites (required/optional, public/private, ...).

:func:`select` chooses the pairs without a model, the most alike first, at most
:data:`MAX_PAIRS`. Only ``draft`` and ``conflicting`` requirements are compared: what a person
confirmed is not put in doubt by a model. A pair is asked once (``requirement_pair_checks``).

:func:`apply` stores the verdicts. A confirmed contradiction joins a conflict group exactly as
a lexical one does (``conflicting``, ``conflicts_with`` links, ``needs_human_input``), so the
same resolution and the same clarifying question handle it; the links are written by ``agent``
and the check row says ``found_by = model``. A model's verdict never resolves a conflict by
precedence: a person decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.jobs import queue
from aifp.requirements import service, unify

CHECK_JOB = "check_contradictions"
MAX_PAIRS = 40
MIN_SHARED = 3
MIN_SIMILARITY = 0.3
MAX_STATEMENT = 500
COMPARED = ("draft", "conflicting")
NEGATIONS = frozenset({"not", "never", "no", "cannot", "none", "nor", "neither"})
OPPOSITES: tuple[tuple[str, str], ...] = (
    ("required", "optional"),
    ("mandatory", "optional"),
    ("allowed", "forbidden"),
    ("allow", "deny"),
    ("allow", "prevent"),
    ("enabled", "disabled"),
    ("public", "private"),
    ("unique", "duplicate"),
    ("minimum", "maximum"),
    ("least", "most"),
    ("before", "after"),
    ("always", "never"),
    ("synchronous", "asynchronous"),
    ("ascending", "descending"),
    ("include", "exclude"),
    ("visible", "hidden"),
    ("permanent", "temporary"),
    ("manual", "automatic"),
    ("single", "multiple"),
    ("online", "offline"),
    ("daily", "weekly"),
    ("daily", "monthly"),
    ("weekly", "monthly"),
    ("anyone", "only"),
    ("all", "only"),
)


@dataclass(frozen=True, slots=True)
class Pair:
    first: unify.Item
    second: unify.Item
    reason: str  # borderline | constraint
    score: float  # the word similarity; the batch takes the most alike first


@dataclass(frozen=True, slots=True)
class Verdict:
    pair: Pair
    contradicts: bool
    statement: str | None  # first | second | both: which statement would have to change
    why: str


def constraint_differs(a: unify.Item, b: unify.Item) -> bool:
    """Whether two statements about the same thing differ in a number, a negation or a pair of
    opposites: the places where a rule changes while its other words stay."""
    if a.numbers and b.numbers and a.numbers != b.numbers:
        return True
    if bool(a.words & NEGATIONS) != bool(b.words & NEGATIONS):
        return True
    for x, y in OPPOSITES:
        for one, other in ((a.words, b.words), (b.words, a.words)):
            if x in one and y in other and x not in other and y not in one:
                return True
    return False


def reason(a: unify.Item, b: unify.Item) -> tuple[str, float] | None:
    """Why a pair is worth asking a model about, with its similarity; None when it is not (too
    different, or the lexical rule already called it a duplicate or a conflict)."""
    lexical = unify.relation(a, b)
    score = unify.similarity(a.words, b.words)
    if lexical == "borderline":
        return "borderline", score
    if lexical is not None:
        return None
    if len(a.words & b.words) < MIN_SHARED or score < MIN_SIMILARITY:
        return None
    return ("constraint", score) if constraint_differs(a, b) else None


def key_of(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    """A pair in one fixed order, as ``requirement_pair_checks`` stores it."""
    return (a, b) if str(a) < str(b) else (b, a)


def select(
    items: list[unify.Item],
    checked: frozenset[tuple[UUID, UUID]] = frozenset(),
    *,
    limit: int = MAX_PAIRS,
) -> list[Pair]:
    """The pairs to ask about: not in one conflict group already, not asked before; borderline
    pairs first, then the most alike."""
    found: list[Pair] = []
    for i, a in enumerate(items):
        if a.status not in COMPARED:
            continue
        for b in items[i + 1 :]:
            if b.status not in COMPARED:
                continue
            if a.group is not None and a.group == b.group:
                continue
            if key_of(a.id, b.id) in checked:
                continue
            why = reason(a, b)
            if why is not None:
                first, second = sorted((a, b), key=lambda x: x.key)
                found.append(Pair(first, second, why[0], why[1]))
    found.sort(key=lambda p: (p.reason != "borderline", -p.score, p.first.key, p.second.key))
    return found[:limit]


async def candidates(session: AsyncSession, project_id: UUID) -> tuple[list[Pair], dict[UUID, str]]:
    """The project's pairs to ask about and, per requirement in them, its statement."""
    rows = (
        await session.execute(
            text(
                "SELECT id, req_key, req_status, title, description, conflict_group_id "
                "FROM project_requirements WHERE project_id = :p AND parent_id IS NULL "
                "AND kind <> 'acceptance_criterion' "
                "AND req_status = ANY(CAST(:s AS text[])) ORDER BY req_key LIMIT :n"
            ),
            {"p": project_id, "s": list(COMPARED), "n": unify.MAX_REQUIREMENTS},
        )
    ).all()
    items: list[unify.Item] = []
    statements: dict[UUID, str] = {}
    for row in rows:
        words, numbers = unify.tokens(f"{row.title} {row.description}")
        items.append(
            unify.Item(
                row.id, row.req_key, row.req_status, words, numbers, group=row.conflict_group_id
            )
        )
        body = str(row.description or "").strip()
        statements[row.id] = (
            row.title if not body or body == row.title else f"{row.title}. {body}"
        )[:MAX_STATEMENT]
    seen = await session.execute(
        text("SELECT first_id, second_id FROM requirement_pair_checks WHERE project_id = :p"),
        {"p": project_id},
    )
    pairs = select(items, frozenset((r[0], r[1]) for r in seen))
    used = {i.id for p in pairs for i in (p.first, p.second)}
    return pairs, {k: v for k, v in statements.items() if k in used}


async def apply(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    verdicts: list[Verdict],
    model: str | None,
) -> list[list[str]]:
    """Store the verdicts; each confirmed contradiction whose requirements are still open joins
    a conflict group. Returns the pairs (keys) that became conflicts."""
    await service._lock(session, project_id)
    ids = [i.id for v in verdicts for i in (v.pair.first, v.pair.second)]
    live = {
        row[0]: row[1]
        for row in await session.execute(
            text(
                "SELECT id, conflict_group_id FROM project_requirements "
                "WHERE id = ANY(CAST(:ids AS uuid[])) AND req_status = ANY(CAST(:s AS text[]))"
            ),
            {"ids": ids, "s": list(COMPARED)},
        )
    }
    opened: list[list[str]] = []
    for verdict in verdicts:
        a, b = verdict.pair.first, verdict.pair.second
        first, second = key_of(a.id, b.id)
        await session.execute(
            text(
                "INSERT INTO requirement_pair_checks (id, organization_id, project_id, first_id, "
                "second_id, reason, contradicts, statement, why, model) VALUES (:id, :o, :p, :a, "
                ":b, :reason, :c, :statement, :why, :model) "
                "ON CONFLICT (first_id, second_id) DO NOTHING"
            ),
            {
                "id": uuid7(),
                "o": organization_id,
                "p": project_id,
                "a": first,
                "b": second,
                "reason": verdict.pair.reason,
                "c": verdict.contradicts,
                "statement": verdict.statement,
                "why": verdict.why[:500],
                "model": model,
            },
        )
        if not verdict.contradicts or a.id not in live or b.id not in live:
            continue
        group = live[a.id] or live[b.id] or uuid7()
        for item, other in ((a, b), (b, a)):
            await unify._set_status(session, item.id, "conflicting", group=group)
            live[item.id] = group
            await service.add_link(
                session,
                organization_id=organization_id,
                project_id=project_id,
                requirement_id=item.id,
                relation="conflicts_with",
                target_kind="requirement",
                target_id=other.id,
                created_by="agent",  # the model found it, not the lexical rule ("system")
            )
        opened.append([a.key, b.key])
    if opened:
        await emit(
            session,
            organization_id=organization_id,
            project_id=project_id,
            type="requirements.unified",
            data={
                "found_by": "model",
                "conflict_groups": len(opened),
                "conflicting_keys": sorted({k for pair in opened for k in pair})[:100],
            },
        )
    return opened


async def request(session: AsyncSession, *, organization_id: UUID, project_id: UUID) -> bool:
    """Queue the model check for a project (one at a time)."""
    return await queue.enqueue(
        session,
        job_type=CHECK_JOB,
        queue="agents",
        organization_id=organization_id,
        dedupe_key=f"contradictions:{project_id}",
        payload={"project_id": str(project_id)},
    )
