"""The review gates end to end (04 §11.5, 08 §B2): a reviewer's blocking finding fails the
gate and goes to the file's owner as a fix; after the fix the reviewer looks again and the
gate passes. Scripted agents; no real model is called: the second opinion on a blocking
finding (aifp.gates.review_check) gets the script's default text, which is not a valid
answer, so the finding blocks as the reviewer said."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_followups import ROUTES, patch, report
from tests.integration.test_run_views import base, owner

REVIEW = task(
    "review",
    role="code_review",
    task_type="review_code",
    owned_paths=[],
    read_paths=["app/**"],
    depends_on=["api"],
)
BLOCKING = {
    "id": "rev-1",
    "severity": "error",
    "confidence": "high",
    "category": "correctness",
    "file": "app/api/routes.py",
    "line": 1,
    "quote": "ROUTES = []",
    "summary": "ROUTES is empty, so no route is ever served",
    "suggested_fix": "Add 'jobs' to ROUTES.",
}
NOTE = {
    "id": "rev-2",
    "severity": "warning",
    "confidence": "medium",
    "category": "maintainability",
    "file": "app/api/routes.py",
    "summary": "ROUTES has no type annotation",
}


def review(summary: str, findings: list[dict[str, Any]] | None) -> list[Any]:
    payload = {} if findings is None else {"findings": findings}
    return [
        (
            "task.report",
            {
                "status": "completed",
                "summary": summary,
                "changed_files": [],
                "role_payload": payload,
            },
        )
    ]


async def review_gates(w: World, gate: str = "code_review") -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT attempt, status, blocking, scope, cardinality(evidence_exec_ids), "
        "jsonb_array_length(result->'blockers') FROM quality_gate_results "
        "WHERE gate_type = :gate AND scope = 'task' ORDER BY created_at",
        {"gate": gate},
    )
    return [tuple(r) for r in rows]


async def test_a_blocking_finding_is_fixed_and_reviewed_again(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()  # api merged; the review is dispatched

    w.provider.turns = [review("One defect.", [BLOCKING, NOTE])]
    assert await w.execute("review") is Outcome.CHANGE_REQUEST
    assert await review_gates(w) == [(1, "fail", True, "task", 0, 1)]
    reviewer = await w.task("review")
    assert (reviewer.status, reviewer.wait_reason) == ("waiting", "change_request")
    follow = await w.task("cr-review-1")
    assert (follow.role, follow.owned_paths) == ("backend_dev", ["app/api/routes.py"])
    assert "ROUTES is empty" in follow.spec["goal"]
    assert "Suggested fix: Add 'jobs' to ROUTES." in follow.spec["goal"]
    assert "no type annotation" not in follow.spec["goal"]  # only what blocks is sent

    await w.tick()  # the fix is dispatched
    w.provider.turns = [
        [patch("app/api/routes.py", ROUTES, "ROUTES = []", "ROUTES = ['jobs']")],
        [report("Added the jobs route.", ["app/api/routes.py"])],
    ]
    assert await w.execute("cr-review-1") is Outcome.REPORTED
    await w.tick()  # the fix merged: the reviewer is dispatched again

    w.provider.turns = [review("Fixed; one note left.", [NOTE])]
    assert await w.execute("review") is Outcome.REPORTED
    assert await review_gates(w) == [
        (1, "fail", True, "task", 0, 1),
        (2, "warn", False, "task", 0, 0),
    ]
    assert (await w.task("review")).status == "completed"

    latest = (await owner(w).get(f"{base(w)}/gates")).json()["items"]
    [gate] = [g for g in latest if g["gate_type"] == "code_review"]
    assert (gate["status"], gate["attempt"], gate["blockers_count"]) == ("warn", 2, 0)
    detail = (await owner(w).get(f"{base(w)}/gates/{gate['id']}")).json()["result"]
    assert detail["metrics"]["warnings"] == 1
    assert detail["metrics"]["non_blocking"][0]["id"] == "rev-2"


async def test_a_security_reviewer_blocks_like_a_code_reviewer(world: World) -> None:  # noqa: F811
    """The security role reports findings in the code review's shape (04 §11.6): a blocking one
    goes to the file's owner as a fix, and the security review waits for it."""
    w = world
    security_review = task(
        "security-review",
        role="security",
        task_type="security_review",
        owned_paths=[],
        read_paths=["app/**"],
        depends_on=["api"],
    )
    await plan(w, task("api", owned_paths=["app/api/**"]), security_review)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()

    hole = {
        **BLOCKING,
        "id": "sec-1",
        "category": "security",
        "summary": "Any visitor can list every account: the route has no role check",
        "suggested_fix": "Require the admin role on the accounts route.",
    }
    w.provider.turns = [review("One hole.", [hole])]
    assert await w.execute("security-review") is Outcome.CHANGE_REQUEST
    # Recorded under its own gate type, not as a code review.
    assert await review_gates(w, "security_review") == [(1, "fail", True, "task", 0, 1)]
    assert await review_gates(w) == []
    # The checkpoint's code_review gate still counts it.
    open_ = await final_review(w)
    assert (open_.status, open_.metrics["review_tasks"]) == ("fail", ["security-review"])
    reviewer = await w.task("security-review")
    assert (reviewer.status, reviewer.wait_reason) == ("waiting", "change_request")
    follow = await w.task("cr-security-review-1")
    assert (follow.role, follow.owned_paths) == ("backend_dev", ["app/api/routes.py"])
    assert "no role check" in follow.spec["goal"]


async def test_a_review_without_findings_is_not_a_verdict(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()

    w.provider.turns = [review("Looks fine.", None)]  # no `findings` at all
    assert await w.execute("review") is Outcome.FAILED
    assert await review_gates(w) == []
    reviewer = await w.task("review")
    assert reviewer.status != "completed"
    [execution] = await owner_sql(
        w.owner_url,
        "SELECT error_class FROM agent_executions WHERE task_id = :t",
        {"t": reviewer.id},
    )
    assert execution[0] == "output_invalid"


async def final_review(w: World) -> Any:
    """The ``code_review`` gate as a final checkpoint runs it."""
    from aifp.gates.runner import GateRunner

    repo = w.executor.workspace.repo_dir(w.org, w.project)
    head = await w.executor.workspace.rev_parse(repo, "HEAD")
    assert head is not None
    [outcome] = await GateRunner(w.sessions, None).run(
        organization_id=w.org,
        project_id=w.project,
        run_id=w.run_id,
        task_id=None,
        gates=["code_review"],
        workdir=repo,
        commit_sha=head,
        scope="final",
    )
    return outcome


async def test_the_final_review_gate_follows_the_latest_task_reviews(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    nothing = await final_review(w)
    assert (nothing.status, nothing.reason) == ("not_run", "no code review ran in this run")

    w.provider.turns = [review("One defect.", [BLOCKING])]
    assert await w.execute("review") is Outcome.CHANGE_REQUEST
    open_ = await final_review(w)
    assert (open_.status, open_.metrics["failing"]) == ("fail", 1)
    [blocker] = open_.blockers
    assert (blocker["id"], blocker["review_task"]) == ("rev-1", "review")

    await w.tick()
    w.provider.turns = [
        [patch("app/api/routes.py", ROUTES, "ROUTES = []", "ROUTES = ['jobs']")],
        [report("Added the jobs route.", ["app/api/routes.py"])],
    ]
    assert await w.execute("cr-review-1") is Outcome.REPORTED
    await w.tick()
    w.provider.turns = [review("Fixed.", [])]
    assert await w.execute("review") is Outcome.REPORTED
    closed = await final_review(w)
    assert (closed.status, closed.blockers, closed.metrics["reviews"]) == ("pass", [], 1)
    stored = await owner_sql(
        w.owner_url,
        "SELECT status FROM quality_gate_results WHERE gate_type = 'code_review' "
        "AND scope = 'final' ORDER BY created_at",
    )
    assert [s[0] for s in stored] == ["not_run", "fail", "pass"]


async def test_past_the_fix_rounds_a_code_review_warns_and_a_security_review_still_fails(
    world: World,  # noqa: F811
) -> None:
    """After as many fix rounds as a task may ask for, what a code reviewer still finds is a
    warning for the owners; a security finding stays blocking until it is fixed."""
    w = world
    security_review = task(
        "security-review",
        role="security",
        task_type="security_review",
        owned_paths=[],
        read_paths=["app/**"],
        depends_on=["api"],
    )
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW, security_review)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    rounds = '[{"kind": "change"}, {"kind": "change"}, {"kind": "change"}]'
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET spec = jsonb_set(spec, '{change_requests}', "
        "CAST(:c AS jsonb)) WHERE task_key IN ('review', 'security-review')",
        {"c": rounds},
    )
    w.provider.turns = [review("Still one defect.", [BLOCKING])]
    await w.execute("review")
    w.provider.turns = [
        review("Still one hole.", [{**BLOCKING, "id": "sec-1", "category": "security"}])
    ]
    await w.execute("security-review")
    rows = await owner_sql(
        w.owner_url,
        "SELECT t.task_key, g.gate_type, g.status FROM quality_gate_results g "
        "JOIN execution_tasks t ON t.id = g.task_id "
        "WHERE g.gate_type IN ('code_review', 'security_review') ORDER BY t.task_key",
    )
    assert [tuple(r) for r in rows] == [
        ("review", "code_review", "warn"),
        ("security-review", "security_review", "fail"),
    ]


async def test_a_blocking_finding_whose_quote_is_not_in_the_file_only_warns(
    world: World,  # noqa: F811
) -> None:
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()

    w.provider.turns = [review("One defect.", [{**BLOCKING, "quote": "ROUTES = None"}])]
    assert await w.execute("review") is Outcome.REPORTED  # no fix cycle starts
    assert await review_gates(w) == [(1, "warn", False, "task", 0, 0)]
    [row] = await owner_sql(
        w.owner_url,
        "SELECT result->'metrics'->'non_blocking'->0 FROM quality_gate_results "
        "WHERE gate_type = 'code_review' AND scope = 'task'",
    )
    assert (row[0]["evidence"], row[0]["confidence"]) == ("unverified", "medium")


async def test_past_the_fix_rounds_a_security_reviewers_other_findings_soften(
    world: World,  # noqa: F811
) -> None:
    """P10 slice 21. In the 10-build load test a security review blocked nine times: three real
    security findings were fixed, then a performance finding kept failing it; every further
    change request was refused (``tool_error``) and retried until the build was cancelled.
    Past the fix rounds, a security reviewer's findings outside the ``security`` category are
    warnings like a code reviewer's; its security findings fail the task once, not retried
    (``stagnation``, reason ``review_unresolved``), and no change request is asked for."""
    w = world
    reviews = [
        task(key, role="security", task_type="security_review", owned_paths=[],
             read_paths=["app/**"], depends_on=["api"])
        for key in ("performance-review", "security-review")
    ]  # fmt: skip
    await plan(w, task("api", owned_paths=["app/api/**"]), *reviews)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET spec = jsonb_set(spec, '{change_requests}', "
        "CAST(:c AS jsonb)) WHERE task_key IN ('performance-review', 'security-review')",
        {"c": '[{"kind": "change"}, {"kind": "change"}, {"kind": "change"}]'},
    )
    slow = {**BLOCKING, "id": "sec-1", "category": "performance",
            "summary": "GET /jobs deep-copies every job under the store lock"}  # fmt: skip
    hole = {**BLOCKING, "id": "sec-2", "category": "security",
            "summary": "Any client can read every job, including other users' ones"}  # fmt: skip
    w.provider.turns = [review("Still slow.", [slow])]
    await w.execute("performance-review")
    w.provider.turns = [review("Still one hole.", [hole, slow])]
    await w.execute("security-review")

    rows = await owner_sql(
        w.owner_url,
        "SELECT t.task_key, g.status, g.result FROM quality_gate_results g JOIN execution_tasks t "
        "ON t.id = g.task_id WHERE t.task_key IN ('performance-review', 'security-review')",
    )
    found = {r.task_key: r for r in rows}
    assert found["performance-review"].status == "warn"
    assert found["performance-review"].result["metrics"]["softened"][0]["category"] == "performance"
    strict = found["security-review"]
    assert strict.status == "fail"
    assert [b["category"] for b in strict.result["blockers"]] == ["security"]
    assert [b["category"] for b in strict.result["metrics"]["softened"]] == ["performance"]

    assert (await w.task("performance-review")).status == "completed"
    failed = await w.task("security-review")
    assert failed.status == "failed"  # once: not retryable
    assert failed.last_error is not None
    assert failed.last_error["error_class"] == "stagnation"
    assert failed.last_error["reason"] == "review_unresolved"
    assert "other users" in failed.last_error["message"]
    [asked] = await owner_sql(
        w.owner_url, "SELECT count(*) FROM execution_tasks WHERE inserted_cause = 'change_request'"
    )
    assert asked[0] == 0
