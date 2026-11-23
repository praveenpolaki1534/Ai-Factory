"""The review gates' verdict from a reviewer's findings (04 §11.5): the quote checked against
the file, then the verdict from severity, confidence and validation."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents.executor import is_review
from aifp.gates.review import (
    GATE_TYPES,
    REVIEW_GATES,
    Finding,
    InvalidFindingsError,
    change_request,
    locate,
    outcome,
    parse,
    with_evidence,
    with_screen_evidence,
)

COMMIT = "a" * 40
ORDERS = """from fastapi import APIRouter

router = APIRouter()


@router.post("/orders")
def create(order: OrderIn) -> Response:
    saved = service.create(order)
    return Response(saved, status_code=200)
"""
FILES = {"app/orders.py": ORDERS, "app/users.py": "def list_users():\n    return USERS\n"}


def finding(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": "rev-1",
        "severity": "error",
        "confidence": "high",
        "category": "correctness",
        "file": "app/orders.py",
        "line": 9,
        "quote": "return Response(saved, status_code=200)",
        "summary": "create returns 200, the contract says 201",
        "suggested_fix": "Set status_code=201 on the route.",
        "validated": False,
    }
    values.update(overrides)
    return values


def checked(*findings: dict[str, Any]) -> list[Finding]:
    """The findings as the executor weighs them: parsed, then their quotes checked."""
    return with_evidence(parse({"findings": list(findings)}), FILES.get)


def test_the_verdict_is_computed_from_severity_confidence_and_validation() -> None:
    blocking = checked(finding())
    result = outcome(blocking, reviewed_commit=COMMIT)
    assert (result.gate_type, result.status, result.blocking) == ("code_review", "fail", True)
    [blocker] = result.blockers
    assert (blocker["file"], blocker["line"], blocker["id"]) == ("app/orders.py", 9, "rev-1")
    assert (blocker["evidence"], blocker["quote"]) == (
        "verified",
        "return Response(saved, status_code=200)",
    )
    assert result.metrics["reviewed_commit"] == COMMIT

    # An unvalidated medium-confidence error does not block; a validated one does.
    unsure = checked(finding(confidence="medium"))
    assert outcome(unsure, reviewed_commit=COMMIT).status == "warn"
    proven = checked(finding(confidence="low", validated=True))
    assert outcome(proven, reviewed_commit=COMMIT).status == "fail"

    warned = outcome(checked(finding(severity="warning")), reviewed_commit=COMMIT)
    assert (warned.status, warned.blockers, warned.metrics["warnings"]) == ("warn", [], 1)
    assert warned.metrics["non_blocking"][0]["summary"].startswith("create returns 200")
    noted = outcome(checked(finding(severity="info")), reviewed_commit=COMMIT)
    assert noted.status == "pass"
    clean = outcome(checked(), reviewed_commit=COMMIT)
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
    (found,) = parse(
        {"findings": [finding(summary="s" * 1500, suggested_fix="f" * 5000, quote="q" * 900)]}
    )
    assert (len(found.summary), found.summary[-1]) == (1000, "…")
    assert found.suggested_fix is not None
    assert len(found.suggested_fix) == 4000
    assert found.quote is not None
    assert len(found.quote) == 600
    assert found.blocking_level  # the finding still counts


def test_blocking_findings_become_a_change_request() -> None:
    findings = checked(
        finding(),
        finding(id="rev-2", line=None, suggested_fix=None),
        finding(id="rev-3", file="app/users.py", severity="warning", quote="return USERS"),
    )
    request = change_request(findings)
    assert request["target_paths"] == ["app/orders.py"]  # once, and only the blocking files
    assert "- [correctness] app/orders.py:9: create returns 200" in request["proposed_change"]
    assert "Suggested fix: Set status_code=201" in request["proposed_change"]
    assert "app/users.py" not in request["proposed_change"]


# --- evidence: the quote against the file ------------------------------------------------------


def test_a_quote_is_found_at_or_near_its_line_whatever_the_whitespace() -> None:
    assert locate(ORDERS, "return Response(saved, status_code=200)", 9) == 9
    assert locate(ORDERS, "   return   Response(saved,\tstatus_code=200)\n", 9) == 9  # whitespace
    assert locate(ORDERS, "`return Response(saved, status_code=200)`", 9) == 9  # backticks
    assert locate(ORDERS, "status_code=200", 9) == 9  # part of the line
    assert locate(ORDERS, "return Response(saved, status_code=200)", 5) == 9  # a few lines off
    assert locate(ORDERS, "return Response(saved, status_code=200)", None) == 9  # no line given
    two = '@router.post("/orders")\ndef create(order: OrderIn) -> Response:'
    assert locate(ORDERS, two, 6) == 6  # a run of lines
    fenced = "```python\nsaved = service.create(order)\n```"
    assert locate(ORDERS, fenced, 8) == 8


def test_a_quote_that_is_not_in_the_file_is_not_found() -> None:
    assert locate(ORDERS, "return Response(saved, status_code=201)", 9) is None  # not the text
    assert locate(ORDERS, "router = APIRouter()", 60) is None  # far from the stated line
    assert locate(ORDERS, None, 9) is None
    assert locate(ORDERS, "   ", 9) is None
    assert locate(ORDERS, ")", 9) is None  # too short to mean anything: it is in every file
    # Two lines that are both in the file, but not one after the other.
    apart = "router = APIRouter()\nreturn Response(saved, status_code=200)"
    assert locate(ORDERS, apart, None) is None


def test_a_blocking_finding_without_a_matching_quote_warns_instead_of_blocking() -> None:
    missing, wrong, elsewhere, good = checked(
        finding(id="rev-1", quote=None),
        finding(id="rev-2", quote="return Response(saved, status_code=500)"),
        finding(id="rev-3", file="app/gone.py"),  # the file is not in the commit
        finding(id="rev-4"),
    )
    for lowered in (missing, wrong, elsewhere):
        assert (lowered.evidence, lowered.confidence, lowered.blocking) == (
            "unverified",
            "medium",
            False,
        )
    assert (good.evidence, good.confidence, good.blocking) == ("verified", "high", True)
    result = outcome([missing, wrong, elsewhere], reviewed_commit=COMMIT)
    assert (result.status, result.blockers) == ("warn", [])
    assert result.metrics["unverified"] == 3
    assert result.metrics["non_blocking"][0]["evidence"] == "unverified"
    assert change_request([missing, wrong, elsewhere])["target_paths"] == []


def test_a_reviewer_cannot_validate_or_verify_its_own_finding() -> None:
    # `validated` without a quote that is there is the reviewer's word only.
    (claimed,) = checked(finding(confidence="low", validated=True, quote="nothing like the file"))
    assert (claimed.validated, claimed.evidence, claimed.blocking) == (False, "unverified", False)
    # What the platform decides is dropped from a report that claims it.
    (forged,) = parse({"findings": [finding(quote=None, evidence="verified", check="confirmed")]})
    assert (forged.evidence, forged.check) == (None, None)
    assert not forged.blocking


def test_a_finding_whose_quote_was_never_checked_does_not_block() -> None:
    unchecked = parse({"findings": [finding()]})
    assert unchecked[0].blocking_level
    assert not unchecked[0].blocking
    assert outcome(unchecked, reviewed_commit=COMMIT).status == "warn"


def test_evidence_is_recorded_on_findings_that_do_not_block_too() -> None:
    note, loose = checked(
        finding(id="rev-1", severity="warning", confidence="medium"),
        finding(id="rev-2", severity="warning", confidence="high", quote=None),
    )
    assert (note.evidence, note.confidence) == ("verified", "medium")
    assert (loose.evidence, loose.confidence) == ("unverified", "high")  # nothing to lower


def test_a_stored_finding_without_the_new_fields_is_still_valid() -> None:
    old = {k: v for k, v in finding().items() if k != "quote"}
    assert Finding.model_validate(old).quote is None
    listed = outcome(checked(old), reviewed_commit=COMMIT).metrics["non_blocking"][0]
    assert "quote" not in listed
    assert "check" not in listed


def test_the_security_reviewers_verdict_has_its_own_gate_type() -> None:
    assert GATE_TYPES == {"code_review": "code_review", "security": "security_review"}
    assert REVIEW_GATES == ("code_review", "security_review")
    result = outcome(checked(finding()), reviewed_commit=COMMIT, gate_type=GATE_TYPES["security"])
    assert (result.gate_type, result.status) == ("security_review", "fail")
    assert result.result_v2()["gate_type"] == "security_review"


def test_a_designers_review_of_built_screens_reports_in_the_same_shape() -> None:
    """G-15: what the designer saw in the browser and could not fix goes through the review
    cycle: a broken state blocks and becomes a change request to the screen's owner."""
    seen = finding(
        id="design-1",
        category="design",
        file="frontend/src/features/orders/OrdersPage.tsx",
        line=None,
        summary="Orders, phone, empty: the page scrolls sideways (overflow_px 120)",
        suggested_fix="Stack the toolbar below 768 px.",
    )
    look = finding(id="design-2", category="design", severity="warning", confidence="medium")
    # Its evidence is the screen: a finding is weighed once it names a file of the commit.
    screens = {"frontend/src/features/orders/OrdersPage.tsx": "export function OrdersPage() {}"}
    findings = with_screen_evidence(parse({"findings": [seen, look]}), lambda p: screens.get(p))
    result = outcome(findings, reviewed_commit=COMMIT)
    assert (result.status, len(result.blockers)) == ("fail", 1)
    # A screen file that is not in the commit has no owner to send the fix to: it warns.
    nowhere = with_screen_evidence(parse({"findings": [seen]}), lambda _: None)
    assert outcome(nowhere, reviewed_commit=COMMIT).status == "warn"
    assert result.blockers[0]["category"] == "design"
    request = change_request(findings)
    assert request["target_paths"] == ["frontend/src/features/orders/OrdersPage.tsx"]
    assert (
        "[design] frontend/src/features/orders/OrdersPage.tsx: Orders, phone, empty"
        in (request["proposed_change"])
    )


def test_only_a_designers_report_with_findings_is_a_review() -> None:
    clean = {"status": "completed", "role_payload": {"findings": []}}
    spec = {"status": "completed", "role_payload": {"screens": 4}}
    assert is_review("code_review", {"status": "completed"})  # must report findings to pass
    assert is_review("security", None)
    assert is_review("uiux", clean)  # a design review, even one that found nothing
    assert not is_review("uiux", spec)  # a design spec or a design system reports none
    assert not is_review("uiux", {"status": "completed"})
    assert not is_review("uiux", {"role_payload": {"findings": "none"}})
    assert not is_review("frontend_dev", clean)  # no other writer's report is a review
