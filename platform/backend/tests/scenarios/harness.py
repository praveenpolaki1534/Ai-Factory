"""``ScenarioRunner`` (11 §6): drives a run the way the product does and reads the outcome back
through the public API.

A scenario starts a run with ``POST /execute`` and then *pumps* the worker's jobs in-process:
the orchestrator tick, the planner, each dispatched task, each due checkpoint and the export job,
with the real handlers. Only two things are stand-ins, and both are named in every scenario:

- the model is scripted (``ScenarioModel``): the planner's graph and each agent's tool calls
  come from the scenario. Replaying recorded real-model runs (``ReplayProvider``) needs
  recordings made with a provider key;
- the sandbox is the local development backend: gates run as host processes, without network
  access (no installs, no dependency audit).

Everything else is real: the API, PostgreSQL with RLS, git workspaces, the gates' commands and
their parsed reports.
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.definitions import seed_agent_definitions
from aifp.agents.executor import TaskExecutor
from aifp.agents.planner import Planner, run_plan
from aifp.agents.runtime import AgentRuntime
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.exports.service import EXPORT_JOB, export_build
from aifp.gates.runner import GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.llm.types import ContentBlock, LLMRequest, LLMResponse, StopReason
from aifp.orchestrator.checkpoints import gate_run
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.tick import tick
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, ApiUser, Users
from tests.integration.test_agent_runtime import MODELS, Scripted, ToolTurn
from tests.integration.test_budget_gateway import gateway, verify_all
from tests.integration.test_registry import seed

TERMINAL = {"completed", "failed", "cancelled", "budget_exhausted"}
Turns = list[ToolTurn | str | Callable[[LLMRequest], ToolTurn]]


@dataclass
class ScenarioModel(Scripted):
    """One scripted model for the whole run: structured-output calls (the planner) take the next
    plan, every other call takes the next agent turn."""

    plans: list[str] = field(default_factory=list)

    async def call(self, req: LLMRequest) -> LLMResponse:
        if req.output_schema is None:
            return await super().call(req)
        self.requests.append(req)
        self.calls += 1
        await asyncio.sleep(0)
        return LLMResponse(
            content=(ContentBlock.of_text(self.plans.pop(0) if self.plans else "{}"),),
            stop_reason=StopReason.END_TURN,
            stop_details=None,
            usage=self.usage,
            provider_model_id=self.model or req.model_config_id,
            provider_request_id=f"req-{self.calls}",
            latency_ms=2,
        )


class StuckError(AssertionError):
    """The run is not terminal and nothing is left to pump."""


@dataclass
class ScenarioRunner:
    users: Users
    sessions: async_sessionmaker[AsyncSession]
    workspace: WorkspaceService
    model: ScenarioModel
    executor: TaskExecutor
    planner: Planner
    gates: GateRunner
    log: list[str] = field(default_factory=list)

    # --- the product's entry points -------------------------------------------------------------

    async def tenant(self, email: str, organization: str) -> ApiUser:
        return await self.users.register(email, organization)

    async def create_project(self, user: ApiUser, name: str) -> UUID:
        response = await user.post("/api/v1/projects", json={"name": name, "mode": "build"})
        assert response.status_code == 201, response.text
        return UUID(response.json()["id"])

    async def execute(self, user: ApiUser, project: UUID, prompt: str) -> dict[str, Any]:
        response = await user.post(
            f"/api/v1/projects/{project}/execute",
            json={"prompt": prompt},
            headers={"Idempotency-Key": f"scenario-{project}"},
        )
        assert response.status_code == 202, response.text
        run: dict[str, Any] = response.json()
        return run

    async def get(self, user: ApiUser, project: UUID, url: str, /, **params: Any) -> Any:
        """``GET /projects/{project}{url}`` with ``params`` as the query string; must be 200."""
        response = await user.get(f"/api/v1/projects/{project}{url}", params=params or None)
        assert response.status_code == 200, f"GET {url}: {response.status_code} {response.text}"
        return response.json()

    # --- the worker, in-process -----------------------------------------------------------------

    async def _run(self, org: UUID, run_id: UUID) -> ExecutionRun:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            run = await s.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
            assert run is not None
            return run

    async def _tasks(self, org: UUID, run_id: UUID) -> list[ExecutionTask]:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            return list(
                await s.scalars(select(ExecutionTask).where(ExecutionTask.run_id == run_id))
            )

    async def drive(
        self,
        user: ApiUser,
        run_id: UUID,
        *,
        plan: dict[str, Any],
        scripts: dict[str, Turns],
        max_steps: int = 60,
    ) -> ExecutionRun:
        """Pump the run to a terminal status: tick, plan, run dispatched tasks with their
        scripts, run due checkpoints. Raises ``StuckError`` when nothing is left to do."""
        org = user.org_id
        scripts = {key: list(turns) for key, turns in scripts.items()}
        planned = False
        for _ in range(max_steps):
            async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
                await tick(s, run_id)
            run = await self._run(org, run_id)
            if run.status in TERMINAL:
                return run
            progressed = False
            if run.plan_version == 0 and not planned:
                self.model.plans.append(json.dumps(plan))
                job = Job(1, org, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0)
                services: dict[str, Any] = {"planner": self.planner}
                await run_plan(job, JobContext(app_sessions=self.sessions, services=services))
                planned = progressed = True
                self.log.append("plan")
            for task in await self._tasks(org, run_id):
                if task.status != "running":
                    continue
                turns = scripts.pop(task.task_key, None)
                if turns is None:
                    msg = f"no script (or it was already used) for task {task.task_key!r}"
                    raise StuckError(msg)
                self.model.turns = list(turns)
                outcome = await self.executor.execute(
                    org, run_id, task.id, task.attempt_count, task.infra_retry_count
                )
                self.log.append(f"task:{task.task_key}:{outcome.value if outcome else 'none'}")
                progressed = True
            states = ((await self._run(org, run_id)).summary or {}).get("checkpoints") or {}
            for name, state in states.items():
                if state.get("status") != "running":
                    continue
                payload = {"run_id": str(run_id), "checkpoint": name, "cycle": state["cycle"]}
                job = Job(1, org, "gates", "gate_run", payload, 1, 5, 0)
                gate_services = {"gates": self.gates, "workspace": self.workspace}
                await gate_run(job, JobContext(app_sessions=self.sessions, services=gate_services))
                self.log.append(f"checkpoint:{name}:{state['cycle']}")
                progressed = True
            if not progressed:
                tasks = {t.task_key: t.status for t in await self._tasks(org, run_id)}
                msg = f"run is {run.status} and nothing is left to pump; tasks: {tasks}"
                raise StuckError(msg)
        msg = f"the run did not finish in {max_steps} steps: {self.log}"
        raise StuckError(msg)

    async def export(self, user: ApiUser, project: UUID) -> tuple[dict[str, Any], set[str]]:
        """Request a source ZIP, build it as the worker would, and list what it contains."""
        created = await user.post(f"/api/v1/projects/{project}/exports", json={})
        assert created.status_code == 202, created.text
        export_id = created.json()["id"]
        payload = {"export_id": export_id, "project_id": str(project)}
        job = Job(1, user.org_id, "export", EXPORT_JOB, payload, 1, 3, 0)
        services = {"workspace": self.workspace, "object_store": LocalObjectStore(OBJECT_ROOT)}
        await export_build(job, JobContext(app_sessions=self.sessions, services=services))
        done = await self.get(user, project, f"/exports/{export_id}")
        download = await user.get(f"/api/v1/projects/{project}/exports/{export_id}/download")
        assert download.status_code == 200, download.text
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            return done, set(archive.namelist())


@pytest.fixture
async def runner(
    users: Users,
    db_urls: tuple[str, str],
    system_url: str,
    app_sessions: async_sessionmaker[AsyncSession],
    system_sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
) -> ScenarioRunner:
    await seed(system_url)
    await verify_all(db_urls[1])
    async with system_sessions() as session, session.begin():
        await seed_agent_definitions(session)
    model = ScenarioModel()
    llm = gateway(app_sessions, dict.fromkeys(MODELS, model))
    gates = GateRunner(
        app_sessions, SandboxService(app_sessions, LocalProcessSandbox()), probe_timeout_s=60
    )
    executor = TaskExecutor(
        sessions=app_sessions,
        system_sessions=system_sessions,
        runtime=AgentRuntime(sessions=app_sessions, llm=llm, workspace=workspace),
        workspace=workspace,
        gates=gates,
    )
    # The api reads the same workspaces as the worker (the local development topology).
    users.app.state.workspace = workspace
    return ScenarioRunner(
        users=users,
        sessions=app_sessions,
        workspace=workspace,
        model=model,
        executor=executor,
        planner=Planner(sessions=app_sessions, llm=llm),
        gates=gates,
    )
