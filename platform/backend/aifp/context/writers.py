"""Memory writers per kind (14 §5, §9): deterministic templates, no LLM calls.

- ``execution_summary`` (scope ``task:<task_id>``): written when a task completes, from the
  validated ``task.report`` plus facts the platform knows (merged commit, gates that passed).
- ``decision`` (scope ``D-NNNN``): ADR-lite records (§9.1) from ``task.report.decisions``. Stored as
  canonical JSON. The architect's decisions are accepted; another role's decision is accepted
  unless an accepted decision has the same title with a different choice, in which case it stays
  ``proposed`` and names the conflict. Repeats of a recorded decision are not stored again.
- ``agent_note`` (scope = role): reusable facts from ``task.report.learnings`` (§9.2), at most 300
  characters each and 50 per role. A repeated note moves to the end; the oldest are pruned.
  Notes containing secret material are dropped.
- ``known_issue`` (scope ``checkpoint:<name>``): opened when a checkpoint's gates fail, resolved
  (a new version) when that checkpoint passes.

Two more kinds have their own modules: ``project_summary`` and ``convention`` are computed from
the code index (:mod:`aifp.context.facts`), and ``learning`` keeps a fixed failure with what
fixed it (:mod:`aifp.context.learnings`; the platform writes it, never a role's report).

Writers that allocate identifiers or merge lists take the project's ``memory:<project>`` advisory
lock, so concurrent task completions never race on ``D-NNNN`` or on a role's note list.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import memory
from aifp.context.memory import MemoryKind, ProjectMemory
from aifp.core.logging import get_logger, is_sensitive_key, redact_text

log = get_logger(__name__)
MAX_NOTES = 50
MAX_NOTE_CHARS = 300
MAX_FILES_LISTED = 30
DECISION_ID = re.compile(r"^D-(\d{4,})$")
_ASSIGNMENT = re.compile(r"\b([A-Za-z_][A-Za-z0-9_-]*)\s*[=:]\s*\S")


async def lock(session: AsyncSession, project_id: UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"memory:{project_id}"},
    )


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def parse(content: str) -> dict[str, Any] | None:
    """A JSON memory record, or None for free text (written by people or imports)."""
    try:
        value = json.loads(content)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


# --- execution summaries ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaskFacts:
    task_id: UUID
    task_key: str
    title: str
    role: str
    run_no: int
    merged_commit: str | None
    gates_passed: tuple[str, ...] = ()
    agent_execution_id: UUID | None = None


def execution_summary(
    facts: TaskFacts, report: Mapping[str, Any], decision_ids: Sequence[str]
) -> str:
    files = [str(f) for f in report.get("changed_files") or []]
    shown = ", ".join(files[:MAX_FILES_LISTED]) or "none"
    if len(files) > MAX_FILES_LISTED:
        shown += f" (+{len(files) - MAX_FILES_LISTED} more)"
    lines = [
        f"### {facts.task_key}: {facts.title}",
        f"Run {facts.run_no} · role {facts.role} · status {report.get('status', 'completed')}"
        + (f" · commit {facts.merged_commit[:12]}" if facts.merged_commit else ""),
        f"Summary: {' '.join(str(report.get('summary') or '').split())}",
        f"Files changed: {shown}",
        f"Gates passed: {', '.join(facts.gates_passed) or 'none run'}",
    ]
    if decision_ids:
        lines.append(f"Decisions: {', '.join(decision_ids)}")
    follow_ups = [" ".join(str(f).split()) for f in report.get("follow_ups") or []]
    if follow_ups:
        lines.append("Follow-ups: " + "; ".join(follow_ups[:10]))
    return "\n".join(lines)


# --- decisions --------------------------------------------------------------------------------


def _norm(value: str) -> str:
    return " ".join(value.casefold().split())


def _next_id(entries: Iterable[ProjectMemory]) -> int:
    numbers = [int(m.group(1)) for e in entries if (m := DECISION_ID.match(e.scope_key))]
    return max(numbers, default=0) + 1


async def record_decisions(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    facts: TaskFacts,
    decisions: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Store the report's decisions; returns the ids recorded for (or already holding) them."""
    if not decisions:
        return []
    existing = await memory.current_of_kinds(session, project_id, (MemoryKind.DECISION,))
    records = {e.scope_key: parse(e.content) or {} for e in existing}
    number = _next_id(existing)
    ids: list[str] = []
    for proposal in decisions:
        title = " ".join(str(proposal.get("title", "")).split())[:200]
        choice = " ".join(str(proposal.get("choice", "")).split())[:2000]
        if not title or not choice:
            continue
        same = [
            (key, r) for key, r in records.items() if _norm(str(r.get("title", ""))) == _norm(title)
        ]
        repeat = next(
            (key for key, r in same if _norm(str(r.get("decision", ""))) == _norm(choice)), None
        )
        if repeat is not None:
            ids.append(repeat)
            continue
        conflict = next((key for key, r in same if r.get("status") == "accepted"), None)
        decision_id = f"D-{number:04d}"
        number += 1
        record: dict[str, Any] = {
            "id": decision_id,
            "title": title,
            "status": "proposed" if conflict and facts.role != "architect" else "accepted",
            "decision": choice,
            "context": " ".join(str(proposal.get("rationale", "")).split())[:2000],
            "proposed_by": facts.role,
            "accepted_by": None,
            "assumption": False,
            "supersedes": conflict if facts.role == "architect" else None,
            "conflicts_with": conflict if facts.role != "architect" else None,
            "task": facts.task_key,
            "run_no": facts.run_no,
        }
        if record["status"] == "accepted":
            record["accepted_by"] = "architect" if facts.role == "architect" else "orchestrator"
        await memory.put(
            session,
            organization_id=organization_id,
            project_id=project_id,
            kind=MemoryKind.DECISION,
            scope_key=decision_id,
            owner_role=facts.role,
            content=_json(record),
            source_refs=[{"type": "task", "id": str(facts.task_id), "key": facts.task_key}],
            created_by_agent_execution_id=facts.agent_execution_id,
        )
        records[decision_id] = record
        ids.append(decision_id)
        if record["supersedes"]:
            old = {**records[conflict or ""], "status": "superseded", "superseded_by": decision_id}
            await memory.put(
                session,
                organization_id=organization_id,
                project_id=project_id,
                kind=MemoryKind.DECISION,
                scope_key=str(conflict),
                owner_role=facts.role,
                content=_json(old),
                source_refs=[{"type": "task", "id": str(facts.task_id), "key": facts.task_key}],
                created_by_agent_execution_id=facts.agent_execution_id,
            )
            records[str(conflict)] = old
    return ids


def decision_line(scope_key: str, content: str) -> str:
    """``D-0003 Storage (accepted)`` for the L3 index; free text falls back to its first line."""
    record = parse(content)
    if record is None:
        first = content.strip().splitlines()[0] if content.strip() else ""
        return f"{scope_key} {first[:120]}".strip()
    return f"{scope_key} {record.get('title', '')} ({record.get('status', 'accepted')})"


# --- agent notes ------------------------------------------------------------------------------


def has_secret(note: str) -> bool:
    if redact_text(note) != note:
        return True
    return any(is_sensitive_key(m.group(1)) for m in _ASSIGNMENT.finditer(note))


def _notes(content: str) -> list[str]:
    return [line[2:] for line in content.splitlines() if line.startswith("- ")]


async def record_learnings(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    facts: TaskFacts,
    learnings: Sequence[str],
) -> int:
    """Merge the role's notes; returns how many were accepted."""
    accepted: list[str] = []
    for raw in learnings:
        note = " ".join(str(raw).split())
        if not note or len(note) > MAX_NOTE_CHARS:
            continue
        if has_secret(note):
            log.warning("memory.note_rejected", role=facts.role, reason="secret_pattern")
            continue
        accepted.append(note)
    if not accepted:
        return 0
    current = await memory.current(session, project_id, MemoryKind.AGENT_NOTE, facts.role)
    notes = _notes(current.content) if current is not None else []
    for note in accepted:
        notes = [n for n in notes if _norm(n) != _norm(note)] + [note]  # a repeat is recent again
    notes = notes[-MAX_NOTES:]
    await memory.put(
        session,
        organization_id=organization_id,
        project_id=project_id,
        kind=MemoryKind.AGENT_NOTE,
        scope_key=facts.role,
        owner_role=facts.role,
        content="\n".join(f"- {n}" for n in notes),
        source_refs=[{"type": "task", "id": str(facts.task_id), "key": facts.task_key}],
        created_by_agent_execution_id=facts.agent_execution_id,
    )
    return len(accepted)


async def record_completion(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    facts: TaskFacts,
    report: Mapping[str, Any],
) -> None:
    """Everything a completed task contributes to project memory, in one transaction."""
    await lock(session, project_id)
    ids = await record_decisions(
        session,
        organization_id=organization_id,
        project_id=project_id,
        facts=facts,
        decisions=list(report.get("decisions") or []),
    )
    await record_learnings(
        session,
        organization_id=organization_id,
        project_id=project_id,
        facts=facts,
        learnings=list(report.get("learnings") or []),
    )
    await memory.put(
        session,
        organization_id=organization_id,
        project_id=project_id,
        kind=MemoryKind.EXECUTION_SUMMARY,
        scope_key=f"task:{facts.task_id}",
        owner_role="orchestrator",
        content=execution_summary(facts, report, ids),
        source_refs=[
            {"type": "task", "id": str(facts.task_id), "key": facts.task_key},
            *([{"type": "commit", "sha": facts.merged_commit}] if facts.merged_commit else []),
        ],
        created_by_agent_execution_id=facts.agent_execution_id,
    )


# --- known issues -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IssueScope:
    """A checkpoint's known issue: one per project and checkpoint name (``checkpoint:<name>``)."""

    organization_id: UUID
    project_id: UUID
    checkpoint: str
    run_no: int

    @property
    def key(self) -> str:
        return f"checkpoint:{self.checkpoint}"


async def _put_issue(session: AsyncSession, scope: IssueScope, record: Mapping[str, Any]) -> None:
    await memory.put(
        session,
        organization_id=scope.organization_id,
        project_id=scope.project_id,
        kind=MemoryKind.KNOWN_ISSUE,
        scope_key=scope.key,
        owner_role="orchestrator",
        content=_json(record),
    )


async def open_issue(
    session: AsyncSession,
    scope: IssueScope,
    *,
    summary: str,
    gates: Mapping[str, str],
    blockers: Sequence[str] = (),
    commit: str | None = None,
) -> None:
    record = {
        "status": "open",
        "checkpoint": scope.checkpoint,
        "run_no": scope.run_no,
        "summary": " ".join(summary.split())[:500],
        "gates": dict(sorted(gates.items())),
        "blockers": [" ".join(b.split())[:300] for b in blockers[:5]],
        "commit": commit,
    }
    await _put_issue(session, scope, record)


async def resolve_issue(session: AsyncSession, scope: IssueScope, *, commit: str) -> bool:
    """Close the checkpoint's open issue, if any; returns whether one was closed."""
    current = await memory.current(session, scope.project_id, MemoryKind.KNOWN_ISSUE, scope.key)
    record = parse(current.content) if current is not None else None
    if record is None or record.get("status") != "open":
        return False
    record.update(status="resolved", resolved_in_run=scope.run_no, resolved_commit=commit)
    await _put_issue(session, scope, record)
    return True


def is_open(content: str) -> bool:
    record = parse(content)
    return record is None or record.get("status") == "open"  # free text counts as open
