"""``browser.check``'s companion (sandbox_runner.browser) without Docker or a browser: the
request is validated (paths of the application only, one target per step, no step that
evaluates anything), the companion is hardened like the others and runs the runner's own
script, and the script's own Python compiles and renders the outline's lines. The script
against a real browser is ``scripts/smoke_browser.py``."""

from __future__ import annotations

import json
import sys
import time
import warnings
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sandbox_runner.browser import BROWSER_SCRIPT, MAX_STEPS, BrowserRequest, BrowserStep
from tests.test_runner import FakeEngine, Runner, spec


def body(**changes: Any) -> dict[str, Any]:
    return {
        "check_id": str(uuid4()),
        "port": 8123,
        "out_dir": ".aifp-browser-1",
        "steps": [
            {"action": "open", "path": "/orders?status=open"},
            {"action": "click", "role": "button", "name": "Create order"},
            {"action": "fill", "ref": "e7", "text": "abc"},
            {"action": "screenshot"},
        ],
        "viewport": "phone",
        "sign_in": True,
        "admin_email": "e2e-admin@example.test",
        "admin_password": "E2e-secret",
        "timeout_s": 90,
        **changes,
    }


async def test_the_companion_runs_the_runners_script_in_the_sandboxs_network() -> None:
    engine = FakeEngine()
    client = Runner(engine)
    created = spec(image="python312")
    sandbox_id = created["sandbox_id"]
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    request = body()
    answer = await client.call("POST", f"/v1/sandboxes/{sandbox_id}/browser", request)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "check_id": request["check_id"], "exit_code": 0, "timed_out": False,
        "output_tail": "done" + chr(10),
    }  # fmt: skip
    [(args, timeout_s)] = engine.once
    assert timeout_s == 90
    assert args[:4] == ["run", "--rm", "--name", f"aifp-browser-{request['check_id']}"]
    assert args[args.index("--network") + 1] == f"container:aifp-sbx-{sandbox_id}"
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    expires = int(next(a for a in args if a.startswith("aifp.expires_at=")).split("=", 1)[1])
    assert time.time() + 90 < expires <= time.time() + 90 + 61
    image = args.index("aifp/sbx-playwright:latest")
    assert args[image + 1 : image + 4] == ["python3", "-c", BROWSER_SCRIPT]
    assert args[image + 4 : image + 6] == ["8123", ".aifp-browser-1"]
    options = json.loads(args[image + 6])
    assert options == {
        "viewport": "phone",
        "sign_in": True,
        "login_path": "/login",
        "steps": [
            {"action": "open", "path": "/orders?status=open"},
            {"action": "click", "role": "button", "name": "Create order"},
            {"action": "fill", "ref": "e7", "text": "abc"},
            {"action": "screenshot"},
        ],
    }
    # The seeded administrator travels in the companion's environment, never in its arguments.
    assert "AIFP_E2E_ADMIN_PASSWORD=E2e-secret" in args
    assert "E2e-secret" not in args[image + 6]
    # The smoke script's overrides are never set by the runner.
    assert not any("AIFP_BROWSER_" in a for a in args[:image])
    missing = await client.call("POST", f"/v1/sandboxes/{uuid4()}/browser", request)
    assert missing.status_code == 404


async def test_only_steps_inside_the_application_are_accepted() -> None:
    engine = FakeEngine()
    client = Runner(engine)
    created = spec(image="python312")
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    base = f"/v1/sandboxes/{created['sandbox_id']}/browser"
    opened = {"action": "open", "path": "/"}
    for steps in (
        [],
        [{"action": "snapshot"}],  # nothing is open yet
        [{"action": "open", "path": "https://example.com/"}],
        [{"action": "open", "path": "//example.com/x"}],
        [{"action": "open", "path": "/a b"}],
        [{"action": "open", "path": "/x\\y"}],
        [{"action": "open", "path": "javascript:alert(1)"}],
        [{"action": "open"}],
        [opened, {"action": "evaluate", "text": "document.cookie"}],
        [opened, {"action": "click"}],
        [opened, {"action": "click", "ref": "e1", "label": "Email"}],
        [opened, {"action": "click", "ref": "#submit"}],
        [opened, {"action": "click", "role": "button"}],  # a role needs its name
        [opened, {"action": "click", "ref": "e1", "text": "x"}],
        [opened, {"action": "fill", "ref": "e1"}],
        [opened, {"action": "fill", "ref": "e1", "text": "x", "file": "/etc/passwd"}],
        [opened, {"action": "screenshot", "path": "/tmp/x.png"}],
        [opened] * (MAX_STEPS + 1),
    ):
        refused = await client.call("POST", base, body(steps=steps))
        assert refused.status_code == 422, steps
    for bad in (
        body(out_dir="../../etc"),
        body(port=22),
        body(viewport="tv"),
        body(timeout_s=3600),
        body(login_path="https://example.com/login"),
    ):
        assert (await client.call("POST", base, bad)).status_code == 422, bad
    assert engine.once == []


def test_a_step_names_its_element_one_way() -> None:
    by_label = BrowserStep.model_validate({"action": "fill", "label": "Email", "text": ""})
    assert (by_label.label, by_label.text) == ("Email", "")
    assert BrowserStep.model_validate({"action": "click", "ref": "e12"}).ref == "e12"
    with pytest.raises(ValidationError):
        BrowserStep.model_validate({"action": "click", "label": "Email", "role": "textbox"})
    request = BrowserRequest.model_validate(body(steps=[{"action": "open", "path": "/"}]))
    assert (request.viewport, request.sign_in) == ("phone", True)


def script_namespace(tmp_path: Any) -> dict[str, Any]:
    """The script's own definitions, without running it (no browser here)."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # an escape the script's Python would misread
        code = compile(BROWSER_SCRIPT, "browser_script", "exec")
    namespace: dict[str, Any] = {"__name__": "aifp_browser_script"}
    argv = sys.argv
    sys.argv = ["-c", "8123", str(tmp_path), json.dumps({"viewport": "phone", "steps": []})]
    try:
        exec(code, namespace)  # the runner's own script
    finally:
        sys.argv = argv
    return namespace


def test_the_script_compiles_and_reads_its_arguments(tmp_path: Any) -> None:
    script = script_namespace(tmp_path)
    assert script["base"] == "http://127.0.0.1:8123"
    assert script["viewport"] == {"width": 390, "height": 844}
    assert script["channel"] is None
    # What the script can do is what it lists: no step evaluates, uploads or reads a file.
    assert "set_input_files" not in BROWSER_SCRIPT
    assert "accept_downloads=False" in BROWSER_SCRIPT
    assert 'context.route("**/*", guard)' in BROWSER_SCRIPT
    # The page's JavaScript keeps its regular expression through two layers of quoting.
    assert "replace(/\\s+/g" in script["OUTLINE"]


def test_the_outlines_lines_name_what_a_test_would_look_for(tmp_path: Any) -> None:
    line = script_namespace(tmp_path)["line"]
    assert line({"depth": 0, "role": "main", "name": ""}) == "- main"
    assert line({"depth": 1, "role": "heading", "name": "Orders", "level": 1}) == (
        '  - heading "Orders" [level=1]'
    )
    assert line({"depth": 2, "role": "button", "name": 'Say "hi"', "ref": "e3"}) == (
        '    - button "Say \\"hi\\"" [ref=e3]'
    )
    assert (
        line({"depth": 0, "role": "textbox", "name": "", "ref": "e4", "value": "", "required": 1})
        == '- textbox "" [ref=e4] [required] value=""'
    )
    assert line(
        {"depth": 0, "role": "checkbox", "name": "Paid", "ref": "e5", "checked": False}
    ) == ('- checkbox "Paid" [ref=e5] [unchecked]')
    select = {
        "depth": 0, "role": "combobox", "name": "Status", "ref": "e6", "value": "Open",
        "options": ["Open", "Closed"], "expanded": False,
    }  # fmt: skip
    assert line(select) == (
        '- combobox "Status" [ref=e6] [collapsed] value="Open" options="Open | Closed"'
    )
    assert line({"depth": 0, "role": "link", "name": "Orders", "ref": "e1", "url": "/orders"}) == (
        '- link "Orders" [ref=e1] url="/orders"'
    )
    assert line({"depth": 1, "role": "text", "name": "No orders yet"}) == (
        '  - text "No orders yet"'
    )
