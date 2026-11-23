"""Learnings from failures (memory kind ``learning``): what failed in which files and what fixed it.

A failure that a later attempt fixed used to be forgotten: the task's ``last_error`` served its
own retry, the checkpoint's fingerprint served stagnation detection, and the next task that
touched the same files met the same failure cold. A learning keeps the pair.

- **One entry per failure fingerprint** (scope key = the fingerprint of
  :mod:`aifp.orchestrator.fingerprint`), stored as canonical JSON: ``fingerprint``,
  ``error_class`` (the failed gates, or the error class), ``files``, ``what_failed``,
  ``what_fixed``, ``source``, ``confidence`` (1-10), ``first_seen``, ``last_seen``, ``hits``.
  The same fingerprint fixed again updates ``hits``, ``last_seen`` and the fix instead of adding
  an entry (a new memory version, as every memory change is).
- **The platform writes it, not the agent** (:func:`record`): when a checkpoint that was
  debugging passes, and when a task's retry lands after its gates had failed. ``what_failed``
  comes from the gate blockers; ``what_fixed`` from the fixing attempt's report. A role's own
  ``learnings`` stay ``agent_note`` memory (:mod:`aifp.context.writers`) and never become a
  ``platform`` learning.
- **Write-time safety** (:func:`clean_text`): the fix summary is agent output and the failure
  text is tool output, so both are untrusted. Credentials are redacted, the injection scanner
  runs on each text, and text it flags is not stored: a learning whose failure text is flagged
  is not written at all; one whose fix text is flagged keeps only the changed files.
- **Retrieval** (:func:`select`): at most :data:`MAX_SELECTED` entries whose files overlap the
  task's owned, read or suspected paths, or whose fingerprint is the failure a debugging task was
  made for. Ranked by fingerprint match, overlap, confidence after decay, then recency.
  A ``platform`` or ``agent`` entry loses one point per :data:`DECAY_DAYS` days since
  ``last_seen`` and drops out at zero; a ``person``'s never decays. :func:`render` writes them
  as one small L6 item within :data:`MAX_TOKENS`.

Learnings belong to one project. :class:`Scope` is the seam for anything wider: every read and
write takes it, and today it names exactly one project.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import memory, writers
from aifp.context.memory import MemoryKind
from aifp.core.logging import get_logger, redact_text
from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic
from aifp.security.injection_scan import redact, scan_text
from aifp.workspace.paths import covered

log = get_logger(__name__)

Source = Literal["platform", "agent", "person"]
SOURCES: frozenset[str] = frozenset({"platform", "agent", "person"})
MAX_TEXT_CHARS = 300
MAX_FILES = 8
MAX_PATH_CHARS = 200
MAX_SELECTED = 5
MAX_TOKENS = 500
DECAY_DAYS = 30
MAX_CONFIDENCE = 10
# A fix the gates confirmed (the checkpoint passed, the retry's gates passed) starts here; one
# that landed without a gate run starts lower. A person's statement would be 10.
VERIFIED_CONFIDENCE = 6
UNVERIFIED_CONFIDENCE = 4
HEADING = "Earlier failures in these files and what fixed them (from this project's history):"
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_PATH = re.compile(r"^[\w@.+()\[\] -]+(?:/[\w@.+()\[\] -]+)*$")


@dataclass(frozen=True, slots=True)
class Scope:
    """Whose learnings: one project today. Sharing across projects would widen this, and only
    this."""

    organization_id: UUID
    project_id: UUID


@dataclass(frozen=True, slots=True)
class Learning:
    fingerprint: str
    error_class: str
    files: tuple[str, ...]
    what_failed: str
    what_fixed: str
    source: Source
    confidence: int
    first_seen: datetime
    last_seen: datetime
    hits: int = 1

    def as_json(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "error_class": self.error_class,
            "files": list(self.files),
            "what_failed": self.what_failed,
            "what_fixed": self.what_fixed,
            "source": self.source,
            "confidence": self.confidence,
            "first_seen": self.first_seen.isoformat(),
            "last_seen": self.last_seen.isoformat(),
            "hits": self.hits,
        }


def _when(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def parse(content: str) -> Learning | None:
    """A stored learning, or None when the content is not one (free text, a damaged record)."""
    record = writers.parse(content)
    if record is None:
        return None
    first, last = _when(record.get("first_seen")), _when(record.get("last_seen"))
    source = str(record.get("source", ""))
    fingerprint = str(record.get("fingerprint", ""))
    try:
        confidence, hits = int(record.get("confidence", 0)), int(record.get("hits", 1))
    except (TypeError, ValueError):
        return None
    if first is None or last is None or source not in SOURCES or not fingerprint:
        return None
    return Learning(
        fingerprint=fingerprint,
        error_class=str(record.get("error_class", "")),
        files=tuple(str(f) for f in record.get("files") or ()),
        what_failed=str(record.get("what_failed", "")),
        what_fixed=str(record.get("what_fixed", "")),
        source=cast(Source, source),
        confidence=max(1, min(MAX_CONFIDENCE, confidence)),
        first_seen=first,
        last_seen=last,
        hits=max(1, hits),
    )


# --- write-time safety ------------------------------------------------------------------------


def clean_text(raw: str, limit: int = MAX_TEXT_CHARS) -> str | None:
    """``raw`` as one line of at most ``limit`` characters with credentials redacted, or None
    when the injection scanner flags it: text that tries to direct an AI is never stored where
    later tasks read it. Strict: an instruction in a code block counts too."""
    line = " ".join(str(raw).split())
    if not line:
        return ""
    if scan_text(line, strict=True).verdict != "clean":
        return None
    line = redact_text(redact(line)[0])
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def clean_files(paths: Iterable[Any], limit: int = MAX_FILES) -> tuple[str, ...]:
    """Repository-relative paths made of ordinary path characters, sorted, at most ``limit``.
    A name with anything else in it (a line break, a quote, a sentence) is left out."""
    found = set()
    for raw in paths:
        path = str(raw).replace("\\", "/").strip().removeprefix("./")
        if path and len(path) <= MAX_PATH_CHARS and _PATH.match(path) and ".." not in path:
            found.add(path)
    return tuple(sorted(found)[:limit])


# --- evidence ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Failure:
    """What failed, as the platform saw it: the gate results v2 of the failing run (or an error
    class and message), never an agent's account of it."""

    fingerprint: str
    error_class: str
    summary: str
    files: tuple[str, ...]


def failure_from_gates(
    fingerprint: str, gate_results: Sequence[Mapping[str, Any]], extra_files: Iterable[str] = ()
) -> Failure | None:
    """The failure in a list of gate results v2 (a task's ``last_error.gates``, a debugging
    task's ``spec.gate_results``); None when no gate in it failed with something to say."""
    gates: list[str] = []
    summaries: list[str] = []
    files: list[str] = [*extra_files]
    for result in gate_results:
        gate = str(result.get("gate_type", "")).strip()
        if gate and gate not in gates:
            gates.append(gate)
        files += [str(f) for f in result.get("affected_files") or []]
        for blocker in result.get("blockers") or []:
            if not isinstance(blocker, Mapping):
                continue
            if blocker.get("summary"):
                summaries.append(str(blocker["summary"]))
            if blocker.get("file"):
                files.append(str(blocker["file"]))
    if not gates or not _FINGERPRINT.match(fingerprint):
        return None
    summary = "; ".join(dict.fromkeys(" ".join(s.split()) for s in summaries[:3]))
    return Failure(
        fingerprint=fingerprint,
        error_class=",".join(gates)[:120],
        summary=summary or f"the {', '.join(gates)} gate failed",
        files=tuple(files),
    )


@dataclass(frozen=True, slots=True)
class Fix:
    """What fixed it: the fixing attempt's validated report. ``verified`` says a gate run
    confirmed it."""

    summary: str
    changed_files: tuple[str, ...]
    verified: bool = True

    @staticmethod
    def of_report(report: Mapping[str, Any], *, verified: bool = True) -> Fix:
        return Fix(
            summary=str(report.get("summary") or ""),
            changed_files=tuple(str(f) for f in report.get("changed_files") or ()),
            verified=verified,
        )


def build(
    failure: Failure,
    fix: Fix,
    *,
    now: datetime,
    source: Source = "platform",
    previous: Learning | None = None,
) -> Learning | None:
    """The learning to store for ``failure`` fixed by ``fix``, merged into ``previous`` (the
    entry of the same fingerprint) when there is one. None when it must not be stored: the
    failure text is flagged, or there is neither a fix text nor a changed file to point at."""
    failed = clean_text(failure.summary)
    if not failed:
        return None
    changed = clean_files(fix.changed_files)
    fixed = clean_text(fix.summary) or ""  # flagged agent text is dropped; the files remain
    if not fixed and not changed:
        return None
    if changed:
        listing = "changed " + ", ".join(changed[:4])
        if len(changed) > 4:
            listing += f" (+{len(changed) - 4} more)"
        fixed = f"{fixed} ({listing})" if fixed else listing.capitalize()
    files = clean_files([*failure.files, *changed, *(previous.files if previous else ())])
    start = VERIFIED_CONFIDENCE if fix.verified else UNVERIFIED_CONFIDENCE
    if previous is None:
        return Learning(
            fingerprint=failure.fingerprint,
            error_class=failure.error_class,
            files=files,
            what_failed=failed,
            what_fixed=fixed,
            source=source,
            confidence=MAX_CONFIDENCE if source == "person" else start,
            first_seen=now,
            last_seen=now,
        )
    # Seen and fixed again: the newest fix replaces the text. A person's entry keeps its source
    # and its confidence; a platform one gains a point for each confirmed repeat, below 10.
    kept: Source = "person" if previous.source == "person" else source
    gained = previous.confidence + (1 if fix.verified else 0)
    confidence = (
        previous.confidence if kept == "person" else max(start, min(MAX_CONFIDENCE - 1, gained))
    )
    return replace(
        previous,
        error_class=failure.error_class,
        files=files,
        what_failed=failed,
        what_fixed=fixed,
        source=kept,
        confidence=confidence,
        last_seen=now,
        hits=previous.hits + 1,
    )


async def record(
    session: AsyncSession,
    scope: Scope,
    failure: Failure,
    fix: Fix,
    *,
    now: datetime | None = None,
    source: Source = "platform",
    task: Mapping[str, str] | None = None,
    agent_execution_id: UUID | None = None,
) -> Learning | None:
    """Store (or update) the learning for a failure that ``fix`` fixed; None when nothing was
    stored. ``task`` (``{"id", "key"}``) is the fixing task, kept as the source reference."""
    await writers.lock(session, scope.project_id)
    current = await memory.current(
        session, scope.project_id, MemoryKind.LEARNING, failure.fingerprint
    )
    previous = parse(current.content) if current is not None else None
    learning = build(failure, fix, now=now or datetime.now(UTC), source=source, previous=previous)
    if learning is None:
        log.info("memory.learning_rejected", fingerprint=failure.fingerprint[:12])
        return None
    await memory.put(
        session,
        organization_id=scope.organization_id,
        project_id=scope.project_id,
        kind=MemoryKind.LEARNING,
        scope_key=failure.fingerprint,
        owner_role="orchestrator",
        content=json.dumps(learning.as_json(), ensure_ascii=False, sort_keys=True, indent=2),
        source_refs=[{"type": "task", **task}] if task else [],
        created_by_agent_execution_id=agent_execution_id,
    )
    return learning


# --- retrieval --------------------------------------------------------------------------------


def effective_confidence(learning: Learning, now: datetime) -> int:
    """Confidence after decay: one point per :data:`DECAY_DAYS` days since ``last_seen`` for an
    inferred entry (``platform``, ``agent``), never below zero; a person's is what they gave."""
    if learning.source == "person":
        return learning.confidence
    days = max(0, (now - learning.last_seen).days)
    return max(0, learning.confidence - days // DECAY_DAYS)


def overlap(learning: Learning, paths: Sequence[str]) -> int:
    """How many of the learning's files the task's paths (globs or plain paths) cover."""
    globs = [p for p in paths if p]
    return sum(1 for f in learning.files if covered(f, globs)) if globs else 0


def select(
    learnings: Iterable[Learning],
    *,
    paths: Sequence[str],
    now: datetime,
    fingerprint: str | None = None,
    limit: int = MAX_SELECTED,
) -> list[Learning]:
    """The learnings worth showing a task (see the module docstring for the ranking)."""
    ranked = []
    for learning in learnings:
        exact = fingerprint is not None and learning.fingerprint == fingerprint
        shared = overlap(learning, paths)
        confidence = effective_confidence(learning, now)
        if (not exact and shared == 0) or confidence <= 0:
            continue
        ranked.append((not exact, -shared, -confidence, -learning.last_seen.timestamp(), learning))
    ranked.sort(key=lambda r: (*r[:4], r[4].fingerprint))
    return [r[4] for r in ranked[:limit]]


def render(
    selected: Sequence[Learning],
    *,
    max_tokens: int = MAX_TOKENS,
    heuristic: Heuristic = DEFAULT_HEURISTIC,
) -> str:
    """The L6 text, best first, cut at ``max_tokens``; empty when nothing fits. No dates and
    no counts that change between calls, so the same learnings give the same bytes."""
    lines = [HEADING]
    for learning in selected:
        files = ", ".join(learning.files[:4]) or "no file named"
        entry = (
            f"- [{learning.error_class}] in {files}\n"
            f"  Failed: {learning.what_failed}\n"
            f"  Fixed by: {learning.what_fixed}"
        )
        if heuristic.text_tokens(len("\n".join([*lines, entry]))) > max_tokens:
            break
        lines.append(entry)
    return "\n".join(lines) if len(lines) > 1 else ""


async def load(session: AsyncSession, scope: Scope) -> list[Learning]:
    """Every current learning in ``scope`` (one project; see :class:`Scope`)."""
    entries = await memory.current_of_kinds(session, scope.project_id, (MemoryKind.LEARNING,))
    return [found for e in entries if (found := parse(e.content)) is not None]


async def for_task(
    session: AsyncSession, scope: Scope, task_id: UUID, *, now: datetime | None = None
) -> str:
    """The rendered learnings for a task, from its owned and read paths and, for a debugging
    task, the paths its evidence names and the fingerprint of the failure it was made for
    (``spec.suspected_paths``, ``spec.failure_fingerprint``). Empty when there are none."""
    learnings = await load(session, scope)
    if not learnings:
        return ""
    row = (
        await session.execute(
            text(
                "SELECT owned_paths, read_paths, spec -> 'suspected_paths', "
                "spec ->> 'failure_fingerprint' FROM execution_tasks WHERE id = :t"
            ),
            {"t": task_id},
        )
    ).one_or_none()
    if row is None:
        return ""
    suspected = row[2] if isinstance(row[2], list) else []
    paths = [str(p) for p in (*(row[0] or ()), *(row[1] or ()), *suspected)]
    chosen = select(learnings, paths=paths, now=now or datetime.now(UTC), fingerprint=row[3])
    return render(chosen)
