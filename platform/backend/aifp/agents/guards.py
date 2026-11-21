"""Loop guards for one attempt (07 §7.7, 04 §7.2-7.3, 08 §A9). Pure: the runtime feeds it.

Each guard ends the attempt as a counted failure (04 §12) with its error class:

- ``repetition``: the same tool with the same arguments (canonical JSON) a third time while the
  workspace did not change in between. The third call is not run. A write starts the count afresh,
  so reading a file again or re-running the tests after an edit is not a loop. Control tools
  (``task.report``, ``task.request_change``, ``human.ask``) have their own limits.
- ``no_progress``: eight tool turns in a row in which nothing was written and no tool returned
  anything not already seen in this attempt (the same file read again, the same error again).
  Fields that differ on every call (``exec_ref``, ``duration_ms``) do not make a result new.
- ``stagnation``: the same failing command three times in one attempt: ``exec.run`` with a
  non-zero exit or a timeout, compared by the command and its normalized output's fingerprint.
- A tool call that infrastructure refused (``infrastructure: true`` in its error, e.g. the
  sandbox host at capacity) counts toward none of these: the agent may ask again. One agent
  re-ran ``exec.run`` after two "sandbox unavailable" answers and the attempt was failed as a
  repetition.
- ``attempt_timeout``: the attempt has run for 45 minutes; checked before each model call.
- ``task_timeout``: the task's total across all its attempts (08 §A9, 2 hours by default) runs out
  first; checked the same way with the time the task had left when the attempt started
  (:mod:`aifp.orchestrator.tasktime`). Terminal: the task fails instead of retrying.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from aifp.orchestrator.fingerprint import error_fingerprint
from aifp.orchestrator.tasktime import ATTEMPT_WALL_CLOCK_S, TASK_TIMEOUT
from aifp.tools.gateway import ToolCall, ToolResult
from aifp.tools.specs import TOOLS

REPEAT_LIMIT = 3
NO_PROGRESS_LIMIT = 8
STAGNATION_LIMIT = 3
VOLATILE = frozenset({"exec_ref", "duration_ms", "archived"})
OUTPUT_TAIL = 2000  # characters of a failing command's output that identify the failure


@dataclass(frozen=True, slots=True)
class Stop:
    error_class: str
    message: str


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _writes(name: str) -> bool:
    tool = TOOLS.get(name)
    return tool is not None and tool.side_effect == "write"


def infrastructure(result: ToolResult) -> bool:
    """Infrastructure refused the call (a sandbox unavailable): not the agent's doing."""
    return result.is_error and result.content.get("infrastructure") is True


def call_key(call: ToolCall) -> str:
    return f"{call.name}:{_digest(_canonical(call.input or {}))}"


def result_key(result: ToolResult) -> str:
    content = {k: v for k, v in result.content.items() if k not in VOLATILE}
    return f"{result.name}:{result.is_error}:{_digest(_canonical(content))}"


def failed_command(call: ToolCall, result: ToolResult) -> str | None:
    """The fingerprint of a failing ``exec.run`` (in-attempt stagnation), else ``None``."""
    if call.name != "exec.run" or result.is_error:
        return None
    content = result.content
    if content.get("status") == "completed" and content.get("exit_code") == 0:
        return None
    argv = " ".join(str(a) for a in (call.input or {}).get("argv") or [])
    output = str(content.get("output") or "")[-OUTPUT_TAIL:]
    return error_fingerprint("exec", f"{argv}\n{content.get('status')}\n{output}")


@dataclass
class LoopGuard:
    clock: Callable[[], float] = time.monotonic
    task_left_s: float | None = None  # what the task's total had left at the start (08 §A9)
    started: float = field(default=0.0)
    calls: Counter[str] = field(default_factory=Counter)
    seen: set[str] = field(default_factory=set)
    failures: Counter[str] = field(default_factory=Counter)
    idle_turns: int = 0

    def __post_init__(self) -> None:
        self.started = self.clock()

    def before_call(self) -> Stop | None:
        """Before each model call: the attempt's wall clock, or the task's total when that runs
        out first (08 §A9)."""
        elapsed = self.clock() - self.started
        if self.task_left_s is not None and self.task_left_s < ATTEMPT_WALL_CLOCK_S:
            if elapsed >= self.task_left_s:
                return Stop(TASK_TIMEOUT, "the task used its total time across all attempts")
            return None
        if elapsed >= ATTEMPT_WALL_CLOCK_S:
            minutes = ATTEMPT_WALL_CLOCK_S // 60
            return Stop("attempt_timeout", f"the attempt ran for more than {minutes} minutes")
        return None

    def before_tools(self, calls: Sequence[ToolCall]) -> Stop | None:
        """Before a turn's tools run: a third identical call on an unchanged workspace."""
        for call in calls:
            tool = TOOLS.get(call.name)
            if tool is None or tool.side_effect == "control":
                continue
            key = call_key(call)
            self.calls[key] += 1
            if self.calls[key] >= REPEAT_LIMIT:
                return Stop(
                    "repetition",
                    f"{call.name} was called {REPEAT_LIMIT} times with the same arguments "
                    "and no change to the workspace in between",
                )
        return None

    def after_tools(self, calls: Sequence[ToolCall], results: Sequence[ToolResult]) -> Stop | None:
        """After a turn's tools ran: progress and repeated failing commands."""
        wrote = any(not r.is_error and _writes(r.name) for r in results)
        if wrote:
            self.calls.clear()  # a changed workspace makes the same call meaningful again
        by_id = {c.id: c for c in calls}
        refused = [r for r in results if infrastructure(r)]
        for result in refused:  # asked again later, it is not a repetition
            call = by_id.get(result.call_id)
            if call is not None and self.calls[call_key(call)] > 0:
                self.calls[call_key(call)] -= 1
        if refused and len(refused) == len(results):
            return None  # a turn infrastructure refused is neither progress nor idleness
        fresh = False
        for result in results:
            key = result_key(result)
            if key not in self.seen:
                self.seen.add(key)
                fresh = True
        self.idle_turns = 0 if wrote or fresh else self.idle_turns + 1
        for result in results:
            call = by_id.get(result.call_id)
            fingerprint = failed_command(call, result) if call is not None else None
            if fingerprint is None:
                continue
            self.failures[fingerprint] += 1
            if self.failures[fingerprint] >= STAGNATION_LIMIT:
                return Stop(
                    "stagnation",
                    f"the same command failed the same way {STAGNATION_LIMIT} times "
                    "in this attempt",
                )
        if self.idle_turns >= NO_PROGRESS_LIMIT:
            return Stop(
                "no_progress",
                f"{NO_PROGRESS_LIMIT} tool turns in a row without a change or anything new",
            )
        return None
