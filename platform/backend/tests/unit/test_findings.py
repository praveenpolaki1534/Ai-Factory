"""A run's findings as one list (aifp.gates.findings): shaped from stored verdicts, no model."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from aifp.gates import findings, review

TASK = UUID(int=7)
REVIEW_TASK = UUID(int=8)


def row(
    n: int,
    gate: str,
    status: str,
    *,
    blockers: list[dict[str, Any]] | None = None,
    scope: str = "task",
    checkpoint: str | None = None,
    commit: str = "a" * 40,
    task: UUID | None = TASK,
    role: str | None = "backend",
    metrics: dict[str, Any] | None = None,
    reason: str | None = None,
) -> findings.GateRow:
    result: dict[str, Any] = {"blockers": blockers or [], "metrics": metrics or {}}
    if reason:
        result["reason"] = reason
    return findings.GateRow(
        id=UUID(int=n),
        gate_type=gate,
        scope=scope,
        checkpoint_name=checkpoint,
        status=status,
        result=result,
        commit_sha=commit,
        task_id=task,
        task_key="api.orders" if task else None,
        task_role=role if task else None,
    )


def blocker(summary: str = "tests fail", **more: Any) -> dict[str, Any]:
    return {"id": "b-1", "severity": "error", "summary": summary, **more}


def reviewed(*found: dict[str, Any], commit: str = "a" * 40) -> dict[str, Any]:
    """What the executor stores for a review report: the gate result v2 of its outcome."""
    # The executor checks each quote against the file first; here every finding is evidenced.
    parsed = [
        f.model_copy(update={"evidence": "verified"})
        for f in review.parse({"findings": list(found)})
    ]
    return review.outcome(parsed, reviewed_commit=commit).result_v2()


def finding(**more: Any) -> dict[str, Any]:
    return {
        "id": "F1",
        "severity": "error",
        "confidence": "high",
        "category": "correctness",
        "file": "backend/app/orders.py",
        "line": 12,
        "summary": "the total ignores tax",
        "suggested_fix": "add the tax",
        **more,
    }


def review_row(
    n: int, result: dict[str, Any], *, role: str = "code_review", commit: str = "a" * 40
) -> findings.GateRow:
    return findings.GateRow(
        id=UUID(int=n),
        gate_type="code_review",
        scope="task",
        checkpoint_name=None,
        status=result["status"],
        result=result,
        commit_sha=commit,
        task_id=REVIEW_TASK,
        task_key="review.orders",
        task_role=role,
    )


def test_a_failing_gates_blockers_are_open_findings_of_that_gate() -> None:
    [found] = findings.collect(
        [row(1, "unit_tests", "fail", blockers=[blocker(file="tests/test_a.py", line=3)])], []
    )
    assert found.source == "gate:unit_tests"
    assert (found.severity, found.status) == ("error", "open")
    assert (found.file, found.line) == ("tests/test_a.py", 3)
    assert (found.task_id, found.task_key) == (TASK, "api.orders")
    assert found.gate_result_id == UUID(int=1)
    assert found.id == f"{UUID(int=1)}:b-1"


def test_two_blockers_with_the_same_own_id_are_two_findings_with_distinct_ids() -> None:
    # A failing test's blocker and the output tail's are both `unit_tests-1`; the page keys its
    # list by id, so a repeat would hide a finding.
    same = [blocker("test_a failed", id="unit_tests-1"), blocker("exit 1", id="unit_tests-1")]
    found = findings.collect([row(1, "unit_tests", "fail", blockers=same)], [])
    assert sorted(f.id for f in found) == [
        f"{UUID(int=1)}:unit_tests-1",
        f"{UUID(int=1)}:unit_tests-1#2",
    ]
    assert {f.summary for f in found} == {"test_a failed", "exit 1"}


def test_a_passing_gate_has_no_findings() -> None:
    assert findings.collect([row(1, "unit_tests", "pass")], []) == []


def test_only_the_latest_verdict_of_a_check_is_listed_while_it_still_fails() -> None:
    found = findings.collect(
        [
            row(1, "unit_tests", "fail", blockers=[blocker("first")], commit="a" * 40),
            row(2, "unit_tests", "fail", blockers=[blocker("second")], commit="b" * 40),
        ],
        [],
    )
    assert [(f.summary, f.status) for f in found] == [("second", "open")]


def test_a_later_pass_on_another_commit_marks_the_earlier_blockers_fixed() -> None:
    found = findings.collect(
        [
            row(1, "unit_tests", "fail", blockers=[blocker("first")], commit="a" * 40),
            row(2, "unit_tests", "pass", commit="b" * 40),
        ],
        [],
    )
    assert [(f.summary, f.status) for f in found] == [("first", "fixed")]


def test_a_later_pass_on_the_same_commit_does_not_say_fixed() -> None:
    # The same code passed and failed: a flaky check, not a fix.
    rows = [
        row(1, "unit_tests", "fail", blockers=[blocker()]),
        row(2, "unit_tests", "pass"),
    ]
    assert findings.collect(rows, []) == []


def test_the_same_blocker_of_several_failing_rounds_is_fixed_once() -> None:
    found = findings.collect(
        [
            row(1, "lint", "fail", blockers=[blocker("unused import")], commit="a" * 40),
            row(2, "lint", "fail", blockers=[blocker("unused import")], commit="b" * 40),
            row(3, "lint", "pass", commit="c" * 40),
        ],
        [],
    )
    assert [(f.summary, f.status) for f in found] == [("unused import", "fixed")]


def test_the_same_gate_of_two_tasks_and_two_checkpoints_are_separate_checks() -> None:
    other = UUID(int=9)
    found = findings.collect(
        [
            row(1, "lint", "fail", blockers=[blocker("in a")]),
            row(2, "lint", "pass", task=other, commit="b" * 40),
            row(3, "lint", "fail", blockers=[blocker("at s1")], scope="checkpoint",
                checkpoint="sprint-1", task=None),
            row(4, "lint", "pass", scope="final", task=None, commit="c" * 40),
        ],
        [],
    )  # fmt: skip
    assert sorted((f.summary, f.status) for f in found) == [("at s1", "open"), ("in a", "open")]


def test_a_gate_that_warns_lists_its_blockers_without_blocking() -> None:
    [found] = findings.collect(
        [row(1, "security", "warn", blockers=[{"summary": "old package", "source": "x"}])], []
    )
    assert (found.severity, found.status) == ("warning", "listed")
    assert found.extra == {"source": "x"}


def test_a_checkpoint_gate_the_checkpoint_softened_is_listed_not_open() -> None:
    failing = row(
        1, "e2e_tests", "fail", blockers=[blocker("US-1 fails")], scope="final", task=None
    )
    checkpoints = {"final": {"commit": "a" * 40, "gates": {"e2e_tests": "warn"}}}
    assert findings.softened(failing, checkpoints)
    [found] = findings.collect([failing], [], checkpoints)
    assert found.status == "listed"
    # Another commit's state says nothing about this result.
    stale = {"final": {"commit": "b" * 40, "gates": {"e2e_tests": "warn"}}}
    assert findings.collect([failing], [], stale)[0].status == "open"


def test_a_failing_gate_without_blockers_still_says_why() -> None:
    [found] = findings.collect(
        [row(1, "backend_start", "fail", reason="the server did not start")], []
    )
    assert (found.summary, found.severity, found.status) == (
        "the server did not start",
        "error",
        "open",
    )
    [warned] = findings.collect([row(1, "e2e_tests", "warn", reason="no browser")], [])
    assert (warned.severity, warned.status) == ("warning", None)


def test_a_reviews_blocking_findings_are_open_and_the_others_listed() -> None:
    result = reviewed(
        finding(),
        finding(id="F2", severity="warning", summary="a long function", line=None),
        finding(id="F3", severity="info", summary="a note"),
    )
    found = findings.collect([review_row(1, result)], [])
    assert [(f.summary, f.severity, f.status) for f in found] == [
        ("the total ignores tax", "error", "open"),
        ("a long function", "warning", "listed"),
        ("a note", "info", None),
    ]
    first = found[0]
    assert first.source == "code_review"
    assert (first.confidence, first.category) == ("high", "correctness")
    assert (first.file, first.line, first.suggested_fix) == (
        "backend/app/orders.py",
        12,
        "add the tax",
    )
    assert first.extra == {"validated": False, "evidence": "verified"}
    assert (first.task_id, first.task_key) == (REVIEW_TASK, "review.orders")


def test_the_security_reviewers_findings_are_named_by_the_review_tasks_role() -> None:
    [found] = findings.collect([review_row(1, reviewed(finding()), role="security")], [])
    assert found.source == "security_review"


def test_a_review_softened_after_its_rounds_of_fixes_lists_what_is_left() -> None:
    result = {**reviewed(finding()), "status": "warn", "reason": "1 finding(s) left"}
    [found] = findings.collect([review_row(1, result)], [])
    assert (found.severity, found.status) == ("error", "listed")


def test_a_clean_review_on_a_later_commit_marks_the_earlier_findings_fixed() -> None:
    found = findings.collect(
        [
            review_row(1, reviewed(finding()), commit="a" * 40),
            review_row(2, reviewed(), commit="b" * 40),
        ],
        [],
    )
    assert [(f.summary, f.status) for f in found] == [("the total ignores tax", "fixed")]


def test_the_checkpoints_code_review_gate_does_not_repeat_the_review_tasks_findings() -> None:
    result = reviewed(finding())
    repeated = findings.GateRow(
        id=UUID(int=2),
        gate_type="code_review",
        scope="final",
        checkpoint_name=None,
        status="fail",
        result={"blockers": [{**result["blockers"][0], "review_task": "review.orders"}]},
        commit_sha="a" * 40,
    )
    assert len(findings.collect([review_row(1, result), repeated], [])) == 1


def test_unknown_keys_of_a_finding_are_passed_through_in_extra() -> None:
    stored = blocker(
        quote="total = price", evidence={"exec": "exec_1"}, validated=True, risk="high",
        excerpt="x" * 9000, nothing=None,
    )  # fmt: skip
    [found] = findings.collect([row(1, "lint", "fail", blockers=[stored])], [])
    assert found.extra["quote"] == "total = price"
    assert found.extra["evidence"] == {"exec": "exec_1"}
    assert found.extra["validated"] is True
    assert found.extra["risk"] == "high"
    assert len(found.extra["excerpt"]) == findings.EXTRA_VALUE_MAX
    assert "nothing" not in found.extra
    assert "summary" not in found.extra


def test_a_malformed_blocker_is_skipped_and_a_bad_severity_or_line_is_not_trusted() -> None:
    found = findings.collect(
        [
            row(
                1,
                "lint",
                "fail",
                blockers=[
                    {"summary": ""},
                    {"no": "summary"},
                    {"summary": "odd", "severity": "fatal", "line": "12", "file": 4},
                ],
            )
        ],
        [],
    )
    [only] = found
    assert (only.severity, only.line, only.file) == ("error", None, None)
    assert only.id.endswith(":3")


def test_weakened_checks_of_a_tasks_report_are_listed_warnings_of_that_task() -> None:
    report = findings.TaskReport(
        TASK,
        "api.orders",
        [
            {
                "rule": "skipped_test",
                "file": "backend/tests/test_orders.py",
                "line": 4,
                "detail": "a test no longer runs or counts: @pytest.mark.skip",
            },
            {"rule": "removed_test", "file": "backend/tests/test_a.py", "line": None},
            "not an entry",
        ],
    )
    found = findings.collect([], [report])
    assert [f.source for f in found] == ["test_integrity", "test_integrity"]
    assert {(f.severity, f.status) for f in found} == {("warning", "listed")}
    by_rule = {f.category: f for f in found}
    assert by_rule["skipped_test"].line == 4
    assert by_rule["skipped_test"].summary.startswith("a test no longer runs")
    assert by_rule["removed_test"].summary == "removed_test"  # no detail: the rule names it
    assert by_rule["removed_test"].task_key == "api.orders"


def test_findings_are_ordered_by_severity_then_open_before_fixed() -> None:
    found = findings.collect(
        [
            row(1, "lint", "fail", blockers=[blocker("old")], commit="a" * 40),
            row(2, "lint", "pass", commit="b" * 40),
            row(3, "unit_tests", "fail", blockers=[blocker("now")]),
            row(4, "security", "warn", blockers=[{"summary": "advisory"}]),
        ],
        [],
    )
    assert [f.summary for f in found] == ["now", "old", "advisory"]


def test_the_filters_match_severity_one_source_or_every_gate() -> None:
    found = findings.collect(
        [
            row(1, "lint", "fail", blockers=[blocker()]),
            review_row(2, reviewed(finding(severity="warning"))),
        ],
        [],
    )

    def kept(**filters: str | None) -> list[str]:
        want: dict[str, Any] = {"severity": None, "source": None, **filters}
        return [f.source for f in found if findings.matches(f, **want)]

    assert kept() == ["gate:lint", "code_review"]
    assert kept(severity="warning") == ["code_review"]
    assert kept(source="gate") == ["gate:lint"]
    assert kept(source="gate:lint") == ["gate:lint"]
    assert kept(source="security_review") == []


def test_the_task_filter_keeps_one_tasks_findings() -> None:
    other = UUID(int=9)
    found = findings.collect(
        [
            row(1, "lint", "fail", blockers=[blocker("mine")]),
            row(2, "lint", "fail", blockers=[blocker("theirs")], task=other),
        ],
        [],
    )
    kept = [f for f in found if findings.matches(f, severity=None, source=None, task_id=other)]
    assert [f.summary for f in kept] == ["theirs"]


def test_a_security_review_stored_under_its_own_gate_type_is_a_security_finding() -> None:
    from dataclasses import replace

    stored = review_row(1, reviewed(finding()))
    own_type = replace(stored, gate_type="security_review", task_role="security")
    assert findings.source_of(own_type) == findings.SECURITY_REVIEW
    assert findings.source_of(replace(own_type, task_role=None)) == findings.SECURITY_REVIEW
    # Stored before the type existed: a code_review row of a task of the security role.
    assert findings.source_of(replace(stored, task_role="security")) == findings.SECURITY_REVIEW
    assert findings.source_of(stored) == findings.CODE_REVIEW
    [listed] = findings.collect([own_type], [])
    assert listed.source == findings.SECURITY_REVIEW
