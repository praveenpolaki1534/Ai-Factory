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
