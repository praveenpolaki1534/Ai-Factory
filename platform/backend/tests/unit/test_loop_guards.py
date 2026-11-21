"""In-attempt loop guards (07 §7.7, 04 §7.3, 08 §A9): repetition, no progress, stagnation, the
attempt wall clock and the task's total, fed tool calls and results the way the runtime does."""

from __future__ import annotations

from typing import Any

from aifp.agents.guards import (
    NO_PROGRESS_LIMIT,
    LoopGuard,
    Stop,
    result_key,
)
from aifp.orchestrator.tasktime import ATTEMPT_WALL_CLOCK_S
from aifp.tools.gateway import ToolCall, ToolResult


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def turn(
    guard: LoopGuard,
    name: str,
    args: dict[str, Any],
    content: dict[str, Any],
    *,
    error: bool = False,
) -> Stop | None:
    call = ToolCall(f"c{id(args)}-{len(guard.seen)}", name, args)
    if (stop := guard.before_tools([call])) is not None:
        return stop
    return guard.after_tools([call], [ToolResult(call.id, name, content, is_error=error)])


def test_a_third_identical_call_on_an_unchanged_workspace_is_repetition() -> None:
    guard = LoopGuard()
    read = {"path": "app/a.py", "start_line": 1, "end_line": 50}
    assert turn(guard, "fs.read", read, {"content": "x"}) is None
    assert turn(guard, "fs.read", dict(reversed(read.items())), {"content": "x"}) is None
    stop = turn(guard, "fs.read", read, {"content": "x"})
    assert stop is not None
    assert stop.error_class == "repetition"


def test_a_write_starts_the_repetition_count_afresh() -> None:
    guard = LoopGuard()
    tests = {"argv": ["pytest", "-q"], "timeout_s": 300}
    passed = {"status": "completed", "exit_code": 0, "output": "1 passed"}
    for i in range(4):  # run the tests, edit, run them again: never a loop
        assert turn(guard, "exec.run", tests, {**passed, "exec_ref": f"e{i}"}) is None
        write = {"path": f"app/f{i}.py", "content": "x"}
        assert turn(guard, "fs.write_new", write, {"path": f"app/f{i}.py"}) is None


def test_control_tools_are_not_counted_as_repetition() -> None:
    guard = LoopGuard()
    report = {"status": "completed", "summary": "Done", "changed_files": []}
    for _ in range(3):
        assert guard.before_tools([ToolCall("r", "task.report", report)]) is None


def test_turns_that_find_nothing_new_end_the_attempt() -> None:
    guard = LoopGuard()
    files = [f"app/m{i}.py" for i in range(3)]
    for path in files:  # new content: progress
        assert turn(guard, "fs.read", {"path": path}, {"content": path}) is None
    stop: Stop | None = None
    for i in range(NO_PROGRESS_LIMIT):  # the same results again, through different calls
        stop = turn(guard, "fs.read", {"path": files[i % 3], "end_line": 100 + i},
                    {"content": files[i % 3]})  # fmt: skip
        if i < NO_PROGRESS_LIMIT - 1:
            assert stop is None
    assert stop is not None
    assert stop.error_class == "no_progress"


def test_volatile_exec_fields_do_not_make_a_result_new() -> None:
    first = ToolResult("1", "exec.run", {"exec_ref": "a", "duration_ms": 10, "output": "ok"})
    again = ToolResult("2", "exec.run", {"exec_ref": "b", "duration_ms": 99, "output": "ok"})
    assert result_key(first) == result_key(again)


def test_the_same_failing_command_three_times_is_stagnation() -> None:
    guard = LoopGuard()
    tests = {"argv": ["pytest", "-q"], "timeout_s": 300}
    failing = {"status": "completed", "exit_code": 1, "output": "FAILED test_items - assert 1 == 2"}
    for i in range(2):
        assert turn(guard, "exec.run", tests, {**failing, "exec_ref": f"e{i}"}) is None
        fix = {"path": "app/a.py", "n": i}
        assert turn(guard, "fs.apply_patch", fix, {"sha256": f"{i}"}) is None
    stop = turn(guard, "exec.run", tests, {**failing, "exec_ref": "e3", "duration_ms": 4})
    assert stop is not None
    assert stop.error_class == "stagnation"


def test_a_long_attempt_times_out_before_its_next_model_call() -> None:
    clock = Clock()
    guard = LoopGuard(clock=clock)
    assert guard.before_call() is None
    clock.now += ATTEMPT_WALL_CLOCK_S - 1
    assert guard.before_call() is None
    clock.now += 1
    stop = guard.before_call()
    assert stop is not None
    assert stop.error_class == "attempt_timeout"


def test_an_attempt_stops_when_its_task_runs_out_of_time_first() -> None:
    clock = Clock()
    guard = LoopGuard(clock=clock, task_left_s=600.0)  # 10 minutes of the task's 2 hours left
    clock.now += 599
    assert guard.before_call() is None
    clock.now += 1
    stop = guard.before_call()
    assert stop is not None
    assert stop.error_class == "task_timeout"
    assert "total time" in stop.message


def test_a_task_with_more_time_left_than_an_attempt_keeps_the_attempt_wall_clock() -> None:
    clock = Clock()
    guard = LoopGuard(clock=clock, task_left_s=ATTEMPT_WALL_CLOCK_S + 600.0)
    clock.now += ATTEMPT_WALL_CLOCK_S
    stop = guard.before_call()
    assert stop is not None
    assert stop.error_class == "attempt_timeout"  # the attempt's 45 minutes come first


def test_calls_infrastructure_refused_count_toward_no_guard() -> None:
    """P8: an agent re-ran exec.run after "sandbox unavailable (429)" answers and the attempt
    was failed as a repetition. A refused call may be asked again, as often as it takes."""
    guard = LoopGuard()
    args = {"argv": ["npx", "vitest", "run"], "timeout_s": 600}
    refused = {
        "error": "unavailable",
        "message": "the sandbox is unavailable, try again: sandbox-runner answered 429",
        "infrastructure": True,
    }
    for _ in range(NO_PROGRESS_LIMIT + 2):
        assert turn(guard, "exec.run", args, refused, error=True) is None
    # Once it runs, the usual count applies from there.
    ran = {"status": "completed", "exit_code": 0, "output": "ok"}
    assert turn(guard, "exec.run", args, ran) is None
    assert turn(guard, "exec.run", args, ran) is None
    stop = turn(guard, "exec.run", args, ran)
    assert stop is not None
    assert stop.error_class == "repetition"
