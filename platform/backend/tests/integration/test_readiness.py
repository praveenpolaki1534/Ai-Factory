"""The readiness loop end to end (04 §10.8): a completed build is scored, and below the target a
fix run starts by itself, its plan approved without a person; the loop stops when the target is
met, when a round does not raise the score, or when a fix run fails. Scripted agents and local
gates; no model is called."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.worker import JobContext
from aifp.orchestrator import approvals, readiness, service
from aifp.scorecard import fixes
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def review(w: World, payload: dict[str, Any]) -> dict[str, Any] | None:
    """One step of the loop, the way the worker runs it."""
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"workspace": w.executor.workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    return await readiness.review(ctx, w.org, payload)


async def deliver(w: World) -> str:
    """A build that completes with a new version; returns its commit."""
    gates_on(w)
    assert w.executor.gates is not None
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()
    commit: str = state["commit"]
    return commit


async def allow_rounds(w: World, rounds: int) -> None:
    """A project that asks for more rounds than the single default one."""
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET settings = settings || CAST(:s AS jsonb) WHERE id = :p",
        {"p": w.project, "s": f'{{"readiness": {{"max_rounds": {rounds}}}}}'},
    )


async def system_runs(w: World) -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT id, run_no, kind, params->'options'->>'skip_plan_approval', "
        "params->'readiness'->>'round', params->>'prompt', params->'constraints', parent_run_id "
        "FROM execution_runs WHERE trigger = 'system' ORDER BY run_no",
    )
    return [tuple(r) for r in rows]


async def test_a_delivery_under_the_target_is_fixed_without_asking(world: World) -> None:  # noqa: F811
    w = world
    await allow_rounds(w, 3)
    commit = await deliver(w)
    # The completed build queued its review.
    queued = await owner_sql(
        w.owner_url,
        "SELECT payload->>'run_id' FROM jobs WHERE job_type = 'readiness_review'",
    )
    assert [q[0] for q in queued] == [str(w.run_id)]

    loop = await review(w, {"run_id": str(w.run_id), "job_id": 1})
    assert loop is not None
    assert (loop["status"], loop["round"], loop["target"]) == ("fixing", 1, 8.5)
    [scored] = loop["rounds"]
    assert (scored["round"], scored["commit"]) == (0, commit)
    assert scored["score"] < 8.5  # the scripted service has no CI, no logging set up...

    # The fix round: a feature run started by the system, its plan approved without a person.
    [fix] = await system_runs(w)
    fix_id, fix_no, kind, skip, round_no, prompt, constraints, parent = fix
    assert (kind, skip, round_no, parent) == ("feature", "true", "1", w.run_id)
    assert loop["fix_run_no"] == fix_no
    assert prompt.startswith("Raise the production readiness of the application")
    assert f"scored the current version {scored['score']}/10" in prompt
    assert "Add a CI workflow" in prompt
    assert constraints == list(fixes.CONSTRAINTS)
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, fix_id)
        assert not await approvals.plan_approval_required(s, run)

    # The Delivery page sees the loop.
    page = (await owner(w).get(f"{base(w)}/scorecard")).json()
    assert page["target"] == 8.5
    assert (page["readiness"]["status"], page["readiness"]["fix_run_no"]) == ("fixing", fix_no)
    assert [r["round"] for r in page["readiness"]["rounds"]] == [0]
    # The same job delivered again takes no second step.
    assert await review(w, {"run_id": str(w.run_id), "job_id": 1}) is None
    assert len(await system_runs(w)) == 1

    # The round ends on a version that scores no better: the loop stops instead of spending.
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'completed', completed_at = now(), "
        "checkpoint_end_id = (SELECT current_version_id FROM projects WHERE id = :p) "
        "WHERE id = :r",
        {"p": w.project, "r": fix_id},
    )
    loop = await review(w, {"run_id": str(fix_id), "job_id": 2})
    assert loop is not None
    assert (loop["status"], loop["fix_run_id"]) == ("stalled", None)
    assert [r["round"] for r in loop["rounds"]] == [0, 1]
    assert len(await system_runs(w)) == 1


async def test_a_delivery_that_meets_the_target_is_left_alone(world: World) -> None:  # noqa: F811
    w = world
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET settings = settings || CAST(:s AS jsonb) WHERE id = :p",
        {"p": w.project, "s": '{"readiness": {"target": 1}}'},
    )
    await deliver(w)
    loop = await review(w, {"run_id": str(w.run_id), "job_id": 1})
    assert loop is not None
    assert (loop["status"], loop["target"]) == ("met", 1.0)
    assert await system_runs(w) == []


async def fail_run(w: World, run_id: Any) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'failed', completed_at = now(), "
        "failure_reason = 'all_blocked' WHERE id = :r",
        {"r": run_id},
    )


async def test_one_fallback_round_by_default(world: World) -> None:  # noqa: F811
    """A build checks its own work as it goes, so the loop's default is a single round."""
    w = world
    await deliver(w)
    loop = await review(w, {"run_id": str(w.run_id), "job_id": 1})
    assert loop is not None
    assert (loop["status"], loop["max_rounds"]) == ("fixing", 1)
    [fix] = await system_runs(w)
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'completed', completed_at = now(), "
        "checkpoint_end_id = (SELECT current_version_id FROM projects WHERE id = :p) "
        "WHERE id = :r",
        {"p": w.project, "r": fix[0]},
    )
    loop = await review(w, {"run_id": str(fix[0]), "job_id": 2})
    assert loop is not None
    assert loop["status"] == "exhausted"
    assert "after 1 fix round;" in loop["reason"]
    assert len(await system_runs(w)) == 1


async def test_a_failed_fix_round_is_tried_once_more(world: World) -> None:  # noqa: F811
    w = world
    await allow_rounds(w, 3)
    await deliver(w)
    loop = await review(w, {"run_id": str(w.run_id), "job_id": 1})
    assert loop is not None
    [first] = await system_runs(w)
    await fail_run(w, first[0])

    # The version stayed as it was: a fresh plan from it, without judging the round's gain.
    loop = await review(w, {"run_id": str(first[0]), "job_id": 2})
    assert loop is not None
    assert (loop["status"], loop["round"], loop["failures"]) == ("fixing", 2, 1)
    assert f"Fix run #{first[1]} ended failed" in loop["reason"]
    assert loop["reason"].endswith("trying again")
    assert [r["round"] for r in loop["rounds"]] == [0]  # no new version was scored
    first_again, second = await system_runs(w)
    assert first_again[0] == first[0]
    assert (second[4], second[7]) == ("2", first[0])

    # A second failure ends the loop.
    await fail_run(w, second[0])
    loop = await review(w, {"run_id": str(second[0]), "job_id": 3})
    assert loop is not None
    assert loop["status"] == "failed"
    assert f"Fix run #{second[1]} ended failed" in loop["reason"]
    assert len(await system_runs(w)) == 2


async def test_a_person_starts_the_loop_for_a_project_built_before_it(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    url = f"{base(w)}/readiness"
    early = await owner(w).post(url)
    assert early.status_code == 409  # nothing delivered yet (and the build is still going on)
    await deliver(w)
    viewer = await member(w, users, "viewer@readiness.test", "viewer")
    assert (await viewer.post(url)).status_code == 403

    started = await owner(w).post(url)
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "queued"
    [job] = await owner_sql(
        w.owner_url,
        "SELECT id, payload->>'project_id', payload->>'requested_by' FROM jobs "
        "WHERE job_type = 'readiness_review' AND payload ? 'project_id'",
    )
    assert job[1] == str(w.project)
    loop = await review(w, {"project_id": job[1], "requested_by": job[2], "job_id": job[0]})
    assert loop is not None
    assert (loop["origin"], loop["status"], loop["round"]) == ("manual", "fixing", 1)
    [fix] = await system_runs(w)
    assert fix[7] is None  # no run to follow: the person asked
    requested = await owner_sql(
        w.owner_url, "SELECT requested_by FROM execution_runs WHERE id = :r", {"r": fix[0]}
    )
    assert str(requested[0][0]) == job[2]
    # While the fix round runs, a second start is refused.
    assert (await owner(w).post(url)).status_code == 409
    assert UUID(str(fix[0]))
