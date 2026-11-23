"""``e2e_tests``: the project's end-to-end tests, one per user story, in a real browser, and the
phase's demo recorded from them.

The tests are ``e2e/test_*.py`` (the contract is the starter kit's ``e2e/README.md``): each names
its story (``STORY = "REQ-0003"``) and walks through its acceptance criteria with ``step(...)``.
The gate (:meth:`aifp.gates.runner.GateRunner._e2e_tests`) builds the web app, starts the backend
on a new migrated database serving that build (``FRONTEND_DIST``, one origin for the screens and
the API, as production has behind its proxy) with the administrator the tests sign in as, and runs
the runner's browser harness against it. Every test must pass; a failing one is a blocker that
names its story, the step that failed and why, so the debugging task fixes the code (or the test).
A failing test's blocker also names the stored screenshot of the screen it stopped on
(:func:`attach_shots`), at every checkpoint. A test whose steps all passed still fails when the
page threw an exception nothing caught or the application answered a request with 500 or above
while it ran (:func:`strict`): a person watching would not call that screen working. Console
messages alone never fail a test (a browser logs every expected 401 and 404 as an error).

The results are also the checkpoint's evidence for the requirements: :func:`test_report` turns
them into a test report whose cases name their story (and the acceptance criteria their steps
name), stored as a ``test_runs`` row of suite ``e2e`` with its ``test_results``, so that
``requirements_coverage`` counts a story proved in a browser as tested.

At a release's **final** checkpoint the harness also records: each test is one video clip (a
title card with the story, then the test at a person's pace with each step as a caption), and the
clips, the step screenshots and the results become the phase's demo (:func:`store_demo`), kept in
the object store under the run and shown on the Delivery page.

The debugging and testing agents run the same tests themselves with ``e2e.run``
(:meth:`aifp.gates.runner.GateRunner.e2e_for_tool`): all of them, or the files and test functions
they name. The harness runs every ``test_*`` function of every ``test_*.py`` file in the folder it
is given, so a narrower run gets a folder of its own (:func:`select`) with one small module per
chosen file that loads the real file from ``e2e/`` and re-exports only the chosen functions: the
tests run from their own files (their imports and ``__file__`` unchanged), and the runner needs no
new options.
"""

from __future__ import annotations

import ast
import json
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import UUID

from aifp.adapters.base import TestCase, TestReport
from aifp.core.ids import uuid7
from aifp.core.objectstore import ObjectStore, project_key

TESTS_DIR = "e2e"
ADMIN_EMAIL = "e2e-admin@example.test"
# Every story signs in: the sign-in rate limit must never be what fails a test.
RATE_LIMIT = "100000"
RATE_LIMIT_SCALE = "1000"
MAX_BLOCKERS = 10
MAX_RESULTS_BYTES = 4 * 1024 * 1024
DEMO_PARTS = ("demos",)
CONTENT_TYPES = {".webm": "video/webm", ".png": "image/png", ".json": "application/json"}
# A narrower run's folder of re-exporting modules (:func:`select`), removed after the run.
SELECTION_PREFIX = ".aifp-e2e-only-"
MAX_LISTED = 50  # names offered back when a file or a test does not exist
# Sideways scrolling on a phone below this many pixels is a rounding matter, not a layout fault.
MOBILE_OVERFLOW_PX = 8
FRAMEWORK = "playwright"  # test_runs.framework of the stored story results
# A requirement key as the tests name it: the module's STORY, and the start of a step's text.
_KEY = re.compile(r"^(?:REQ|US|AC)-[0-9]{3,5}(?:\.[0-9]{1,3})?")
MAX_KEYS = 20  # requirement keys kept per test


def has_tests(workdir: Path, tests_dir: str = TESTS_DIR) -> bool:
    folder = workdir / tests_dir
    return folder.is_dir() and any(folder.glob("test_*.py"))


class SelectionError(ValueError):
    """The files or tests asked for are not among the project's end-to-end tests; ``available``
    lists what there is, so the agent can ask again."""

    def __init__(self, message: str, *, available: list[str]) -> None:
        super().__init__(message)
        self.message = message
        self.available = available[:MAX_LISTED]


@dataclass(frozen=True, slots=True)
class Selection:
    """What the harness runs: ``tests_dir`` is ``e2e`` itself for every test, or a folder of
    re-exporting modules; ``sources`` maps each module's file name there to the test file it
    runs (``e2e/test_req_0003.py``), to name the real file in the results."""

    tests_dir: str = TESTS_DIR
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def narrowed(self) -> bool:
        return self.tests_dir != TESTS_DIR

    def source_of(self, file: str) -> str:
        """The project's test file for a ``file`` the harness reported."""
        return self.sources.get(PurePosixPath(file.replace("\\", "/")).name, file)


_WRAPPER = '''"""Runs some tests of {source} for the platform's e2e.run."""
import importlib.util as _util
import sys as _sys

_spec = _util.spec_from_file_location({module!r}, {source!r})
_source = _util.module_from_spec(_spec)
_sys.modules[_spec.name] = _source
_spec.loader.exec_module(_source)
__doc__ = _source.__doc__
STORY = getattr(_source, "STORY", "")
{exports}
'''
_EVERY_TEST = "globals().update({k: v for k, v in vars(_source).items() if k[:5] == 'test_'})"


def file_name(value: str) -> str:
    """``e2e/test_req_0003.py``, ``./e2e/test_req_0003.py``, ``test_req_0003.py`` and
    ``test_req_0003`` all name ``test_req_0003.py``."""
    name = PurePosixPath(value.strip().replace("\\", "/")).name
    return name if name.endswith(".py") else f"{name}.py"


def test_names(path: Path) -> list[str] | None:
    """The ``test_*`` functions a test file defines at its top level, in order; None when the
    file does not parse (the harness then reports why it does not load)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
    except (SyntaxError, UnicodeDecodeError, OSError):
        return None
    return [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]


def select(workdir: Path, files: list[str], tests: list[str]) -> Selection:
    """The harness's folder for the chosen ``files`` (all of them when empty) and test
    functions (every one when empty); writes the re-exporting modules when the run is narrower
    than every test. Raises :class:`SelectionError` for a file or a test that does not exist."""
    folder = workdir / TESTS_DIR
    available = sorted(p.name for p in folder.glob("test_*.py")) if folder.is_dir() else []
    if not available:
        raise SelectionError(
            f"the project has no end-to-end tests ({TESTS_DIR}/test_*.py)", available=[]
        )
    if not files and not tests:
        return Selection()
    names = list(dict.fromkeys(file_name(f) for f in files)) or available
    missing = [n for n in names if n not in available]
    if missing:
        raise SelectionError(
            "no such end-to-end test file: " + ", ".join(f"{TESTS_DIR}/{n}" for n in missing),
            available=[f"{TESTS_DIR}/{n}" for n in available],
        )
    wanted = list(dict.fromkeys(tests))
    chosen: dict[str, list[str] | None] = {}
    found: set[str] = set()
    defined: dict[str, list[str]] = {}
    opaque = False  # a named file that does not parse: its tests cannot be looked up
    for name in names:
        functions = test_names(folder / name)
        if not wanted:
            chosen[name] = None
        elif functions is None:
            if files:  # named explicitly: run it, and the harness says why it does not load
                chosen[name] = None
                opaque = True
        else:
            defined[name] = functions
            picked = [f for f in functions if f in wanted]
            found.update(picked)
            if picked:
                chosen[name] = picked
    unknown = [t for t in wanted if t not in found]
    if unknown and not opaque:
        raise SelectionError(
            "no such end-to-end test: " + ", ".join(unknown),
            available=[f"{TESTS_DIR}/{n}::{t}" for n, ts in defined.items() for t in ts],
        )
    relative = f"{SELECTION_PREFIX}{uuid7().hex}"
    target = workdir / relative
    target.mkdir()
    sources: dict[str, str] = {}
    for n, (name, only) in enumerate(chosen.items()):
        source = f"{TESTS_DIR}/{name}"
        lines = [f"{t} = _source.{t}" for t in only] if only is not None else [_EVERY_TEST]
        exports = "\n".join(lines)
        text = _WRAPPER.format(source=source, module=f"aifp_e2e_only_{n:03d}", exports=exports)
        (target / name).write_text(text, encoding="utf-8")
        sources[name] = source
    return Selection(relative, sources)


def admin() -> tuple[str, str]:
    """The administrator the application is started with for the tests: a new password each run,
    for an account on a database that exists only for the run."""
    return ADMIN_EMAIL, f"E2e-{secrets.token_urlsafe(18)}"


def read_results(folder: Path) -> list[dict[str, Any]] | None:
    """The harness's ``results.json``; None when it did not finish."""
    path = folder / "results.json"
    if not path.is_file() or path.stat().st_size > MAX_RESULTS_BYTES:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return strict([r for r in data if isinstance(r, dict)]) if isinstance(data, list) else None


def _noted(result: dict[str, Any], key: str) -> list[str]:
    found = result.get(key)
    return [str(x) for x in found][:5] if isinstance(found, list) else []


def strict(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The results with every test that passed its steps on a broken screen turned into a
    failure that says what broke; ``unclean`` marks them (their steps are all ok, so the
    reason is in ``error``). Everything that reads the results sees the same verdict: the gate,
    the agents' ``e2e.run`` and the recorded demo."""
    out: list[dict[str, Any]] = []
    for result in results:
        if result.get("status") == "pass":
            thrown, answered = _noted(result, "page_errors"), _noted(result, "server_errors")
            if thrown or answered:
                reasons = [
                    *(
                        ["the page threw an error nothing caught: " + "; ".join(thrown)]
                        if thrown
                        else []
                    ),
                    *(["the application answered " + "; ".join(answered)] if answered else []),
                ]
                result = {
                    **result,
                    "status": "fail",
                    "unclean": True,
                    "error": ("every step passed, but " + " and ".join(reasons))[:1500],
                }
        out.append(result)
    return out


def _failed_step(result: dict[str, Any]) -> str | None:
    for step in result.get("steps") or []:
        if isinstance(step, dict) and step.get("ok") is False:
            return str(step.get("text") or "")
    return None


def judge(
    results: list[dict[str, Any]],
) -> tuple[Literal["pass", "fail", "not_run"], list[dict[str, Any]], dict[str, Any]]:
    """The gate's status, blockers and metrics from the harness's results."""
    failed = [r for r in results if r.get("status") != "pass"]
    blockers: list[dict[str, Any]] = []
    for n, result in enumerate(failed[:MAX_BLOCKERS], start=1):
        story = str(result.get("story") or "")
        name = str(result.get("test") or result.get("title") or "")
        step = _failed_step(result)
        where = f" at step '{step}'" if step else ""
        error = str(result.get("error") or "failed")
        console = [str(c) for c in result.get("console_errors") or []][:5]
        blockers.append(
            {
                "id": f"e2e-{n}",
                "severity": "error",
                "summary": f"{story + ' ' if story else ''}{name}{where}: {error}"[:300],
                "excerpt": "\n".join(
                    [
                        str(result.get("trace") or error)[-1600:],
                        *([f"Browser console errors: {'; '.join(console)}"] if console else []),
                    ]
                )[:2000],
                "file": str(result.get("file") or TESTS_DIR),
            }
        )
    metrics: dict[str, Any] = {
        "tests": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "stories": sorted({str(r.get("story")) for r in results if r.get("story")}),
    }
    # A story is verified when every test of it passed; one failing test leaves it open.
    failing = sorted({str(r.get("story")) for r in failed if r.get("story")})
    if failing:
        metrics["failing_stories"] = failing
    unclean = sum(1 for r in failed if r.get("unclean"))
    if unclean:
        metrics["unclean"] = unclean
    # Reported, never a failure: one measurement of each test's last screen is a hint for the
    # design review, not proof of a broken layout.
    wide = [
        {
            "test": str(r.get("test") or ""),
            "story": str(r.get("story") or ""),
            "px": int(r["mobile_overflow_px"]),
        }
        for r in results
        if isinstance(r.get("mobile_overflow_px"), int)
        and r["mobile_overflow_px"] > MOBILE_OVERFLOW_PX
    ]
    if wide:
        metrics["mobile_overflow"] = wide[:MAX_LISTED]
    if not results:
        return "not_run", [], metrics
    return ("fail" if failed else "pass"), blockers, metrics


def last_shot(result: dict[str, Any]) -> str | None:
    """The screenshot a test ended on (where a failing one stopped): the one that ends its last
    step, or the test's own when it had no step. None when the harness could not take it."""
    steps = [s for s in result.get("steps") or [] if isinstance(s, dict)]
    name = steps[-1].get("shot") if steps else result.get("shot")
    return name if isinstance(name, str) else None


def attach_shots(
    results: list[dict[str, Any]], blockers: list[dict[str, Any]], kept: dict[str, str]
) -> dict[str, str]:
    """Name, in each of :func:`judge`'s ``blockers``, the stored screenshot of the failing test
    it describes (``kept``: screenshot name -> object key), as ``screenshot``. Returns the
    screenshots by test (``file::test`` -> key) for the gate's metrics."""
    failed = [r for r in results if r.get("status") != "pass"][:MAX_BLOCKERS]
    by_test: dict[str, str] = {}
    for result, blocker in zip(failed, blockers, strict=False):
        key = kept.get(last_shot(result) or "")
        if key is None:
            continue
        blocker["screenshot"] = key
        by_test[test_id(result)] = key
    return by_test


def test_id(result: dict[str, Any]) -> str:
    """A story test's id in ``test_results``: ``e2e/test_req_0003.py::test_place_an_order``; the
    file alone for one that did not load."""
    file = str(result.get("file") or TESTS_DIR).replace("\\", "/")
    name = result.get("test")
    return f"{file}::{name}"[:500] if name else file[:500]


def requirement_keys(result: dict[str, Any]) -> list[str]:
    """The requirements a story test verifies: its story, and each acceptance criterion a step
    names at its start (``step("AC-0003.1 The order is listed")``)."""
    keys: list[str] = []
    story = _KEY.fullmatch(str(result.get("story") or "").strip())
    if story is not None:
        keys.append(story.group(0))
    for step in result.get("steps") or []:
        named = _KEY.match(str(step.get("text") or "")) if isinstance(step, dict) else None
        if named is not None and named.group(0) not in keys:
            keys.append(named.group(0))
    return keys[:MAX_KEYS]


def test_report(results: list[dict[str, Any]]) -> tuple[TestReport, dict[str, list[str]]]:
    """The harness's (strict) results as a test report, and each test's requirement keys by
    test id: what the gate stores as the checkpoint's ``e2e`` test run. A test that failed, or
    passed on a broken screen, is ``failed``; a file that did not load is an ``error``."""
    cases: list[TestCase] = []
    keys: dict[str, list[str]] = {}
    for result in results:
        status = str(result.get("status") or "fail")
        tid = test_id(result)
        if tid in keys or any(c.test_id == tid for c in cases):
            continue  # one row per test: the first result stands
        duration = result.get("duration_ms")
        cases.append(
            TestCase(
                test_id=tid,
                name=str(result.get("test") or result.get("title") or tid)[:500],
                file_path=str(result.get("file") or "")[:1024] or None,
                status="passed" if status == "pass" else "error" if status == "error" else "failed",
                duration_ms=int(duration) if isinstance(duration, int | float) else None,
                failure_message=None
                if status == "pass"
                else str(result.get("error") or "failed")[:4096],
            )
        )
        found = requirement_keys(result)
        if found:
            keys[tid] = found
    statuses = [c.status for c in cases]
    durations = [c.duration_ms for c in cases if c.duration_ms is not None]
    report = TestReport(
        total=len(cases),
        passed=statuses.count("passed"),
        failed=statuses.count("failed"),
        skipped=0,
        errored=statuses.count("error"),
        duration_ms=sum(durations) if durations else None,
        cases=tuple(cases),
    )
    return report, keys


def demo_key(org_id: UUID, project_id: UUID, run_id: UUID, name: str) -> str:
    return project_key(org_id, project_id, *DEMO_PARTS, str(run_id), name)


async def store_demo(
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    run_id: UUID,
    folder: Path,
    results: list[dict[str, Any]],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Keep the recorded demo: every clip and screenshot the results name, and a manifest with the
    results and ``meta`` (the commit, when it was recorded). Returns the manifest."""
    names: set[str] = set()
    for result in results:
        if isinstance(result.get("video"), str):
            names.add(result["video"])
        names.update(
            str(s["shot"])
            for s in result.get("steps") or []
            if isinstance(s, dict) and isinstance(s.get("shot"), str)
        )
        if isinstance(result.get("shot"), str):
            names.add(result["shot"])
    for name in sorted(names):
        path = folder / name
        if path.parent != folder or not path.is_file():
            continue
        await store.put_file(
            demo_key(org_id, project_id, run_id, name),
            path,
            content_type=CONTENT_TYPES.get(path.suffix, "application/octet-stream"),
        )
    manifest = {**meta, "run_id": str(run_id), "tests": results}
    target = folder / "manifest.json"
    target.write_text(json.dumps(manifest), encoding="utf-8")
    await store.put_file(
        demo_key(org_id, project_id, run_id, "manifest.json"),
        target,
        content_type="application/json",
    )
    return manifest


async def stored_demo(
    store: ObjectStore, org_id: UUID, project_id: UUID, run_id: UUID
) -> dict[str, Any] | None:
    """The demo recorded for a run, or None."""
    key = demo_key(org_id, project_id, run_id, "manifest.json")
    if not await store.exists(key):
        return None
    try:
        data = json.loads(await store.read_head(key, MAX_RESULTS_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
