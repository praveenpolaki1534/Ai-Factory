"""Pure orchestration core (08 §A3-A8, 04 §10.3): states, globs, fingerprints, plan validation,
and the scheduler, including property-based invariants over random task graphs (E3.2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aifp.orchestrator.checkpoints import supersede
from aifp.orchestrator.fingerprint import error_fingerprint, normalize
from aifp.orchestrator.globs import intersects
from aifp.orchestrator.plan import PlanRejectedError, validate
from aifp.orchestrator.scheduler import (
    ConditionContext,
    DepEdge,
    EdgeKind,
    Snapshot,
    TaskNode,
    decide,
    evaluate_condition,
)
from aifp.orchestrator.states import (
    FAILED_TASK,
    SATISFIED_TASK,
    TERMINAL_TASK,
    InvalidTransitionError,
    RunStatus,
    TaskStatus,
    check_run_transition,
    check_task_transition,
)
from aifp.orchestrator.tick import CHECKPOINT_WALL_CLOCK_FACTOR, over_wall_clock

T = TaskStatus
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


# --- states, globs, fingerprints ------------------------------------------------------------


def test_state_machines_follow_08() -> None:
    check_run_transition(RunStatus.QUEUED, RunStatus.RUNNING)
    check_run_transition(RunStatus.BUDGET_EXHAUSTED, RunStatus.RUNNING)
    check_task_transition(T.RUNNING, T.READY)  # pause_now returns the task
    with pytest.raises(InvalidTransitionError, match="run cannot go from completed to running"):
        check_run_transition(RunStatus.COMPLETED, RunStatus.RUNNING)
    with pytest.raises(InvalidTransitionError):
        check_task_transition(T.PENDING, T.RUNNING)
    with pytest.raises(InvalidTransitionError):
        check_task_transition(T.FAILED, T.READY)  # only the manual retry reopens


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("backend/app/**", "backend/app/orders.py", True),
        ("backend/**", "frontend/**", False),
        ("backend/app/orders.py", "backend/app/orders.py", True),
        ("backend/app/orders.py", "backend/app/orders_test.py", False),
        ("./backend/app", "backend/app/x.py", True),  # a directory and a file inside it
        ("src/*.ts", "src/components/Button.tsx", True),  # conservative
        ("docs/**", "docs2/readme.md", False),
        ("backend*", "backend2/x.py", True),  # conservative false positive
    ],
)
def test_glob_intersection_is_conservative(a: str, b: str, expected: bool) -> None:
    assert intersects(a, b) is expected
    assert intersects(b, a) is expected


def test_fingerprints_ignore_ids_times_paths_and_line_numbers() -> None:
    one = (
        "AssertionError at /tmp/pytest-of-ci/pytest-12/test_a0/app.py:41:7 "
        "order 0192f7a0-1b2c-7d3e-8f40-1234567890ab at 2026-11-05T10:00:01Z"
    )
    two = (
        "assertionerror at /tmp/pytest-of-ci/pytest-99/test_b3/app.py:44:2 "
        "order 0193aaaa-1b2c-7d3e-8f40-1234567890cd at 2026-11-06T11:12:13.5Z"
    )
    assert normalize(one) == normalize(two)
    assert error_fingerprint("tool_error", one, failing_tests=["b", "a"]) == error_fingerprint(
        "tool_error", two, failing_tests=["a", "b"]
    )
    assert error_fingerprint("tool_error", one) != error_fingerprint("no_report", one)


# --- plan validation ------------------------------------------------------------------------


def task(key: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "key": key,
        "role": "backend_dev",
        "task_type": "implement_backend",
        "title": key.replace("-", " "),
        "spec": f"Implement {key}.",
        "requirements": [],
        "owned_paths": [f"app/{key}/**"],
        "depends_on": [],
        "gates": ["unit_tests"],
        "priority": 50,
    }
    values.update(overrides)
    return values


def graph(
    *tasks: dict[str, Any], checkpoints: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"schema_version": 1, "tasks": list(tasks), "checkpoints": checkpoints or []}


def test_valid_plan_gets_critical_paths_and_a_final_checkpoint() -> None:
    plan = validate(
        graph(
            task(
                "scaffold",
                role="integrator",
                task_type="scaffold",
                owned_paths=["app/main.py"],
                estimate={"complexity": "s"},
            ),
            task("items-api", depends_on=["scaffold"], estimate={"complexity": "l"}),
            task(
                "tests",
                role="testing",
                task_type="generate_tests",
                owned_paths=["tests/**"],
                depends_on=["items-api"],
            ),
        )
    )
    assert plan.critical_path == {"scaffold": 1 + 4 + 2, "items-api": 4 + 2, "tests": 2}
    assert [c.name for c in plan.checkpoints] == ["final"]
    assert plan.checkpoints[0].after == ("tests",)
    snapshot = plan.snapshot()
    assert {"from": "scaffold", "to": "items-api", "kind": "hard"} in snapshot["edges"]
    assert snapshot["notes"] == ["V8 added the final checkpoint after every leaf task"]


def test_overlapping_concurrent_tasks_are_serialised_lower_priority_last() -> None:
    plan = validate(
        graph(
            task("orders", owned_paths=["app/**"], priority=40),
            task("users", owned_paths=["app/users/**"], priority=80),
            task("docs", role="documentation", task_type="generate_docs", owned_paths=["docs/**"]),
        )
    )
    order_edges = [e for e in plan.edges if e.kind == "order"]
    assert [(e.task, e.depends_on) for e in order_edges] == [("orders", "users")]
    assert any("V4 orders waits for users" in n for n in plan.notes)


def test_final_checkpoint_keeps_the_planner_gates() -> None:
    plan = validate(
        graph(
            task("api", owned_paths=["app/**"]),
            task("docs", role="documentation", task_type="generate_docs", owned_paths=["docs/**"]),
            checkpoints=[{"name": "final", "after": ["api"], "gates": ["unit_tests", "compile"]}],
        )
    )
    [final] = plan.checkpoints
    assert final.after == ("api", "docs")  # every leaf is covered
    assert final.gates == ("unit_tests", "compile")


def test_dependent_overlaps_need_no_extra_edge() -> None:
    plan = validate(
        graph(
            task("aa", owned_paths=["app/**"]),
            task("bb", owned_paths=["app/**"], depends_on=["aa"]),
            task("cc", owned_paths=["app/**"], depends_on=["bb"]),
        )
    )
    assert all(e.kind == "hard" for e in plan.edges)


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (graph(task("aa", role="uiux")), "V1 aa: role uiux cannot do implement_backend"),
        (graph(task("aa"), task("aa")), "V1 duplicate task keys: aa"),
        (
            graph(task("aa", owned_paths=["app/**", "./.ai-factory/plans/6-impact.md"])),
            "V1 aa: owned paths ./.ai-factory/plans/6-impact.md are protected",
        ),
        (graph(task("aa", owned_paths=[".env"])), "V1 aa: owned paths .env are protected"),
        (graph(task("aa", depends_on=["ghost"])), "V2 aa: unknown dependency ghost"),
        (graph(task("aa", depends_on=["bb"]), task("bb", depends_on=["aa"])), "cycle"),
        (graph(task("aa", depends_on=["final_validation"])), "not available yet"),
        (graph(task("aa"), checkpoints=[{"name": "mid", "after": ["zz"]}]), "unknown tasks zz"),
        (graph(task("A b")), "tasks.0.key"),
        (graph(task("aa", gates=["vibes"])), "tasks.0.gates.0"),
        ({"schema_version": 2, "tasks": [], "checkpoints": []}, "schema_version"),
        (graph(), "the plan has no tasks"),
    ],
)
def test_plan_rejections_explain_the_rule(bad: dict[str, Any], message: str) -> None:
    with pytest.raises(PlanRejectedError) as caught:
        validate(bad)
    assert message in str(caught.value)


# --- scheduler: unit cases ------------------------------------------------------------------


def uid(n: int) -> UUID:
    return UUID(int=n)


def nodes(*specs: tuple[int, TaskStatus], **extra: Any) -> dict[UUID, TaskNode]:
    return {
        uid(n): TaskNode(uid(n), f"t{n}", status, seq=n, **extra.get(str(n), {}))
        for n, status in specs
    }


def snap(tasks: dict[UUID, TaskNode], edges: list[DepEdge], **kw: Any) -> Snapshot:
    values: dict[str, Any] = {"now": NOW, "free_slots": 4}
    values.update(kw)
    return Snapshot(tasks=tasks, edges=tuple(edges), **values)


def test_edge_kinds_and_transitive_blocking() -> None:
    tasks = nodes((1, T.FAILED), (2, T.PENDING), (3, T.PENDING), (4, T.PENDING), (5, T.PENDING))
    edges = [
        DepEdge(uid(2), uid(1), "hard"),  # blocked
        DepEdge(uid(3), uid(2), "hard"),  # blocked transitively
        DepEdge(uid(4), uid(1), "order"),  # failure does not block an order edge
        DepEdge(uid(5), uid(1), "on_failure"),  # debug task becomes eligible
    ]
    decision = decide(snap(tasks, edges, dispatch_allowed=False))
    reasons = {c.task_id: (c.new, c.reason) for c in decision.changes}
    assert reasons[uid(2)] == (T.BLOCKED, "dependency_failed:t1")
    assert reasons[uid(3)] == (T.BLOCKED, "dependency_blocked:t2")
    assert reasons[uid(4)] == (T.READY, None)
    assert reasons[uid(5)] == (T.READY, None)


def test_on_failure_successor_is_skipped_when_the_predecessor_succeeds() -> None:
    tasks = nodes((1, T.COMPLETED), (2, T.PENDING))
    decision = decide(snap(tasks, [DepEdge(uid(2), uid(1), "on_failure")]))
    assert decision.changes[0].new is T.SKIPPED
    assert decision.changes[0].reason == "predecessor_completed:t1"
    assert decision.outcome == "completed"  # skipped satisfies


def test_conditions_and_retry_promotion() -> None:
    tasks = nodes(
        (1, T.PENDING),
        (2, T.PENDING),
        (3, T.RETRYING),
        (4, T.RETRYING),
        **{
            "1": {"condition": {"on_mode": ["modernize"]}},
            "2": {"condition": {"any": [{"if_artifact": "openapi_spec"}, {"unknown": 1}]}},
            "3": {"retry_at": NOW - timedelta(seconds=1)},
            "4": {"retry_at": NOW + timedelta(seconds=30)},
        },
    )
    ctx = ConditionContext(mode="build", artifacts=frozenset({"openapi_spec"}))
    decision = decide(snap(tasks, [], conditions=ctx, dispatch_allowed=False))
    after = decision.statuses
    assert after[uid(1)] is T.SKIPPED
    assert after[uid(2)] is T.READY
    assert after[uid(3)] is T.READY
    assert after[uid(4)] is T.RETRYING
    assert not evaluate_condition({"if_stack_has": "e2e"}, ctx)
    assert evaluate_condition({"all": []}, ctx)


def test_dispatch_order_slots_and_leases() -> None:
    tasks = nodes(
        (1, T.READY),
        (2, T.READY),
        (3, T.READY),
        (4, T.READY),
        **{
            "1": {"critical_path": 2, "priority": 90, "owned_paths": ("app/a/**",)},
            "2": {"critical_path": 5, "priority": 10, "owned_paths": ("app/**",)},
            "3": {"critical_path": 5, "priority": 60, "owned_paths": ("docs/**",)},
            "4": {"critical_path": 1, "priority": 50, "owned_paths": ("web/**",)},
        },
    )
    # Another run's task holds web/**, so t4 must wait even though a slot is free.
    leases = ((uid(99), "web/src/**"),)
    decision = decide(snap(tasks, [], free_slots=3, active_leases=leases))
    # By critical path then priority: t3, t2, then t1 overlaps t2's app/** and t4 is leased.
    assert decision.dispatch == (uid(3), uid(2))
    assert decision.statuses[uid(1)] is T.READY
    assert decision.statuses[uid(4)] is T.READY
    paused = decide(snap(tasks, [], dispatch_allowed=False))
    assert paused.dispatch == ()


def test_held_back_tasks_stay_ready_and_free_their_slot() -> None:
    # 07 §7.2: t2's role used its tokens; it stays ready and t3 takes the slot it would have had.
    tasks = nodes(
        (1, T.READY),
        (2, T.READY),
        (3, T.READY),
        **{"1": {"critical_path": 3}, "2": {"critical_path": 2}, "3": {"critical_path": 1}},
    )
    decision = decide(snap(tasks, [], free_slots=2, held_back=frozenset({uid(2)})))
    assert decision.dispatch == (uid(1), uid(3))
    assert decision.statuses[uid(2)] is T.READY
    assert decision.outcome == "continue"


def test_outcomes() -> None:
    done = nodes((1, T.COMPLETED), (2, T.SKIPPED), (3, T.FAILED), **{"3": {"is_mandatory": False}})
    assert decide(snap(done, [])).outcome == "completed"
    failed = nodes((1, T.COMPLETED), (2, T.BLOCKED))
    assert decide(snap(failed, [])).outcome == "failed"
    waiting = nodes((1, T.WAITING), (2, T.PENDING))
    assert decide(snap(waiting, [DepEdge(uid(2), uid(1))])).outcome == "continue"


# --- scheduler: property-based invariants (E3.2) --------------------------------------------

GLOBS = ["app/**", "app/a/**", "app/b/x.py", "docs/**", "web/**", "tests/**"]
OUTCOMES = ["complete", "complete", "complete", "fail", "retry", "wait"]


@st.composite
def scenarios(draw: st.DrawFn) -> tuple[dict[UUID, TaskNode], list[DepEdge], list[str], int]:
    size = draw(st.integers(min_value=1, max_value=10))
    tasks: dict[UUID, TaskNode] = {}
    for i in range(size):
        owned = tuple(draw(st.lists(st.sampled_from(GLOBS), max_size=2, unique=True)))
        tasks[uid(i + 1)] = TaskNode(
            uid(i + 1),
            f"t{i + 1}",
            T.PENDING,
            priority=draw(st.integers(0, 100)),
            critical_path=draw(st.integers(0, 8)),
            seq=i,
            owned_paths=owned,
            is_mandatory=draw(st.booleans()),
        )
    edges: list[DepEdge] = []
    for later in range(size):  # edges only point backwards: the graph is acyclic
        for earlier in range(later):
            if draw(st.integers(0, 3)) == 0:
                kinds: list[EdgeKind] = ["hard", "hard", "order", "on_failure"]
                kind = draw(st.sampled_from(kinds))
                edges.append(DepEdge(uid(later + 1), uid(earlier + 1), kind))
    outcomes = draw(st.lists(st.sampled_from(OUTCOMES), min_size=80, max_size=80))
    slots = draw(st.integers(min_value=1, max_value=4))
    return tasks, edges, outcomes, slots


def _edge_ok(edge: DepEdge, status: dict[UUID, TaskStatus]) -> bool:
    dep = status[edge.depends_on]
    if edge.kind == "hard":
        return dep in SATISFIED_TASK
    if edge.kind == "order":
        return dep in TERMINAL_TASK
    return dep in {T.FAILED, T.BLOCKED}


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(scenarios())
def test_scheduling_invariants_hold_on_random_graphs(
    scenario: tuple[dict[UUID, TaskNode], list[DepEdge], list[str], int],
) -> None:
    tasks, edges, outcomes, slots = scenario
    status = {tid: node.status for tid, node in tasks.items()}
    retry_at: dict[UUID, datetime] = {}
    retries: dict[UUID, int] = {}
    terminal_seen: dict[UUID, TaskStatus] = {}
    now = NOW
    feed = iter(outcomes * 10)
    for _tick in range(400):
        running = [t for t, s in status.items() if s is T.RUNNING]
        current = {
            tid: TaskNode(
                tid,
                n.key,
                status[tid],
                n.priority,
                n.critical_path,
                n.seq,
                n.owned_paths,
                None,
                retry_at.get(tid),
                n.is_mandatory,
            )
            for tid, n in tasks.items()
        }
        leases = tuple((t, g) for t in running for g in tasks[t].owned_paths)
        decision = decide(
            Snapshot(
                tasks=current,
                edges=tuple(edges),
                now=now,
                free_slots=slots - len(running),
                active_leases=leases,
            )
        )
        before = dict(status)
        status = dict(decision.statuses)
        # Invariant 1: a dispatched task has every incoming edge satisfied.
        for tid in decision.dispatch:
            assert before[tid] in {T.READY, T.RETRYING, T.PENDING}
            assert all(_edge_ok(e, status) for e in edges if e.task_id == tid)
        # Invariant 2: running tasks never hold intersecting owned paths; 3: within slots.
        running = [t for t, s in status.items() if s is T.RUNNING]
        assert len(running) <= slots
        for i, a in enumerate(running):
            for b in running[i + 1 :]:
                assert not any(
                    intersects(x, y) for x in tasks[a].owned_paths for y in tasks[b].owned_paths
                )
        # Invariant 4: a terminal task never changes again.
        for tid, s in status.items():
            if tid in terminal_seen:
                assert s is terminal_seen[tid]
            elif s in TERMINAL_TASK:
                terminal_seen[tid] = s
        # Invariant 5: a blocked task has a failed hard dependency.
        for tid, s in status.items():
            if s is T.BLOCKED:
                assert any(
                    e.kind == "hard" and status[e.depends_on] in FAILED_TASK
                    for e in edges
                    if e.task_id == tid
                )
        assert decision.outcome != "stuck"
        if decision.outcome in {"completed", "failed"}:
            mandatory_ok = all(
                status[t] in SATISFIED_TASK for t, n in tasks.items() if n.is_mandatory
            )
            assert (decision.outcome == "completed") is mandatory_ok
            return
        # A fake executor finishes every running attempt.
        now += timedelta(seconds=5)
        for tid in sorted(running, key=lambda t: tasks[t].seq):
            outcome = next(feed)
            if outcome == "retry" and retries.get(tid, 0) < 2:
                retries[tid] = retries.get(tid, 0) + 1
                status[tid], retry_at[tid] = T.RETRYING, now
            elif outcome == "wait":
                status[tid] = T.WAITING
            elif outcome in {"fail", "retry"}:
                status[tid] = T.FAILED
            else:
                status[tid] = T.COMPLETED
        for tid, s in list(status.items()):
            if s is T.WAITING and tid not in running:
                status[tid] = T.READY  # the question was answered
    pytest.fail("the run did not finish within 400 ticks")


def test_medium_and_large_implementation_tasks_get_a_review() -> None:
    raw = graph(
        task("small", estimate={"complexity": "s"}),
        task("orders", estimate={"complexity": "m"}, requirements=["REQ-0001"], priority=70),
        task("billing", estimate={"complexity": "l"}),
        task("unsized"),
        task(
            "docs",
            role="documentation",
            task_type="generate_docs",
            owned_paths=["docs/**"],
            estimate={"complexity": "l"},
        ),
    )
    assert len(validate(raw).tasks) == 5  # opt-in: plain validation adds nothing
    plan = validate(raw, reviews=True)
    added = {t.key: t for t in plan.tasks if t.task_type == "review_code"}
    assert set(added) == {"review-orders", "review-billing"}
    review = added["review-orders"]
    assert (review.role, review.depends_on, review.owned_paths) == ("code_review", ("orders",), ())
    assert review.read_paths == ("app/orders/**",)
    assert (review.requirements, review.priority, review.gates) == (("REQ-0001",), 70, ())
    assert {"from": "orders", "to": "review-orders", "kind": "hard"} in plan.snapshot()["edges"]
    [final] = plan.checkpoints
    assert {"review-orders", "review-billing"} <= set(final.after)  # the reviews are leaves
    assert "V9 added review-orders: orders is sized m" in plan.notes


def test_a_plan_that_already_reviews_a_task_is_left_alone() -> None:
    raw = graph(
        task("orders", estimate={"complexity": "l"}),
        task(
            "check-orders",
            role="code_review",
            task_type="review_code",
            owned_paths=[],
            depends_on=["orders"],
            gates=[],
        ),
    )
    plan = validate(raw, reviews=True)
    assert [t.key for t in plan.tasks] == ["orders", "check-orders"]
    assert not any(n.startswith("V9") for n in plan.notes)


def test_a_feature_plan_puts_an_impact_analysis_before_every_change() -> None:
    analysis = task(
        "impact", role="architect", task_type="impact_analysis", owned_paths=[], gates=[]
    )
    change = task("orders", depends_on=["impact"])
    indirect = task("billing", depends_on=["orders"])  # after the analysis through `orders`
    plan = validate(graph(analysis, change, indirect), feature=True)
    assert [t.key for t in plan.tasks] == ["impact", "orders", "billing"]

    with pytest.raises(PlanRejectedError) as none:
        validate(graph(task("orders")), feature=True)
    assert "V10 a feature plan needs an impact_analysis task" in none.value.problems[0]

    with pytest.raises(PlanRejectedError) as beside:
        validate(graph(analysis, change, task("users")), feature=True)
    assert beside.value.problems == [
        "V10 users: an implementation task of a feature plan must depend on the "
        "impact_analysis task (directly or through other tasks)"
    ]
    # A build plan has no such rule.
    assert len(validate(graph(task("orders"))).tasks) == 1


def test_a_run_past_its_wall_clock_keeps_validating_once_every_planned_task_is_over() -> None:
    """A real build was cancelled for its wall clock after all of its 160 tasks were done, while
    only its checkpoints were being validated and fixed; a person had to continue it."""
    run: Any = SimpleNamespace(started_at=NOW, wall_clock_limit_s=3600, plan_version=1)

    def tasks(*pairs: tuple[str, str]) -> Any:
        return [SimpleNamespace(inserted_cause=c, status=s) for c, s in pairs]

    late = NOW + timedelta(hours=1, minutes=1)
    building = tasks(("plan", "completed"), ("plan", "running"))
    assert not over_wall_clock(run, building, NOW + timedelta(minutes=59))
    assert over_wall_clock(run, building, late)
    # A change request or a conflict resolution is still the build.
    assert over_wall_clock(run, tasks(("plan", "completed"), ("change_request", "ready")), late)
    checking = tasks(("plan", "completed"), ("plan", "failed"), ("debug", "running"))
    assert not over_wall_clock(run, checking, late)
    assert not over_wall_clock(run, tasks(("plan", "completed")), late)  # a gate job runs
    beyond = NOW + timedelta(hours=CHECKPOINT_WALL_CLOCK_FACTOR, seconds=1)
    assert over_wall_clock(run, checking, beyond)  # a checkpoint that never settles
    assert over_wall_clock(cast(Any, SimpleNamespace(**{**vars(run), "plan_version": 0})), [], late)


def test_a_passing_checkpoint_supersedes_the_failed_ones_before_it() -> None:
    names = ["sprint-1", "sprint-2", "sprint-3", "final"]
    run: Any = SimpleNamespace(
        plan={"checkpoints": [{"name": n, "after": [], "gates": ["compile"]} for n in names]}
    )

    def states() -> dict[str, dict[str, Any]]:
        return {
            "sprint-1": {"status": "failed", "reason": "stagnation"},
            "sprint-2": {"status": "passed"},
            "sprint-3": {"status": "failed"},
            "final": {"status": "running"},
        }

    after_two = states()
    assert supersede(run, after_two, "sprint-2") == ["sprint-1"]
    assert after_two["sprint-1"] == {
        "status": "superseded",
        "reason": "stagnation",
        "by": "sprint-2",
    }
    assert after_two["sprint-3"]["status"] == "failed"  # a later one stays
    at_final = states()
    assert supersede(run, at_final, "final") == ["sprint-1", "sprint-3"]
    # Without a final checkpoint, any failed one decides the run: nothing is superseded.
    alone: Any = SimpleNamespace(plan={"checkpoints": run.plan["checkpoints"][:3]})
    assert supersede(alone, states(), "sprint-2") == []
