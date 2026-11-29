"""The agent runtime on a Claude Code session (``AIFP_AGENT_BACKEND=claude_session``).

One attempt is one session (:mod:`aifp.agents.session`). The session's model runs the turn loop;
this runtime keeps everything else the API runtime does (:mod:`aifp.agents.runtime`):

- the same context (L1 playbook … L6 failure digest) as the system prompt and first message;
- the same tools, each call through the ToolGateway with the attempt's leases and audit,
  including the organization's plugin tools for the role (FR-PLG-03/04, P10 slice 13), served
  by the session's MCP server like the platform's;
- the same stop conditions: a valid ``task.report`` (``changed_files`` must equal the diff; one
  invalid report is returned to the model, a second is ``output_invalid``), ``human.ask``,
  ``task.request_change``, the tool-turn limit, two nudges without a report (``no_report``), the
  loop guards (``repetition``, ``no_progress``, ``stagnation``, ``attempt_timeout``,
  ``task_timeout``) and cancellation of the run.

What differs, because the session is not a gateway call:

- **No routing or fallback**, and the limits are checked at the boundary between model calls,
  not before each one: the CLI runs the turn loop. Every model call of the session is still one
  call for the platform (:mod:`aifp.agents.session_spend`): counted towards
  ``max_llm_calls_per_run``, reserved on the budget chain (so the task's token ceiling, its
  retry share, ``max_tokens_per_agent_role`` and the USD budgets apply) and settled with what it
  used. A refusal ends the attempt as the API runtime's does: ``budget_denied``,
  ``call_limit`` or ``role_token_limit``.
- **Imputed cost.** The session is billed to the signed-in account; the attempt's cost here is
  its tokens at the served model's list price. One ``model_usage`` row per attempt with provider
  ``claude_session`` and ``metadata.cost_basis = "imputed"``; a served model without a registry
  price gets its row with the cost unknown (NULL), never zero.
- **The account's usage limit** ends the attempt as ``provider_quota``: the run pauses until
  someone resumes it after the limit resets (the same path as an API account without credit).
- **History** is the CLI's: it compacts its own conversation, so there is no ``context_full``
  checkpoint.
- A session that cannot start (CLI missing, not signed in) is an infrastructure failure. It never
  falls back to the API key by itself: that would spend money the operator chose not to spend.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from aifp.agents.guards import LoopGuard
from aifp.agents.playbooks import l1_budget
from aifp.agents.runtime import (
    CONTEXT_WINDOW,
    MAX_OUTPUT_TOKENS,
    NO_TOOL_NUDGE,
    AgentRuntime,
    AttemptContext,
    AttemptResult,
    Outcome,
)
from aifp.agents.session import (
    AUTH_HINT,
    PROVIDER,
    LimitHit,
    LiveSession,
    Picture,
    SessionBackend,
    SessionError,
    SessionSpec,
    Turn,
    TurnEnd,
    limit_message,
    served_model,
    session_tool_name,
)
from aifp.agents.session_gateway import record_usage, routed_tier
from aifp.agents.session_spend import RUN_GUARDS, Guards, SessionMeter
from aifp.agents.store import ExecutionStore
from aifp.context.builder import build_context
from aifp.core.logging import get_logger
from aifp.llm.gateway import CallContext
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.llm.types import BudgetDenied, CallLimitReached, RoleTokenLimitReached, Usage
from aifp.tools.exec_tools import ExecAccess
from aifp.tools.gateway import ToolCall, ToolContext
from aifp.tools.specs import EXEC_TOOLS, TOOLS, llm_tools

log = get_logger(__name__)
POLL_S = 2.0  # how often cancellation and the wall clock are checked while the model works
DRAIN_S = 10.0  # how long an interrupted session may take to say it stopped
ENDED = json.dumps({"ended": True, "note": "The attempt is over. Do not call any more tools."})


def tool_note(names: list[str]) -> str:
    """The playbooks name tools as ``fs.read``; the session serves them under MCP names."""
    lines = "\n".join(f"- {name} is {session_tool_name(name)}" for name in names)
    return (
        "Tool names in this session\n"
        "The instructions above name tools in dotted form. Call them by these names:\n"
        f"{lines}\n"
        "These are your only tools. Finish by calling task.report."
    )


@dataclass
class _Attempt:
    result: AttemptResult
    guard: LoopGuard
    max_tool_turns: int
    tier: str | None = None  # routed like an API attempt; the session runs the tier's model
    effort: str | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    # By message id, the latest wins: the messages since the last result only. Each result's
    # usage (the session's real count) replaces what its messages reported.
    usage: dict[str, Usage] = field(default_factory=dict)
    results: list[Usage] = field(default_factory=list)
    messages: int = 0
    calls_seen: set[str] = field(default_factory=set)  # message ids: one model call each
    meter: SessionMeter | None = None  # the calls' reservations (aifp.agents.session_spend)
    tool_messages: set[str] = field(default_factory=set)
    model: str | None = None
    error: str | None = None  # the last assistant error (authentication_failed, rate_limit, ...)
    limit: LimitHit | None = None  # the last rejected usage window the CLI reported
    calls: int = 0
    turns: int = 0
    nudges: int = 0
    report_failures: int = 0
    started: float = field(default_factory=time.perf_counter)

    def end(self, outcome: Outcome, error_class: str | None = None, msg: str | None = None) -> None:
        if self.ended.is_set():  # the first stop condition decides
            return
        self.result.outcome, self.result.error_class = outcome, error_class
        self.result.error_message = msg
        self.ended.set()

    def settle(self, result: Usage | None) -> None:
        """A turn ended: its result's usage stands for the messages it covers."""
        if result is not None:
            self.results.append(result)
            self.usage.clear()

    def total(self) -> Usage:
        parts = [*self.results, *self.usage.values()]
        return Usage(
            input_tokens=sum(u.input_tokens for u in parts),
            output_tokens=sum(u.output_tokens for u in parts),
            cache_read_input_tokens=sum(u.cache_read_input_tokens for u in parts),
            cache_write_input_tokens=sum(u.cache_write_input_tokens for u in parts),
            cache_write_5m_tokens=sum(u.cache_write_5m_tokens for u in parts),
            cache_write_1h_tokens=sum(u.cache_write_1h_tokens for u in parts),
        )


class SessionAgentRuntime(AgentRuntime):
    def __init__(
        self,
        *,
        backend: SessionBackend,
        poll_s: float = POLL_S,
        spend_guards: Guards = RUN_GUARDS,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.backend = backend
        self.poll_s = poll_s
        self.spend_guards = spend_guards  # the run's call limit and the role's tokens

    async def _run_attempt(
        self,
        ctx: AttemptContext,
        store: ExecutionStore,
        cancelled: Callable[[], Awaitable[bool]],
        sandbox: ExecAccess | None,
    ) -> AttemptResult:
        allowed = frozenset(ctx.definition.tools) & frozenset(TOOLS)
        if sandbox is None:
            allowed -= EXEC_TOOLS
        plugin_specs = await self._plugin_tools(ctx)
        allowed |= frozenset(plugin_specs)
        design = await self._design_access(ctx, allowed)
        if design is None:
            allowed -= {"design.view"}
        specs = tuple(
            sorted(
                (*llm_tools(allowed), *(spec.llm_spec() for spec in plugin_specs.values())),
                key=lambda spec: spec.name,
            )
        )
        built = build_context(
            await self._context_items(ctx),
            task_type=ctx.task_type,
            max_input_tokens=CONTEXT_WINDOW,
            max_tokens=MAX_OUTPUT_TOKENS,
            tools=specs,
            l1_ceiling=l1_budget(ctx.definition.role),
        )
        tool_ctx = ToolContext(
            workspace=self.workspace,
            worktree=ctx.worktree,
            org_id=ctx.organization_id,
            project_id=ctx.project_id,
            run_no=ctx.run_no,
            task_id=ctx.task_id,
            role=ctx.definition.role,
            allowed_tools=allowed,
            lease_globs=ctx.owned_paths,
            write_scope=ctx.definition.write_scope,
            other_leases=ctx.other_leases,
            audit=store,
            sessions=self.sessions,
            sandbox=sandbox,
            plugins=plugin_specs,
            plugin_caller=self.plugins,
            design=design,
            # Every Claude model reads images: design.view's and browser.check's pictures are
            # shown to the session (its MCP server passes image blocks through).
            vision=True,
        )
        prompt = "\n\n".join(b.text or "" for b in built.first_user_message.content)
        await store.message(
            "system",
            {
                "playbook_role": ctx.definition.role,
                "prefix_sha256": built.manifest["prefix_sha256"],
            },
        )
        await store.message("user", {"text": prompt})
        tier, effort = await routed_tier(
            self.sessions,
            ctx.organization_id,
            task_type=ctx.task_type,
            complexity_score=ctx.complexity_score,
            attempt_no=ctx.attempt_no,
            failure="quality" if ctx.attempt_no > 1 else None,  # as the API runtime routes
        )
        attempt = _Attempt(
            result=AttemptResult(Outcome.FAILED, manifest=built.manifest),
            guard=LoopGuard(clock=self.clock, task_left_s=ctx.task_time_left_s),
            max_tool_turns=ctx.definition.max_tool_turns,
            tier=tier,
            effort=effort,
        )
        attempt.meter = SessionMeter(
            self.sessions,
            CallContext(
                organization_id=ctx.organization_id,
                task_type=ctx.task_type,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                agent_execution_id=ctx.execution_id,
                agent_role=ctx.definition.role,
                complexity_score=ctx.complexity_score,
                attempt_no=min(ctx.attempt_no, 3),
            ),
            guards=self.spend_guards,
            tier=tier,
        )
        try:
            # The first model call is admitted before the session exists: a run at its call
            # limit, or a task with no budget left, starts no session at all.
            await attempt.meter.open(
                est_input_tokens=DEFAULT_HEURISTIC.text_tokens(
                    sum(len(b.text or "") for b in built.system_blocks) + len(prompt)
                )
                + DEFAULT_HEURISTIC.tools_tokens(specs)
            )
        except (BudgetDenied, CallLimitReached, RoleTokenLimitReached) as exc:
            self._refused(attempt, exc)
            await self._record_usage(ctx, attempt)
            return attempt.result
        lock = asyncio.Lock()  # the session may send a turn's tool calls at once

        async def call_tool(
            name: str, tool_input: dict[str, Any]
        ) -> tuple[str, bool, Picture | None]:
            async with lock:
                if attempt.ended.is_set():
                    return ENDED, True, None
                attempt.calls += 1
                call = ToolCall(f"session_{attempt.calls}", name, tool_input)
                if (stop := attempt.guard.before_tools([call])) is not None:
                    attempt.end(Outcome.FAILED, stop.error_class, stop.message)
                    return ENDED, True, None
                results = await self.tools.call_many(tool_ctx, [call])
                attempt.result.tool_calls += 1
                outcome = await self._control(ctx, [call], results, attempt.result, store)
                answer = results[0]  # _control may have replaced an invalid report's result
                if outcome == "self_check":
                    # Readiness findings on the task's own lines: fixed in this attempt, once.
                    return answer.as_text(), True, None
                if outcome == "invalid_report" or (
                    outcome is None and answer.name == "task.report" and answer.is_error
                ):
                    attempt.report_failures += 1
                    if attempt.report_failures > 1:
                        attempt.end(
                            Outcome.FAILED, "output_invalid", "the report was invalid twice"
                        )
                        return ENDED, True, None
                elif outcome is not None:
                    attempt.end(outcome)
                    return ENDED, False, None
                elif (stop := attempt.guard.after_tools([call], results)) is not None:
                    attempt.end(Outcome.FAILED, stop.error_class, stop.message)
                    return ENDED, True, None
                image = answer.image
                picture = (image.media_type, image.data) if image is not None else None
                return answer.as_text(), answer.is_error, picture

        spec = SessionSpec(
            system="\n\n".join(
                [*(b.text or "" for b in built.system_blocks), tool_note(sorted(allowed))]
            ),
            prompt=prompt,
            tools=specs,
            effort=effort,
            tier=tier,
        )
        try:
            async with self.backend.open(spec, call_tool) as live:
                await self._drive(live, attempt, store, cancelled)
        except SessionError as exc:
            log.warning("session.failed", task_id=str(ctx.task_id), error=str(exc))
            attempt.end(Outcome.INFRA, "provider_transient", f"{PROVIDER}: {exc}"[:1000])
        attempt.end(
            Outcome.INFRA, "provider_transient", f"{PROVIDER}: the session closed without a result"
        )
        await self._record_usage(ctx, attempt)
        return attempt.result

    async def _drive(
        self,
        live: LiveSession,
        attempt: _Attempt,
        store: ExecutionStore,
        cancelled: Callable[[], Awaitable[bool]],
    ) -> None:
        """Read the session until a stop condition; then interrupt it and let it say it stopped."""
        pump = asyncio.create_task(self._consume(live, attempt, store))
        ended = asyncio.create_task(attempt.ended.wait())
        try:
            while not pump.done():
                await asyncio.wait(
                    {pump, ended}, timeout=self.poll_s, return_when=asyncio.FIRST_COMPLETED
                )
                if pump.done():
                    break
                if attempt.ended.is_set():
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(live.interrupt(), DRAIN_S)
                    await asyncio.wait({pump}, timeout=DRAIN_S)
                    break
                if await cancelled():
                    attempt.end(Outcome.CANCELLED, "cancelled")
                elif (stop := attempt.guard.before_call()) is not None:
                    attempt.end(Outcome.FAILED, stop.error_class, stop.message)
            if pump.done() and not pump.cancelled() and (exc := pump.exception()) is not None:
                raise exc
        finally:
            for task in (pump, ended):
                task.cancel()
            await asyncio.gather(pump, ended, return_exceptions=True)

    async def _consume(self, live: LiveSession, attempt: _Attempt, store: ExecutionStore) -> None:
        async for event in live.events():
            if isinstance(event, Turn):
                await self._turn(event, attempt, store)
            elif isinstance(event, LimitHit):
                # Only a notice: the attempt stops when a request is refused (_session_error).
                attempt.limit = event
                log.info("session.limit_notice", kind=event.kind, resets_at=event.resets_at)
            elif isinstance(event, TurnEnd):
                attempt.settle(event.usage)  # also after an interrupt: its result still counts
                if attempt.ended.is_set():
                    return
                if event.is_error or attempt.error is not None:
                    self._session_error(event, attempt)
                    return
                attempt.nudges += 1
                if attempt.nudges > 2:
                    attempt.end(Outcome.FAILED, "no_report", "no task.report after two nudges")
                    return
                await store.message("user", {"text": NO_TOOL_NUDGE})
                await live.send(NO_TOOL_NUDGE)

    async def _turn(self, turn: Turn, attempt: _Attempt, store: ExecutionStore) -> None:
        attempt.model = served_model(turn.model) or attempt.model
        attempt.error = turn.error or attempt.error
        key = turn.message_id or f"turn_{attempt.messages}"
        if key not in attempt.usage:
            attempt.messages += 1
        if turn.usage is not None:
            attempt.usage[key] = turn.usage
        if key not in attempt.calls_seen and served_model(turn.model) is not None:
            # A new assistant message is a new model call. The first was admitted when the
            # attempt opened; each later one is admitted here, at the boundary between calls.
            attempt.calls_seen.add(key)
            # Once the attempt has ended the session is being interrupted: a call it still
            # started is settled from the open hold when the attempt closes, not admitted.
            if (
                len(attempt.calls_seen) > 1
                and attempt.meter is not None
                and not attempt.ended.is_set()
            ):
                try:
                    await attempt.meter.next_call(attempt.total(), turn.usage, attempt.model)
                except (BudgetDenied, CallLimitReached, RoleTokenLimitReached) as exc:
                    self._refused(attempt, exc)
        blocks: list[dict[str, Any]] = [{"type": "text", "text": t} for t in turn.text]
        blocks += [
            {"type": "tool_use", "data": {"id": u.id, "name": u.name, "input": u.input}}
            for u in turn.tool_uses
        ]
        if not blocks:  # thinking only
            return
        await store.message(
            "assistant", blocks, tokens=turn.usage.output_tokens if turn.usage else None
        )
        if not turn.tool_uses or key in attempt.tool_messages:
            return
        attempt.tool_messages.add(key)
        await store.event(
            "agent.step",
            {
                "turn": attempt.turns,
                "model": turn.model,
                "cost_usd": "0",
                "stop_reason": "tool_use",
            },
        )
        attempt.turns += 1
        attempt.result.tool_turns = attempt.turns
        if attempt.turns > attempt.max_tool_turns:
            attempt.end(
                Outcome.FAILED,
                "turn_limit",
                f"{attempt.max_tool_turns} tool turns without a report",
            )

    @staticmethod
    def _refused(
        attempt: _Attempt, exc: BudgetDenied | CallLimitReached | RoleTokenLimitReached
    ) -> None:
        """A limit refused the session's next model call: the attempt ends with the outcome and
        error class the API runtime gives the same refusal, so the orchestrator blocks the task,
        asks for the budget or pauses the run exactly as it does there."""
        if isinstance(exc, BudgetDenied):
            attempt.result.denied = exc
            attempt.end(Outcome.BUDGET_DENIED, "budget_denied", exc.message)
        elif isinstance(exc, RoleTokenLimitReached):
            attempt.result.limited = exc
            attempt.end(Outcome.ROLE_LIMIT, "cancelled", f"role_token_limit: {exc.message}")
        else:
            attempt.end(Outcome.CALL_LIMIT, "cancelled", f"call_limit: {exc.message}")

    @staticmethod
    def _session_error(event: TurnEnd, attempt: _Attempt) -> None:
        detail = (event.detail or attempt.error or "the session failed")[:800]
        if attempt.error in {"rate_limit", "billing_error"} or event.api_status == 429:
            limit = attempt.limit
            attempt.end(
                Outcome.PROVIDER_QUOTA,
                "cancelled",
                limit_message(limit.kind, limit.resets_at)
                if limit is not None
                else f"The Claude account has no usage left: {detail}",
            )
        elif attempt.error == "authentication_failed" or event.api_status in {401, 403}:
            attempt.end(Outcome.INFRA, "provider_transient", f"{PROVIDER}: {AUTH_HINT} ({detail})")
        else:
            attempt.end(Outcome.INFRA, "provider_transient", f"{PROVIDER}: {detail}")

    async def _record_usage(self, ctx: AttemptContext, attempt: _Attempt) -> None:
        """Settle the session's last reservation and write the attempt's tokens as one ledger
        row at their imputed cost; the route on the execution. ``AttemptResult.cost_usd`` is
        that cost, or 0 when it is unknown (the ledger row then holds NULL)."""
        model = attempt.model
        spent = (
            await attempt.meter.close(attempt.total(), model) if attempt.meter is not None else None
        )
        attempt.result.cost_usd = (spent.cost_usd if spent is not None else None) or Decimal(0)
        attempt.result.effort = attempt.effort
        attempt.result.route = {
            "model": model,
            "tier": attempt.tier,
            "effort": attempt.effort,
            "reason_codes": [PROVIDER],
            "fallback_chain": [],
        }
        if not (attempt.usage or attempt.results):
            return
        recorded = await record_usage(
            self.sessions,
            organization_id=ctx.organization_id,
            model=model or PROVIDER,  # usage with no served model named: still a row
            usage=attempt.total(),
            status="success" if attempt.result.outcome is not Outcome.INFRA else "fatal_error",
            latency_ms=round((time.perf_counter() - attempt.started) * 1000),
            preferred_tier=attempt.tier,
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            agent_execution_id=ctx.execution_id,
            metadata={
                "agent_role": ctx.definition.role,
                "task_type": ctx.task_type,
                "model_messages": attempt.messages,
                "model_calls": spent.calls if spent is not None else None,
            },
            spent=spent,
        )
        attempt.result.model_config_id, attempt.result.tier = (
            recorded.model_config_id,
            recorded.tier,
        )
        attempt.result.route["tier"] = recorded.tier
