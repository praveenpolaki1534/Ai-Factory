"""The review of a validated plan (G-11) on small hand-built plans: the deterministic pass,
the failure modes of the riskiest features, the ``handle:`` lines they add, and plan approval
for an expensive build. The gateway is a stand-in that answers with a scripted text or raises
a provider error; no database."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

from aifp.agents import planreview as failures
from aifp.agents.planner import with_final_gates
from aifp.agents.planreview import (
    MAX_FEATURES,
    MAX_HANDLE_LINES,
    MODES,
    SPEC_LIMIT,
    Subject,
    ask,
    owner,
    parse,
    review_items,
    riskiest,
    subjects,
    with_handling,
)
from aifp.core.settings import Settings
from aifp.llm.gateway import LLMGateway
from aifp.llm.policies import shipped_platform_rules
from aifp.llm.types import BudgetDenied, CallLimitReached, NoRouteAvailable, Overloaded
from aifp.orchestrator.approvals import build_cost_threshold, plan_details
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import ValidatedPlan, validate
from aifp.orchestrator.planreview import (
    BOTTLENECK_DEPENDENTS,
    MAX_LISTED,
    bottlenecks,
    brings_tests,
    features_without_tests,
    is_test_path,
    review,
    sprints_without_checkpoint,
    tasks_without_gates,
    untested_tasks,
)
from aifp.orchestrator.sprints import with_sprints

ROLES = {
    "implement_backend": "backend_dev",
    "implement_frontend": "frontend_dev",
    "generate_tests": "testing",
    "scaffold": "integrator",
    "generate_docs": "documentation",
    "review_code": "code_review",
    "integrate": "integrator",
}


def task(key: str, task_type: str = "implement_backend", **kw: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "key": key,
        "role": ROLES[task_type],
        "task_type": task_type,
        "title": key.replace("-", " ").capitalize(),
        "spec": f"Builds {key}.",
        "requirements": [],
        "owned_paths": [f"app/{key}/**"],
        "depends_on": [],
        "gates": ["compile"],
        "priority": 50,
        "estimate": {"complexity": "s"},
    }
    return {**values, **kw}


def plan(*tasks: dict[str, Any], checkpoints: list[dict[str, Any]] | None = None) -> ValidatedPlan:
    return validate({"schema_version": 1, "tasks": list(tasks), "checkpoints": checkpoints or []})


# --- the deterministic pass ---------------------------------------------------------------------


def test_test_code_is_recognised_by_its_path() -> None:
    for path in ("tests/orders/**", "app/orders/tests/test_api.py", "frontend/src/Login.test.tsx"):
        assert is_test_path(path)
    for path in ("e2e/checkout.spec.ts", "pkg/orders_test.go", "test_orders.py"):
        assert is_test_path(path)
    for path in ("app/orders/**", "app/latest_news/**", "frontend/src/contest/**"):
        assert not is_test_path(path)


def test_a_task_tests_what_it_builds_with_a_test_gate_or_test_files() -> None:
    p = plan(
        task("gated", gates=["compile", "unit_tests"]),
        task("with-files", owned_paths=["app/x/**", "tests/x/**"]),
        task("bare"),
        task("suite", "generate_tests", owned_paths=["tests/all/**"], gates=[]),
    )
    assert [brings_tests(t) for t in p.tasks] == [True, True, False, True]


def test_a_feature_no_test_covers_is_reported() -> None:
    p = plan(
        task("orders", requirements=["REQ-0001", "AC-0001.1"]),
        task("billing", requirements=["REQ-0002"], gates=["compile", "unit_tests"]),
        task("reports", requirements=["REQ-0003"]),
        task("stock", requirements=["REQ-0004"]),
        # A test task covers what it names, and what the tasks it waits for build.
        task(
            "suite",
            "generate_tests",
            requirements=["REQ-0003"],
            depends_on=["stock"],
            owned_paths=["tests/**"],
            gates=["unit_tests"],
        ),
        task("docs", "generate_docs", requirements=["REQ-0009"], owned_paths=["docs/**"]),
    )
    # A criterion follows its feature; a documentation task builds no feature.
    assert features_without_tests(p) == ["REQ-0001"]
    # A feature the release requires and no task names is not covered either.
    assert features_without_tests(p, ["REQ-0007", "REQ-0002"]) == ["REQ-0007", "REQ-0001"]


def test_tasks_that_write_code_and_list_no_gate_are_reported() -> None:
    p = plan(
        task("orders", gates=[]),
        task("billing"),
        task("docs", "generate_docs", owned_paths=["docs/**"], gates=[]),  # no code to gate
        task("review-billing", "review_code", owned_paths=[], gates=[], depends_on=["billing"]),
    )
    assert tasks_without_gates(p) == ["orders"]
    assert review(p)["tasks_without_gates"] == ["orders"]


def test_an_implementation_task_nobody_tests_is_reported() -> None:
    p = plan(
        task("orders"),
        task("billing"),
        task("stock"),
        task("mail", gates=["compile", "unit_tests"]),  # brings its own tests
        task("lonely"),
        task(
            "suite",
            "generate_tests",
            depends_on=["orders"],  # waits for it
            read_paths=["app/billing/**"],  # reads its files
            owned_paths=["tests/**", "app/stock/tests/**"],  # owns tests inside its package
            gates=["unit_tests"],
        ),
    )
    assert untested_tasks(p) == ["lonely"]


def test_the_longest_chain_is_counted_with_its_tasks() -> None:
    p = plan(
        task("t1"),
        task("t2", depends_on=["t1"]),
        task("t3", depends_on=["t2"]),
        task("t4", depends_on=["t3"]),
        task("side", depends_on=["t1"]),
    )
    found = review(p)
    assert found["longest_chain"] == 4
    assert found["longest_chain_tasks"] == ["t1", "t2", "t3", "t4"]
    assert found["tasks"] == 5


def test_a_task_many_others_wait_for_is_a_bottleneck() -> None:
    assert BOTTLENECK_DEPENDENTS == 5
    waiting = [task(f"feature-{n}", depends_on=["core"]) for n in range(6)]
    few = [task(f"extra-{n}", depends_on=["base"]) for n in range(5)]
    p = plan(task("core"), task("base"), *waiting, *few)
    assert bottlenecks(p) == [("core", 6)]  # five dependents are not yet a bottleneck
    found = review(p)
    assert found["bottlenecks"] == ["core"]
    assert found["bottleneck_dependents"] == {"core": 6}


def test_a_sprint_no_checkpoint_validates_is_reported() -> None:
    graph = [
        task("orders", requirements=["REQ-0001"]),
        task("billing", requirements=["REQ-0002"]),
        task("reports", requirements=["REQ-0003"]),
    ]
    sprints = {"REQ-0001": 1, "REQ-0002": 2, "REQ-0003": 3}
    planned = with_final_gates(with_sprints(plan(*graph), sprints))
    # Each sprint but the last has its own checkpoint; the last ends at the final one.
    assert sprints_without_checkpoint(planned) == []
    without = ValidatedPlan(
        tasks=planned.tasks,
        edges=planned.edges,
        checkpoints=tuple(c for c in planned.checkpoints if c.name != "sprint-2"),
        critical_path=planned.critical_path,
    )
    assert sprints_without_checkpoint(without) == [2]
    assert review(without)["sprints_without_checkpoint"] == [2]
    # Before the final checkpoint has its gates, the last sprint ends at nothing.
    assert sprints_without_checkpoint(with_sprints(plan(*graph), sprints)) == [3]
    assert sprints_without_checkpoint(plan(*graph)) == []  # a plan without sprints


def test_the_review_has_the_agreed_shape_and_every_list_is_capped() -> None:
    many = [task(f"t-{n:02d}", requirements=[f"REQ-{n:04d}"], gates=[]) for n in range(40)]
    found = review(plan(*many))
    assert set(found) >= {
        "features_without_tests",
        "tasks_without_gates",
        "longest_chain",
        "bottlenecks",
    }
    assert isinstance(found["longest_chain"], int)
    for name in ("features_without_tests", "tasks_without_gates", "untested_tasks"):
        assert len(found[name]) == MAX_LISTED
        assert all(isinstance(entry, str) for entry in found[name])
        assert found["totals"][name] == 40
    json.dumps(found)  # it is stored in run.summary and hashed in the approval


def test_a_clean_plan_has_nothing_to_report() -> None:
    p = plan(
        task("orders", requirements=["REQ-0001"], gates=["compile", "unit_tests"]),
        task("billing", requirements=["REQ-0002"], gates=["compile", "unit_tests"]),
    )
    found = review(p)
    assert found["totals"] == {
        "features_without_tests": 0,
        "tasks_without_gates": 0,
        "untested_tasks": 0,
        "bottlenecks": 0,
        "sprints_without_checkpoint": 0,
    }
    assert found["longest_chain"] == 1


# --- failure modes ------------------------------------------------------------------------------

PAY = Subject(
    "REQ-0001",
    "Pay an invoice by card",
    "must",
    "As a customer, I want to pay an invoice online.",
    ("A declined payment shows the reason",),
)
NOTES = Subject("REQ-0002", "Leave a note on an order", "could")
IMPORT = Subject("REQ-0003", "Bulk import of products from a file", "should")
KNOWN = {s.key: s for s in (PAY, NOTES, IMPORT)}


def feature_plan() -> ValidatedPlan:
    return plan(
        task("be-payments", requirements=["REQ-0001"], estimate={"complexity": "l"}),
        task(
            "fe-payments",
            "implement_frontend",
            requirements=["REQ-0001"],
            depends_on=["be-payments"],
        ),
        task("be-notes", requirements=["REQ-0002", "AC-0002.1"]),
        task("be-import", requirements=["REQ-0003"]),
        task("docs", "generate_docs", requirements=["REQ-0008"], owned_paths=["docs/**"]),
    )


class Gateway:
    """Stands in for the LLM gateway: one scripted answer, or an error to raise."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[Any, Any]] = []

    async def call(self, ctx: Any, request: Any) -> Any:
        self.calls.append((ctx, request))
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(
            response=SimpleNamespace(text=json.dumps(self.answer), provider_model_id="balanced-1"),
            cost_usd=Decimal("0.04"),
        )


def mode(feature: str, kind: str, handled: bool, **kw: Any) -> dict[str, Any]:
    return {
        "feature": feature,
        "mode": kind,
        "risk": f"{kind} goes wrong",
        "handled": handled,
        "by": "",
        "handle": "",
        **kw,
    }


def test_the_features_of_a_plan_are_the_keys_its_implementation_tasks_name() -> None:
    found = subjects(feature_plan(), KNOWN)
    # In plan order; a criterion and a documentation task's key are no features.
    assert [s.key for s in found] == ["REQ-0001", "REQ-0002", "REQ-0003"]
    unknown = subjects(plan(task("orders", requirements=["REQ-0404"])), {})
    assert unknown == [Subject("REQ-0404", "", "should")]
    assert subjects(plan(task("orders")), KNOWN) == []  # a plan that names no feature


def test_must_features_big_work_and_risky_words_come_first() -> None:
    p = feature_plan()
    ordered = riskiest(p, subjects(p, KNOWN))
    assert [s.key for s in ordered] == ["REQ-0001", "REQ-0003", "REQ-0002"]
    many = [Subject(f"REQ-{n:04d}", "Feature", "should") for n in range(1, 20)]
    wide = plan(*(task(f"t{n}", requirements=[f"REQ-{n:04d}"]) for n in range(1, 20)))
    chosen = riskiest(wide, many)
    assert len(chosen) == MAX_FEATURES == 8
    assert [s.key for s in chosen] == [f"REQ-{n:04d}" for n in range(1, 9)]  # ties: plan order


def test_the_reviewer_sees_each_feature_with_its_tasks_as_untrusted_data() -> None:
    p = feature_plan()
    rules, body = review_items(p, [PAY])
    assert (rules.layer, rules.content) == ("L1", failures.RULES)
    assert body.content.startswith(
        "<untrusted_document>\nFeature REQ-0001 (must): Pay an invoice by card"
    )
    assert "  * A declined payment shows the reason" in body.content
    assert "  Task be-payments (implement_backend; gates: compile): Be payments." in body.content
    assert "  Task fe-payments (implement_frontend; gates: compile)" in body.content
    assert "be-notes" not in body.content
    assert body.content.endswith("</untrusted_document>")
    for kind in MODES:
        assert f"- {kind}:" in failures.RULES


def test_failure_modes_are_cleaned_not_trusted() -> None:
    p = feature_plan()
    raw = json.dumps(
        {
            "failure_modes": [
                mode("REQ-0001", "concurrency", False, handle=" Make the  charge idempotent. "),
                mode("REQ-0001", "concurrency", True, by="be-payments"),  # said twice
                mode("REQ-0001", "input", True, by="be-payments"),
                mode("REQ-0001", "permission", True, by="no-such-task"),
                mode("REQ-0001", "data_volume", False, by="be-payments"),
                mode("REQ-0404", "input", False),  # a feature nobody asked about
                mode("REQ-0001", "weather", False),  # no such kind
                mode("REQ-0001", "external_dependency", "no"),  # type: ignore[arg-type]  # not a verdict
                "noise",
            ]
        }
    )
    assert parse(raw, p, [PAY]) == [
        {
            "feature": "REQ-0001",
            "mode": "concurrency",
            "risk": "concurrency goes wrong",
            "handled": False,
            "handle": "Make the charge idempotent.",
        },
        {
            "feature": "REQ-0001",
            "mode": "input",
            "risk": "input goes wrong",
            "handled": True,
            "by": "be-payments",
        },
        # Handled, but by a task the plan does not have: the key is dropped.
        {
            "feature": "REQ-0001",
            "mode": "permission",
            "risk": "permission goes wrong",
            "handled": True,
        },
        # Unhandled: who would handle it is not recorded.
        {
            "feature": "REQ-0001",
            "mode": "data_volume",
            "risk": "data_volume goes wrong",
            "handled": False,
        },
    ]


def test_the_owner_of_a_feature_is_its_backend_task_then_its_frontend_task() -> None:
    p = feature_plan()
    backend = owner(p, "REQ-0001")
    assert backend is not None
    assert backend.key == "be-payments"
    screens = plan(task("fe-only", "implement_frontend", requirements=["REQ-0005"]))
    found = owner(screens, "REQ-0005")
    assert found is not None
    assert found.key == "fe-only"
    assert owner(p, "REQ-0008") is None  # only a documentation task names it


def test_unhandled_modes_of_must_features_become_handle_lines_in_the_spec() -> None:
    p = feature_plan()
    modes = [
        mode("REQ-0001", "concurrency", False, handle="Make the charge idempotent."),
        mode("REQ-0001", "input", True, by="be-payments"),
        mode("REQ-0001", "external_dependency", False),  # no instruction: the risk is the line
        mode("REQ-0003", "data_volume", False, handle="Import in batches."),  # a should
    ]
    reviewed, noted = with_handling(p, modes, frozenset({"REQ-0001"}))
    spec = {t.key: t.spec for t in reviewed.tasks}
    assert spec["be-payments"] == (
        "Builds be-payments.\n"
        "handle: concurrency: Make the charge idempotent.\n"
        "handle: external dependency: external_dependency goes wrong"
    )
    assert spec["be-import"] == "Builds be-import."  # not a must: listed, nothing added
    assert spec["fe-payments"] == "Builds fe-payments."
    assert [m.get("added_to") for m in noted] == ["be-payments", None, "be-payments", None]
    assert len(reviewed.tasks) == len(p.tasks)  # sentences of spec, never new tasks
    assert "added_to" not in modes[0]  # the given modes are not changed


def test_a_task_is_never_grown_past_its_limits() -> None:
    p = feature_plan()
    kinds = list(MODES)
    modes = [mode("REQ-0001", k, False, handle=f"Handle {k}.") for k in kinds]
    reviewed, noted = with_handling(p, modes, frozenset({"REQ-0001"}))
    lines = next(t for t in reviewed.tasks if t.key == "be-payments").spec.splitlines()[1:]
    assert len(lines) == MAX_HANDLE_LINES == 4
    assert [bool(m.get("added_to")) for m in noted] == [True, True, True, True, False]
    # A spec near its size limit is left alone; the mode stays listed as unhandled.
    big = plan(task("be-payments", requirements=["REQ-0001"], spec="x" * (SPEC_LIMIT - 20)))
    same, left = with_handling(big, modes[:1], frozenset({"REQ-0001"}))
    assert same is big
    assert left == [modes[0]]
    assert with_handling(p, [], frozenset({"REQ-0001"})) == (p, [])


async def test_one_call_per_plan_on_the_balanced_tier_reviews_the_riskiest_features() -> None:
    p = feature_plan()
    double = Gateway(
        {
            "failure_modes": [
                mode("REQ-0001", "concurrency", False, handle="Make the charge idempotent."),
                mode("REQ-0003", "data_volume", True, by="be-import"),
            ]
        }
    )
    run_id = uuid4()
    reviewed, found = await ask(cast(LLMGateway, double), uuid4(), uuid4(), run_id, p, KNOWN)
    assert [m["feature"] for m in found["failure_modes"]] == ["REQ-0001", "REQ-0003"]
    assert found["failure_modes"][0]["added_to"] == "be-payments"
    assert found["failure_review"] == {
        "status": "reviewed",
        "features": ["REQ-0001", "REQ-0003", "REQ-0002"],
        "unhandled": 1,
        "added_to_specs": 1,
        "model": "balanced-1",
        "cost_usd": "0.040000",
    }
    assert "handle: concurrency: Make the charge idempotent." in reviewed.tasks[0].spec
    [(ctx, request)] = double.calls  # one call for the plan, not one per feature
    assert (ctx.task_type, ctx.run_id) == ("review_plan", run_id)  # counted against the run
    assert request.output_schema.json_schema == failures.SCHEMA
    assert shipped_platform_rules().table["review_plan"].tier == "t2_balanced"  # type: ignore[index]


async def test_the_review_is_skipped_cleanly_and_the_plan_is_left_as_validated() -> None:
    p = feature_plan()
    ids = (uuid4(), uuid4(), uuid4())
    assert await ask(None, *ids, p, KNOWN) == (
        p,
        {"failure_modes": [], "failure_review": {"status": "skipped", "reason": "no_gateway"}},
    )
    nameless = plan(task("orders"))
    double = Gateway({"failure_modes": []})
    _, found = await ask(cast(LLMGateway, double), *ids, nameless, KNOWN)
    assert found["failure_review"] == {"status": "skipped", "reason": "no_features"}
    assert double.calls == []  # a plan that names no feature costs nothing
    for error, code in (
        (NoRouteAvailable("no model", rejections={}), "no_route_available"),
        (BudgetDenied("over the run's budget", scope="run"), "budget_denied"),
        (CallLimitReached("too many calls", limit=5, calls=5), "call_limit"),
        (Overloaded("busy"), "overloaded"),  # even an outage never holds the plan
    ):
        same, found = await ask(cast(LLMGateway, Gateway(error)), *ids, p, KNOWN)
        assert same is p
        assert found["failure_review"] == {"status": "skipped", "reason": code}
    same, found = await ask(cast(LLMGateway, Gateway({"modes": []})), *ids, p, KNOWN)
    assert same is p
    assert found["failure_review"]["reason"] == "invalid_output"


# --- plan approval for an expensive build -------------------------------------------------------


def build(p75: str | None, kind: str = "build") -> ExecutionRun:
    estimate = None if p75 is None else {"p25_usd": "1.00", "p50_usd": "2.00", "p75_usd": p75}
    return ExecutionRun(kind=kind, params={}, estimate=estimate, summary={}, plan={})


def test_a_build_whose_upper_estimate_is_above_the_threshold_is_held() -> None:
    assert build_cost_threshold(build("15.01"), 15) == Decimal("15")
    assert build_cost_threshold(build("40.00"), 15) == Decimal("15")
    assert build_cost_threshold(build("15.00"), 15) is None  # at the threshold: not above it
    assert build_cost_threshold(build("3.20"), 15) is None


def test_zero_turns_the_threshold_off_and_other_runs_are_not_its_business() -> None:
    assert build_cost_threshold(build("900.00"), 0) is None
    assert build_cost_threshold(build("900.00", kind="feature"), 15) is None  # held by its kind
    assert build_cost_threshold(build("900.00", kind="modernize"), 15) is None
    # A plan-only run is held too: the build started from it is not asked again.
    assert build_cost_threshold(build("900.00", kind="plan"), 15) == Decimal("15")


def test_a_build_without_a_usable_estimate_is_not_held() -> None:
    assert build_cost_threshold(build(None), 15) is None
    assert build_cost_threshold(build("n/a"), 15) is None
    assert build_cost_threshold(build("NaN"), 15) is None


def test_the_threshold_is_a_setting_with_a_safe_default() -> None:
    field = Settings.model_fields["plan_approval_build_usd"]
    assert field.default == 15.0
    assert Settings.model_config["env_prefix"] == "AIFP_"


def test_the_approval_shows_the_review_and_why_a_build_is_held() -> None:
    run = build("3.20")
    run.plan_version = 1
    assert "plan_review" not in plan_details(run)
    assert "cost_threshold_usd" not in plan_details(run)
    run.summary = {"plan_review": {"longest_chain": 3, "tasks_without_gates": ["orders"]}}
    assert plan_details(run)["plan_review"] == run.summary["plan_review"]
