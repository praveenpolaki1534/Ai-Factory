"""The readiness loop's decisions and the fix request it sends (04 §10.8): pure functions, no
database. The loop end to end is in ``tests/integration/test_readiness.py``."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.orchestrator.readiness import (
    DEFAULT_ROUNDS,
    DEFAULT_TARGET,
    MAX_ROUNDS_CAP,
    Settings,
    decide,
    settings_of,
)
from aifp.scorecard import fixes


def check(id_: str, status: str, weight: int = 2, places: int = 1) -> dict[str, Any]:
    return {
        "id": id_,
        "label": f"Check {id_}",
        "weight": weight,
        "status": status,
        "detail": f"Detail of {id_}",
        "fix": "" if status == "pass" else f"Fix {id_}",
        "evidence": [{"file": f"app/{id_}.py", "line": n + 1} for n in range(places)],
    }


def card(*areas: tuple[str, list[dict[str, Any]]], overall: float = 6.6) -> dict[str, Any]:
    return {
        "overall": overall,
        "areas": [{"key": k, "label": k.title(), "score": 5, "checks": c} for k, c in areas],
    }


def state(*scores: float, round_no: int = 0, origin: str = "run") -> dict[str, Any]:
    return {
        "target": 8.5,
        "max_rounds": 3,
        "origin": origin,
        "round": round_no,
        "rounds": [{"score": s} for s in scores],
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, Settings()),
        ({}, Settings()),
        ({"readiness": "yes"}, Settings()),
        ({"readiness": {"auto": False, "target": 9, "max_rounds": 2}}, Settings(False, 9.0, 2)),
        # Wrong types and out-of-range values fall back to the defaults.
        (
            {"readiness": {"auto": "no", "target": 11, "max_rounds": -1}},
            Settings(True, DEFAULT_TARGET, DEFAULT_ROUNDS),
        ),
        ({"readiness": {"target": True, "max_rounds": True}}, Settings()),
        # Every round spends: the cap holds whatever the settings say.
        ({"readiness": {"max_rounds": 50}}, Settings(max_rounds=MAX_ROUNDS_CAP)),
        ({"readiness": {"max_rounds": 0}}, Settings(max_rounds=0)),
    ],
)
def test_settings_are_checked_with_defaults(raw: Any, expected: Settings) -> None:
    assert settings_of(raw) == expected


def test_the_loop_fixes_until_the_target_then_stops() -> None:
    on = Settings()
    assert decide(state(6.6), 6.6, on, has_findings=True) == "fix"
    assert decide(state(6.6, 8.5, round_no=1), 8.5, on, has_findings=True) == "met"
    # A round must raise the score by MIN_GAIN to earn another.
    assert decide(state(6.6, 7.9, round_no=1), 7.9, on, has_findings=True) == "fix"
    assert decide(state(7.9, 8.0, round_no=2), 8.0, on, has_findings=True) == "stalled"
    assert decide(state(6.6, 7.0, 7.5, 8.0, round_no=3), 8.0, on, has_findings=True) == "exhausted"
    # Nothing the agents could fix: no round is started.
    assert decide(state(6.6), 6.6, on, has_findings=False) == "exhausted"
    # A failed round left the version as it was: it is tried again, not judged on its gain.
    assert decide(state(6.6, 6.6, round_no=1), 6.6, on, has_findings=True) == "stalled"
    assert decide(state(6.6, 6.6, round_no=1), 6.6, on, has_findings=True, retry=True) == "fix"


def test_a_readiness_round_has_no_review_gate_to_wait_for() -> None:
    """Its fixes are checked by the scorecard and the gates: no review tasks, so a code_review
    gate the planner listed would never run; a person's change keeps it."""
    from aifp.agents.planner import with_final_gates
    from aifp.orchestrator.models import ExecutionRun
    from tests.unit.test_feature_plan import plan

    round_run = ExecutionRun(kind="feature", params={"readiness": {"round": 1}})
    [final] = with_final_gates(plan(["compile", "code_review"]), round_run).checkpoints
    assert final.gates == ("compile", "unit_tests", "security")
    change = ExecutionRun(kind="feature", params={})
    [kept] = with_final_gates(plan(["compile", "code_review"]), change).checkpoints
    assert kept.gates == ("compile", "code_review", "unit_tests", "security")


def test_a_readiness_round_plans_the_fixes_without_an_impact_analysis() -> None:
    from aifp.agents import planner

    project = {"name": "LMS", "mode": "build", "tech_stack": {}, "description": ""}
    round_params = {"prompt": "Fix these.", "readiness": {"round": 1}}
    text = planner.brief(project, round_params, [], kind="feature", codebase=[])
    assert planner.READINESS_RULES in text
    assert planner.FEATURE_RULES not in text
    change = planner.brief(project, {"prompt": "Add a timer."}, [], kind="feature", codebase=[])
    assert planner.FEATURE_RULES in change
    assert planner.is_readiness_round(round_params)
    assert not planner.is_readiness_round({"prompt": "Add a timer."})


def test_automatic_fixes_can_be_turned_off_but_a_person_can_still_ask() -> None:
    off = Settings(auto=False)
    assert decide(state(6.6), 6.6, off, has_findings=True) == "off"
    assert decide(state(6.6, origin="manual"), 6.6, off, has_findings=True) == "fix"
    assert decide(state(9.1), 9.1, off, has_findings=True) == "met"


def test_findings_come_failures_first_then_by_weight() -> None:
    scored = card(
        ("security", [check("xss", "warn", 3), check("secrets", "pass", 3)]),
        ("delivery", [check("ci", "fail", 1), check("workers", "fail", 3)]),
    )
    assert [c["id"] for _, c in fixes.findings(scored)] == ["workers", "ci", "xss"]


def test_the_fix_request_names_what_how_and_where() -> None:
    scored = card(("security", [check("xss", "fail", 3, places=8)]), overall=6.6)
    text, named = fixes.fix_request(scored, target=8.5, round_no=1, max_rounds=3)
    assert named == 1
    assert "scored the current version 6.6/10" in text
    assert "the target is 8.5. This is round 1 of 3" in text
    assert "1. Security, Check xss (failing): Detail of xss" in text
    assert "   Fix: Fix xss" in text
    places = ", ".join(f"app/xss.py:{n}" for n in range(1, fixes.PLACES_PER_FINDING + 1))
    assert f"   Where: {places}, and 2 more places" in text


def test_a_round_asks_for_a_bounded_number_of_findings() -> None:
    many = card(("quality", [check(f"c{n}", "warn", 1) for n in range(30)]))
    text, named = fixes.fix_request(many, target=8.5, round_no=2, max_rounds=3)
    assert named == fixes.MAX_FINDINGS
    assert f"{fixes.MAX_FINDINGS}. Quality" in text
    long = card(("quality", [{**check(f"c{n}", "fail"), "detail": "x" * 3000} for n in range(9)]))
    text, named = fixes.fix_request(long, target=8.5, round_no=1, max_rounds=3)
    assert len(text) <= fixes.MAX_CHARS
    assert 0 < named < 9
