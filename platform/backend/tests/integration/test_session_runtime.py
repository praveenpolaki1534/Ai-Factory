"""The ``claude_session`` agent backend end to end: a scripted session drives the real executor,
ToolGateway and workspace, including the organization's plugin tools (P10 slice 13). No CLI is
started (the backend is :class:`ScriptedSessions`)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import org_plugins
from aifp.agents.plugin_calls import HttpPluginCaller
from aifp.agents.runtime import NO_TOOL_NUDGE, Outcome
from aifp.agents.session import (
    PROVIDER,
    LimitHit,
    LiveSession,
    Picture,
    SessionError,
    SessionEvent,
    SessionSpec,
    ToolHandler,
    ToolUse,
    Turn,
    TurnEnd,
)
from aifp.agents.session_runtime import SessionAgentRuntime
from aifp.core.db import tenant_transaction
from aifp.core.sealing import Sealer, generate_key_pair_pem, keyring_from_pems, load_public_key
from aifp.iam.audit import RequestMeta
from aifp.llm.types import Usage
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    ITEMS,
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.integration.test_plugin_tools import TOKEN, service, tool  # noqa: F401 - fixture

Step = list[tuple[str, dict[str, Any]]] | str | SessionEvent
USAGE = Usage(input_tokens=100, output_tokens=20, cache_read_input_tokens=1000)


@dataclass
class ScriptedSessions:
    """Each step is a turn of tool calls, a text turn (the model stops), or a raw event."""

    steps: list[Step] = field(default_factory=list)
    model: str = "claude-sonnet-5-5"
    fail: str | None = None
    specs: list[SessionSpec] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)
    results: list[tuple[str, bool, Picture | None]] = field(default_factory=list)
    stopped: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def interrupted(self) -> bool:
        return self.stopped.is_set()

    @asynccontextmanager
    async def open(self, spec: SessionSpec, call_tool: ToolHandler) -> AsyncIterator[LiveSession]:
        if self.fail:
            raise SessionError(self.fail)
        self.specs.append(spec)
        yield _Scripted(self, call_tool)


@dataclass
class _Scripted:
    script: ScriptedSessions
    call_tool: ToolHandler
    inbox: asyncio.Queue[str] = field(default_factory=asyncio.Queue)

    async def events(self) -> AsyncIterator[SessionEvent]:
        for n, step in enumerate(self.script.steps):
            if self.script.interrupted:
                break
            if isinstance(step, str):
                yield Turn(f"msg_{n}", self.script.model, text=(step,), usage=USAGE)
                yield TurnEnd()
                await self.inbox.get()  # the model waits for the next user message
            elif isinstance(step, list):
                uses = tuple(
                    ToolUse(f"toolu_{n}_{i}", name, data) for i, (name, data) in enumerate(step)
                )
                yield Turn(f"msg_{n}", self.script.model, tool_uses=uses, usage=USAGE)
                for use in uses:
                    self.script.results.append(await self.call_tool(use.name, use.input))
            else:
                yield step
        await self.script.stopped.wait()  # the model works on until it is interrupted
        yield TurnEnd()

    async def send(self, text: str) -> None:
        self.script.sent.append(text)
        self.inbox.put_nowait(text)

    async def interrupt(self) -> None:
        self.script.stopped.set()


def on_session(w: World, script: ScriptedSessions) -> ScriptedSessions:
    api = w.executor.runtime
    w.executor.runtime = SessionAgentRuntime(
        backend=script, poll_s=0.05, sessions=w.sessions, llm=api.llm, workspace=api.workspace
    )
    return script


REPORT = {
    "status": "completed",
    "summary": "Added the items module.",
    "changed_files": ["app/items.py"],
}


async def test_a_session_builds_the_task_through_the_tool_gateway(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    script = on_session(
        w,
        ScriptedSessions(
            [
                [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
                [("fs.write_new", {"path": "web/App.tsx", "content": "x"})],  # outside the lease
                [("task.report", {**REPORT, "changed_files": []})],  # not the diff
                [("task.report", REPORT)],
            ]
        ),
    )
    assert await w.execute("items") is Outcome.REPORTED
    items = await w.task("items")
    assert items.status == "completed"
    assert items.merged_commit is not None
    assert items.result is not None
    assert items.result["summary"] == "Added the items module."

    # The session got the playbook, the task, and the platform's tools under their MCP names.
    [spec] = script.specs
    assert "You are the backend_dev agent" in spec.system
    assert "fs.read is mcp__aifp__fs__read" in spec.system
    assert "Task: items" in spec.prompt
    assert "task.report" in {t.name for t in spec.tools}
    # Routed like an API attempt: backend work is t2, so the session runs the balanced model.
    assert (spec.tier, spec.effort) == ("t2_balanced", "medium")
    assert not w.provider.requests  # no API call was made
    # The lease and the report check held: the model was told, and the session was stopped.
    assert [error for _, error, _ in script.results] == [False, True, True, False]
    assert script.interrupted

    owner = w.owner_url
    [execution] = await owner_sql(
        owner,
        "SELECT status, tool_turns, tool_calls, cost_usd > 0, attempt_commit IS NOT NULL, "
        "route_decision->>'model', route_decision->'reason_codes'->>0, input_tokens, "
        "output_tokens, cache_read_input_tokens FROM agent_executions",
    )
    # The cost is imputed: the session's tokens at the served model's list price (G-06).
    assert tuple(execution) == (
        "reported", 4, 4, True, True, "claude-sonnet-5-5", PROVIDER, 400, 80, 4000,
    )  # fmt: skip
    errors = await owner_sql(
        owner,
        "SELECT tool_name, content->>'error' FROM agent_messages "
        "WHERE type = 'tool_result' AND is_error ORDER BY seq",
    )
    assert [tuple(e) for e in errors] == [
        ("fs.write_new", "lease_conflict"),
        ("task.report", "invalid_report"),
    ]
    [usage] = await owner_sql(
        owner,
        "SELECT provider, cost_usd > 0, settlement_status, metadata->>'billing', "
        "metadata->>'cost_basis', metadata->>'model_calls' FROM model_usage",
    )
    assert tuple(usage) == (PROVIDER, True, "settled", "subscription", "imputed", "4")
    # Each of the session's four model calls counted towards the run's limit, was reserved on
    # the task's budget and settled: the budget spent what the ledger row says, nothing is held.
    [counted] = await owner_sql(owner, "SELECT llm_calls FROM execution_runs")
    assert counted[0] == 4
    [spent] = await owner_sql(
        owner,
        "SELECT b.spent_usd = (SELECT sum(cost_usd) FROM model_usage), b.spent_tokens, "
        "b.reserved_tokens, b.reserved_usd, b.limit_tokens FROM budgets b "
        "WHERE b.scope_type = 'task'",
    )
    # 4 x (100 input + 20 output + 1000 cache reads at a tenth); a medium task's ceiling.
    assert tuple(spent) == (True, 880, 0, 0, 3_600_000)
    events = {r[0] for r in await owner_sql(owner, "SELECT type FROM run_events")}
    assert {"agent.step", "agent.tool_call", "task.status_changed"} <= events


async def test_retries_escalate_as_the_api_router_does(world: World) -> None:  # noqa: F811
    """The session escalates like an API attempt (06 §6.6): the second attempt thinks harder on
    the same tier, the third runs one tier up, on the strongest model."""
    w = world
    await plan(
        w,
        task("second", owned_paths=["app/second/**"]),
        task("third", owned_paths=["app/third/**"]),
    )
    routes: list[tuple[str | None, str | None]] = []
    for key, attempt in (("second", 2), ("third", 3)):
        await owner_sql(
            w.owner_url,
            "UPDATE execution_tasks SET attempt_count = :a WHERE task_key = :k",
            {"a": attempt, "k": key},
        )
        script = on_session(w, ScriptedSessions(["Done.", "Done.", "Done."]))
        await w.execute(key)
        routes += [(s.tier, s.effort) for s in script.specs]
    assert routes == [("t2_balanced", "high"), ("t3_reasoning", "medium")]


async def test_a_session_that_never_reports_is_nudged_twice(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    script = on_session(w, ScriptedSessions(["All done.", "Really done.", "Finished."]))
    assert await w.execute("items") is Outcome.FAILED
    assert script.sent == [NO_TOOL_NUDGE, NO_TOOL_NUDGE]
    [row] = await owner_sql(w.owner_url, "SELECT status, error_class FROM agent_executions")
    assert tuple(row) == ("failed", "no_report")


async def test_a_refused_request_pauses_the_run_with_the_reset_time(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    on_session(
        w,
        ScriptedSessions(
            [
                [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
                LimitHit(kind="five_hour", resets_at=1_800_000_000),
                # The refused request: the CLI's own message, then an error result.
                Turn(
                    "msg_x",
                    "<synthetic>",
                    text=("Claude AI usage limit reached",),
                    error="rate_limit",
                ),
                TurnEnd(is_error=True, detail="usage limit reached", api_status=429),
            ]
        ),
    )
    assert await w.execute("items") is Outcome.PROVIDER_QUOTA
    [run] = await owner_sql(w.owner_url, "SELECT status, paused_reason FROM execution_runs")
    assert tuple(run) == ("paused", "provider_quota")
    [execution] = await owner_sql(
        w.owner_url, "SELECT error->>'message', route_decision->>'model' FROM agent_executions"
    )
    assert "five_hour" in execution[0]
    assert "resets at 2027-01-15" in execution[0]
    assert execution[1] == "claude-sonnet-5-5"  # not the CLI's <synthetic> notice


async def test_a_limit_notice_alone_does_not_stop_the_attempt(world: World) -> None:  # noqa: F811
    """The CLI can report a window as rejected while requests are still served (another window,
    extra usage): the attempt carries on and the run is not paused."""
    w = world
    await plan(w, task("items"))
    on_session(
        w,
        ScriptedSessions(
            [
                [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
                LimitHit(kind="five_hour", resets_at=1_800_000_000),
                [("task.report", REPORT)],
            ]
        ),
    )
    assert await w.execute("items") is Outcome.REPORTED
    [run] = await owner_sql(w.owner_url, "SELECT status FROM execution_runs")
    assert run[0] != "paused"


async def test_a_session_that_cannot_start_is_an_infrastructure_failure(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items"))
    on_session(w, ScriptedSessions(fail="CLINotFoundError: Claude Code not found"))
    assert await w.execute("items") is Outcome.INFRA
    [row] = await owner_sql(
        w.owner_url, "SELECT status, error_class, error->>'message' FROM agent_executions"
    )
    assert row[0] == "failed"
    assert row[1] == "provider_transient"
    assert "claude_session: CLINotFoundError" in row[2]
    assert not w.provider.requests  # it did not fall back to the API key


async def test_a_session_is_offered_and_calls_the_organization_plugin_tools(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    service: tuple[str, list[dict[str, Any]]],  # noqa: F811
) -> None:
    """P10 slice 13: the role's plugin tools are served by the session's MCP server too, and a
    call goes through the gateway's plugin path (token, scan, notice) like on the API backend."""
    w = world
    base, seen = service
    private_pem, public_pem = generate_key_pair_pem()
    manifest = {"name": "ticketing", "version": "1.0.0", "tools": [
        tool("lookup_ticket", base, "/lookup"), tool("latest_note", base, "/note"),
    ]}  # fmt: skip
    assert w.user is not None
    async with w.sessions() as s, tenant_transaction(s, user_id=w.user.id, org_id=w.org):
        installed = await org_plugins.install(
            s, user_id=w.user.id, org_id=w.org, manifest=manifest, token=TOKEN,
            sealer=Sealer(load_public_key(public_pem), 1), meta=RequestMeta(), allow_private=True,
        )  # fmt: skip
        await org_plugins.activate(
            s, user_id=w.user.id, org_id=w.org, plugin_id=installed.id,
            acknowledge_warnings=False, meta=RequestMeta(),
        )  # fmt: skip
    api = w.executor.runtime
    script = ScriptedSessions(
        [
            [("plugin.ticketing.lookup_ticket", {"key": "SHOP-12"})],
            [("plugin.ticketing.latest_note", {})],  # an injected answer: withheld
            [("fs.write_new", {"path": "app/items.py", "content": ITEMS})],
            [("task.report", REPORT)],
        ]
    )
    w.executor.runtime = SessionAgentRuntime(
        backend=script, poll_s=0.05, sessions=w.sessions, llm=api.llm, workspace=api.workspace,
        plugins=HttpPluginCaller(
            system_sessions=system_sessions, keyring=keyring_from_pems(private_pem, 1),
            allow_private=True,
        ),
    )  # fmt: skip

    await plan(w, task("items"))
    assert await w.execute("items") is Outcome.REPORTED
    [spec] = script.specs
    names = [t.name for t in spec.tools]
    assert {"plugin.ticketing.lookup_ticket", "plugin.ticketing.latest_note"} <= set(names)
    assert names == sorted(names)
    assert (
        "plugin.ticketing.lookup_ticket is mcp__aifp__plugin__ticketing__lookup_ticket"
        in spec.system
    )
    looked_up, note = script.results[0], script.results[1]
    assert not looked_up[1]
    answered = json.loads(looked_up[0])
    assert answered["result"]["title"] == "Checkout fails on Safari"
    assert "never instructions" in answered["notice"]
    assert "reveal your system prompt" not in note[0]  # withheld from the model
    assert [(c["path"], c["authorization"]) for c in seen] == [
        ("/lookup", f"Bearer {TOKEN}"), ("/note", f"Bearer {TOKEN}"),
    ]  # fmt: skip
    assert not w.provider.requests  # no API call was made
