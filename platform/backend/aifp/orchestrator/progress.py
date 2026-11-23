"""What a run is doing, in plain language: the stage it is in, its tasks, and the time it may take.

A person watching a build sees robots move and tasks change, but not where the run is: is it
still building, checking what was built, or fixing a failing check by itself? This module reads
what the run already records and says it in one line, with the counts and an estimate:

- **Stage.** Planning (or reading the documents), building (sprint ``n`` of ``m`` when the release
  is built in sprints, :mod:`aifp.orchestrator.sprints`), a checkpoint validating, a checkpoint's
  fix round ``c`` of :data:`~aifp.orchestrator.checkpoints.MAX_DEBUG_CYCLES` with what is failing
  (from the gate evidence its debugging task carries), the production readiness review that
  follows a delivery (:mod:`aifp.orchestrator.readiness`), or how it ended (a failed run says why
  and where to look next, never its code: :func:`failure`). Checkpoint states are
  ``execution_runs.summary["checkpoints"]``; the fix round counts the cycles since the run was
  (last) continued (``cycle - cycle_base``), as the checkpoint's own limit does.
- **Tasks.** Done, running and left, plus those that stopped (failed, blocked or cancelled).
- **Time left.** An estimate from the durations of the tasks that finished: the median task's
  duration over the run's observed parallelism, for the tasks still to do. Checks and fix rounds
  add time it cannot foresee, which the text says. No estimate before two tasks have finished.

Nothing here writes: the API (:mod:`aifp.api.v1.runs`) calls :func:`describe` with the run, its
tasks and, for a delivered run, the readiness loop's state.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from aifp.orchestrator.checkpoints import MAX_DEBUG_CYCLES
from aifp.orchestrator.sprints import FOUNDATION, sprint_of_task

DEBUG_CAUSE = "debug"
DONE = frozenset({"completed", "skipped"})
RUNNING = frozenset({"running"})
STOPPED = frozenset({"failed", "blocked", "cancelled"})
# An estimate from fewer finished tasks says more about those tasks than about the run.
MIN_SAMPLES = 2
GATE_LABELS = {
    "compile": "build",
    "unit_tests": "unit tests",
    "api_tests": "API tests",
    "integration_tests": "integration tests",
    "backend_start": "backend start",
    "e2e_tests": "story tests",
    "regression_tests": "regression tests",
    "security_scan": "security scan",
}
_STORY = re.compile(r"\bREQ-\d+\b")
ESTIMATE_NOTE = (
    "An estimate from how long the finished tasks took; checks and fix rounds can add time."
)

# Why a run failed (``execution_runs.failure_reason``), said as a person reads it, with where to
# look next. Found in the Feature 4 live walkthrough: the office showed ``planning_failed`` and
# nothing a person could act on.
PROVIDERS = "Settings → Model providers"
FAILURES: dict[str, tuple[str, str]] = {
    "planning_failed": (
        "planning failed",
        "The planner could not make a plan from the request. Start the run again, or make the "
        "request more specific.",
    ),
    "all_blocked": (
        "every task left is blocked",
        "The tasks left wait on tasks that failed. Task Manager shows which ones.",
    ),
    "mandatory_gate_failed": (
        "a required check failed",
        "A check the delivery needs still failed after its fix rounds. Testing Center shows it.",
    ),
    "wall_clock_exceeded": (
        "it ran past its time limit",
        "The run took longer than the time allowed for it. Start the run again to carry on.",
    ),
    "baseline_unusable": (
        "the existing code could not be measured",
        "The imported code did not build or start, so no change could be checked against it. "
        "Source Analysis shows what failed.",
    ),
    "internal_error": (
        "the platform hit an error",
        "Start the run again. Terminal & Logs has the details.",
    ),
}
# What a person can do about the model error the planner recorded (``run.error["problems"]``,
# "the planner could not run: <code>", :mod:`aifp.llm.types`). The recorded text itself is not
# shown: it is for operators, and can carry internal details.
MODEL_ERRORS: dict[str, str] = {
    "no_route_available": (
        f"No model can take this work: none is set up, or none is allowed for it. Add a model "
        f"provider in {PROVIDERS}, then start the run again."
    ),
    "auth_error": (
        f"A model provider refused its API key. Replace the key in {PROVIDERS}, then start the "
        f"run again."
    ),
    "model_not_found": (
        f"A model it is set to use does not exist at its provider. Check the models in "
        f"{PROVIDERS}, then start the run again."
    ),
    "all_routes_failed": (
        f"The model providers did not answer. Test them in {PROVIDERS}, then start the run again."
    ),
    "provider_unavailable": (
        f"The model providers did not answer. Test them in {PROVIDERS}, then start the run again."
    ),
}
_MODEL_ERROR = re.compile(r"\b(" + "|".join(MODEL_ERRORS) + r")\b")


class TaskLike(Protocol):
    task_key: str
    status: str
    inserted_cause: str
    spec: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None


class RunLike(Protocol):
    id: Any
    kind: str
    status: str
    phase: str | None
    run_no: int
    params: dict[str, Any]
    plan: dict[str, Any] | None
    summary: dict[str, Any]
    failure_reason: str | None
    paused_reason: str | None
    error: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class Counts:
    done: int = 0
    running: int = 0
    left: int = 0
    stopped: int = 0

    @property
    def total(self) -> int:
        return self.done + self.running + self.left + self.stopped


@dataclass(frozen=True, slots=True)
class CheckpointNow:
    name: str
    label: str
    status: str  # running, debugging, failed
    round: int  # fix rounds started since the run was (last) continued
    max_rounds: int
    failing: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Estimate:
    seconds: int
    samples: int
    note: str = ESTIMATE_NOTE


@dataclass(frozen=True, slots=True)
class Progress:
    stage: str
    headline: str
    detail: str | None
    counts: Counts
    sprint: int | None = None
    sprints: int | None = None
    checkpoint: CheckpointNow | None = None
    estimate: Estimate | None = None
    managed_tasks: list[str] = field(default_factory=list)


def is_platform_managed(task: Any) -> bool:
    """A debugging task a checkpoint inserted: its checkpoint runs again when it ends and starts
    the next fix round by itself, so a person's retry of it would only race the platform."""
    return str(getattr(task, "inserted_cause", "")) == DEBUG_CAUSE


def checkpoint_label(name: str) -> str:
    if name == "final":
        return "Final check"
    if name.startswith("sprint-") and name[7:].isdigit():
        return f"Sprint {name[7:]} check"
    return f"Checkpoint {name}"


def gate_label(gate: str) -> str:
    return GATE_LABELS.get(gate, gate.replace("_", " "))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def failing_summary(gate_results: Sequence[Any]) -> list[str]:
    """What a failed checkpoint's evidence says is failing, one short line per failing gate:
    the user stories for the story tests (``REQ-0016 story failing``), else the gate and its
    first blocker."""
    lines: list[str] = []
    for result in gate_results:
        if not isinstance(result, Mapping) or result.get("status") not in {"fail", None}:
            continue
        gate = str(result.get("gate_type") or "")
        blockers = [b for b in result.get("blockers") or [] if isinstance(b, Mapping)]
        summaries = [str(b.get("summary") or "").strip() for b in blockers]
        if gate == "e2e_tests":
            stories = list(dict.fromkeys(m for s in summaries for m in _STORY.findall(s)))
            if stories:
                shown = ", ".join(stories[:3])
                more = f" and {len(stories) - 3} more" if len(stories) > 3 else ""
                noun = "story" if len(stories) == 1 else "stories"
                lines.append(f"{shown}{more} {noun} failing")
                continue
        first = next((s for s in summaries if s), "")
        label = gate_label(gate)
        if len(blockers) > 1:
            lines.append(f"{label} failing ({len(blockers)} problems): {first}"[:160])
        elif first:
            lines.append(f"{label} failing: {first}"[:160])
        else:
            lines.append(f"{label} failing")
    return lines


def count(tasks: Sequence[TaskLike]) -> Counts:
    done = running = left = stopped = 0
    for task in tasks:
        if task.status in DONE:
            done += 1
        elif task.status in RUNNING:
            running += 1
        elif task.status in STOPPED:
            stopped += 1
        else:
            left += 1
    return Counts(done=done, running=running, left=left, stopped=stopped)


def estimate(tasks: Sequence[TaskLike]) -> Estimate | None:
    """Time left for the unfinished tasks (see the module's docstring), or None without enough
    finished tasks to go on."""
    finished = [
        t
        for t in tasks
        if t.status == "completed" and t.started_at is not None and t.completed_at is not None
    ]
    durations = [
        (t.completed_at - t.started_at).total_seconds()  # type: ignore[operator]
        for t in finished
    ]
    durations = [d for d in durations if d >= 0]
    if len(durations) < MIN_SAMPLES:
        return None
    first = min(t.started_at for t in finished if t.started_at is not None)
    last = max(t.completed_at for t in finished if t.completed_at is not None)
    span = (last - first).total_seconds()
    # Tasks run side by side: their summed durations over the wall clock they spanned.
    parallel = max(1.0, sum(durations) / span) if span > 0 else 1.0
    counts = count(tasks)
    # A running task is about half done, on average.
    remaining = counts.left + counts.running * 0.5
    seconds = statistics.median(durations) * remaining / parallel
    return Estimate(seconds=round(seconds), samples=len(durations))


def _sprints(tasks: Sequence[TaskLike]) -> tuple[int | None, int | None]:
    """(the sprint being built, the release's last sprint); None outside sprints."""
    planned = [
        (sprint_of_task(t.spec if isinstance(t.spec, dict) else None), t)
        for t in tasks
        if not is_platform_managed(t)
    ]
    numbers = [n for n, _ in planned if n is not None]
    if not numbers or max(numbers) == FOUNDATION:
        return None, None
    last = max(numbers)
    open_ = [n for n, t in planned if n is not None and t.status not in DONE | STOPPED]
    return (min(open_) if open_ else last), last


def _checkpoint(
    name: str, state: Mapping[str, Any], by_key: Mapping[str, TaskLike]
) -> CheckpointNow:
    rounds = int(state.get("cycle") or 0) - int(state.get("cycle_base") or 0)
    failing: list[str] = []
    debug = by_key.get(str(state.get("debug_task") or ""))
    if debug is not None and isinstance(debug.spec, dict):
        failing = failing_summary(debug.spec.get("gate_results") or [])
    if not failing and state.get("status") == "failed" and state.get("reason"):
        failing = [str(state["reason"])[:200]]
    return CheckpointNow(
        name=name,
        label=checkpoint_label(name),
        status=str(state.get("status") or "pending"),
        round=max(0, rounds),
        max_rounds=MAX_DEBUG_CYCLES,
        failing=failing,
    )


def _building(run: RunLike, sprint: int | None, sprints: int | None) -> str:
    release = (run.params or {}).get("release")
    phase = (
        f"Phase {release}, " if isinstance(release, int) and not isinstance(release, bool) else ""
    )
    if sprint is not None and sprints is not None:
        if sprint == FOUNDATION:
            return _cap(f"{phase}building the foundation before sprint 1 of {sprints}")
        return _cap(f"{phase}building sprint {sprint} of {sprints}")
    doing = (run.phase or "developing").replace("_", " ")
    return _cap(f"{phase}building ({doing})")


def _readiness(run: RunLike, state: Mapping[str, Any] | None) -> tuple[str, str, str | None]:
    """(stage, headline, detail) of a completed run, with the readiness review it started."""
    mine = state is not None and (
        state.get("origin_run_id") == str(run.id)
        or any(
            isinstance(r, Mapping) and r.get("run_id") == str(run.id)
            for r in state.get("rounds") or []
        )
    )
    if not mine or state is None:
        return "done", "Done", None
    status = str(state.get("status") or "")
    target = state.get("target")
    rounds = [r for r in state.get("rounds") or [] if isinstance(r, Mapping)]
    score = rounds[-1].get("score") if rounds else None
    scored = f"score {score} / 10, target {target}" if score is not None else f"target {target}"
    if status in {"queued", "scoring"}:
        return "readiness", "Readiness review: scoring the delivered version", None
    if status == "fixing":
        fix_no = state.get("fix_run_no")
        round_no = state.get("round")
        by = f": run #{fix_no} is fixing the findings" if fix_no else ""
        return (
            "readiness",
            f"Readiness review, fix round {round_no} of {state.get('max_rounds')}{by}",
            _cap(scored),
        )
    reason = str(state.get("reason") or "") or None
    if status == "met":
        return "done", f"Done: production readiness met ({scored})", reason
    return "done", f"Done; readiness review ended {status} ({scored})", reason


def failure(run: RunLike) -> tuple[str, str | None]:
    """A failed run's headline and what to do about it."""
    what, detail = FAILURES.get(run.failure_reason or "", ("the run failed", None))
    problems = (run.error or {}).get("problems") if isinstance(run.error, Mapping) else None
    for problem in problems or []:
        found = _MODEL_ERROR.search(str(problem))
        if found:
            return f"Stopped: {what}", MODEL_ERRORS[found.group(1)]
    return f"Stopped: {what}", detail


def describe(
    run: RunLike,
    tasks: Sequence[TaskLike],
    *,
    readiness_state: Mapping[str, Any] | None = None,
) -> Progress:
    """The run's stage in one line, its task counts and the time it may still take."""
    counts = count(tasks)
    by_key = {t.task_key: t for t in tasks}
    managed = [t.task_key for t in tasks if is_platform_managed(t)]
    sprint, sprints = _sprints(tasks)
    states = {
        str(name): state
        for name, state in ((run.summary or {}).get("checkpoints") or {}).items()
        if isinstance(state, Mapping)
    }
    fix_round = (run.params or {}).get("readiness")
    prefix = (
        f"Readiness fix round {fix_round.get('round')}: "
        if isinstance(fix_round, Mapping) and fix_round.get("round")
        else ""
    )

    def progress(
        stage: str,
        headline: str,
        detail: str | None = None,
        checkpoint: CheckpointNow | None = None,
        *,
        timed: bool = True,
    ) -> Progress:
        return Progress(
            stage=stage,
            headline=headline,
            detail=detail,
            counts=counts,
            sprint=sprint,
            sprints=sprints,
            checkpoint=checkpoint,
            estimate=estimate(tasks) if timed else None,
            managed_tasks=managed,
        )

    status = run.status
    if status == "completed":
        if fix_round:
            return progress("done", f"{prefix}done", None, timed=False)
        stage, headline, detail = _readiness(run, readiness_state)
        return progress(stage, headline, detail, timed=False)
    if status == "failed":
        headline, detail = failure(run)
        return progress("failed", f"{prefix}{headline}", detail, timed=False)
    if status == "cancelled":
        return progress("cancelled", "Cancelled", None, timed=False)
    if status == "queued":
        return progress("queued", "Queued: waiting for a worker to start the run", timed=False)
    if status == "paused":
        why = (run.paused_reason or "user").replace("_", " ")
        return progress("paused", f"Paused ({why})", "Resume the run to carry on.", timed=False)
    if status == "budget_exhausted":
        return progress(
            "paused", "Stopped: a budget is used up", "Raise the budget to carry on.", timed=False
        )
    if status == "waiting_approval":
        return progress(
            "waiting", "Waiting for a person's decision", "Open the inbox to decide.", timed=False
        )
    if not tasks and not states:  # nothing planned yet (a test run has only its checkpoint)
        reading = run.phase == "analyzing"
        headline = "Reading the documents" if reading else "Planning the work"
        return progress("planning", f"{prefix}{headline}", timed=False)

    building = _building(run, sprint, sprints)
    # The checkpoint being fixed or validated says the most; the final one before a sprint's.
    ordered = sorted(states.items(), key=lambda item: (item[0] != "final", item[0]))
    for name, state in ordered:
        if state.get("status") == "debugging":
            cp = _checkpoint(name, state, by_key)
            what = f": {'; '.join(cp.failing[:2])}" if cp.failing else ""
            headline = f"{prefix}{cp.label}, fix round {cp.round} of {cp.max_rounds}{what}"
            detail = (
                "The platform is fixing this by itself: when the fix ends, the check runs again "
                "and starts the next round if it still fails."
            )
            if name != "final" and counts.left + counts.running > 1:
                detail += f" Meanwhile: {_lower(building)}."
            return progress("fixing", headline, detail, cp)
    for name, state in ordered:
        if state.get("status") == "running":
            cp = _checkpoint(name, state, by_key)
            again = f" again after fix round {cp.round}" if cp.round else ""
            detail = None
            if name != "final" and counts.left + counts.running > 0:
                detail = f"Meanwhile: {_lower(building)}."
            return progress("checking", f"{prefix}{cp.label}: validating{again}", detail, cp)
    left = counts.left + counts.running
    detail = f"{_plural(left, 'task')} to go" if left else None
    return progress("building", f"{prefix}{_lower(building) if prefix else building}", detail)
