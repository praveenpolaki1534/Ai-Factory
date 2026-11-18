"""The production readiness scorecard through the API and its worker job: computed once per
checkpoint commit, kept in the object store, and served with the evidence of each check.
Scripted agents and local gates; no model is called."""

from __future__ import annotations

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.scorecard.service import SCORECARD_JOB, scorecard_assess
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


async def assess(w: World, commit: str) -> None:
    """Run the queued scorecard job the way the worker would."""
    job = Job(
        1,
        w.org,
        "default",
        SCORECARD_JOB,
        {"project_id": str(w.project), "commit": commit},
        1,
        2,
        0,
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"workspace": w.executor.workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    await scorecard_assess(job, ctx)


async def test_a_checkpoint_gets_a_scorecard_with_evidence(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    url = f"{base(w)}/scorecard"
    early = (await owner(w).get(url)).json()
    assert (early["status"], early["areas"]) == ("unavailable", [])

    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    # The first request queues the computation; asking again does not queue a second one.
    pending = (await owner(w).get(url)).json()
    assert (pending["status"], pending["commit_sha"]) == ("pending", state["commit"])
    assert (await owner(w).get(url)).json()["status"] == "pending"
    queued = await owner_sql(
        w.owner_url,
        "SELECT payload->>'commit' FROM jobs WHERE job_type = 'scorecard_assess'",
    )
    assert [q[0] for q in queued] == [state["commit"]]

    await assess(w, state["commit"])
    viewer = await member(w, users, "viewer@scorecard.test", "viewer")
    ready = (await viewer.get(url)).json()
    assert ready["status"] == "ready"
    assert ready["commit_sha"] == state["commit"]
    assert 0 < ready["overall"] <= 10
    assert ready["computed_at"] is not None
    checks = {c["id"]: c for area in ready["areas"] for c in area["checks"]}
    # The scripted service: a FastAPI app with one test file, no CI, no logging set up.
    assert checks["ci"]["status"] == "fail"
    assert checks["ci"]["fix"].startswith("Add a CI workflow")
    assert checks["backend_tests"]["status"] == "warn"
    assert checks["structured_logs"]["status"] == "fail"
    assert checks["secrets"]["status"] == "pass"
    assert "rate_limits" not in checks  # no sign-in to limit
    assert ready["counts"]["fail"] >= 2
    # Computed once: the job finds the stored scorecard and leaves it.
    await assess(w, state["commit"])
    assert (await viewer.get(url)).json()["computed_at"] == ready["computed_at"]

    stranger = await users.register("stranger@scorecard.test", "Elsewhere")
    assert (await stranger.get(url)).status_code == 404
