"""Clarifying questions about the specification, asked before anything is built (G-10).

Extraction leaves two kinds of open points on the requirements: an analyst's **ambiguity** note
on one requirement, and a **conflict** group nobody could resolve by precedence
(:mod:`aifp.requirements.unify`). Both were only listed. :func:`refresh` turns them into one
batch of concrete questions a person answers on the scope page, without a model:

- **Wording** (:func:`ambiguity_question`, :func:`conflict_question`) is a template over the
  note: a note that is a question is asked as it stands, "X is not specified" becomes "what
  should X be?", and alternatives the note names ("whether A or B", a list in brackets) become
  the suggested answers. A conflict offers one answer per statement.
- **The batch** holds at most :data:`MAX_OPEN` open questions, the most important first
  (:func:`rank`): ``must`` requirements, then conflicts, then the other priorities. A question
  is identified by what it asks (``subject``), so it is asked once; one whose requirement
  changed meanwhile is cancelled.
- **An answer** (:func:`answer`) is a clarification a person confirmed: it is added to the
  requirement's description, the note is cleared and the requirement becomes ``confirmed``,
  which is the status the unifier ranks first. A conflict's answer keeps the chosen statement
  and rejects the others. The unifier then runs again, so the confirmed text settles the group.
- **No answer never blocks.** Approving a scope (:func:`assume_open`) turns the open questions
  into recorded assumptions: the suggested answer when the note named one, else "not
  decided". They are shown in the specification and given to the planner as ``assumed`` lines
  (:func:`assumed_lines`), and can still be answered later.

The questions are data a person reads; the notes come from uploaded documents and are never
instructions.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.requirements import service, unify

MAX_OPEN = 10
MAX_OPTIONS = 5
MAX_OPTION_CHARS = 200
MAX_ASSUMED_LINES = 20
LIVE = ("draft", "confirmed", "conflicting")
# Written by the analyst job itself, not by the model (aifp.agents.analyst._write).
NO_SOURCE = "The analyst cited no passage of the document for this requirement."
KEEP, DROP = "keep", "drop"
_PRIORITY_RANK = {"must": 0, "should": 2, "could": 3, "wont": 4}
CONFLICT_RANK = 1  # after the must requirements, before the rest

_SPACE = re.compile(r"\s+")
_WHETHER = re.compile(r"\bwhether\s+(.+?)\s+or\s+(.+?)\s*[.?;]*$", re.IGNORECASE)
_BRACKETS = re.compile(r"\(\s*(?:e\.g\.,?|i\.e\.,?|such as|for example,?)?\s*([^()]{3,200})\)")
_LIST_SPLIT = re.compile(r"\s*(?:,\s*(?:or|and)\s+|,|\s+or\s+|\s*/\s*)\s*", re.IGNORECASE)
_MISSING = re.compile(
    r"^(.{3,120}?)\s+(?:is|are)\s+(?:not\s+(?:specified|defined|given|stated|"
    r"mentioned|described|clear)|unspecified|undefined|unclear|missing|ambiguous)\b",
    re.IGNORECASE,
)
_UNCLEAR_WH = re.compile(
    r"^(?:it\s+is\s+)?(?:unclear|not\s+clear|ambiguous|unspecified|not\s+specified|unknown)\s+"
    r"(which|what|who|when|where|how|whether|if)\s+(.{3,300}?)\s*[.?]*$",
    re.IGNORECASE,
)
_NONE_GIVEN = re.compile(
    r"^no\s+(.{3,120}?)\s+(?:(?:is|are|was|were)\s+)?(?:given|specified|defined|stated|"
    r"mentioned|provided)\b",
    re.IGNORECASE,
)


class QuestionError(ValueError):
    """The answer does not fit the question."""


class QuestionClosedError(QuestionError):
    """The question can no longer be answered."""


@dataclass(frozen=True, slots=True)
class Draft:
    """A question before it is stored."""

    kind: str  # ambiguity | conflict
    subject: str
    requirement_keys: tuple[str, ...]
    question: str
    options: tuple[dict[str, str], ...] = ()
    context: dict[str, Any] = field(default_factory=dict)
    rank: int = 0


@dataclass(frozen=True, slots=True)
class Question:
    id: UUID
    kind: str
    requirement_keys: list[str]
    question: str
    options: list[dict[str, str]]
    context: dict[str, Any]
    rank: int
    status: str
    answer: dict[str, Any] | None
    answered_by: UUID | None
    answered_at: datetime | None
    scope_id: UUID | None
    created_at: datetime


_COLUMNS = (
    "id, kind, requirement_keys, question, options, context, rank, status, answer, answered_by, "
    "answered_at, scope_id, created_at"
)


def _clean(value: str, limit: int) -> str:
    return _SPACE.sub(" ", value).strip()[:limit]


def _sentence(value: str) -> str:
    """Without the trailing full stop, so a template can end the sentence itself."""
    return value.strip().rstrip(".;: ")


def _lower_first(value: str) -> str:
    return value[:1].lower() + value[1:] if value[:2] != value[:2].upper() else value


def _options(labels: Sequence[str]) -> tuple[dict[str, str], ...]:
    """Suggested answers ``a``, ``b``, ...: distinct, non-empty, at most :data:`MAX_OPTIONS`."""
    seen: dict[str, str] = {}
    for label in labels:
        cleaned = _clean(label, MAX_OPTION_CHARS).strip(" .?;:\"'")
        if cleaned and cleaned.casefold() not in seen:
            seen[cleaned.casefold()] = cleaned
    if not 2 <= len(seen) <= MAX_OPTIONS:
        return ()
    return tuple(
        {"id": chr(ord("a") + i), "label": label[:1].upper() + label[1:]}
        for i, label in enumerate(seen.values())
    )


def suggested(note: str) -> tuple[dict[str, str], ...]:
    """The alternatives an ambiguity note names itself: "whether A or B", or a short list in
    brackets ("(email, SMS or push)"). Nothing is invented: a note without alternatives gets
    a free-text answer only."""
    whether = _WHETHER.search(note)
    if whether is not None:
        return _options([whether.group(1), whether.group(2)])
    brackets = _BRACKETS.search(note)
    if brackets is not None:
        parts = [p for p in _LIST_SPLIT.split(brackets.group(1)) if p.strip()]
        if all(len(p) <= 60 for p in parts):
            return _options(parts)
    return ()


def _subject(kind: str, *parts: str) -> str:
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{kind}:{parts[0][:60]}:{digest}"


def rank(kind: str, priority: str) -> int:
    """The order of the batch: ``must`` requirements, then conflicts, then the rest."""
    if kind == "conflict":
        return CONFLICT_RANK
    return _PRIORITY_RANK.get(priority, 2)


def ambiguity_question(key: str, title: str, priority: str, note: str) -> Draft | None:
    """The question for one requirement's ambiguity note, or None for an empty note."""
    full = _clean(note, 2000)
    if not full:
        return None
    name = f'{key} "{_clean(title, 160)}"'
    own = _clean(full.replace(NO_SOURCE, ""), 2000)
    context = {"note": full, "priority": priority, "title": _clean(title, 300)}
    if not own:
        # The analyst stated it without a passage: only a person can say whether it holds.
        return Draft(
            kind="ambiguity",
            subject=_subject("ambiguity", key, full),
            requirement_keys=(key,),
            question=f"{name} is not backed by a passage of the documents. Is it a requirement?",
            options=(
                {"id": KEEP, "label": "Yes, keep it"},
                {"id": DROP, "label": "No, drop it"},
            ),
            context={**context, "default_option": KEEP, "unsourced": True},
            rank=rank("ambiguity", priority),
        )
    options = suggested(own)
    missing, unclear, none_given = (
        _MISSING.match(own),
        _UNCLEAR_WH.match(own),
        _NONE_GIVEN.match(own),
    )
    if own.endswith("?"):
        asked = f"{name}: {own}"
    elif unclear is not None:
        word = unclear.group(1).lower()
        rest = _sentence(unclear.group(2))
        asked = (
            f"{name}: is it {options[0]['label']} or {options[1]['label']}?"
            if word in {"whether", "if"} and len(options) == 2
            else f"{name}: {word} {rest}?"
        )
    elif missing is not None:
        asked = f"{name}: what should {_lower_first(_sentence(missing.group(1)))} be?"
    elif none_given is not None:
        asked = f"{name}: which {_lower_first(_sentence(none_given.group(1)))} applies?"
    else:
        asked = f"{name} is unclear: {_sentence(own)}. What should the application do?"
    if options:
        context["default_option"] = options[0]["id"]
    return Draft(
        kind="ambiguity",
        subject=_subject("ambiguity", key, full),
        requirement_keys=(key,),
        question=asked[:4000],
        options=options,
        context=context,
        rank=rank("ambiguity", priority),
    )


def conflict_question(members: Sequence[tuple[str, str, str]]) -> Draft | None:
    """The question for a group of requirements that disagree. ``members`` are ``(key, title,
    description)``; the answers are the statements, and the numbers they differ in are named."""
    ordered = sorted(members)[: unify.MAX_GROUP]
    if len(ordered) < 2:
        return None
    keys = tuple(m[0] for m in ordered)
    numbers = [set(unify.tokens(f"{title} {description}")[1]) for _, title, description in ordered]
    shared = set.intersection(*numbers) if numbers else set()
    differing = [sorted(n - shared, key=float) for n in numbers]
    versus = (
        " (" + " vs ".join("/".join(d) for d in differing) + ")"
        if all(differing) and all(len(d) <= 3 for d in differing)
        else ""
    )
    return Draft(
        kind="conflict",
        subject=_subject("conflict", ",".join(keys)),
        requirement_keys=keys,
        question=(
            f"{', '.join(keys[:-1])} and {keys[-1]} disagree{versus}. Which statement holds?"
        )[:4000],
        options=tuple(
            {"id": key.lower(), "label": f"{key}: {_clean(title, MAX_OPTION_CHARS - 20)}"}
            for key, title, _ in ordered
        ),
        context={"statements": [{"req_key": k, "title": _clean(t, 300)} for k, t, _ in ordered]},
        rank=CONFLICT_RANK,
    )


def batch(drafts: Sequence[Draft], *, known: frozenset[str], open_now: int) -> list[Draft]:
    """The questions to add: not asked before, the most important first, as many as keep the
    open ones at :data:`MAX_OPEN`."""
    room = max(0, MAX_OPEN - open_now)
    fresh = [d for d in drafts if d.subject not in known]
    fresh.sort(key=lambda d: (d.rank, d.requirement_keys))
    return fresh[:room]


def assumption(kind: str, options: Sequence[dict[str, Any]], context: dict[str, Any]) -> str:
    """What the build assumes for a question nobody answered: the suggested answer when the
    note named one, else that nothing was decided."""
    if kind == "conflict":
        return (
            "not decided: none of the statements is confirmed, so they stay out of the build "
            "until a person chooses one"
        )
    default = context.get("default_option")
    label = next((str(o.get("label") or "") for o in options if o.get("id") == default), "")
    if context.get("unsourced"):
        return "kept as a requirement although no passage of the documents states it"
    if label:
        return f"{label} (the first alternative the documents name; nobody confirmed it)"
    note = _sentence(str(context.get("note") or ""))
    return f"not decided: the simplest reading applies. Unclear: {note}"


def assumed_lines(questions: Sequence[Question]) -> list[str]:
    """One line per recorded assumption, for the planner's brief and the specification."""
    lines = []
    for q in questions[:MAX_ASSUMED_LINES]:
        said = str((q.answer or {}).get("assumption") or "not decided")
        lines.append(f"- assumed ({', '.join(q.requirement_keys)}): {said} [asked: {q.question}]")
    return lines


def _row(row: Any) -> Question:
    return Question(
        id=row.id,
        kind=row.kind,
        requirement_keys=[str(k) for k in row.requirement_keys or []],
        question=row.question,
        options=[
            {"id": str(o.get("id", "")), "label": str(o.get("label", ""))}
            for o in row.options or []
            if isinstance(o, dict)
        ],
        context=dict(row.context or {}),
        rank=row.rank,
        status=row.status,
        answer=dict(row.answer) if row.answer else None,
        answered_by=row.answered_by,
        answered_at=row.answered_at,
        scope_id=row.scope_id,
        created_at=row.created_at,
    )


async def drafts(session: AsyncSession, project_id: UUID) -> list[Draft]:
    """Every question the project's requirements raise now: one per ambiguity note on a live
    top-level requirement, one per conflict group still waiting for a person."""
    rows = (
        await session.execute(
            text(
                "SELECT req_key, title, description, priority, req_status, ambiguity_notes, "
                "conflict_group_id FROM project_requirements WHERE project_id = :p "
                "AND parent_id IS NULL AND kind <> 'acceptance_criterion' "
                "AND req_status = ANY(CAST(:live AS text[])) ORDER BY req_key LIMIT :n"
            ),
            {"p": project_id, "live": list(LIVE), "n": unify.MAX_REQUIREMENTS},
        )
    ).all()
    found: list[Draft] = []
    groups: dict[UUID, list[tuple[str, str, str]]] = {}
    for row in rows:
        if row.req_status == "conflicting" and row.conflict_group_id is not None:
            groups.setdefault(row.conflict_group_id, []).append(
                (row.req_key, row.title, row.description)
            )
        if row.ambiguity_notes:
            draft = ambiguity_question(row.req_key, row.title, row.priority, row.ambiguity_notes)
            if draft is not None:
                found.append(draft)
    for members in groups.values():
        draft = conflict_question(members)
        if draft is not None:
            found.append(draft)
    return found


async def cancel_stale(session: AsyncSession, project_id: UUID) -> list[Draft]:
    """Cancel the open and assumed questions whose requirement changed since (its note was
    cleared, it was rejected, its conflict was decided); returns what the requirements raise
    now."""
    current = await drafts(session, project_id)
    await session.execute(
        text(
            "UPDATE requirement_questions SET status = 'cancelled' WHERE project_id = :p "
            "AND status IN ('open', 'assumed') AND subject <> ALL(CAST(:s AS text[]))"
        ),
        {"p": project_id, "s": [d.subject for d in current]},
    )
    return current


async def refresh(session: AsyncSession, *, organization_id: UUID, project_id: UUID) -> int:
    """Bring the project's questions in line with its requirements: cancel the open ones that
    no longer apply, and ask new ones up to the batch limit. Returns how many were asked."""
    await service._lock(session, project_id)
    current = await cancel_stale(session, project_id)
    existing = (
        await session.execute(
            text("SELECT subject, status FROM requirement_questions WHERE project_id = :p"),
            {"p": project_id},
        )
    ).all()
    open_now = sum(1 for row in existing if row.status == "open")
    added = batch(current, known=frozenset(r.subject for r in existing), open_now=open_now)
    for draft in added:
        await session.execute(
            text(
                "INSERT INTO requirement_questions (id, organization_id, project_id, kind, "
                "subject, requirement_keys, question, options, context, rank) VALUES (:id, :o, "
                ":p, :kind, :subject, CAST(:keys AS jsonb), :q, CAST(:options AS jsonb), "
                "CAST(:context AS jsonb), :rank)"
            ),
            {
                "id": uuid7(),
                "o": organization_id,
                "p": project_id,
                "kind": draft.kind,
                "subject": draft.subject,
                "keys": json.dumps(list(draft.requirement_keys)),
                "q": draft.question,
                "options": json.dumps(list(draft.options)),
                "context": json.dumps(draft.context),
                "rank": draft.rank,
            },
        )
    if added:
        await emit(
            session,
            organization_id=organization_id,
            project_id=project_id,
            type="requirements.questions_asked",
            data={"asked": len(added), "open": open_now + len(added)},
        )
    return len(added)


async def list_questions(
    session: AsyncSession, project_id: UUID, *, statuses: Sequence[str] | None = None
) -> list[Question]:
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM requirement_questions WHERE project_id = :p "  # noqa: S608
            "AND (:any OR status = ANY(CAST(:s AS text[]))) "
            "ORDER BY (status = 'open') DESC, rank, created_at, id LIMIT 200"
        ),
        {"p": project_id, "any": not statuses, "s": list(statuses or [])},
    )
    return [_row(r) for r in rows]


async def assumptions(session: AsyncSession, project_id: UUID) -> list[Question]:
    """The questions a scope was approved without an answer to, the most important first."""
    return await list_questions(session, project_id, statuses=("assumed",))


async def assume_open(session: AsyncSession, *, project_id: UUID, scope_id: UUID) -> int:
    """A scope is approved: its open questions become recorded assumptions (never a block)."""
    opened = await list_questions(session, project_id, statuses=("open",))
    for question in opened:
        record = {
            "assumption": assumption(question.kind, question.options, question.context),
            "by": "assumed",
        }
        await session.execute(
            text(
                "UPDATE requirement_questions SET status = 'assumed', scope_id = :s, "
                "answer = CAST(:a AS jsonb) WHERE id = :q AND status = 'open'"
            ),
            {"s": scope_id, "a": json.dumps(record), "q": question.id},
        )
    return len(opened)


def clarification(question: Question, option_id: str | None, reply: str | None) -> str:
    """The answer as one sentence for the requirement's description."""
    label = next((o["label"] for o in question.options if o["id"] == option_id), "")
    return "; ".join(part for part in (label, reply or "") if part)


async def answer(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    question_id: UUID,
    option_id: str | None,
    text_: str | None,
    user_id: UUID,
) -> Question:
    """A person's answer: stored on the question and, as a confirmed clarification, on the
    requirement; the unifier then runs again for the project. ``LookupError`` for an unknown
    question."""
    await service._lock(session, project_id)
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM requirement_questions "  # noqa: S608 - fixed columns
                "WHERE id = :q AND project_id = :p FOR UPDATE"
            ),
            {"q": question_id, "p": project_id},
        )
    ).one_or_none()
    if row is None:
        msg = "No such question"
        raise LookupError(msg)
    question = _row(row)
    if question.status not in {"open", "assumed"}:
        msg = f"This question is {question.status}"
        raise QuestionClosedError(msg)
    labels = {o["id"] for o in question.options}
    if option_id is not None and option_id not in labels:
        msg = f"Unknown option {option_id!r}; choose one of: {', '.join(sorted(labels)) or 'none'}"
        raise QuestionError(msg)
    reply = _clean(text_ or "", 2000) or None
    if option_id is None and reply is None:
        msg = "Choose an option or write an answer"
        raise QuestionError(msg)
    if question.kind == "conflict" and option_id is None:
        msg = "Choose the statement that holds"
        raise QuestionError(msg)
    said = clarification(question, option_id, reply)
    if question.kind == "conflict":
        await _keep(session, project_id, question, str(option_id), reply)
    elif question.context.get("unsourced") and option_id == DROP:
        await session.execute(
            text(
                "UPDATE project_requirements SET req_status = 'rejected', version = version + 1 "
                "WHERE project_id = :p AND req_key = :k"
            ),
            {"p": project_id, "k": question.requirement_keys[0]},
        )
    else:
        note = None if question.context.get("unsourced") and reply is None else said
        await _clarify(session, project_id, question.requirement_keys[0], note)
    await session.execute(
        text(
            "UPDATE requirement_questions SET status = 'answered', answer = CAST(:a AS jsonb), "
            "answered_by = :u, answered_at = now() WHERE id = :q"
        ),
        {
            "a": json.dumps({"option_id": option_id, "text": reply, "clarification": said}),
            "u": user_id,
            "q": question_id,
        },
    )
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="requirements.question_answered",
        data={"question_id": str(question_id), "requirement_keys": question.requirement_keys},
    )
    # The confirmed text may now settle (or open) a group: the same pass extraction runs.
    await unify.unify(session, organization_id=organization_id, project_id=project_id)
    await cancel_stale(session, project_id)  # no new questions while a person answers
    updated = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM requirement_questions WHERE id = :q"),  # noqa: S608
            {"q": question_id},
        )
    ).one()
    return _row(updated)


async def _clarify(session: AsyncSession, project_id: UUID, key: str, said: str | None) -> None:
    """The requirement with the person's clarification: confirmed, its note cleared. A
    requirement in a conflict stays there until the conflict itself is decided."""
    await session.execute(
        text(
            "UPDATE project_requirements SET "
            "description = left(description || CAST(:add AS text), 20000), "
            "ambiguity_notes = NULL, version = version + 1, "
            "req_status = CASE WHEN req_status = 'draft' THEN 'confirmed' ELSE req_status END "
            "WHERE project_id = :p AND req_key = :k"
        ),
        {"p": project_id, "k": key, "add": f"\n\nClarified by a person: {said}" if said else ""},
    )


async def _keep(
    session: AsyncSession, project_id: UUID, question: Question, option_id: str, reply: str | None
) -> None:
    """A conflict's answer: the chosen statement is confirmed, the others of the question are
    rejected (what ``conflict_resolution`` does for one requirement of a group)."""
    kept = next(k for k in question.requirement_keys if k.lower() == option_id)
    others = [k for k in question.requirement_keys if k != kept]
    await session.execute(
        text(
            "UPDATE project_requirements SET req_status = 'rejected', version = version + 1 "
            "WHERE project_id = :p AND req_key = ANY(CAST(:keys AS text[])) "
            "AND req_status <> 'rejected'"
        ),
        {"p": project_id, "keys": others},
    )
    await session.execute(
        text(
            "UPDATE project_requirements SET req_status = 'confirmed', version = version + 1, "
            "description = left(description || CAST(:add AS text), 20000), "
            "impl_status = CASE WHEN impl_status = 'needs_human_input' THEN 'not_implemented' "
            "  ELSE impl_status END "
            "WHERE project_id = :p AND req_key = :k"
        ),
        {
            "p": project_id,
            "k": kept,
            "add": f"\n\nClarified by a person: {reply}" if reply else "",
        },
    )
