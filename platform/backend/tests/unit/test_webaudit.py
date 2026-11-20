"""The browser audit's verdicts (aifp.gates.webaudit): axe-core violations grouped by rule and
impact, blocking only on the configured impacts; performance against named budgets, warn-first.
The pages below are trimmed from a real run of the runner's audit script (sandbox_runner.audit)
in a browser."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aifp.gates import webaudit
from aifp.orchestrator import checkpoints

FAST = {
    "ttfb_ms": 21, "dom_content_loaded_ms": 120, "load_ms": 120, "lcp_ms": 132, "cls": 0,
    "js_bytes": 200_323, "css_bytes": 328, "js_files": 1, "css_files": 1,
}  # fmt: skip
BUTTON = {
    "id": "button-name",
    "impact": "critical",
    "help": "Buttons must have discernible text",
    "help_url": "https://dequeuniversity.com/rules/axe/4.10/button-name?application=axeAPI",
    "tags": ["wcag2a", "wcag412"],
    "count": 1,
    "nodes": [{"target": "button", "summary": "Fix any of the following: no inner text"}],
}
CONTRAST = {
    "id": "color-contrast",
    "impact": "serious",
    "help": "Elements must meet minimum color contrast ratio thresholds",
    "help_url": "https://dequeuniversity.com/rules/axe/4.10/color-contrast?application=axeAPI",
    "tags": ["wcag2aa", "wcag143"],
    "count": 2,
    "nodes": [
        {"target": ".muted", "summary": "Element has insufficient color contrast of 1.6"},
        {"target": "footer > p", "summary": "Element has insufficient color contrast of 2.1"},
    ],
}


def page(path: str, *violations: dict[str, Any], **timing: Any) -> dict[str, Any]:
    return {
        "path": path,
        "final_path": path,
        "status": 200,
        "title": path,
        "axe_version": "4.10.2",
        "violations": list(violations),
        "timing": {**FAST, **timing},
        "error": None,
        "console_errors": [],
    }


def results(*pages: dict[str, Any], signed_in: bool = True) -> dict[str, Any]:
    return {
        "signed_in": signed_in,
        "sign_in_error": None if signed_in else "TimeoutError: no field labelled Email",
        "pages_source": "navigation",
        "pages": list(pages),
    }


def test_violations_are_grouped_by_rule_and_impact_and_only_critical_blocks() -> None:
    audit = results(
        page("/login"),
        page("/tasks", BUTTON, CONTRAST),
        page("/board", CONTRAST),
    )
    status, blockers, metrics, reason = webaudit.judge_accessibility(
        audit, blocking=webaudit.DEFAULT_BLOCKING_IMPACTS
    )
    assert status == "fail"
    assert reason.startswith("1 blocking accessibility rule(s) violated (1 critical, 1 serious)")
    assert metrics["by_impact"] == {"critical": 1, "serious": 1, "moderate": 0, "minor": 0}
    assert metrics["pages"] == 3
    assert metrics["page_list"] == ["/login", "/tasks", "/board"]
    assert (metrics["violations"], metrics["elements"]) == (2, 5)
    critical, serious = metrics["rules"]
    assert (critical["rule"], critical["impact"], critical["pages"]) == (
        "button-name",
        "critical",
        ["/tasks"],
    )
    assert (serious["rule"], serious["pages"], serious["elements"]) == (
        "color-contrast",
        ["/tasks", "/board"],
        4,
    )
    assert serious["examples"][0] == {
        "page": "/tasks",
        "selector": ".muted",
        "summary": "Element has insufficient color contrast of 1.6",
    }
    # The critical one blocks; serious and below are listed as warnings, with page, selector and
    # help URL for whoever fixes them.
    assert [(b["rule"], b["severity"]) for b in blockers] == [
        ("button-name", "error"),
        ("color-contrast", "warning"),
    ]
    assert blockers[0]["summary"].startswith("critical button-name: Buttons must have")
    assert "/tasks  button" in blockers[0]["excerpt"]
    assert "Help: https://dequeuniversity.com/rules/axe/4.10/button-name" in blockers[0]["excerpt"]


def test_serious_violations_alone_warn_and_an_advisory_gate_never_blocks() -> None:
    audit = results(page("/"), page("/board", CONTRAST))
    status, blockers, _, reason = webaudit.judge_accessibility(
        audit, blocking=webaudit.DEFAULT_BLOCKING_IMPACTS
    )
    assert (status, [b["severity"] for b in blockers]) == ("warn", ["warning"])
    assert reason == "1 accessibility rule(s) violated (1 serious)"

    critical = results(page("/tasks", BUTTON))
    status, blockers, _, reason = webaudit.judge_accessibility(critical, blocking=frozenset())
    assert (status, blockers[0]["severity"]) == ("warn", "warning")
    assert reason.endswith("not blocking here")
    # Configured stricter: serious blocks too.
    stricter = webaudit.blocking_impacts(["critical", "Serious", "nonsense"])
    assert stricter == frozenset({"critical", "serious"})
    assert webaudit.judge_accessibility(audit, blocking=stricter)[0] == "fail"


def test_a_clean_audit_passes_and_one_that_reached_no_page_did_not_run() -> None:
    status, blockers, metrics, reason = webaudit.judge_accessibility(
        results(page("/login"), page("/")), blocking=webaudit.DEFAULT_BLOCKING_IMPACTS
    )
    assert (status, blockers, reason) == ("pass", [], "no violation on 2 page(s)")
    assert metrics["axe_version"] == "4.10.2"

    broken = {"path": "/", "error": "TimeoutError: page.goto: Timeout 20000ms exceeded"}
    status, _, metrics, reason = webaudit.judge_accessibility(
        results(broken), blocking=webaudit.DEFAULT_BLOCKING_IMPACTS
    )
    assert status == "not_run"
    assert reason == "no page was audited: TimeoutError: page.goto: Timeout 20000ms exceeded"
    assert webaudit.judge_performance(results(broken))[0] == "not_run"


def test_a_failed_sign_in_is_a_warning_that_says_what_was_not_reached() -> None:
    status, _, metrics, reason = webaudit.judge_accessibility(
        results(page("/login"), signed_in=False), blocking=webaudit.DEFAULT_BLOCKING_IMPACTS
    )
    assert status == "warn"
    assert "the signed-in pages were not reached (TimeoutError: no field labelled Email)" in reason
    assert metrics["signed_in"] is False


def test_performance_within_budget_passes() -> None:
    status, blockers, metrics, reason = webaudit.judge_performance(
        results(page("/login"), page("/"))
    )
    assert (status, blockers, reason) == ("pass", [], "2 page(s) within budget")
    assert metrics["budgets"]["lcp_ms"] == webaudit.LCP_BUDGET_MS == 2500
    assert metrics["worst"]["js_bytes"] == {"value": 200_323, "path": "/login"}
    assert metrics["pages"][1] == {"path": "/", "over": [], **FAST}


def test_a_page_over_its_budgets_is_a_warning_never_a_failure() -> None:
    slow = page(
        "/board",
        lcp_ms=4100,
        cls=0.25,
        ttfb_ms=950,
        js_bytes=webaudit.JS_BUDGET_BYTES + 1024,
    )
    status, blockers, metrics, reason = webaudit.judge_performance(results(page("/"), slow))
    assert status == "warn"
    assert reason == "4 measurement(s) over budget on 1 of 2 page(s)"
    assert metrics["pages"][1]["over"] == ["ttfb_ms", "lcp_ms", "cls", "js_bytes"]
    assert metrics["over_budget"] == 4
    summaries = [b["summary"] for b in blockers]
    assert "/board: largest contentful paint 4100 ms is over the budget of 2500 ms" in summaries
    assert "/board: cumulative layout shift 0.250 is over the budget of 0.100" in summaries
    assert "/board: JavaScript transferred 513 KiB is over the budget of 512 KiB" in summaries
    assert {b["severity"] for b in blockers} == {"warning"}
    # A missing measurement (no LCP in this browser) is not a breach.
    status, _, metrics, _ = webaudit.judge_performance(results(page("/", lcp_ms=None)))
    assert status == "pass"
    assert metrics["pages"][0]["lcp_ms"] is None


def test_the_results_are_read_only_when_the_audit_finished(tmp_path: Path) -> None:
    assert webaudit.read_results(tmp_path) is None
    (tmp_path / "results.json").write_text("not json", encoding="utf-8")
    assert webaudit.read_results(tmp_path) is None
    (tmp_path / "results.json").write_text(json.dumps([1, 2]), encoding="utf-8")
    assert webaudit.read_results(tmp_path) is None
    audit = results(page("/"))
    audit["pages"].append("noise")
    (tmp_path / "results.json").write_text(json.dumps(audit), encoding="utf-8")
    read = webaudit.read_results(tmp_path)
    assert read is not None
    assert [p["path"] for p in read["pages"]] == ["/"]


def test_the_audit_never_counts_as_a_missing_gate_at_a_checkpoint() -> None:
    assert frozenset(webaudit.GATES) == checkpoints.OPTIONAL_GATES
    assert webaudit.GATES == ("accessibility", "performance")
