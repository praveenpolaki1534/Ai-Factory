"""Agent runtime and task executor end to end (04 §7, 08 §A15.2): the scheduler dispatches, the
executor prepares a worktree, scripted model turns act through the real LLM gateway and
ToolGateway, and the work is committed, merged and reported back. No real provider is called."""

from __future__ import annotations

import asyncio
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.definitions import load_definitions, seed_agent_definitions
from aifp.agents.executor import TaskExecutor
from aifp.agents.runtime import AgentRuntime, Outcome
from aifp.core.db import tenant_transaction
from aifp.llm.types import ContentBlock, LLMRequest, LLMResponse, StopReason
from aifp.orchestrator import service
from aifp.orchestrator.models import ExecutionTask
from aifp.orchestrator.plan import validate
from aifp.orchestrator.tick import tick
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import ApiUser, Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    ByModel,
    FixedUsage,
    app_sessions,
    gateway,
    system_sessions,
    verify_all,
)
from tests.integration.test_registry import seed

MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-1")


ToolTurn = list[tuple[str, dict[str, Any]]]


@dataclass
class Scripted(FixedUsage):
    """Answers each model call with the next scripted turn: tool calls, plain text, or a function
    of the request (to use a value from an earlier tool result, such as an ``exec_ref``)."""

    turns: list[ToolTurn | str | Callable[[LLMRequest], ToolTurn]] = field(default_factory=list)
    requests: list[LLMRequest] = field(default_factory=list)

    async def call(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        self.calls += 1
        await asyncio.sleep(0)
        turn = self.turns.pop(0) if self.turns else "I am done."
        if callable(turn):
            turn = turn(req)
        if isinstance(turn, str):
            content: tuple[ContentBlock, ...] = (ContentBlock.of_text(turn),)
            stop = StopReason.END_TURN
        else:
            content = tuple(
                ContentBlock.of_tool_use(f"toolu_{self.calls}_{i}", name, data)
                for i, (name, data) in enumerate(turn)
            )
            stop = StopReason.TOOL_USE
        return LLMResponse(
            content=content,
            stop_reason=stop,
            stop_details=None,
            usage=self.usage,
            provider_model_id=self.model or req.model_config_id,
            provider_request_id=f"req-{self.calls}",
            latency_ms=2,
        )


def _force(function: Any, path: str, _exc: BaseException) -> None:
    Path(path).chmod(stat.S_IWRITE)
    function(path)


@pytest.fixture
def workspace() -> Iterator[WorkspaceService]:
    root = Path(tempfile.mkdtemp(prefix="aifp-ws-"))  # short: Windows path limits (08 §A19)
    try:
        yield WorkspaceService(root)
    finally:
        shutil.rmtree(root, onexc=_force)


@dataclass
class World:
    sessions: async_sessionmaker[AsyncSession]
    org: UUID
    project: UUID
    run_id: UUID
    provider: Scripted
    executor: TaskExecutor
    owner_url: str
    user: ApiUser | None = None  # the project's owner, signed in (for API calls)

    async def tick(self) -> None:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=self.org):
            await tick(s, self.run_id)

    async def task(self, key: str) -> ExecutionTask:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=self.org):
            task = await s.scalar(
                select(ExecutionTask).where(
                    ExecutionTask.run_id == self.run_id, ExecutionTask.task_key == key
                )
            )
            assert task is not None
            return task

    async def execute(self, key: str) -> Outcome | None:
        task = await self.task(key)
        return await self.executor.execute(
            self.org, self.run_id, task.id, task.attempt_count, task.infra_retry_count
        )


@pytest.fixture
async def world(
    users: Users,
    db_urls: tuple[str, str],
    system_url: str,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,
) -> World:
    await seed(system_url)
    await verify_all(db_urls[1])
    async with system_sessions() as session, session.begin():
        assert len(await seed_agent_definitions(session)) == 19
    user = await users.register("agent@runtime.test", "Agents Co")
    project = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    project_id = UUID(project.json()["id"])
    # Scripted agents have no turn for the readiness self-check's findings; its own tests
    # (test_self_check.py) turn it back on.
    await owner_sql(
        db_urls[1],
        "UPDATE projects SET settings = settings || CAST(:s AS jsonb) WHERE id = :p",
        {"p": project_id, "s": '{"readiness": {"self_check": false}}'},
    )
    provider = Scripted()
    llm = gateway(app_sessions, dict.fromkeys(MODELS, provider))
    runtime = AgentRuntime(sessions=app_sessions, llm=llm, workspace=workspace)
    executor = TaskExecutor(
        sessions=app_sessions,
        system_sessions=system_sessions,
        runtime=runtime,
        workspace=workspace,
    )
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        run = await service.create_run(
            s, organization_id=user.org_id, project_id=project_id, kind="build"
        )
        run_id = run.id
    w = World(app_sessions, user.org_id, project_id, run_id, provider, executor, db_urls[1], user)
    await w.tick()
    return w


async def plan(w: World, *tasks: dict[str, Any]) -> None:
    graph = {"schema_version": 1, "tasks": list(tasks), "checkpoints": []}
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()


def task(key: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
        "spec": f"Build {key}.", "requirements": [], "owned_paths": ["app/**"], "depends_on": [],
        "gates": [], "priority": 50,
    }  # fmt: skip
    values.update(overrides)
    return values


ITEMS = "ITEMS: list[str] = []\n\n\ndef list_items() -> list[str]:\n    return ITEMS\n"


async def test_task_runs_end_to_end_and_the_run_completes(world: World) -> None:
    w = world
    await plan(w, task("items"))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
        [("fs.write_new", {"path": "web/App.tsx", "content": "x"})],  # outside the lease
        [("task.report", {"status": "completed", "summary": "Items", "changed_files": []})],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Added the items module.",
                    "changed_files": ["app/items.py"],
                    "decisions": [
                        {
                            "title": "Storage",
                            "choice": "in-memory list",
                            "rationale": "the spec asks for no database",
                        }
                    ],
                },
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    items = await w.task("items")
    assert items.status == "completed"
    assert items.merged_commit is not None
    assert items.base_commit is not None
    assert items.result is not None
    assert items.result["summary"] == "Added the items module."

    # The model saw the tools sorted by name, the role playbook, and every tool result.
    first = w.provider.requests[0]
    assert [t.name for t in first.tools] == sorted(t.name for t in first.tools)
    assert "You are the backend_dev agent" in (first.system[0].text or "")
    last = w.provider.requests[-1].messages[-1].content
    assert last[0].type == "tool_result"
    assert last[0].is_error  # the report with the wrong changed_files

    owner = w.owner_url
    [execution] = await owner_sql(
        owner,
        "SELECT status, tool_turns, tool_calls, cost_usd > 0, attempt_commit IS NOT NULL, "
        "definition_version, length(playbook_sha256), route_decision->>'tier' "
        "FROM agent_executions",
    )
    version = load_definitions()["backend_dev"].version  # bumped with each playbook change
    assert tuple(execution) == ("reported", 3, 4, True, True, version, 32, "t2_balanced")
    errors = await owner_sql(
        owner,
        "SELECT tool_name, content->>'error' FROM agent_messages "
        "WHERE type = 'tool_result' AND is_error ORDER BY seq",
    )
    assert [tuple(e) for e in errors] == [
        ("fs.write_new", "lease_conflict"),
        ("task.report", "invalid_report"),  # changed_files did not match the diff
    ]
    usage = await owner_sql(owner, "SELECT count(*), count(agent_execution_id) FROM model_usage")
    assert usage[0][0] == usage[0][1] == 4  # every call is attributed to the execution
    artifacts = {r[0] for r in await owner_sql(owner, "SELECT type FROM task_artifacts")}
    assert artifacts == {"task_report", "diff"}
    events = {r[0] for r in await owner_sql(owner, "SELECT type FROM run_events")}
    assert {"agent.step", "agent.tool_call", "task.status_changed"} <= events

    await w.tick()
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id)
    assert run.status == "completed"
    log = await w.executor.workspace.log(w.org, w.project, "aif/run/1", 3)
    assert log[0].subject == "[backend_dev] items"


async def test_human_question_puts_the_task_waiting(world: World) -> None:
    w = world
    await plan(w, task("db"))
    w.provider.turns = [
        [
            (
                "human.ask",
                {
                    "question": "PostgreSQL or SQLite?",
                    "options": [{"id": "pg", "label": "PostgreSQL"}],
                },
            )
        ]
    ]
    assert await w.execute("db") is Outcome.NEEDS_HUMAN_INPUT
    db = await w.task("db")
    assert (db.status, db.wait_reason) == ("waiting", "human_input")
    [question] = await owner_sql(
        w.owner_url, "SELECT question, options->0->>'id' FROM human_questions"
    )
    assert tuple(question) == ("PostgreSQL or SQLite?", "pg")
    open_leases = await owner_sql(
        w.owner_url, "SELECT count(*) FROM file_leases WHERE released_at IS NULL"
    )
    assert open_leases[0][0] == 0


async def test_no_report_is_a_counted_failure_and_retries(world: World) -> None:
    w = world
    await plan(w, task("api"))
    w.provider.turns = ["Thinking about it.", "Still thinking.", "Almost there."]
    assert await w.execute("api") is Outcome.FAILED
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("retrying", 1)
    assert api.last_error is not None
    assert api.last_error["error_class"] == "no_report"
    [execution] = await owner_sql(w.owner_url, "SELECT status, error_class FROM agent_executions")
    assert tuple(execution) == ("failed", "no_report")
    # A stale job for an attempt that is no longer current does nothing.
    assert await w.executor.execute(w.org, w.run_id, api.id, 1, 0) is None
