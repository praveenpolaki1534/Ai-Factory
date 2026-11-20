"""``e2e.run``: the project's end-to-end tests in a browser, run by the agent itself.

A failing ``e2e_tests`` checkpoint hands the code to a debugging task, which used to fix it
blind: it could not run the failing story, so it could neither reproduce the failure nor confirm
its fix. ``e2e.run`` runs the task worktree's ``e2e/test_*.py`` exactly as the gate does
(:meth:`aifp.gates.runner.GateRunner.e2e_for_tool`: the web app built, the backend started on a
new migrated database serving it, the runner's browser harness), all of them or the files and
test functions the agent names, in the attempt's own sandbox (:class:`ExecAccess`: one quota
slot, the dependencies installed as for ``exec.run``).

Like ``exec.*`` it is offered only on an isolated sandbox. The result is bounded
(:func:`summarize`): per test its status and, for a failing one, the step it stopped at, the error
with the end of its traceback, the browser's console errors and a screenshot reference, then the
end of the backend's log when something failed. A run that cannot start is a tool error with its
reason (``unavailable`` when the platform's sandbox or browser is the trouble, ``not_run`` when
the code is: the build, the migrations or the backend's start failed), never a crash.
"""

from __future__ import annotations

from typing import Any

from aifp.core.logging import get_logger
from aifp.sandbox.client import SandboxUnavailableError
from aifp.tools.exec_tools import ExecAccess
from aifp.workspace.files import FileOpError

log = get_logger(__name__)

MAX_LISTED = 40  # tests listed in a result; the counts cover every test
MAX_FAILURES = 10  # failing tests described in full
ERROR_CHARS = 600
EXCERPT_CHARS = 1500
MAX_CONSOLE = 5
CONSOLE_CHARS = 300
LOG_LINES = 40
LOG_CHARS = 3000
MAX_PROBLEMS = 5


def _failed_step(result: dict[str, Any]) -> str | None:
    for step in result.get("steps") or []:
        if isinstance(step, dict) and step.get("ok") is False:
            return str(step.get("text") or "")
    return None


def _shot(result: dict[str, Any], shots: dict[str, str]) -> str | None:
    """The stored screenshot where a failing test stopped (its object key), else the name the
    harness gave it, else None."""
    steps = [s for s in result.get("steps") or [] if isinstance(s, dict)]
    name = steps[-1].get("shot") if steps else result.get("shot")
    if not isinstance(name, str):
        return None
    return shots.get(name, name)


def _log_tail(text: str) -> str:
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    return "\n".join(lines[-LOG_LINES:])[-LOG_CHARS:]


def describe(result: dict[str, Any], shots: dict[str, str], *, full: bool) -> dict[str, Any]:
    """One test of the harness's results as the agent sees it: who it is and its status; for a
    failing one (``full``) where and why it failed."""
    entry: dict[str, Any] = {
        "file": str(result.get("file") or ""),
        "test": result.get("test"),
        "story": str(result.get("story") or ""),
        "status": "pass" if result.get("status") == "pass" else str(result.get("status") or "fail"),
    }
    if entry["status"] == "pass" or not full:
        return entry
    error = str(result.get("error") or "failed")
    trace = str(result.get("trace") or "")
    console = [str(c)[:CONSOLE_CHARS] for c in result.get("console_errors") or []]
    entry.update(
        failed_step=_failed_step(result),
        error=error[:ERROR_CHARS],
        excerpt=trace[-EXCERPT_CHARS:] if trace else None,
        console_errors=console[:MAX_CONSOLE],
        screenshot=_shot(result, shots),
        duration_ms=result.get("duration_ms"),
    )
    return entry


def summarize(
    answer: dict[str, Any], install_failures: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """The tool's result from :class:`~aifp.tools.exec_tools.BrowserRun`'s answer, bounded:
    failing tests first and in full (up to :data:`MAX_FAILURES`), then the others by name; the
    end of the backend's log when something failed. Raises :class:`FileOpError` when no test ran:
    ``not_found`` for a file or test that does not exist (with what does), ``unavailable`` for
    the platform's trouble, ``not_run`` for the code's."""
    if answer.get("error"):
        raise FileOpError(
            str(answer["error"]),
            str(answer.get("message") or "the tests could not be selected"),
            {"available": list(answer.get("available") or [])},
        )
    extra: dict[str, Any] = {}
    if install_failures:
        extra["dependency_install_failed"] = install_failures
    results = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    exec_refs = [str(e) for e in answer.get("exec_refs") or []]
    server_log = _log_tail(str(answer.get("server_log") or ""))
    if not results:
        problems = [
            {
                "summary": str(p.get("summary") or "")[:300],
                **({"excerpt": str(p["excerpt"])[-EXCERPT_CHARS:]} if p.get("excerpt") else {}),
            }
            for p in answer.get("problems") or []
            if isinstance(p, dict)
        ][:MAX_PROBLEMS]
        reason = str(answer.get("reason") or "no end-to-end test ran")
        details: dict[str, Any] = {"exec_refs": exec_refs, **extra}
        if problems:
            details["problems"] = problems
        if server_log:
            details["server_log"] = server_log
        code = "unavailable" if answer.get("infrastructure") else "not_run"
        raise FileOpError(code, f"the end-to-end tests did not run: {reason}"[:800], details)
    shots = {str(k): str(v) for k, v in (answer.get("shots") or {}).items()}
    failing = [r for r in results if r.get("status") != "pass"]
    passing = [r for r in results if r.get("status") == "pass"]
    listed = [describe(r, shots, full=n < MAX_FAILURES) for n, r in enumerate(failing)] + [
        describe(r, shots, full=False) for r in passing
    ]
    out: dict[str, Any] = {
        "status": "failed" if failing else "passed",
        "tests_run": len(results),
        "passed": len(passing),
        "failed": len(failing),
        "tests": listed[:MAX_LISTED],
        **extra,
        "exec_refs": exec_refs,
        "duration_ms": answer.get("duration_ms"),
    }
    if len(listed) > MAX_LISTED:
        out["not_listed"] = len(listed) - MAX_LISTED
    if failing and server_log:
        out["server_log"] = server_log
    return out


async def run(access: ExecAccess, data: dict[str, Any]) -> dict[str, Any]:
    """Run the chosen end-to-end tests in the attempt's sandbox; see the module docstring."""
    if access.e2e is None:
        raise FileOpError("unavailable", "end-to-end tests cannot run in this sandbox")
    try:
        ref = await access.sandbox()  # waits for the organisation's sandbox quota
        install_failures = await access.ensure_dependencies(ref)
        answer = await access.e2e(
            ref,
            files=[str(f) for f in data.get("files") or []],
            tests=[str(t) for t in data.get("tests") or []],
            timeout_s=int(data.get("timeout_s") or 600),
            agent_execution_id=access.agent_execution_id,
        )
    except SandboxUnavailableError as exc:
        raise FileOpError("unavailable", f"the sandbox is unavailable, try again: {exc}") from exc
    except FileOpError:
        raise
    except Exception as exc:  # the runner or the stack in trouble: a tool error, never a crash
        log.warning(
            "e2e_run.failed",
            task_id=str(access.task_id),
            error_type=type(exc).__name__,
            exc_info=True,
        )
        message = f"the end-to-end tests could not run: {type(exc).__name__}: {exc}"
        raise FileOpError("unavailable", message[:500]) from exc
    return summarize(answer, install_failures)
