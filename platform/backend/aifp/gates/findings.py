"""One flat list of what a run's checks found (11 §15.4, the Testing page's findings).

A run records findings in three places, each written by code, never by a model's say-so:

- **Reviews.** A reviewer's report becomes a ``code_review`` gate result of its review task
  (:mod:`aifp.gates.review`, stored by the executor): the blocking findings are the result's
  ``blockers``, the others its ``metrics.non_blocking``. That row is the one authoritative place;
  no ``review_findings`` artifact is written. The security reviewer's findings have the same
  shape and the same gate type, so the review task's role tells the two apart.
- **Gates.** Every other gate result lists its ``blockers`` (00 §3.4).
- **Weakened checks.** What :mod:`aifp.gates.tamper` still found when a task reported is kept in
  the task's report as ``test_integrity``.

:func:`collect` reads the stored rows of one run and says, per finding, only what the rows
support:

- ``open``: the latest verdict of that check failed, and this is one of its blockers.
- ``listed``: recorded without blocking: a blocker of a verdict that ended as a warning (a review
  softened after its rounds of fixes, a checkpoint gate the checkpoint turned into a warning), a
  reviewer's non-blocking error or warning, a weakened check kept in a task's report.
- ``fixed``: a blocker of an earlier failing verdict of the same check, when the latest verdict
  of that check has no blockers and was reached on another commit.
- no status: anything else (an ``info`` note, a warning that only gives a reason).

The findings of an earlier failing verdict are not listed while the same check still fails or
was softened: reviewers number their findings anew every round, so nothing says which of the
earlier ones were fixed, and the latest verdict lists what is left.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal
from uuid import UUID

Severity = Literal["error", "warning", "info"]
Status = Literal["open", "fixed", "listed"]

# The security reviewer's results are ``security_review``; those stored before that type existed
# are ``code_review`` rows of a task of the security role.
REVIEW_GATES = frozenset({"code_review", "security_review"})
SECURITY_ROLE = "security"
CODE_REVIEW = "code_review"
SECURITY_REVIEW = "security_review"
TEST_INTEGRITY = "test_integrity"
GATE_PREFIX = "gate:"

SUMMARY_MAX = 1000
FIX_MAX = 4000
EXTRA_VALUE_MAX = 4000  # one passed-through value, as JSON text or a string
EXTRA_KEYS_MAX = 20

_SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info")
_SEVERITY_ORDER = {s: n for n, s in enumerate(_SEVERITIES)}
_STATUS_ORDER: dict[str | None, int] = {"open": 0, "listed": 1, None: 2, "fixed": 3}
# The keys of a stored finding this module reads; every other key is passed through in ``extra``.
_KNOWN = frozenset(
    {"id", "severity", "confidence", "category", "file", "line", "summary", "suggested_fix"}
)


@dataclass(frozen=True, slots=True)
class GateRow:
    """A stored gate result, with its task's key and role when it belongs to a task."""

    id: UUID
    gate_type: str
    scope: str
    checkpoint_name: str | None
    status: str
    result: dict[str, Any]
    commit_sha: str | None
    task_id: UUID | None = None
    task_key: str | None = None
    task_role: str | None = None


@dataclass(frozen=True, slots=True)
class TaskReport:
    """A task and the ``test_integrity`` entries of its report."""

    task_id: UUID
    task_key: str
    entries: list[Any]


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    source: str
    severity: Severity
    summary: str
    confidence: str | None = None
    category: str | None = None
    file: str | None = None
    line: int | None = None
    suggested_fix: str | None = None
    task_id: UUID | None = None
    task_key: str | None = None
    status: Status | None = None
    gate_result_id: UUID | None = None
    commit_sha: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _line(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


def _extra(stored: dict[str, Any]) -> dict[str, Any]:
    """The keys of a stored finding this module does not name (``quote``, ``evidence``,
    ``validated``, ``risk``, a gate's ``excerpt``…), passed through; long strings are cut."""
    extra: dict[str, Any] = {}
    for key in sorted(k for k in stored if isinstance(k, str) and k not in _KNOWN):
        value = stored[key]
        if value is None:
            continue
        if isinstance(value, str) and len(value) > EXTRA_VALUE_MAX:
            value = value[: EXTRA_VALUE_MAX - 1] + "…"
        extra[key] = value
        if len(extra) >= EXTRA_KEYS_MAX:
            break
    return extra


def _dicts(value: object) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def blockers(result: dict[str, Any]) -> list[dict[str, Any]]:
    return _dicts(result.get("blockers"))


def source_of(row: GateRow) -> str:
    if row.gate_type not in REVIEW_GATES:
        return GATE_PREFIX + row.gate_type
    if row.gate_type == SECURITY_REVIEW or row.task_role == SECURITY_ROLE:
        return SECURITY_REVIEW
    return CODE_REVIEW


def _shape(
    row: GateRow,
    stored: dict[str, Any],
    index: int,
    *,
    fallback: Severity,
    status: Status | None,
) -> Finding | None:
    """One stored blocker or finding of ``row`` as a finding; None when it says nothing."""
    summary = _text(stored.get("summary"), SUMMARY_MAX)
    if summary is None:
        return None
    severity = stored.get("severity")
    own = stored.get("id")
    return Finding(
        id=f"{row.id}:{own if isinstance(own, str) and own else index}",
        source=source_of(row),
        severity=severity if severity in _SEVERITIES else fallback,
        summary=summary,
        confidence=_text(stored.get("confidence"), 40),
        category=_text(stored.get("category"), 80),
        file=_text(stored.get("file"), 1024),
        line=_line(stored.get("line")),
        suggested_fix=_text(stored.get("suggested_fix"), FIX_MAX),
        task_id=row.task_id,
        task_key=row.task_key,
        status=status,
        gate_result_id=row.id,
        commit_sha=row.commit_sha,
        extra=_extra(stored),
    )


def _unique(found: list[Finding]) -> list[Finding]:
    """Findings of one result with distinct ids: two blockers can carry the same own id (a failing
    test's and the output tail's are both ``unit_tests-1``); the first keeps it, a repeat gets
    ``#2``, ``#3`` so a list keyed by id shows each one."""
    seen: dict[str, int] = {}
    out: list[Finding] = []
    for f in found:
        n = seen.get(f.id, 0) + 1
        seen[f.id] = n
        out.append(f if n == 1 else replace(f, id=f"{f.id}#{n}"))
    return out


def softened(row: GateRow, checkpoints: dict[str, Any]) -> bool:
    """Whether the checkpoint turned this failing result into a warning (dependency advisories
    alone, story tests still failing after their debugging cycles): the row keeps the gate's own
    ``fail``, and the checkpoint's state records ``warn`` for that gate on the same commit."""
    if row.status != "fail" or row.scope == "task":
        return False
    state = checkpoints.get("final" if row.scope == "final" else row.checkpoint_name or "")
    if not isinstance(state, dict) or state.get("commit") != row.commit_sha:
        return False
    gates = state.get("gates")
    return isinstance(gates, dict) and gates.get(row.gate_type) == "warn"


def _check(row: GateRow) -> tuple[str, str, str | None, UUID | None]:
    """What a result is a verdict of: a gate at one scope and checkpoint, of one task."""
    return (row.gate_type, row.scope, row.checkpoint_name, row.task_id)


def _same(finding: Finding) -> tuple[str | None, int | None, str]:
    return (finding.file, finding.line, finding.summary)


def _latest(row: GateRow, checkpoints: dict[str, Any]) -> list[Finding]:
    """The findings of a check's latest verdict."""
    found = blockers(row.result)
    listed = softened(row, checkpoints)
    status: Status | None
    if row.status == "fail" and not listed:
        status = "open"
    elif row.status in {"fail", "warn"}:
        status = "listed"
    else:
        status = None
    fallback: Severity = "error" if row.status == "fail" else "warning"
    out: list[Finding] = []
    if row.status in {"fail", "warn"}:
        out += _unique(
            [
                f
                for n, b in enumerate(found, start=1)
                if (f := _shape(row, b, n, fallback=fallback, status=status)) is not None
            ]
        )
        reason = _text(row.result.get("reason"), SUMMARY_MAX)
        if not out and reason is not None and row.gate_type not in REVIEW_GATES:
            # A gate that failed or warned without naming a blocker still says why.
            out.append(
                Finding(
                    id=f"{row.id}:reason",
                    source=source_of(row),
                    severity=fallback,
                    summary=reason,
                    task_id=row.task_id,
                    task_key=row.task_key,
                    status="open" if status == "open" else None,
                    gate_result_id=row.id,
                    commit_sha=row.commit_sha,
                )
            )
    if row.gate_type in REVIEW_GATES:
        metrics = row.result.get("metrics")
        others = _dicts(metrics.get("non_blocking")) if isinstance(metrics, dict) else []
        for n, stored in enumerate(others, start=len(found) + 1):
            noted = stored.get("severity") in {"error", "warning"}
            shaped = _shape(row, stored, n, fallback="warning", status="listed" if noted else None)
            if shaped is not None:
                out.append(shaped)
    return out


def _fixed(earlier: list[GateRow], latest: GateRow) -> list[Finding]:
    """The blockers of a check's earlier failing verdicts, once its latest verdict has none and
    was reached on another commit. The same finding of several rounds is listed once."""
    if latest.status not in {"pass", "warn"} or blockers(latest.result):
        return []
    out: dict[tuple[str | None, int | None, str], Finding] = {}
    for row in earlier:
        if row.status != "fail" or not row.commit_sha or row.commit_sha == latest.commit_sha:
            continue
        for n, stored in enumerate(blockers(row.result), start=1):
            shaped = _shape(row, stored, n, fallback="error", status="fixed")
            if shaped is not None:
                out[_same(shaped)] = shaped  # the latest round's wording wins
    return list(out.values())


def _integrity(report: TaskReport) -> list[Finding]:
    out: list[Finding] = []
    for n, entry in enumerate(_dicts(report.entries), start=1):
        rule = _text(entry.get("rule"), 80)
        summary = _text(entry.get("detail"), SUMMARY_MAX) or rule
        if summary is None:
            continue
        out.append(
            Finding(
                id=f"{report.task_id}:integrity-{n}",
                source=TEST_INTEGRITY,
                severity="warning",
                summary=summary,
                category=rule,
                file=_text(entry.get("file"), 1024),
                line=_line(entry.get("line")),
                task_id=report.task_id,
                task_key=report.task_key,
                # Kept in the report after the agent was asked once to restore the check: known,
                # not blocking, for a person to judge.
                status="listed",
                extra=_extra({k: v for k, v in entry.items() if k not in {"rule", "detail"}}),
            )
        )
    return out


def collect(
    rows: list[GateRow],
    reports: list[TaskReport],
    checkpoints: dict[str, Any] | None = None,
) -> list[Finding]:
    """Every finding of a run, the most severe first, then what is still open.

    ``rows`` are the run's gate results, oldest first; ``checkpoints`` is the run's
    ``summary.checkpoints``. A ``code_review`` result at checkpoint scope repeats the blockers of
    the review tasks' own results, so only those are read."""
    checkpoints = checkpoints or {}
    checks: dict[tuple[str, str, str | None, UUID | None], list[GateRow]] = {}
    for row in rows:
        if row.gate_type in REVIEW_GATES and row.scope != "task":
            continue
        checks.setdefault(_check(row), []).append(row)
    found: list[Finding] = []
    for verdicts in checks.values():
        *earlier, latest = verdicts
        found += _latest(latest, checkpoints)
        found += _fixed(earlier, latest)
    for report in reports:
        found += _integrity(report)
    return sorted(
        found,
        key=lambda f: (
            _SEVERITY_ORDER[f.severity],
            _STATUS_ORDER[f.status],
            f.source,
            f.file or "",
            f.line or 0,
            f.id,
        ),
    )


def matches(
    finding: Finding, *, severity: str | None, source: str | None, task_id: UUID | None = None
) -> bool:
    """The list's filters. ``source=gate`` asks for every gate's findings."""
    if severity is not None and finding.severity != severity:
        return False
    if task_id is not None and finding.task_id != task_id:
        return False
    if source is None:
        return True
    if source == GATE_PREFIX.rstrip(":"):
        return finding.source.startswith(GATE_PREFIX)
    return finding.source == source
