"""The ``regression_tests`` comparison (15 §18): the untouched code's test results against the
changed code's, test by test."""

from __future__ import annotations

from aifp.gates.regression import Result, blockers, compare, index, metrics, verdict


def results(**statuses: str) -> dict[str, Result]:
    return index(
        Result(f"tests.test_app::{name}", status, "tests/test_app.py", f"{name} {status}")
        for name, status in statuses.items()
    )


def test_every_kind_of_difference_is_named() -> None:
    before = results(
        kept="passed",
        broken="passed",
        deleted="passed",
        disabled="passed",
        known="failed",
        repaired="error",
        abandoned="failed",
        enabled="skipped",
    )
    now = results(
        kept="passed",
        broken="failed",
        disabled="skipped",
        known="failed",
        repaired="passed",
        enabled="error",
        added="passed",
        added_broken="failed",
    )
    diff = compare("unit", before, now)
    assert diff.counts() == {
        "baseline_total": 8,
        "baseline_passed": 4,
        "total": 8,
        "still_passing": 1,
        "regressed": 1,
        "removed": 2,  # deleted, and skipped now
        "new_tests": 2,
        "new_failing": 2,  # added_broken, and the skipped test the run enabled
        "known_failures": 1,
        "fixed": 1,
        "removed_failing": 1,  # abandoned: failed before, gone now, not blocking
        "unverified": 0,
    }
    assert diff.blocking == 5
    status, reason = verdict([diff])
    assert status == "fail"
    assert (
        reason
        == "1 passed before and fail now; 2 passed before and no longer run; 2 new tests fail"
    )
    found = blockers([diff])
    assert [b["test_id"] for b in found] == [
        "tests.test_app::broken",  # regressions first
        "tests.test_app::deleted",
        "tests.test_app::disabled",
        "tests.test_app::enabled",
        "tests.test_app::added_broken",
    ]
    assert found[0]["summary"] == (
        "tests.test_app::broken passed before the change and failed now: broken failed"
    )
    assert found[0]["file"] == "tests/test_app.py"  # a debugging task may change it
    assert [b["id"] for b in found] == [f"regression-{i}" for i in range(1, 6)]
    out = metrics([diff])
    assert (out["known"], out["fixed_tests"], out["removed_failing_tests"]) == (
        ["tests.test_app::known"],
        ["tests.test_app::repaired"],
        ["tests.test_app::abandoned"],
    )
    assert out["suites"]["unit"]["regressed"] == 1
    assert out["regressed"] == 1


def test_known_failures_never_block() -> None:
    before = results(a="passed", b="passed", c="failed")
    diff = compare("unit", before, results(a="passed", b="passed", c="failed", d="passed"))
    assert diff.blocking == 0
    assert verdict([diff]) == (
        "pass",
        "2 of 2 tests that passed before still pass; 1 known failures as before",
    )


def test_without_passing_tests_before_the_check_can_only_warn() -> None:
    empty = compare("unit", {}, results(new="passed"))
    assert verdict([empty]) == (
        "warn",
        "the untouched code had no passing test to compare with; 1 new tests pass",
    )
    nothing = compare("unit", {}, {})
    assert verdict([nothing])[0] == "warn"
    # A new suite's failing test blocks: the tests a run adds must pass.
    assert verdict([compare("frontend", {}, results(new="failed"))])[0] == "fail"


def test_a_suite_that_did_not_run_before_holds_nothing_against_the_run() -> None:
    diff = compare("api", None, results(a="passed", b="failed"))
    assert (diff.blocking, len(diff.unverified), diff.new_tests) == (0, 1, 2)
    assert metrics([diff])["unverified_tests"] == ["tests.test_app::b"]


def test_a_suite_that_does_not_run_now_names_the_reason_once() -> None:
    before = results(a="passed", b="passed", c="failed")
    diff = compare(
        "api",
        before,
        None,
        unavailable="the backend did not become healthy: /health answered 500",
        detail="Traceback ... app/main.py line 3",
    )
    assert (len(diff.removed), diff.blocking) == (2, 2)
    [blocker] = blockers([diff])
    assert blocker["summary"] == (
        "the api suite did not run on the changed code (the backend did not become healthy: "
        "/health answered 500); 2 tests that passed before did not run"
    )
    assert blocker["excerpt"] == "Traceback ... app/main.py line 3"
    assert metrics([diff])["unavailable"] == {
        "api": "the backend did not become healthy: /health answered 500"
    }


def test_suites_add_up() -> None:
    unit = compare("unit", results(a="passed"), results(a="passed"))
    front = compare("frontend", results(b="passed", c="passed"), results(b="passed", c="passed"))
    assert verdict([unit, front]) == ("pass", "3 of 3 tests that passed before still pass")
    out = metrics([unit, front])
    assert (out["still_passing"], out["baseline_passed"], sorted(out["suites"])) == (
        3,
        3,
        ["frontend", "unit"],
    )
