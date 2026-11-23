"""``e2e.run`` (aifp.tools.e2e_tools, aifp.gates.e2e.select): its arguments, the selection of
tests the harness runs, the bounded result the agent gets, and the tool errors a run that cannot
start returns. The browser run itself is ``tests/integration/test_e2e_run_tool.py``."""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aifp.agents.definitions import load_definitions
from aifp.gates import e2e
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.service import SandboxRef
from aifp.tools import e2e_tools
from aifp.tools.exec_tools import ExecAccess
from aifp.tools.gateway import ToolCall, ToolContext, ToolGateway
from aifp.tools.specs import EXEC_TOOLS, TOOLS, E2eRunIn
from aifp.workspace.files import FileOpError

ORDER = '''"""REQ-0003 Place an order"""
STORY = "REQ-0003"
HERE = __file__


def test_place_an_order(page, app, step):
    step("AC-0003.1 In the cart")


def test_list_orders(step):
    step("AC-0003.3 The orders are listed")


def helper():
    return 1
'''
SIGN_IN = '"""REQ-0001 Sign in"""\nSTORY = "REQ-0001"\n\n\ndef test_sign_in(step):\n    pass\n'
FAILED = {
    "file": "e2e/test_req_0003.py",
    "test": "test_place_an_order",
    "story": "REQ-0003",
    "status": "fail",
    "error": "AssertionError: Locator expected to be visible: get_by_text('Order placed')",
    "trace": "Traceback (most recent call last):\n" + "x" * 5000 + "\nAssertionError: boom",
    "console_errors": ["Failed to load resource: 500"] * 8,
    "steps": [
        {"text": "AC-0003.1 In the cart", "ok": True, "shot": "001-01.png"},
        {"text": "AC-0003.2 The order is placed", "ok": False, "shot": "001-02.png"},
    ],
    "duration_ms": 9000,
}
PASSED = {
    "file": "e2e/test_req_0001.py",
    "test": "test_sign_in",
    "story": "REQ-0001",
    "status": "pass",
    "error": None,
    "steps": [{"text": "AC-0001.1 Signed in", "ok": True, "shot": "002-01.png"}],
    "duration_ms": 2000,
}


# --- arguments ------------------------------------------------------------------------------


def test_the_arguments_name_test_files_and_functions_only() -> None:
    parsed = E2eRunIn.model_validate({})
    assert (parsed.files, parsed.tests, parsed.timeout_s) == ([], [], 600)
    ok = E2eRunIn.model_validate(
        {
            "files": ["e2e/test_req_0003.py", "test_req_0001", "./e2e/test_x.py"],
            "tests": ["test_place_an_order"],
            "timeout_s": 120,
        }
    )
    assert ok.files[0] == "e2e/test_req_0003.py"
    for bad in (
        {"files": ["../e2e/test_x.py"]},
        {"files": ["e2e/sub/test_x.py"]},  # the harness runs the folder's own files only
        {"files": ["e2e/helpers.py"]},
        {"files": ["/abs/e2e/test_x.py"]},
        {"tests": ["place_an_order"]},
        {"tests": ["test_x; rm -rf /"]},
        {"timeout_s": 30},
        {"timeout_s": 5000},
        {"files": [f"e2e/test_{n}.py" for n in range(21)]},
        {"stories": ["REQ-0001"]},  # extra fields are refused
    ):
        with pytest.raises(ValidationError):
            E2eRunIn.model_validate(bad)


def test_the_tool_is_an_exec_tool_of_the_debugger_and_the_test_engineer() -> None:
    assert "e2e.run" in EXEC_TOOLS  # never offered on the local, unisolated backend
    assert TOOLS["e2e.run"].max_calls == 10
    definitions = load_definitions()
    for role in ("debugging", "testing"):
        assert "e2e.run" in definitions[role].tools, role
    # e2e.run arrived with debugging v5 and testing v6; later versions keep it.
    assert definitions["debugging"].version >= 5
    assert definitions["testing"].version >= 6
    assert "e2e.run" not in definitions["backend_dev"].tools


async def test_the_gateway_validates_and_refuses_without_a_sandbox(tmp_path: Path) -> None:
    gateway = ToolGateway()
    ctx = ToolContext(
        workspace=SimpleNamespace(),  # type: ignore[arg-type]
        worktree=SimpleNamespace(path=tmp_path, base_commit="0" * 40),  # type: ignore[arg-type]
        org_id=uuid4(),
        project_id=uuid4(),
        run_no=1,
        task_id=uuid4(),
        role="debugging",
        allowed_tools=frozenset({"e2e.run"}),
    )
    bad = await gateway.call(ctx, ToolCall("1", "e2e.run", {"tests": ["nope"]}))
    assert (bad.is_error, bad.error_code) == (True, "invalid_input")
    none = await gateway.call(ctx, ToolCall("2", "e2e.run", {}))
    assert (none.is_error, none.error_code) == (True, "unavailable")
    ctx.allowed_tools = frozenset()
    denied = await gateway.call(ctx, ToolCall("3", "e2e.run", {}))
    assert denied.error_code == "permission_denied"


# --- the selection ----------------------------------------------------------------------------


def project(tmp_path: Path) -> Path:
    (tmp_path / "e2e").mkdir()
    (tmp_path / "e2e" / "test_req_0003.py").write_text(ORDER, encoding="utf-8")
    (tmp_path / "e2e" / "test_req_0001.py").write_text(SIGN_IN, encoding="utf-8")
    (tmp_path / "e2e" / "README.md").write_text("contract", encoding="utf-8")
    return tmp_path


def load(path: Path, n: int) -> Any:
    """As the runner's harness loads a test file."""
    spec = importlib.util.spec_from_file_location(f"aifp_e2e_{n:03d}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def harness_view(root: Path, tests_dir: str) -> list[tuple[str, str, str, list[str]]]:
    """(file, story, title, tests) of each file, as the harness sees them from ``root``."""
    seen = []
    for n, path in enumerate(sorted((root / tests_dir).glob("test_*.py"))):
        module = load(path, n)
        tests = [k for k, v in vars(module).items() if k.startswith("test_")
                 and inspect.isfunction(v)]  # fmt: skip
        title = (module.__doc__ or "").strip().splitlines()[0]
        seen.append((path.name, module.STORY, title, tests))
    return seen


def test_every_test_runs_from_the_folder_itself(tmp_path: Path) -> None:
    root = project(tmp_path)
    selection = e2e.select(root, [], [])
    assert (selection.tests_dir, selection.narrowed) == ("e2e", False)
    assert not list(root.glob(e2e.SELECTION_PREFIX + "*"))  # nothing written


def test_a_narrower_run_re_exports_only_the_chosen_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = project(tmp_path)
    selection = e2e.select(root, ["e2e/test_req_0003.py"], ["test_place_an_order"])
    assert selection.narrowed
    assert selection.tests_dir.startswith(e2e.SELECTION_PREFIX)
    assert selection.sources == {"test_req_0003.py": "e2e/test_req_0003.py"}
    # The harness runs with the workspace as its directory: the module loads the real file.
    monkeypatch.chdir(root)
    [(name, story, title, tests)] = harness_view(root, selection.tests_dir)
    assert (name, story, title, tests) == (
        "test_req_0003.py", "REQ-0003", "REQ-0003 Place an order", ["test_place_an_order"],
    )  # fmt: skip
    module = load(root / selection.tests_dir / "test_req_0003.py", 7)
    # The test runs from its own file: its __file__ and module are the project's.
    assert Path(module.test_place_an_order.__globals__["HERE"]).name == "test_req_0003.py"
    assert selection.source_of(f"{selection.tests_dir}/test_req_0003.py") == (
        "e2e/test_req_0003.py"
    )
    assert selection.source_of("e2e/test_other.py") == "e2e/test_other.py"

    # Names only: every file that has them; a file only: all of its tests.
    by_name = e2e.select(root, [], ["test_sign_in", "test_list_orders"])
    assert [(n, t) for n, _, _, t in harness_view(root, by_name.tests_dir)] == [
        ("test_req_0001.py", ["test_sign_in"]),
        ("test_req_0003.py", ["test_list_orders"]),
    ]
    whole = e2e.select(root, ["test_req_0003"], [])
    assert [t for *_, t in harness_view(root, whole.tests_dir)] == [
        ["test_place_an_order", "test_list_orders"]
    ]


def test_a_file_or_a_test_that_does_not_exist_is_refused_with_what_does(tmp_path: Path) -> None:
    root = project(tmp_path)
    with pytest.raises(
        e2e.SelectionError, match=r"no such end-to-end test file: e2e/test_x\.py"
    ) as f:
        e2e.select(root, ["e2e/test_x.py"], [])
    assert f.value.available == ["e2e/test_req_0001.py", "e2e/test_req_0003.py"]
    with pytest.raises(e2e.SelectionError, match="no such end-to-end test: test_nope") as t:
        e2e.select(root, ["e2e/test_req_0003.py"], ["test_place_an_order", "test_nope"])
    assert t.value.available == [
        "e2e/test_req_0003.py::test_place_an_order",
        "e2e/test_req_0003.py::test_list_orders",
    ]
    assert not list(root.glob(e2e.SELECTION_PREFIX + "*"))
    with pytest.raises(e2e.SelectionError, match="has no end-to-end tests"):
        e2e.select(tmp_path / "empty", [], [])


def test_a_file_that_does_not_parse_still_runs_when_named(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "e2e" / "test_broken.py").write_text("def test_x(:\n", encoding="utf-8")
    assert e2e.test_names(root / "e2e" / "test_broken.py") is None
    named = e2e.select(root, ["e2e/test_broken.py"], ["test_x"])
    assert named.sources == {"test_broken.py": "e2e/test_broken.py"}
    # Found by name only: it is not among the files that define the test.
    with pytest.raises(e2e.SelectionError):
        e2e.select(root, [], ["test_x"])


# --- the result -----------------------------------------------------------------------------


def test_the_result_puts_failures_first_and_bounds_them() -> None:
    answer = {
        "results": [PASSED, FAILED],
        "shots": {"001-02.png": "objects/o/p/e2e-runs/r/001-02.png"},
        "exec_refs": ["e1", "e2"],
        "duration_ms": 61000,
        "server_log": "\n".join(f"INFO line {i}" for i in range(100))
        + "\nERROR POST /api/orders 500",
    }
    out = e2e_tools.summarize(answer)
    assert (out["status"], out["tests_run"], out["passed"], out["failed"]) == ("failed", 2, 1, 1)
    failing, passing = out["tests"]
    assert failing["test"] == "test_place_an_order"
    assert failing["failed_step"] == "AC-0003.2 The order is placed"
    assert failing["error"].startswith("AssertionError: Locator expected to be visible")
    assert len(failing["excerpt"]) == e2e_tools.EXCERPT_CHARS
    assert failing["excerpt"].endswith("AssertionError: boom")
    assert len(failing["console_errors"]) == e2e_tools.MAX_CONSOLE
    assert failing["screenshot"] == "objects/o/p/e2e-runs/r/001-02.png"
    assert passing == {
        "file": "e2e/test_req_0001.py", "test": "test_sign_in", "story": "REQ-0001",
        "status": "pass",
    }  # fmt: skip
    assert out["server_log"].endswith("ERROR POST /api/orders 500")
    assert len(out["server_log"].splitlines()) == e2e_tools.LOG_LINES
    assert out["exec_refs"] == ["e1", "e2"]

    # All passing: no log, nothing to explain. Many tests: counted, not all listed.
    many = [dict(PASSED, test=f"test_{n}") for n in range(60)]
    passed = e2e_tools.summarize({"results": many, "server_log": "INFO ok"})
    assert passed["status"] == "passed"
    assert len(passed["tests"]) == e2e_tools.MAX_LISTED
    assert passed["not_listed"] == 20
    assert "server_log" not in passed
    # Only the first failures in full; a screenshot not kept is named as the harness named it.
    failures = [dict(FAILED, test=f"test_{n}") for n in range(12)]
    bounded = e2e_tools.summarize({"results": failures})
    assert sum("error" in t for t in bounded["tests"]) == e2e_tools.MAX_FAILURES
    assert bounded["tests"][0]["screenshot"] == "001-02.png"


def test_a_run_that_did_not_run_is_a_tool_error_with_its_reason() -> None:
    with pytest.raises(FileOpError) as missing:
        e2e_tools.summarize(
            {"error": "not_found", "message": "no such end-to-end test: test_x", "available": ["a"]}
        )
    assert (missing.value.code, missing.value.details) == ("not_found", {"available": ["a"]})

    build = {
        "results": None,
        "reason": "the web app did not build: src/App.tsx(3,1): error TS1005",
        "problems": [{"summary": "the web app did not build: TS1005", "excerpt": "e" * 3000}],
        "infrastructure": False,
        "exec_refs": ["b1"],
        "server_log": "",
    }
    with pytest.raises(FileOpError) as code:
        e2e_tools.summarize(build, [{"command": ["npm", "ci"], "exit_code": 1}])
    assert code.value.code == "not_run"
    assert "did not build" in code.value.message
    [problem] = code.value.details["problems"]
    assert len(problem["excerpt"]) == e2e_tools.EXCERPT_CHARS
    assert code.value.details["dependency_install_failed"][0]["exit_code"] == 1

    browser: dict[str, Any] = {
        "results": None,
        "reason": "no browser",
        "problems": [],
        "infrastructure": True,
    }
    with pytest.raises(FileOpError) as infra:
        e2e_tools.summarize(browser)
    assert infra.value.code == "unavailable"


# --- running it -----------------------------------------------------------------------------


class FakeSandboxes:
    """What ExecAccess needs of the SandboxService: a sandbox, and a client without egress."""

    def __init__(self, workdir: Path) -> None:
        self.client = SimpleNamespace(egress=False)
        self.opened = 0
        self.workdir = workdir

    async def open(self, **_: Any) -> SandboxRef:
        self.opened += 1
        return SandboxRef(uuid4(), uuid4(), uuid4(), None, None, self.workdir)


def access(tmp_path: Path, browser: Any) -> ExecAccess:
    return ExecAccess(
        sandboxes=FakeSandboxes(tmp_path),  # type: ignore[arg-type]
        store=None,
        organization_id=uuid4(),
        project_id=uuid4(),
        run_id=None,
        task_id=uuid4(),
        agent_execution_id=uuid4(),
        workdir=tmp_path,
        e2e=browser,
    )


async def test_run_passes_the_selection_and_never_crashes(tmp_path: Path) -> None:
    asked: list[dict[str, Any]] = []

    async def browser(ref: SandboxRef, **kwargs: Any) -> dict[str, Any]:
        asked.append(kwargs)
        return {"results": [PASSED]}

    tool = access(tmp_path, browser)
    out = await e2e_tools.run(tool, {"files": ["e2e/test_req_0001.py"], "tests": [],
                                     "timeout_s": 300})  # fmt: skip
    assert out["status"] == "passed"
    assert asked == [{"files": ["e2e/test_req_0001.py"], "tests": [], "timeout_s": 300,
                      "agent_execution_id": tool.agent_execution_id}]  # fmt: skip
    await e2e_tools.run(tool, {"timeout_s": 300})
    assert tool.sandboxes.opened == 1  # type: ignore[attr-defined] # the attempt's one sandbox

    async def busy(ref: SandboxRef, **kwargs: Any) -> dict[str, Any]:
        raise SandboxUnavailableError("the organization already has 2 sandboxes running")

    async def broken(ref: SandboxRef, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("sandbox-runner refused POST /v1/sandboxes/x/e2e: 409 busy")

    for fails, words in ((busy, "already has 2 sandboxes"), (broken, "RuntimeError: sandbox")):
        with pytest.raises(FileOpError) as error:
            await e2e_tools.run(access(tmp_path, fails), {"timeout_s": 300})
        assert error.value.code == "unavailable"
        assert words in error.value.message
    with pytest.raises(FileOpError) as missing:
        await e2e_tools.run(access(tmp_path, None), {"timeout_s": 300})
    assert missing.value.code == "unavailable"
