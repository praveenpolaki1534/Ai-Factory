"""What a run is doing, in plain language (aifp.orchestrator.progress): stages, counts, estimate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from aifp.orchestrator import progress
from aifp.orchestrator.checkpoints import MAX_DEBUG_CYCLES

T0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def run(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "id": uuid4(),
        "kind": "build",
        "status": "running",
        "phase": "developing",
        "run_no": 3,
        "params": {},
        "plan": {},
        "summary": {},
        "failure_reason": None,
        "paused_reason": None,
        "error": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def task(
    key: str,
    status: str = "pending",
    *,
    sprint: int | None = None,
    minutes: float | None = None,
    start: float = 0,
    cause: str = "plan",
    spec: dict[str, Any] | None = None,
) -> Any:
    started = T0 + timedelta(minutes=start) if minutes is not None else None
    return SimpleNamespace(
        task_key=key,
        status=status,
        inserted_cause=cause,
        spec={**({"sprint": sprint} if sprint is not None else {}), **(spec or {})},
        started_at=started,
        completed_at=started + timedelta(minutes=minutes) if started and minutes else None,
    )


STORY_FAILURE = {
    "gate_type": "e2e_tests",
    "status": "fail",
    "blockers": [
        {"summary": "REQ-0016 test_drag_card at step 'Drag the card': timeout"},
        {"summary": "REQ-0016 test_drop_card: element not found"},
    ],
}


def test_a_failing_final_check_says_the_fix_round_and_what_fails() -> None:
    debug = task(
        "debug-final-2",
        "running",
        cause="debug",
        spec={"gate_results": [STORY_FAILURE]},
    )
    states = {
        "sprint-1": {"status": "passed", "cycle": 0},
        "final": {
            "status": "debugging",
            "cycle": 3,
            "cycle_base": 2,  # the run was continued after two rounds: this is its first
            "debug_task": "debug-final-2",
        },
    }
    found = progress.describe(
        run(summary={"checkpoints": states}),
        [task("a", "completed"), task("b", "completed"), debug],
    )
    assert found.stage == "fixing"
    assert found.headline == (
        f"Final check, fix round 1 of {MAX_DEBUG_CYCLES}: REQ-0016 story failing"
    )
    assert found.detail is not None
    assert "runs again" in found.detail
    assert found.checkpoint is not None
    assert (found.checkpoint.name, found.checkpoint.round) == ("final", 1)
    assert found.managed_tasks == ["debug-final-2"]
    assert (found.counts.done, found.counts.running, found.counts.left) == (2, 1, 0)


def test_other_gates_name_their_first_problem() -> None:
    lines = progress.failing_summary(
        [
            {
                "gate_type": "unit_tests",
                "status": "fail",
                "blockers": [
                    {"summary": "tests/test_api.py::test_create failed"},
                    {"summary": "tests/test_api.py::test_list failed"},
                ],
            },
            {"gate_type": "compile", "status": "pass", "blockers": []},
            {"gate_type": "backend_start", "status": "fail", "blockers": []},
        ]
    )
    assert lines == [
        "unit tests failing (2 problems): tests/test_api.py::test_create failed",
        "backend start failing",
    ]


def test_building_in_sprints_names_the_sprint_and_its_phase() -> None:
    tasks = [
        task("arch", "completed", sprint=0, minutes=10),
        task("s1", "completed", sprint=1, minutes=20, start=10),
        task("s2a", "running", sprint=2),
        task("s2b", "pending", sprint=2),
        task("s3", "pending", sprint=3),
    ]
    found = progress.describe(run(params={"release": 2}), tasks)
    assert found.stage == "building"
    assert found.headline == "Phase 2, building sprint 2 of 3"
    assert (found.sprint, found.sprints) == (2, 3)
    assert found.detail == "3 tasks to go"


def test_a_sprint_check_runs_while_the_next_sprint_is_built() -> None:
    tasks = [task("s1", "completed", sprint=1), task("s2", "running", sprint=2)]
    states = {"sprint-1": {"status": "running", "cycle": 1, "cycle_base": 0}}
    found = progress.describe(run(summary={"checkpoints": states}), tasks)
    assert found.stage == "checking"
    assert found.headline == "Sprint 1 check: validating again after fix round 1"
    assert found.detail == "Meanwhile: building sprint 2 of 2."


def test_the_time_left_is_an_estimate_from_finished_tasks() -> None:
    # Two 10-minute tasks side by side, then one more: parallelism 1.5 over 20 minutes.
    tasks = [
        task("a", "completed", minutes=10),
        task("b", "completed", minutes=10),
        task("c", "completed", minutes=10, start=10),
        task("d", "pending"),
        task("e", "pending"),
        task("f", "running"),
    ]
    found = progress.describe(run(), tasks)
    assert found.estimate is not None
    # 2.5 tasks of 10 minutes at 1.5 at a time: 1000 s.
    assert (found.estimate.seconds, found.estimate.samples) == (1000, 3)
    assert "estimate" in found.estimate.note
    assert progress.describe(run(), tasks[:1] + tasks[3:]).estimate is None  # one sample


def test_stages_before_and_after_the_build() -> None:
    assert progress.describe(run(status="queued"), []).stage == "queued"
    planning = progress.describe(run(phase="planning"), [])
    assert (planning.stage, planning.headline) == ("planning", "Planning the work")
    assert progress.describe(run(phase="analyzing"), []).headline == "Reading the documents"
    paused = progress.describe(run(status="paused", paused_reason="budget"), [])
    assert paused.headline == "Paused (budget)"
    failed = progress.describe(run(status="failed", failure_reason="mandatory_gate_failed"), [])
    assert (failed.stage, failed.headline) == ("failed", "Stopped: a required check failed")
    assert failed.detail is not None
    assert "Testing Center" in failed.detail
    assert progress.describe(run(status="completed"), []).headline == "Done"


def test_a_delivered_run_follows_its_readiness_review() -> None:
    delivered = run(status="completed")
    state = {
        "origin_run_id": str(delivered.id),
        "status": "fixing",
        "round": 1,
        "max_rounds": 2,
        "fix_run_no": 4,
        "target": 8.5,
        "rounds": [{"round": 0, "run_id": str(delivered.id), "score": 7.9}],
    }
    found = progress.describe(delivered, [], readiness_state=state)
    assert found.stage == "readiness"
    assert found.headline == "Readiness review, fix round 1 of 2: run #4 is fixing the findings"
    assert found.detail == "Score 7.9 / 10, target 8.5"
    met = progress.describe(
        delivered, [], readiness_state={**state, "status": "met", "reason": "8.6 meets"}
    )
    assert (met.stage, met.headline) == (
        "done",
        "Done: production readiness met (score 7.9 / 10, target 8.5)",
    )
    # Another delivery's review says nothing about this run.
    other = progress.describe(
        delivered, [], readiness_state={**state, "origin_run_id": str(uuid4()), "rounds": []}
    )
    assert other.headline == "Done"


def test_a_readiness_fix_round_says_so() -> None:
    fix = run(kind="feature", params={"readiness": {"round": 2}})
    found = progress.describe(fix, [task("a", "running")])
    assert found.headline == "Readiness fix round 2: building (developing)"


def test_only_checkpoint_debugging_tasks_are_platform_managed() -> None:
    assert progress.is_platform_managed(task("debug-final-1", cause="debug"))
    assert not progress.is_platform_managed(task("service", cause="plan"))
    assert not progress.is_platform_managed(task("cr-1", cause="change_request"))


def test_a_failed_run_says_what_to_do_not_its_code() -> None:
    """Found in the Feature 4 live walkthrough: the office showed ``planning_failed``."""
    no_model = run(
        status="failed",
        failure_reason="planning_failed",
        error={"problems": ["the planner could not run: no_route_available"]},
    )
    found = progress.describe(no_model, [])
    assert found.headline == "Stopped: planning failed"
    assert found.detail is not None
    assert "Add a model provider in Settings → Model providers" in found.detail
    assert "no_route_available" not in found.detail  # the recorded text stays internal

    rejected = run(
        status="failed",
        failure_reason="planning_failed",
        error={"problems": ["task T3 depends on T9, which does not exist"]},
    )
    assert progress.describe(rejected, []).detail == progress.FAILURES["planning_failed"][1]
    # Every reason the database allows has its words (0009_orchestration's CHECK).
    for reason in ("planning_failed", "all_blocked", "mandatory_gate_failed",
                   "wall_clock_exceeded", "baseline_unusable", "internal_error"):  # fmt: skip
        assert (
            "_" not in progress.describe(run(status="failed", failure_reason=reason), []).headline
        )
    unknown = progress.describe(run(status="failed"), [])
    assert (unknown.headline, unknown.detail) == ("Stopped: the run failed", None)
