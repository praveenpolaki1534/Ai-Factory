"""The ``code_review`` gate's verdict from the reviewer's findings (04 §11.5)."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.gates.review import InvalidFindingsError, change_request, outcome, parse

COMMIT = "a" * 40


def finding(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": "rev-1",
        "severity": "error",
        "confidence": "high",
        "category": "correctness",
        "file": "app/orders.py",
        "line": 42,
        "summary": "create returns 200, the contract says 201",
        "suggested_fix": "Set status_code=201 on the route.",
        "validated": False,
    }
    values.update(overrides)
    return values


def test_the_verdict_is_computed_from_severity_confidence_and_validation() -> None:
    blocking = parse({"findings": [finding()]})
    result = outcome(blocking, reviewed_commit=COMMIT)
    assert (result.gate_type, result.status, result.blocking) == ("code_review", "fail", True)
    [blocker] = result.blockers
    assert (blocker["file"], blocker["line"], blocker["id"]) == ("app/orders.py", 42, "rev-1")
    assert result.metrics["reviewed_commit"] == COMMIT

    # An unvalidated medium-confidence error does not block; a validated one does.
    unsure = parse({"findings": [finding(confidence="medium")]})
    assert outcome(unsure, reviewed_commit=COMMIT).status == "warn"
    proven = parse({"findings": [finding(confidence="low", validated=True)]})
    assert outcome(proven, reviewed_commit=COMMIT).status == "fail"

    warned = outcome(parse({"findings": [finding(severity="warning")]}), reviewed_commit=COMMIT)
    assert (warned.status, warned.blockers, warned.metrics["warnings"]) == ("warn", [], 1)
    assert warned.metrics["non_blocking"][0]["summary"].startswith("create returns 200")
    noted = outcome(parse({"findings": [finding(severity="info")]}), reviewed_commit=COMMIT)
    assert noted.status == "pass"
    clean = outcome(parse({"findings": []}), reviewed_commit=COMMIT)
    assert (clean.status, clean.metrics["findings"]) == ("pass", 0)
    v2 = result.result_v2()
    assert (v2["schema_version"], v2["status"], v2["affected_files"]) == (
        2, "fail", ["app/orders.py"],
    )  # fmt: skip


@pytest.mark.parametrize(
    "payload",
    [
        {},  # saying nothing is not a pass
        {"findings": "none"},
        {"findings": [finding(severity="blocker")]},
        {"findings": [finding(file="")]},
        {"findings": [finding(line=0)]},
        {"findings": [{"id": "rev-1", "severity": "error"}]},
    ],
)
def test_invalid_findings_are_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(InvalidFindingsError):
        parse(payload)


def test_a_finding_that_says_too_much_is_cut_not_refused() -> None:
    (found,) = parse({"findings": [finding(summary="s" * 1500, suggested_fix="f" * 5000)]})
    assert (len(found.summary), found.summary[-1]) == (1000, "…")
    assert found.suggested_fix is not None
    assert len(found.suggested_fix) == 4000
    assert found.blocking  # the finding still counts


def test_blocking_findings_become_a_change_request() -> None:
    findings = parse(
        {
            "findings": [
                finding(),
                finding(id="rev-2", file="app/orders.py", line=None, suggested_fix=None),
                finding(id="rev-3", file="app/users.py", severity="warning"),
            ]
        }
    )
    request = change_request(findings)
    assert request["target_paths"] == ["app/orders.py"]  # once, and only the blocking files
    assert "- [correctness] app/orders.py:42: create returns 200" in request["proposed_change"]
    assert "Suggested fix: Set status_code=201" in request["proposed_change"]
    assert "app/users.py" not in request["proposed_change"]
