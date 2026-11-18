"""The ``regression_tests`` comparison (15 §18, 08 §B2): the untouched code's test results (the
baseline a modernize run records before it plans) against the same suites on the changed code,
test by test.

- **regressed**: passed on the baseline, fails or errors now. Blocking.
- **removed**: passed on the baseline and is gone now (deleted, renamed or no longer collected),
  or is skipped now. Blocking: 15 §18 allows no removed tests without approval.
- **new failing**: a test the baseline did not have, failing now. Blocking: the tests a run adds
  must pass (FR-MOD-03).
- **known**: failed on the baseline and still fails. Reported, never blocking: the run did not
  cause it and was not asked to fix it.
- **fixed**: failed on the baseline and passes now.
- **dropped**: failed on the baseline and is gone or skipped now. Reported, not blocking (no
  passing behaviour is lost), so the change report can list it.

A test skipped on the baseline that fails now counts as a new failing test: the run enabled it.

A suite that could not run on the untouched code (its server did not start, say) holds nothing
against the run: what fails in it now is **unverified**, reported and not blocking.

The verdict is ``fail`` with any blocking difference. Otherwise it is ``pass`` when at least one
test that passed on the baseline still passes, and ``warn`` when the untouched code had no
passing test to compare with: the gate then shows only that nothing new fails.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

FAILING = frozenset({"failed", "error"})
MAX_BLOCKERS = 30
MAX_LISTED = 50


@dataclass(frozen=True, slots=True)
class Result:
    """One test's outcome: ``passed``, ``failed``, ``skipped`` or ``error``."""

    test_id: str
    status: str
    file_path: str | None = None
    message: str | None = None


def index(results: Iterable[Result]) -> dict[str, Result]:
    """Results by test id (a test reported twice keeps its last outcome)."""
    return {r.test_id: r for r in results}


@dataclass
class SuiteDiff:
    suite: str
    baseline_total: int = 0
    baseline_passed: int = 0
    total: int = 0
    still_passing: int = 0
    new_tests: int = 0
    regressed: list[tuple[Result, Result]] = field(default_factory=list)  # (before, now)
    removed: list[Result] = field(default_factory=list)  # the baseline's result
    new_failing: list[Result] = field(default_factory=list)
    known: list[Result] = field(default_factory=list)  # still failing as before
    fixed: list[Result] = field(default_factory=list)
    dropped: list[Result] = field(default_factory=list)  # failed before, gone or skipped now
    unverified: list[Result] = field(default_factory=list)  # in a suite the baseline lacked
    unavailable: str | None = None  # why the suite produced no results now
    detail: str | None = None  # its output, when it did not run

    @property
    def blocking(self) -> int:
        return len(self.regressed) + len(self.removed) + len(self.new_failing)

    def counts(self) -> dict[str, int]:
        return {
            "baseline_total": self.baseline_total,
            "baseline_passed": self.baseline_passed,
            "total": self.total,
            "still_passing": self.still_passing,
            "regressed": len(self.regressed),
            "removed": len(self.removed),
            "new_tests": self.new_tests,
            "new_failing": len(self.new_failing),
            "known_failures": len(self.known),
            "fixed": len(self.fixed),
            "removed_failing": len(self.dropped),
            "unverified": len(self.unverified),
        }


def compare(
    suite: str,
    baseline: Mapping[str, Result] | None,
    now: Mapping[str, Result] | None,
    *,
    unavailable: str | None = None,
    detail: str | None = None,
) -> SuiteDiff:
    """One suite: ``baseline`` is None when the suite could not run on the untouched code, and
    ``now`` is None when it produced no results on the changed code (``unavailable`` says why,
    ``detail`` is its output)."""
    diff = SuiteDiff(suite)
    if now is None:
        diff.unavailable, diff.detail = unavailable or "the suite did not run", detail
    current = now or {}
    diff.total = len(current)
    if baseline is None:
        # Nothing to compare with: what passes counts, what fails is not held against the run.
        diff.new_tests = len(current)
        for result in current.values():
            if result.status in FAILING:
                diff.unverified.append(result)
        return diff
    diff.baseline_total = len(baseline)
    for test_id, before in baseline.items():
        after = current.get(test_id)
        if before.status == "passed":
            diff.baseline_passed += 1
            if after is None or after.status == "skipped":
                diff.removed.append(before)
            elif after.status in FAILING:
                diff.regressed.append((before, after))
            else:
                diff.still_passing += 1
        elif before.status in FAILING:
            if after is not None and after.status in FAILING:
                diff.known.append(after)
            elif after is not None and after.status == "passed":
                diff.fixed.append(after)
            else:
                diff.dropped.append(before)
        elif after is not None and after.status in FAILING:  # skipped before, enabled and failing
            diff.new_failing.append(after)
    for test_id, result in current.items():
        if test_id in baseline:
            continue
        diff.new_tests += 1
        if result.status in FAILING:
            diff.new_failing.append(result)
    return diff


def verdict(diffs: list[SuiteDiff]) -> tuple[Literal["pass", "warn", "fail"], str]:
    """``(status, reason)`` over every suite."""
    blocking = sum(d.blocking for d in diffs)
    if blocking:
        parts = [
            f"{n} {label}"
            for n, label in (
                (sum(len(d.regressed) for d in diffs), "passed before and fail now"),
                (sum(len(d.removed) for d in diffs), "passed before and no longer run"),
                (sum(len(d.new_failing) for d in diffs), "new tests fail"),
            )
            if n
        ]
        return "fail", "; ".join(parts)
    still = sum(d.still_passing for d in diffs)
    known = sum(len(d.known) for d in diffs)
    tail = f"; {known} known failures as before" if known else ""
    if still:
        before = sum(d.baseline_passed for d in diffs)
        return "pass", f"{still} of {before} tests that passed before still pass{tail}"
    new = sum(d.new_tests for d in diffs)
    if new:
        return "warn", (
            f"the untouched code had no passing test to compare with; {new} new tests pass{tail}"
        )
    return "warn", "the untouched code had no passing test to compare with, and none exist now"


def _short(text: str | None, limit: int = 200) -> str:
    return " ".join((text or "").split())[:limit]


def blockers(diffs: list[SuiteDiff]) -> list[dict[str, Any]]:
    """One blocker per blocking test, regressions first, at most :data:`MAX_BLOCKERS`. Each
    names the test file, so a debugging task may change it and the code it imports."""
    found: list[dict[str, Any]] = []
    for diff in diffs:
        for before, after in diff.regressed:
            found.append(
                {
                    "severity": "error",
                    "file": after.file_path or before.file_path,
                    "test_id": after.test_id,
                    "summary": f"{after.test_id} passed before the change and {after.status} now"
                    + (f": {_short(after.message)}" if after.message else ""),
                    "excerpt": (after.message or "")[:2000],
                }
            )
    for diff in diffs:
        if diff.unavailable and diff.removed:
            # The suite itself did not run: one blocker with its output, not one per test.
            found.append(
                {
                    "severity": "error",
                    "summary": f"the {diff.suite} suite did not run on the changed code "
                    f"({_short(diff.unavailable)}); {len(diff.removed)} tests that passed "
                    "before did not run",
                    "excerpt": (diff.detail or "")[-2000:],
                }
            )
            continue
        for before in diff.removed:
            found.append(
                {
                    "severity": "error",
                    "file": before.file_path,
                    "test_id": before.test_id,
                    "summary": f"{before.test_id} passed before the change and no longer runs "
                    "(deleted, renamed or skipped); keep it, or restore it under its name",
                }
            )
    for diff in diffs:
        for result in diff.new_failing:
            found.append(
                {
                    "severity": "error",
                    "file": result.file_path,
                    "test_id": result.test_id,
                    "summary": f"{result.test_id} is new and {result.status}"
                    + (f": {_short(result.message)}" if result.message else ""),
                    "excerpt": (result.message or "")[:2000],
                }
            )
    return [{"id": f"regression-{i + 1}", **b} for i, b in enumerate(found[:MAX_BLOCKERS])]


def metrics(diffs: list[SuiteDiff]) -> dict[str, Any]:
    """Counts per suite and in total, and the ids of the known, fixed and unverified tests."""
    suites = {d.suite: d.counts() for d in diffs}
    totals: dict[str, int] = {}
    for counts in suites.values():
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
    unavailable = {d.suite: d.unavailable for d in diffs if d.unavailable}
    out: dict[str, Any] = {"suites": suites, **totals}
    for key, items in (
        ("known", [r for d in diffs for r in d.known]),
        ("fixed_tests", [r for d in diffs for r in d.fixed]),
        ("removed_failing_tests", [r for d in diffs for r in d.dropped]),
        ("unverified_tests", [r for d in diffs for r in d.unverified]),
    ):
        if items:
            out[key] = [r.test_id for r in items[:MAX_LISTED]]
    if unavailable:
        out["unavailable"] = unavailable
    return out
