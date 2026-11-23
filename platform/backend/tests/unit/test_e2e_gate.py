"""The ``e2e_tests`` gate's verdict on the browser harness's results, and the phase demo kept from a
recorded run (aifp.gates.e2e). The harness itself runs in the runner's Playwright image."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from aifp.core.objectstore import LocalObjectStore
from aifp.gates import e2e

PASSED = {
    "file": "e2e/test_req_0001.py",
    "test": "test_sign_in",
    "story": "REQ-0001",
    "title": "REQ-0001 Sign in",
    "status": "pass",
    "error": None,
    "steps": [
        {"text": "AC-0001.1 Email asked", "ok": True, "at_ms": 10, "shot": "001-01.png"},
        {"text": "AC-0001.2 In the app", "ok": True, "at_ms": 900, "shot": "001-02.png"},
    ],
    "video": "001.webm",
    "duration_ms": 2100,
}  # fmt: skip
FAILED = {
    "file": "e2e/test_req_0003.py",
    "test": "test_place_an_order",
    "story": "REQ-0003",
    "title": "REQ-0003 Place an order",
    "status": "fail",
    "error": "AssertionError: Locator expected to be visible: get_by_text('Order placed')",
    "trace": "Traceback ... AssertionError",
    "console_errors": ["Failed to load resource: 500"],
    "steps": [
        {"text": "AC-0003.1 In the cart", "ok": True, "at_ms": 5, "shot": "002-01.png"},
        {"text": "AC-0003.2 The order is placed", "ok": False, "at_ms": 700, "shot": "002-02.png"},
    ],
    "video": "002.webm",
    "duration_ms": 9000,
}  # fmt: skip


def test_every_story_must_pass_and_a_failure_names_its_story_and_step() -> None:
    status, blockers, metrics = e2e.judge([PASSED])
    assert (status, blockers) == ("pass", [])
    assert metrics == {"tests": 1, "passed": 1, "failed": 0, "stories": ["REQ-0001"]}

    status, blockers, metrics = e2e.judge([PASSED, FAILED])
    assert status == "fail"
    [blocker] = blockers
    assert blocker["summary"].startswith(
        "REQ-0003 test_place_an_order at step 'AC-0003.2 The order is placed': AssertionError"
    )
    assert blocker["file"] == "e2e/test_req_0003.py"  # the debugging task starts there
    assert "Browser console errors: Failed to load resource: 500" in blocker["excerpt"]
    assert metrics["failed"] == 1
    assert e2e.judge([])[0] == "not_run"


def test_the_results_are_read_only_when_the_harness_finished(tmp_path: Path) -> None:
    assert e2e.read_results(tmp_path) is None
    (tmp_path / "results.json").write_text("not json", encoding="utf-8")
    assert e2e.read_results(tmp_path) is None
    (tmp_path / "results.json").write_text(json.dumps([PASSED, "noise"]), encoding="utf-8")
    assert e2e.read_results(tmp_path) == [PASSED]
    assert not e2e.has_tests(tmp_path)
    (tmp_path / "e2e").mkdir()
    (tmp_path / "e2e" / "README.md").write_text("contract", encoding="utf-8")
    assert not e2e.has_tests(tmp_path)
    (tmp_path / "e2e" / "test_req_0001.py").write_text("STORY = 'REQ-0001'", encoding="utf-8")
    assert e2e.has_tests(tmp_path)
    email, password = e2e.admin()
    assert email == e2e.ADMIN_EMAIL
    assert len(password) > 20
    assert password != e2e.admin()[1]  # new for every run


async def test_a_recorded_run_is_kept_as_the_phase_demo(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    for name in ("001.webm", "001-01.png", "001-02.png", "002.webm", "002-01.png", "002-02.png"):
        (out / name).write_bytes(name.encode())
    (out / "stray.txt").write_text("never kept", encoding="utf-8")
    store = LocalObjectStore(tmp_path / "store")
    org, project, run = uuid4(), uuid4(), uuid4()
    manifest = await e2e.store_demo(
        store, org, project, run, out, [PASSED, FAILED], {"commit": "abc", "status": "fail"}
    )
    assert manifest["commit"] == "abc"
    assert await e2e.stored_demo(store, org, project, run) == manifest
    key = e2e.demo_key(org, project, run, "002.webm")
    assert await store.read_head(key, 100) == b"002.webm"
    assert not await store.exists(e2e.demo_key(org, project, run, "stray.txt"))
    assert await e2e.stored_demo(store, org, project, uuid4()) is None


def test_a_test_that_passed_on_a_broken_screen_fails() -> None:
    thrown = {**PASSED, "page_errors": ["TypeError: orders.map is not a function"]}
    answered = {**PASSED, "test": "test_list", "server_errors": ["500 GET /api/v1/orders"]}
    noisy = {**PASSED, "test": "test_wrong_password", "console_errors": ["401 (Unauthorized)"]}

    results = e2e.strict([thrown, answered, noisy])
    assert [r["status"] for r in results] == ["fail", "fail", "pass"]  # the console alone: no
    assert results[0]["unclean"] is True
    assert results[0]["error"] == (
        "every step passed, but the page threw an error nothing caught: "
        "TypeError: orders.map is not a function"
    )
    assert results[1]["error"].endswith("the application answered 500 GET /api/v1/orders")
    assert thrown["status"] == "pass"  # the harness's own result is not changed in place

    status, blockers, metrics = e2e.judge(results)
    assert status == "fail"
    assert [b["summary"].split(":")[0] for b in blockers] == [
        "REQ-0001 test_sign_in",
        "REQ-0001 test_list",
    ]
    assert "TypeError: orders.map is not a function" in blockers[0]["excerpt"]
    assert (metrics["failed"], metrics["unclean"]) == (2, 2)
    assert e2e.strict([FAILED]) == [FAILED]  # a failing test keeps its own reason


def test_results_are_read_strictly_by_everything(tmp_path: Path) -> None:
    broken = {**PASSED, "server_errors": ["502 POST /api/v1/orders"]}
    (tmp_path / "results.json").write_text(json.dumps([broken]), encoding="utf-8")
    [result] = e2e.read_results(tmp_path) or []
    assert (result["status"], result["unclean"]) == ("fail", True)


def test_a_screen_wider_than_a_phone_is_reported_and_never_fails() -> None:
    wide = {**PASSED, "mobile_overflow_px": 240}
    fits = {**PASSED, "test": "test_other", "mobile_overflow_px": 3}
    status, blockers, metrics = e2e.judge([wide, fits])
    assert (status, blockers) == ("pass", [])
    assert metrics["mobile_overflow"] == [{"test": "test_sign_in", "story": "REQ-0001", "px": 240}]
    assert "mobile_overflow" not in e2e.judge([fits])[2]


def test_a_checkpoint_records_which_stories_were_proved() -> None:
    from types import SimpleNamespace

    from aifp.orchestrator.checkpoints import story_verification

    other = {**PASSED, "story": "REQ-0003", "test": "test_cart"}  # one of REQ-0003's two passed
    status, _, metrics = e2e.judge([PASSED, other, FAILED])
    assert metrics["failing_stories"] == ["REQ-0003"]
    assert "failing_stories" not in e2e.judge([PASSED])[2]

    # The gate's failure was turned into a warning so the build could end: still not verified.
    softened = SimpleNamespace(gate_type="e2e_tests", status="warn", metrics=metrics, reason="x")
    compiled = SimpleNamespace(gate_type="compile", status="pass", metrics={}, reason=None)
    assert story_verification([compiled, softened]) == {
        "verified": ["REQ-0001"],
        "failing": ["REQ-0003"],
    }
    assert story_verification([compiled]) is None  # a checkpoint without story tests says nothing
    missing = SimpleNamespace(
        gate_type="e2e_tests", status="warn", metrics={}, reason="the browser image is missing"
    )
    assert story_verification([missing]) == {
        "verified": [],
        "failing": [],
        "not_run": "the browser image is missing",
    }
    assert status == "fail"
