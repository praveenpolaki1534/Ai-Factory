"""``e2e_tests``: the project's end-to-end tests, one per user story, in a real browser, and the
phase's demo recorded from them.

The tests are ``e2e/test_*.py`` (the contract is the starter kit's ``e2e/README.md``): each names
its story (``STORY = "REQ-0003"``) and walks through its acceptance criteria with ``step(...)``.
The gate (:meth:`aifp.gates.runner.GateRunner._e2e_tests`) builds the web app, starts the backend
on a new migrated database serving that build (``FRONTEND_DIST``, one origin for the screens and
the API, as production has behind its proxy) with the administrator the tests sign in as, and runs
the runner's browser harness against it. Every test must pass; a failing one is a blocker that
names its story, the step that failed and why, so the debugging task fixes the code (or the test).

At a release's **final** checkpoint the harness also records: each test is one video clip (a
title card with the story, then the test at a person's pace with each step as a caption), and the
clips, the step screenshots and the results become the phase's demo (:func:`store_demo`), kept in
the object store under the run and shown on the Delivery page.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from aifp.core.objectstore import ObjectStore, project_key

TESTS_DIR = "e2e"
ADMIN_EMAIL = "e2e-admin@example.test"
# Every story signs in: the sign-in rate limit must never be what fails a test.
RATE_LIMIT = "100000"
MAX_BLOCKERS = 10
MAX_RESULTS_BYTES = 4 * 1024 * 1024
DEMO_PARTS = ("demos",)
CONTENT_TYPES = {".webm": "video/webm", ".png": "image/png", ".json": "application/json"}


def has_tests(workdir: Path) -> bool:
    folder = workdir / TESTS_DIR
    return folder.is_dir() and any(folder.glob("test_*.py"))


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
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else None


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
    metrics = {
        "tests": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "stories": sorted({str(r.get("story")) for r in results if r.get("story")}),
    }
    if not results:
        return "not_run", [], metrics
    return ("fail" if failed else "pass"), blockers, metrics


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
