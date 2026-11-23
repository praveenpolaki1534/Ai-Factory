"""Planner and run start (04 §10, 13 §2.9): plan-only runs, building from a plan, end-to-end
build from a prompt, repair rounds with validator feedback, planning_failed, and API checks.
Scripted providers stand in for the model; nothing calls a real provider."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.definitions import seed_agent_definitions
from aifp.agents.planner import Planner, run_plan
from aifp.core.db import tenant_transaction
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.llm.types import ContentBlock, LLMRequest, LLMResponse, StopReason
from aifp.orchestrator import service
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.tick import tick
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    FixedUsage,
    app_sessions,
    gateway,
    system_sessions,
    verify_all,
)
from tests.integration.test_registry import seed

MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-1")
PROMPT = "Create a FastAPI service with /health and an in-memory /items CRUD, with tests."


# The delivery stages a build plan gets when the planner leaves them out (V11), in order.
STAGE_KEYS = [
    "requirements-analysis",
    "architecture-design",
    "database-design",
    "api-integration",
    "security-review",
    "deployment-setup",
    "project-docs",
]


def graph(*, cycle: bool = False) -> dict[str, Any]:
    tasks = [
        {"key": "scaffold", "role": "integrator", "task_type": "scaffold", "title": "Scaffold",
         "spec": "FastAPI app skeleton with /health.", "requirements": [],
         "owned_paths": ["app/main.py", "app/__init__.py", "pyproject.toml", "requirements.txt"],
         "depends_on": ["items-tests"] if cycle else [], "gates": ["compile"], "priority": 90,
         "estimate": {"complexity": "s"}},
        {"key": "items-api", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Items CRUD", "spec": "In-memory /items CRUD.", "requirements": [],
         "owned_paths": ["app/items/**"], "depends_on": ["scaffold"], "gates": ["compile"],
         "priority": 70},
        {"key": "items-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Items tests", "spec": "pytest for /health and /items.", "requirements": [],
         "owned_paths": ["tests/**"], "depends_on": ["items-api"], "gates": ["unit_tests"],
         "priority": 60},
    ]  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


@dataclass
class Answers(FixedUsage):
    answers: list[str] = field(default_factory=list)
    requests: list[LLMRequest] = field(default_factory=list)

    async def call(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        self.calls += 1
        await asyncio.sleep(0)
        text = self.answers.pop(0) if self.answers else "{}"
        return LLMResponse(
            content=(ContentBlock.of_text(text),),
            stop_reason=StopReason.END_TURN,
            stop_details=None,
            usage=self.usage,
            provider_model_id=self.model or req.model_config_id,
            provider_request_id=f"req-{self.calls}",
            latency_ms=2,
        )


@dataclass
class World:
    user: ApiUser
    project: UUID
    sessions: async_sessionmaker[AsyncSession]
    provider: Answers
    planner: Planner
    owner_url: str
    users: Users

    @property
    def base(self) -> str:
        return f"/api/v1/projects/{self.project}"

    async def tick(self, run_id: UUID) -> str:
        async with (
            self.sessions() as s,
            tenant_transaction(s, user_id=None, org_id=self.user.org_id),
        ):
            return (await tick(s, run_id)).status

    async def plan_job(self, run_id: UUID, attempts: int = 1) -> None:
        job = Job(
            1, self.user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, attempts, 5, 0
        )
        await run_plan(
            job, JobContext(app_sessions=self.sessions, services={"planner": self.planner})
        )

    async def owner_sql(self, sql: str) -> list[Any]:
        return await owner_sql(self.owner_url, sql)

    async def owner_sql_jobs(self, job_type: str) -> list[str]:
        rows = await owner_sql(
            self.owner_url, "SELECT dedupe_key FROM jobs WHERE job_type = :t", {"t": job_type}
        )
        return [r[0] for r in rows]

    async def user_viewer(self) -> ApiUser:
        viewer = await self.users.register("viewer@runs.test", "Elsewhere")
        await add_org_member(self.owner_url, self.user.org_id, viewer.id, "member")
        grant = await self.user.put(f"{self.base}/members/{viewer.id}", json={"role": "viewer"})
        assert grant.status_code in {200, 201}, grant.text
        return viewer

    async def run(self, run_id: UUID) -> ExecutionRun:
        async with (
            self.sessions() as s,
            tenant_transaction(s, user_id=None, org_id=self.user.org_id),
        ):
            return await service.get_run(s, self.project, run_id)


@pytest.fixture
async def world(
    users: Users,
    db_urls: tuple[str, str],
    system_url: str,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> World:
    await seed(system_url)
    await verify_all(db_urls[1])
    async with system_sessions() as session, session.begin():
        await seed_agent_definitions(session)
    user = await users.register("planner@runs.test", "Planner Co")
    project = await user.post("/api/v1/projects", json={"name": "Items", "mode": "build"})
    # These tests plan from scratch: a product without a chosen stack would start from the kit.
    await owner_sql(
        db_urls[1],
        "UPDATE projects SET settings = settings || CAST(:s AS jsonb) WHERE id = :p",
        {"p": UUID(project.json()["id"]), "s": '{"starter_kit": false}'},
    )
    provider = Answers()
    planner = Planner(
        sessions=app_sessions, llm=gateway(app_sessions, dict.fromkeys(MODELS, provider))
    )
    return World(
        user, UUID(project.json()["id"]), app_sessions, provider, planner, db_urls[1], users
    )


async def test_plan_run_then_execute_builds_from_the_plan(world: World) -> None:
    w = world
    headers = {"Idempotency-Key": "plan-1"}
    started = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT}, headers=headers)
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["kind"], body["status"]) == ("plan", "queued")
    again = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT}, headers=headers)
    assert again.json()["id"] == body["id"]  # same Idempotency-Key, same run
    run_id = UUID(body["id"])

    assert await w.tick(run_id) == "running"
    [job] = await w.owner_sql_jobs("run_plan")
    assert job == f"plan:{run_id}"

    w.provider.answers = [json.dumps(graph())]
    await w.plan_job(run_id)
    planned = await w.run(run_id)
    assert planned.plan_version == 1
    # The planner's tasks, then the delivery stages it left out (V11).
    assert [t["key"] for t in (planned.plan or {})["tasks"]] == [
        "scaffold",
        "items-api",
        "items-tests",
        *STAGE_KEYS,
    ]
    # The planner saw the orchestrator playbook, the request and the structured-output schema.
    request = w.provider.requests[0]
    assert request.output_schema is not None
    assert "You are the orchestrator agent" in (request.system[0].text or "")
    assert PROMPT in (request.messages[0].content[-1].text or "")
    assert await w.tick(run_id) == "completed"  # a plan run stores the plan and ends

    build = await w.user.post(f"{w.base}/execute", json={})
    assert build.status_code == 202, build.text
    build_id = UUID(build.json()["id"])
    assert build.json()["plan_version"] == 1  # built from the latest plan run
    build_plan = (await w.user.get(f"{w.base}/runs/{build_id}/plan")).json()
    [final] = [c for c in build_plan["checkpoints"] if c["name"] == "final"]
    assert final["gates"] == [
        "compile",
        "unit_tests",
        "backend_start",
        "security",
    ]  # inherited (08 §B8)
    await w.tick(build_id)
    tasks = (await w.user.get(f"{w.base}/tasks", params={"run_id": str(build_id)})).json()["items"]
    # Requirements come first; the scaffold waits for the architecture and database design.
    assert {t["key"]: t["status"] for t in tasks} == {
        "requirements-analysis": "running",
        **dict.fromkeys(["scaffold", "items-api", "items-tests", *STAGE_KEYS[1:]], "pending"),
    }


async def test_rejected_graph_is_repaired_with_validator_feedback(world: World) -> None:
    w = world
    started = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    run_id = UUID(started.json()["id"])
    assert started.json()["kind"] == "build"
    await w.tick(run_id)
    w.provider.answers = [json.dumps(graph(cycle=True)), json.dumps(graph())]
    await w.plan_job(run_id)
    assert w.provider.calls == 2
    feedback = w.provider.requests[1].messages[-1].content[0].text or ""
    assert "V2 the dependency graph has a cycle" in feedback
    run = await w.run(run_id)
    assert run.plan_version == 1
    revisions = await w.owner_sql(
        "SELECT revision FROM task_artifacts WHERE type = 'task_graph' ORDER BY revision"
    )
    assert [r[0] for r in revisions] == [1, 2]
    await w.tick(run_id)
    tasks = (await w.user.get(f"{w.base}/tasks", params={"status": "running"})).json()["items"]
    assert [t["key"] for t in tasks] == ["requirements-analysis"]


async def test_three_rejections_fail_the_run(world: World) -> None:
    w = world
    started = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    w.provider.answers = ["not json", json.dumps(graph(cycle=True)), json.dumps({"tasks": []})]
    await w.plan_job(run_id)
    run = await w.run(run_id)
    assert (run.status, run.failure_reason) == ("failed", "planning_failed")
    assert run.error is not None
    assert run.error["problems"]
    assert await w.tick(run_id) == "failed"


async def test_run_start_validation_and_permissions(world: World) -> None:
    w = world
    missing = await w.user.post(f"{w.base}/execute", json={})
    assert missing.status_code == 422
    assert missing.json()["errors"][0]["loc"] == ["body", "prompt"]
    assert (await w.user.post(f"{w.base}/execute", json={"budget_usd": 5})).status_code == 422
    viewer = await w.user_viewer()
    assert (await viewer.post(f"{w.base}/plan", json={"prompt": PROMPT})).status_code == 403
    first = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT})
    assert first.status_code == 202
    busy = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    assert busy.status_code == 409
    assert busy.json()["type"].endswith("run_already_active")
    not_a_plan = await w.user.post(f"{w.base}/execute", json={"plan_run_id": first.json()["id"]})
    assert not_a_plan.status_code == 409  # still active, and not completed


async def project_budget(w: World, *, limit: str, spent: str, policy: str) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE budgets SET limit_usd = CAST(:l AS numeric), spent_usd = CAST(:s AS numeric), "
        "policy = :p WHERE scope_type = 'project' AND scope_id = :project",
        {"l": limit, "s": spent, "p": policy, "project": w.project},
    )


async def approve_budget(w: World, increase: str) -> None:
    [approval] = (await w.user.get(f"{w.base}/approvals")).json()["items"]
    assert approval["kind"] == "budget_overrun"
    url = f"{w.base}/approvals/{approval['id']}/approve"
    approved = await w.user.post(url, json={"increase_usd": increase})
    assert approved.status_code == 200, approved.text


async def test_a_used_up_budget_refuses_or_holds_a_new_run(world: World) -> None:
    w = world
    await project_budget(w, limit="1", spent="1", policy="stop")
    refused = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT})
    assert refused.status_code == 402, refused.text
    assert refused.json()["code"] == "budget_exhausted"

    await project_budget(w, limit="1", spent="1", policy="pause_for_approval")
    started = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT})
    assert started.status_code == 202, started.text  # the run starts and asks (07 §7.6)
    run_id = UUID(started.json()["id"])
    assert await w.tick(run_id) == "waiting_approval"
    assert await w.owner_sql_jobs("run_plan") == []  # the planner was not queued
    await approve_budget(w, "5")
    assert await w.tick(run_id) == "running"
    assert await w.owner_sql_jobs("run_plan") == [f"plan:{run_id}"]


async def test_a_planner_refused_by_its_budget_plans_after_approval(world: World) -> None:
    w = world
    started = await w.user.post(f"{w.base}/plan", json={"prompt": PROMPT})
    run_id = UUID(started.json()["id"])
    assert await w.tick(run_id) == "running"
    await project_budget(w, limit="0.000001", spent="0", policy="pause_for_approval")
    w.provider.answers = [json.dumps(graph())]
    await w.plan_job(run_id)  # the gateway refuses the call: no room for its estimate
    assert w.provider.calls == 0
    run = await w.run(run_id)
    assert (run.status, run.plan_version, run.failure_reason) == ("waiting_approval", 0, None)

    await approve_budget(w, "10")
    assert await w.tick(run_id) == "running"
    await w.plan_job(run_id)
    assert w.provider.calls == 1
    assert (await w.run(run_id)).plan_version == 1
    assert await w.tick(run_id) == "completed"


def independent_graph() -> dict[str, Any]:
    tasks = [
        {"key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
         "spec": f"Build {key}.", "requirements": [], "owned_paths": [f"app/{key}/**"],
         "depends_on": [], "gates": [], "priority": 50}
        for key in ("orders", "products")
    ]  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


async def test_execute_options_and_a_run_budget(world: World) -> None:
    w = world
    too_much = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT, "budget_usd": "30"})
    assert too_much.status_code == 422, too_much.text  # the project has USD 25 left
    assert too_much.json()["errors"][0]["loc"] == ["body", "budget_usd"]
    await owner_sql(w.owner_url, "UPDATE projects SET mode = 'modernize', "
                    "settings = '{\"require_plan_approval\": true}' WHERE id = :p",
                    {"p": w.project})  # fmt: skip
    skip = {"prompt": PROMPT, "options": {"skip_plan_approval": True}}
    required = await w.user.post(f"{w.base}/execute", json=skip)
    assert required.status_code == 409, required.text  # set explicitly: it cannot be skipped
    assert required.json()["code"] == "approval_required"
    await owner_sql(w.owner_url, "UPDATE projects SET settings = '{}' WHERE id = :p",
                    {"p": w.project})  # fmt: skip

    started = await w.user.post(
        f"{w.base}/execute",
        json={**skip, "options": {"skip_plan_approval": True, "max_parallel_tasks": 1},
              "budget_usd": "2"},
    )  # fmt: skip
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["budget"] == {"limit_usd": "2.000000", "spent_usd": "0.000000",
                              "inherits_from": "run"}  # fmt: skip
    run_id = UUID(body["id"])
    assert await w.tick(run_id) == "running"
    w.provider.answers = [json.dumps(independent_graph())]
    await w.plan_job(run_id)
    # A modernize project asks for plan approval by default; the run skipped it.
    assert (await w.run(run_id)).status == "running"
    assert await w.owner_sql("SELECT count(*) FROM approvals") == [(0,)]
    await w.tick(run_id)
    tasks = (await w.user.get(f"{w.base}/tasks", params={"run_id": str(run_id)})).json()["items"]
    running = [t["key"] for t in tasks if t["status"] == "running"]
    assert running == ["requirements-analysis"]  # the design comes before the two modules
    # Once the design is done, the two independent modules are ready, and the run's limit
    # (max_parallel_tasks = 1) starts only one of them.
    await owner_sql(
        w.owner_url,
        # A completed writing task has a merged commit (any id does here).
        "UPDATE execution_tasks SET status = 'completed', merged_commit = repeat('a', 40) "
        "WHERE run_id = :r AND task_key IN "
        "('requirements-analysis', 'architecture-design', 'database-design')",
        {"r": run_id},
    )
    await w.tick(run_id)
    tasks = (await w.user.get(f"{w.base}/tasks", params={"run_id": str(run_id)})).json()["items"]
    modules = sorted(t["status"] for t in tasks if t["key"] in {"orders", "products"})
    assert modules == ["ready", "running"]  # one at a time
    spent = (await w.user.get(f"{w.base}/runs")).json()["items"][0]["budget"]
    assert (spent["limit_usd"], spent["inherits_from"]) == ("2.000000", "run")
    assert float(spent["spent_usd"]) > 0  # the planner's call was settled against it

    await owner_sql(
        w.owner_url,
        "UPDATE budgets SET spent_usd = limit_usd WHERE scope_type = 'run' AND scope_id = :r",
        {"r": run_id},
    )
    await owner_sql(w.owner_url, "UPDATE execution_tasks SET status = 'ready' "
                    "WHERE run_id = :r AND status = 'running'", {"r": run_id})  # fmt: skip
    assert await w.tick(run_id) == "waiting_approval"  # 07 §7.6 at run scope
    [approval] = (await w.user.get(f"{w.base}/approvals")).json()["items"]
    assert (approval["details"]["scope"], approval["details"]["limit_usd"]) == ("run", "2.000000")
    approved = await w.user.post(f"{w.base}/approvals/{approval['id']}/approve",
                                 json={"increase_usd": "3"})  # fmt: skip
    assert approved.status_code == 200, approved.text
    run = (await w.user.get(f"{w.base}/runs/{run_id}")).json()
    assert (run["status"], run["budget"]["limit_usd"]) == ("running", "5.000000")


async def test_a_plan_carries_its_cost_estimate(world: World) -> None:
    """FR-TOK-11, 07 §11.4: the default figures in a new organization, its own past task costs
    once it has some; on the run, its API and the run.plan_ready event."""
    w = world

    async def planned_estimate(key: str) -> dict[str, Any]:
        started = await w.user.post(
            f"{w.base}/plan", json={"prompt": PROMPT}, headers={"Idempotency-Key": key}
        )
        run_id = UUID(started.json()["id"])
        await w.tick(run_id)
        w.provider.answers = [json.dumps(graph())]
        await w.plan_job(run_id)
        served = (await w.user.get(f"{w.base}/runs/{run_id}")).json()["estimate"]
        [event] = await w.owner_sql(
            f"SELECT payload FROM run_events WHERE run_id = '{run_id}' AND type = 'run.plan_ready'"
        )
        assert event[0]["estimate"] == (await w.run(run_id)).estimate
        assert await w.tick(run_id) == "completed"
        return dict(served)

    first = await planned_estimate("estimate-1")
    assert first["basis"] == "defaults"
    assert first["samples"] == 0
    assert Decimal(first["p25_usd"]) < Decimal(first["p50_usd"]) < Decimal(first["p75_usd"])

    # Ten finished tasks that cost 50 cents each (two model calls of 25 cents).
    build = await w.user.post(f"{w.base}/execute", json={})
    assert build.status_code == 202, build.text
    build_id = build.json()["id"]
    assert build.json()["estimate"] == first  # the build keeps its plan's estimate
    await w.tick(UUID(build_id))
    # Nothing spent and nothing done: it heads for its plan's estimate.
    heading = (await w.user.get(f"{w.base}/runs/{build_id}")).json()["forecast"]
    assert heading["basis"] == "plan"
    assert heading["remaining_tasks"] == first["tasks"]
    assert (heading["p25_usd"], heading["p75_usd"]) == (first["p25_usd"], first["p75_usd"])
    await w.owner_sql(
        f"UPDATE execution_tasks SET status = 'completed', completed_at = now(), "
        f"started_at = now(), merged_commit = repeat('a', 40) "
        f"WHERE run_id = '{build_id}'"
    )
    for _ in range(2):
        await w.owner_sql(
            "INSERT INTO model_usage (id, organization_id, project_id, run_id, task_id, "
            "model_config_id, provider, model, tier, status, cost_usd) "
            "SELECT gen_random_uuid(), t.organization_id, t.project_id, t.run_id, t.id, m.id, "
            "'anthropic', m.model_id, 't2_balanced', 'success', 0.25 "
            "FROM execution_tasks t, (SELECT id, model_id FROM model_configurations "
            "WHERE organization_id IS NULL LIMIT 1) m "
            f"WHERE t.run_id = '{build_id}'"
        )
    await w.owner_sql(
        f"UPDATE execution_runs SET status = 'completed', phase = NULL, completed_at = now() "
        f"WHERE id = '{build_id}'"
    )
    finished = (await w.user.get(f"{w.base}/runs/{build_id}")).json()
    assert finished["forecast"] is None  # a finished run has no forecast, only its spend
    second = await planned_estimate("estimate-2")
    assert second["basis"] == "history"
    assert second["samples"] >= 5
    per_task = Decimal("0.50") * second["tasks"]
    assert Decimal(second["p25_usd"]) == Decimal(second["p75_usd"]) == per_task
