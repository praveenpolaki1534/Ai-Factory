"""The agent runtime loop: one attempt of one role on one task (04 §7).

1. Context: L1 is the rendered role playbook; L2/L3 come from project memory; L5 is the task
   and its code; L4 the code around it (:mod:`aifp.agents.codecontext`, 14 §8); L6 the previous
   attempt's failure for a retry (07 §5, 14 §4). Tools are the role's allowlist intersected with
   the implemented tools, sorted by name (07 §3.1).
2. Per turn: check cancellation, call the model through the LLM gateway (route, budget, ledger),
   persist the assistant message, run the tool calls through the ToolGateway (audited), and send
   every tool result back in one user message.
3. Stop conditions (04 §7.3):

   - a valid ``task.report`` → ``reported``. The report's ``changed_files`` must equal the worktree
     diff; an invalid report is returned to the model once, a second one is ``output_invalid``.
     A report whose manifests add a dependency from outside the package registry is handed
     back until they do not (:mod:`aifp.agents.dependency_check`);
   - ``human.ask`` → ``needs_human_input``; ``task.request_change`` → ``change_request``;
   - 40 tool turns → ``turn_limit``; two nudges without tool calls → ``no_report``; output cut off
     twice → ``output_truncated``; a refusal after fallbacks → ``provider_refusal``;
   - a budget denial → ``budget_denied``, with the refusal kept for the orchestrator (07 §7.6);
     the run's model-call limit → ``call_limit`` (07 §7.7, not counted); the role's tokens for the
     run → ``role_token_limit`` (07 §7.2, not counted); a provider account with no usage left →
     ``provider_quota`` (the run pauses, not counted); other provider failures → ``infra`` (not
     counted);
   - the loop guards (:mod:`aifp.agents.guards`, 07 §7.7): a third identical call on an unchanged
     workspace → ``repetition``; eight turns without progress → ``no_progress``; the same failing
     command three times → ``stagnation``; 45 minutes → ``attempt_timeout`` (all counted); the
     task's total time across attempts running out first → ``task_timeout`` (08 §A9, terminal);
   - the history (:mod:`aifp.agents.history`, 07 §5.7): over 85% of ``C_total``, old tool
     results become stubs; still over it → ``context_full`` (the executor continues the attempt
     from a checkpoint). ``ContextTooLarge`` from the provider rebuilds the first message at 70%
     of the budget, or clears all but the last two tool turns, once; a second →
     ``context_overflow`` (counted);
   - cancellation of the run → ``cancelled``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import codecontext, dependency_check, org_playbooks, plugin_calls
from aifp.agents.definitions import AgentDef
from aifp.agents.guards import LoopGuard
from aifp.agents.history import Fit, HistoryManager, clear
from aifp.agents.playbooks import PlaybookLoader, l1_budget
from aifp.agents.store import ExecutionStore
from aifp.brand import service as brand_service
from aifp.brand import styles as brand_styles
from aifp.context import learnings, memory, writers
from aifp.context.builder import ContextItem, ContextOverflow, build_context, memory_item
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.documents import design_references
from aifp.documents.figma import Figma
from aifp.gates import tamper
from aifp.gates.runner import GateRunner
from aifp.llm.caching import canonical_json, role_ttl
from aifp.llm.gateway import CallContext, LLMGateway
from aifp.llm.router import CapabilityNeeds
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.llm.types import (
    BudgetDenied,
    CacheTtl,
    CallLimitReached,
    ContentBlock,
    ContextTooLarge,
    LLMError,
    LLMRequest,
    Message,
    QuotaExhausted,
    Refused,
    Role,
    RoleTokenLimitReached,
    StopReason,
)
from aifp.orchestrator import followups
from aifp.requirements import features
from aifp.sandbox.service import SandboxService
from aifp.scorecard import assess, selfcheck
from aifp.tools.design_tools import DesignAccess, Viewer
from aifp.tools.exec_tools import ExecAccess
from aifp.tools.gateway import LeaseHolder, ToolCall, ToolContext, ToolGateway, ToolResult
from aifp.tools.plugin_tools import PluginCaller, PluginToolSpec
from aifp.tools.specs import EXEC_TOOLS, TOOLS, llm_tools
from aifp.workspace.service import WorkspaceError, WorkspaceService, Worktree

CONTEXT_WINDOW = 200_000  # sized for the smallest routed window; caps are far below (07 §5.2)
MAX_OUTPUT_TOKENS = 16_000
NO_TOOL_NUDGE = "Submit your result by calling task.report."
TRUNCATED_NUDGE = "Your output was cut off. Continue concisely; submit with task.report."
# A tool call cut off by the output limit has lost the end of its input (a file's content): it
# never runs, and the agent is told why and how to write large content.
TRUNCATED_CALL = {
    "error": "output_truncated",
    "message": "Your answer reached the output limit while writing this call, so its input was "
    "cut off and it did not run. Write large content in parts: split it into several smaller "
    "files (docs/requirements/<area>.md and the like), or create the file with a first part "
    "and add the rest with fs.apply_patch, keeping each call well under 6000 words.",
}
L2_KINDS = (MemoryKind.PROJECT_SUMMARY, MemoryKind.CONVENTION, MemoryKind.GLOSSARY)
L3_KINDS = (MemoryKind.ARCHITECTURE_SUMMARY,)  # decisions enter L3 as an index (14 §4)


async def _upstream(session: AsyncSession, ctx: AttemptContext) -> list[UUID]:
    """Tasks whose execution summaries this attempt should see (14 §4 L6, §12): the ones it
    depends on, or, for a task inserted during the run (debugging), the run's completed tasks."""
    rows = await session.execute(
        text("SELECT depends_on_task_id FROM task_dependencies WHERE task_id = :t"),
        {"t": ctx.task_id},
    )
    upstream = [row[0] for row in rows]
    if upstream:
        return upstream
    cause = await session.scalar(
        text("SELECT inserted_cause FROM execution_tasks WHERE id = :t"), {"t": ctx.task_id}
    )
    if cause in {None, "plan"}:
        return []
    rows = await session.execute(
        text(
            "SELECT id FROM execution_tasks WHERE run_id = :r AND status = 'completed' AND id <> :t"
        ),
        {"r": ctx.run_id, "t": ctx.task_id},
    )
    return [row[0] for row in rows]


class Outcome(StrEnum):
    REPORTED = "reported"
    NEEDS_HUMAN_INPUT = "needs_human_input"
    CHANGE_REQUEST = "change_request"
    FAILED = "failed"
    INFRA = "infra"
    BUDGET_DENIED = "budget_denied"
    CALL_LIMIT = "call_limit"  # the run's model-call limit (07 §7.7)
    ROLE_LIMIT = "role_token_limit"  # the role's tokens for the run (07 §7.2)
    PROVIDER_QUOTA = "provider_quota"  # the provider account has no usage left: the run pauses
    CONTEXT_FULL = "context_full"  # the history outgrew the budget: continue from a checkpoint
    CANCELLED = "cancelled"


log = get_logger(__name__)

# The roles that build screens get the project's design brief (aifp.brand.service).
DESIGN_ROLES = frozenset({"frontend_dev", "uiux", "integrator"})


@dataclass
class AttemptContext:
    organization_id: UUID
    project_id: UUID
    run_id: UUID
    run_no: int
    task_id: UUID
    task_key: str
    task_type: str
    title: str
    spec: dict[str, Any]
    owned_paths: tuple[str, ...]
    gates: tuple[str, ...]
    requirement_keys: tuple[str, ...]
    attempt_no: int
    execution_id: UUID
    definition: AgentDef
    worktree: Worktree
    complexity_score: int = 0
    last_error: dict[str, Any] | None = None
    other_leases: tuple[LeaseHolder, ...] = ()
    continuation: dict[str, Any] | None = None  # digest of an interrupted attempt (14 §12.2)
    # The failed previous attempt's work, carried into this retry's worktree (or why not).
    carried: dict[str, Any] | None = None
    inserted_cause: str = "plan"  # plan, debug, change_request, conflict_resolution, ...
    task_time_left_s: float | None = None  # the task's total across attempts (08 §A9)
    run_kind: str = "build"  # a migration keeps the source's behaviour: no self-check
    self_check: bool = True  # the project's settings.readiness.self_check


@dataclass
class AttemptResult:
    outcome: Outcome
    report: dict[str, Any] | None = None
    question: dict[str, Any] | None = None
    change_request: dict[str, Any] | None = None
    error_class: str | None = None
    error_message: str | None = None
    tool_turns: int = 0
    tool_calls: int = 0
    cost_usd: Decimal = Decimal(0)
    model_config_id: UUID | None = None
    tier: str | None = None
    effort: str | None = None
    route: dict[str, Any] | None = None
    manifest: dict[str, Any] = field(default_factory=dict)
    denied: BudgetDenied | None = None  # the budget refusal behind ``budget_denied``
    limited: RoleTokenLimitReached | None = None  # the refusal behind ``role_token_limit``
    # The readiness self-check ran on a report (once per attempt), and what it handed back.
    self_checked: bool = False
    self_check_findings: int = 0
    # What the task did to the project's checks (aifp.gates.tamper): handed back once, and what
    # is still there when it reports again goes into the report as ``test_integrity``.
    integrity_asked: bool = False
    test_integrity: list[dict[str, Any]] = field(default_factory=list)
    # The attempt passed its gates and waits for a person's approval before it lands (a
    # destructive migration, a major upgrade): its execution stays open with the receipt.
    held: bool = False


def task_text(ctx: AttemptContext) -> str:
    lines = [
        f"Task: {ctx.title}",
        f"Key: {ctx.task_key}",
        f"Type: {ctx.task_type}",
        f"Attempt: {ctx.attempt_no}",
        "",
        "Goal:",
        str(ctx.spec.get("goal", "")).strip(),
        "",
        "You own (may write): " + (", ".join(ctx.owned_paths) or "nothing (read-only task)"),
        "Gates run after your report: " + (", ".join(ctx.gates) or "none"),
    ]
    if ctx.requirement_keys:
        lines.append("Requirements: " + ", ".join(ctx.requirement_keys))
    if ctx.spec.get("retry_note"):
        lines += ["", "Note from the user for this retry:", str(ctx.spec["retry_note"])]
    answers = [a for a in ctx.spec.get("answers") or [] if isinstance(a, dict)]
    if answers:
        lines += ["", "Answers to your questions (04 §9.4):"]
        for a in answers:
            reply = " — ".join(str(v) for v in (a.get("label"), a.get("text")) if v)
            source = " (the default: nobody was asked)" if a.get("by") == "default" else ""
            lines += [f"- Q: {a.get('question', '')}", f"  A: {reply}{source}"]
    if ctx.spec.get("replan_note"):
        lines += [
            "",
            "The plan was changed after a triage (04 §10.1):",
            str(ctx.spec["replan_note"]),
        ]
    requests = [r for r in ctx.spec.get("change_requests") or [] if r.get("kind") == "change"]
    if requests:
        lines += ["", "Your earlier change requests (04 §9.3):"]
        for r in requests:
            lines.append(
                f"- {', '.join(r.get('paths', []))}: {r.get('status', 'open')} "
                f"(follow-ups {', '.join(r.get('follow_ups', [])) or 'none'})"
            )
        lines.append("Merged changes are on your base commit; continue the task with them.")
    return "\n".join(lines)


def continuation_text(digest: dict[str, Any]) -> str:
    """What an interrupted attempt already did, so the continuation does not redo it (14 §12.2)."""
    kept = digest.get("workspace_kept", False)
    why = (
        "filled its context window and was checkpointed"
        if digest.get("reason") == "context_full"
        else "was interrupted (the worker was lost)"
    )
    lines = [
        f"Your previous run of this attempt {why} after "
        f"{digest.get('model_turns', 0)} model turns. This is a continuation, not a retry.",
        "Its changes are in your worktree (commit "
        f"{str(digest.get('wip_commit') or 'none')[:12]}); continue from them instead of "
        "starting over."
        if kept
        else "Its workspace changes could not be recovered; the worktree starts fresh.",
    ]
    files = digest.get("files_changed") or []
    lines.append("Files changed so far: " + (", ".join(files) or "none"))
    calls = digest.get("recent_tool_calls") or []
    if calls:
        lines += ["Its last tool calls:", *(f"- {c}" for c in calls)]
    if digest.get("diff"):
        lines += ["Diff so far against your base commit:", "```diff", digest["diff"], "```"]
    return "\n".join(lines)


def carried_text(digest: dict[str, Any]) -> str:
    """What a retry starts from: the previous attempt's changes, already in the worktree."""
    attempt, commit = digest.get("attempt"), str(digest.get("commit") or "")[:12]
    if not digest.get("carried"):
        return (
            f"Attempt {attempt} of this task made changes (commit {commit}) but did not pass; "
            "they conflict with what was merged into the run branch since, so they could not be "
            "carried over: your worktree starts at the run-branch head. The previous failure "
            "says what went wrong."
        )
    lines = [
        f"Attempt {attempt} of this task did not pass, and its changes (commit {commit}) are "
        "already in your worktree, merged onto the run branch's latest code. Do not redo or "
        "undo them: read them, find what still fails (the previous failure below says what the "
        "checks found) and fix that. git.diff shows them against your base commit.",
        "Files it changed: " + (", ".join(digest.get("files_changed") or []) or "none"),
    ]
    if digest.get("diff"):
        lines += ["Its diff against your base commit:", "```diff", digest["diff"], "```"]
    return "\n".join(lines)


async def changed_files(workspace: WorkspaceService, worktree: Worktree) -> list[str]:
    """Paths that differ from the attempt's base commit, untracked files included."""
    await workspace.git(worktree.path, "add", "--all")
    _, out, _ = await workspace.git(
        worktree.path, "diff", "--cached", "--name-only", "--no-renames", worktree.base_commit
    )
    return sorted(line for line in out.splitlines() if line)


class AgentRuntime:
    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        llm: LLMGateway,
        workspace: WorkspaceService,
        tools: ToolGateway | None = None,
        playbooks: PlaybookLoader | None = None,
        sandboxes: SandboxService | None = None,
        object_store: ObjectStore | None = None,
        plugins: PluginCaller | None = None,
        figma_token: Callable[[UUID], Awaitable[str | None]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.clock = clock  # the attempt wall clock's time source (tests move it)
        self.sessions = sessions
        self.llm = llm
        self.workspace = workspace
        self.tools = tools or ToolGateway()
        self.playbooks = playbooks or PlaybookLoader()
        self.sandboxes = sandboxes
        self.object_store = object_store
        # The organization's Figma sign-in (a fresh access token, or None), for design.view.
        self.figma_token = figma_token
        self.plugins = plugins  # the organization's plugin tools (FR-PLG-03), when the worker has

    def _exec_access(self, ctx: AttemptContext) -> ExecAccess | None:
        """exec.* only on an isolated sandbox (08 §C12); never on the local development backend.
        ``e2e.run`` runs the end-to-end tests, and ``browser.check`` opens the application in
        a browser, with the gate's own machinery in the same sandbox."""
        if self.sandboxes is None or not self.sandboxes.client.isolated:
            return None
        gates = GateRunner(self.sessions, self.sandboxes, store=self.object_store)
        return ExecAccess(
            sandboxes=self.sandboxes,
            store=self.object_store,
            organization_id=ctx.organization_id,
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            agent_execution_id=ctx.execution_id,
            workdir=ctx.worktree.path,
            e2e=gates.e2e_for_tool,
            browser=gates.browser_for_tool,
            # What the attempt's installs compare its manifests with (G-20).
            base_text=lambda path: dependency_check.base_text(self.workspace, ctx.worktree, path),
        )

    async def _design_access(
        self, ctx: AttemptContext, allowed: frozenset[str]
    ) -> DesignAccess | None:
        """``design.view`` for a role that has it on a project with design references; None
        otherwise (the tool is then not offered)."""
        if "design.view" not in allowed:
            return None
        access = DesignAccess(
            sessions=self.sessions,
            org_id=ctx.organization_id,
            project_id=ctx.project_id,
            store=self.object_store,
            figma=await self._figma(ctx.organization_id),
            viewer=self._design_viewer(),
        )
        return access if await access.references() else None

    def _design_viewer(self) -> Viewer | None:
        """A public Figma prototype through the runner's design companion, when the sandbox
        backend is the runner (the local backend has no browser)."""
        if self.sandboxes is None or not self.sandboxes.client.isolated:
            return None
        return self.sandboxes.client.design_view

    async def _figma(self, org_id: UUID) -> Figma | None:
        """Figma with the organization's sign-in, or None when it has not signed in."""
        if self.figma_token is None:
            return None
        token = await self.figma_token(org_id)
        return Figma(token) if token else None

    async def _context_items(self, ctx: AttemptContext) -> list[ContextItem]:
        """L1 playbook; L2 project memory and this role's notes; L3 architecture and the decision
        index; L5 the task; L6 what earlier tasks did, open known issues, earlier failures in
        the task's files with what fixed them, and the last failure."""
        playbook = self.playbooks.render(ctx.definition.role)
        items = [ContextItem.of("L1", f"playbook:{ctx.definition.role}", playbook.text)]
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            entries = await memory.current_of_kinds(session, ctx.project_id, (*L2_KINDS, *L3_KINDS))
            # The organization's own playbooks for this role (FR-PLG-05), scanned and activated.
            org_rules = await org_playbooks.active_for(
                session, ctx.organization_id, ctx.definition.role
            )
            note = await memory.current(
                session, ctx.project_id, MemoryKind.AGENT_NOTE, ctx.definition.role
            )
            decisions = await memory.current_of_kinds(
                session, ctx.project_id, (MemoryKind.DECISION,)
            )
            summaries = await memory.current_in(
                session,
                ctx.project_id,
                MemoryKind.EXECUTION_SUMMARY,
                [f"task:{t}" for t in await _upstream(session, ctx)],
            )
            issues = await memory.current_of_kinds(
                session, ctx.project_id, (MemoryKind.KNOWN_ISSUE,)
            )
            # What the task builds, in full: the keys alone left out the acceptance criteria.
            built = await features.for_task(session, ctx.project_id, ctx.requirement_keys)
            # The look a person chose on the Look and feel page, for the roles that build
            # screens. Without a chosen brand, the project's own styling stays the reference.
            look = None
            # The person's design references (a Figma design, screenshots) decide the look when
            # the project has any: the platform's UI style guide is then left out.
            refs = design_references.References()
            if ctx.definition.role in DESIGN_ROLES:
                refs = await design_references.get(session, ctx.project_id)
            if (
                ctx.definition.role in DESIGN_ROLES
                and (await brand_service.get(session, ctx.project_id)).stored
            ):
                look = await brand_service.look(session, ctx.project_id)
            learned = await learnings.for_task(
                session, learnings.Scope(ctx.organization_id, ctx.project_id), ctx.task_id
            )
        items += [memory_item(entry) for entry in entries]
        items += org_playbooks.context_items(org_rules)
        if note is not None:
            items.append(memory_item(note, priority=0.6))
        if decisions:
            index = "\n".join(
                f"- {writers.decision_line(d.scope_key, d.content)}" for d in decisions
            )
            items.append(
                ContextItem.of(
                    "L3",
                    "decision_index",
                    "Recorded decisions (read one with context.get_decisions):\n" + index,
                    source_ref="project_memory/decision",
                    priority=0.6,
                )
            )
        items.append(ContextItem.of("L5", f"task:{ctx.task_key}", task_text(ctx), required=True))
        if built:
            items.append(
                ContextItem.of(
                    "L5",
                    "task:features",
                    features.task_brief(built),
                    source_ref="project_requirements",
                    required=True,
                )
            )
        if refs:
            items.append(
                ContextItem.of(
                    "L5",
                    "project:design_references",
                    design_references.brief(
                        refs,
                        figma_readable=bool(refs.figma)
                        and (
                            self._design_viewer() is not None
                            or await self._figma(ctx.organization_id) is not None
                        ),
                        viewer="design.view" in ctx.definition.tools,
                    ),
                    source_ref="projects.description",
                    required=True,
                )
            )
        if look is not None:
            items.append(
                ContextItem.of(
                    "L5",
                    "project:design",
                    brand_service.design_brief(look, follows_references=bool(refs)),
                    source_ref="project_brands",
                    required=True,
                )
            )
        if look is not None and not refs:
            # The chosen UI style's guide: how its surfaces, type and motion look on every screen.
            items.append(
                ContextItem.of(
                    "L5",
                    "project:style",
                    brand_styles.guide(look.style),
                    source_ref=f"platform/playbooks/standards/styles/{look.style.key}.md",
                    required=True,
                )
            )
        items += await self._code_items(ctx)
        items += [memory_item(s, priority=0.7) for s in summaries]  # what is already built (§12)
        items += [memory_item(i, priority=0.8) for i in issues if writers.is_open(i.content)]
        if learned:
            items.append(
                ContextItem.of(
                    "L6", "learnings", learned, source_ref="project_memory/learning", priority=0.75
                )
            )
        if ctx.carried is not None:
            # Required: a retry that does not know its earlier work is there redoes it.
            items.append(
                ContextItem.of(
                    "L6",
                    "previous_attempt_work",
                    carried_text(ctx.carried),
                    source_ref=f"commit/{ctx.carried.get('commit', '')}",
                    priority=1.0,
                    required=True,
                )
            )
        if ctx.last_error:
            digest = canonical_json({"previous_attempt_failure": ctx.last_error})
            items.append(ContextItem.of("L6", "failure_digest", digest, priority=0.9))
        if ctx.continuation is not None:
            # Required: the first message must say what this attempt already did (14 §4 invariant).
            items.append(
                ContextItem.of(
                    "L6",
                    "interrupted_attempt",
                    continuation_text(ctx.continuation),
                    source_ref=f"agent_executions/{ctx.continuation.get('execution_id', '')}",
                    priority=1.0,
                    required=True,
                )
            )
        return items

    async def _bp1_ttl(self, ctx: AttemptContext) -> CacheTtl:
        """The cache lifetime the role's playbook block asks for (07 §3.4): one hour when the
        run has enough tasks of the role to pay for the dearer write."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            count = await session.scalar(
                text("SELECT count(*) FROM execution_tasks WHERE run_id = :r AND role = :role"),
                {"r": ctx.run_id, "role": ctx.definition.role},
            )
        return role_ttl(int(count or 0))

    async def _code_items(self, ctx: AttemptContext) -> list[ContextItem]:
        """L4/L5 code for the task (14 §8); best effort, the agent still has its tools."""
        try:
            return await codecontext.code_items(
                self.sessions,
                self.workspace,
                org_id=ctx.organization_id,
                project_id=ctx.project_id,
                run_no=ctx.run_no,
                worktree=ctx.worktree,
                title=ctx.title,
                spec=ctx.spec,
                owned_paths=ctx.owned_paths,
                last_error=ctx.last_error,
                task_id=ctx.task_id,
            )
        except Exception as exc:  # retrieval must never fail the attempt
            log.warning(
                "runtime.code_context_failed",
                task_id=str(ctx.task_id),
                error_type=type(exc).__name__,
                exc_info=True,
            )
            return []

    async def run_attempt(
        self,
        ctx: AttemptContext,
        store: ExecutionStore,
        cancelled: Callable[[], Awaitable[bool]],
    ) -> AttemptResult:
        sandbox = self._exec_access(ctx)
        try:
            return await self._run_attempt(ctx, store, cancelled, sandbox)
        finally:
            if sandbox is not None:
                await sandbox.close()

    async def _plugin_tools(self, ctx: AttemptContext) -> dict[str, PluginToolSpec]:
        """The organization's plugin tools for the role, when the worker can call them."""
        if self.plugins is None:
            return {}
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            found = await plugin_calls.tools_for(session, ctx.organization_id, ctx.definition.role)
        return {spec.name: spec for spec in found}

    async def _run_attempt(
        self,
        ctx: AttemptContext,
        store: ExecutionStore,
        cancelled: Callable[[], Awaitable[bool]],
        sandbox: ExecAccess | None,
    ) -> AttemptResult:
        allowed = frozenset(ctx.definition.tools) & frozenset(TOOLS)
        if sandbox is None:
            allowed -= EXEC_TOOLS  # not even described to the model (09 SC-39)
        # The organization's plugin tools for this role (FR-PLG-03): offered next to the
        # platform's, sorted by name with them so the cached prefix stays stable.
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
        items = await self._context_items(ctx)
        bp1_ttl = await self._bp1_ttl(ctx)
        built = build_context(
            items,
            task_type=ctx.task_type,
            max_input_tokens=CONTEXT_WINDOW,
            max_tokens=MAX_OUTPUT_TOKENS,
            tools=specs,
            bp1_ttl=bp1_ttl,
            l1_ceiling=l1_budget(ctx.definition.role),
        )
        result = AttemptResult(Outcome.FAILED, manifest=built.manifest)
        history = HistoryManager.of(
            int(built.manifest["budget"]["c_total"]),
            built.system_blocks,
            DEFAULT_HEURISTIC.tools_tokens(specs),
        )
        shrunk = False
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
        )
        await store.message(
            "system",
            {
                "playbook_role": ctx.definition.role,
                "prefix_sha256": built.manifest["prefix_sha256"],
            },
        )
        await store.message(
            "user", {"text": "\n\n".join(b.text or "" for b in built.first_user_message.content)}
        )
        messages: list[Message] = [built.first_user_message]
        guard = LoopGuard(clock=self.clock, task_left_s=ctx.task_time_left_s)
        nudges = truncations = report_failures = 0
        pictured = False  # a tool result carried a picture: later calls need a model that reads one
        failure: Literal["quality", "infrastructure"] | None = (
            "quality" if ctx.attempt_no > 1 else None
        )

        def finish(
            outcome: Outcome, error_class: str | None = None, message: str | None = None
        ) -> AttemptResult:
            result.outcome, result.error_class, result.error_message = outcome, error_class, message
            return result

        while True:
            if await cancelled():
                return finish(Outcome.CANCELLED, "cancelled")
            if (stop := guard.before_call()) is not None:
                return finish(Outcome.FAILED, stop.error_class, stop.message)
            fit = history.fit(messages)
            if fit is Fit.CLEARED:
                await store.event(
                    "agent.history_cleared",
                    {"cleared": history.cleared, "tokens_saved": history.saved_tokens},
                )
            elif fit is Fit.FULL:
                return finish(
                    Outcome.CONTEXT_FULL,
                    "context_full",
                    f"the conversation needs more than {history.limit} tokens after clearing "
                    "old tool results",
                )
            request = LLMRequest(
                model_config_id="routed",
                system=built.system_blocks,
                messages=tuple(messages),
                tools=specs,
                tool_choice="auto",
                stream=False,
                request_cache_ttl="5m",
            )
            call = CallContext(
                organization_id=ctx.organization_id,
                task_type=ctx.task_type,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                agent_execution_id=ctx.execution_id,
                agent_role=ctx.definition.role,
                complexity_score=ctx.complexity_score,
                attempt_no=min(ctx.attempt_no, 3),
                failure=failure,
                # A history that holds a picture goes to a model that reads pictures.
                needs=CapabilityNeeds(tools=True, vision=pictured),
            )
            try:
                answer = await self.llm.call(call, request)
            except BudgetDenied as exc:
                result.denied = exc
                return finish(Outcome.BUDGET_DENIED, "budget_denied", exc.message)
            except CallLimitReached as exc:  # stored as a cancellation: the run pauses
                return finish(Outcome.CALL_LIMIT, "cancelled", f"call_limit: {exc.message}")
            except RoleTokenLimitReached as exc:  # the same, at the role's tokens
                result.limited = exc
                return finish(Outcome.ROLE_LIMIT, "cancelled", f"role_token_limit: {exc.message}")
            except QuotaExhausted as exc:  # stored as a cancellation: the run pauses
                return finish(Outcome.PROVIDER_QUOTA, "cancelled", exc.message)
            except Refused as exc:
                return finish(Outcome.FAILED, "provider_refusal", exc.message)
            except ContextTooLarge as exc:  # an estimate was wrong (07 §5.6): shrink once
                if shrunk:
                    return finish(Outcome.FAILED, "context_overflow", exc.message)
                shrunk = True
                if len(messages) > 1:
                    clear(messages, keep_turns=2)
                    continue
                try:
                    built = build_context(
                        items,
                        task_type=ctx.task_type,
                        max_input_tokens=CONTEXT_WINDOW,
                        max_tokens=MAX_OUTPUT_TOKENS,
                        tools=specs,
                        l1_ceiling=l1_budget(ctx.definition.role),
                        cap=int(history.c_total * 0.7),
                        bp1_ttl=bp1_ttl,
                    )
                except ContextOverflow as overflow:
                    return finish(Outcome.FAILED, "context_overflow", str(overflow))
                result.manifest = built.manifest
                messages = [built.first_user_message]
                continue
            except LLMError as exc:
                return finish(Outcome.INFRA, "provider_transient", f"{exc.code}: {exc.message}")
            result.cost_usd += answer.cost_usd
            decision = answer.decision
            result.model_config_id = result.model_config_id or decision.model_config_id
            result.tier, result.effort = decision.tier, decision.effort
            result.route = result.route or {
                "model": decision.model_id,
                "tier": decision.tier,
                "effort": decision.effort,
                "reason_codes": list(decision.reason_codes),
                "fallback_chain": [str(m) for m in decision.fallback_chain],
            }
            response = answer.response
            # A screenshot is shown only to a model that reads images: the one that asks.
            tool_ctx.vision = bool(getattr(answer, "served_vision", False))
            await store.message(
                "assistant",
                [_block_json(b) for b in response.content],
                tokens=response.usage.output_tokens,
            )
            await store.event(
                "agent.step",
                {
                    "turn": result.tool_turns,
                    "model": response.provider_model_id,
                    "cost_usd": str(answer.cost_usd),
                    "stop_reason": response.stop_reason.value,
                },
            )
            if response.stop_reason is StopReason.REFUSAL:
                return finish(Outcome.FAILED, "provider_refusal", "the model declined the task")
            calls = [
                ToolCall(str(b.data["id"]), str(b.data["name"]), b.data.get("input"))
                for b in response.tool_calls
                if b.data
            ]
            messages.append(Message(Role.ASSISTANT, response.content))
            if calls and response.stop_reason is StopReason.MAX_TOKENS:
                # The last call's input was cut off: running it would write a truncated file or
                # fail its schema, and the agent would only try the same again.
                truncations += 1
                if truncations > 2:
                    return finish(
                        Outcome.FAILED, "output_truncated", "tool calls cut off three times"
                    )
                for cut in calls:
                    await store.message(
                        "tool_result",
                        TRUNCATED_CALL,
                        tool_name=cut.name,
                        tool_call_id=cut.id,
                        is_error=True,
                    )
                messages.append(
                    Message(
                        Role.USER,
                        tuple(
                            ContentBlock.of_tool_result(
                                c.id, json.dumps(TRUNCATED_CALL), is_error=True
                            )
                            for c in calls
                        ),
                    )
                )
                result.tool_turns += 1
                continue
            if not calls:
                if response.stop_reason is StopReason.MAX_TOKENS:
                    truncations += 1
                    if truncations > 1:
                        return finish(Outcome.FAILED, "output_truncated", "output cut off twice")
                    messages.append(Message.user(TRUNCATED_NUDGE))
                    continue
                nudges += 1
                if nudges > 2:
                    return finish(Outcome.FAILED, "no_report", "no task.report after two nudges")
                messages.append(Message.user(NO_TOOL_NUDGE))
                await store.message("user", {"text": NO_TOOL_NUDGE})
                continue

            if (stop := guard.before_tools(calls)) is not None:
                return finish(Outcome.FAILED, stop.error_class, stop.message)
            results = await self.tools.call_many(tool_ctx, calls)
            result.tool_calls += len(calls)
            outcome = await self._control(ctx, calls, results, result, store)
            if outcome is not None:
                if outcome == "invalid_report":
                    report_failures += 1
                    if report_failures > 1:
                        return finish(
                            Outcome.FAILED, "output_invalid", "the report was invalid twice"
                        )
                elif outcome != "self_check":  # readiness findings go back: not a failure
                    return finish(outcome)
            elif any(r.name == "task.report" and r.is_error for r in results):
                report_failures += 1
                if report_failures > 1:
                    return finish(Outcome.FAILED, "output_invalid", "the report was invalid twice")
            pictured = pictured or any(r.image is not None for r in results)
            messages.append(Message(Role.USER, tuple(_result_block(r) for r in results)))
            result.tool_turns += 1
            if result.tool_turns >= ctx.definition.max_tool_turns:
                return finish(
                    Outcome.FAILED,
                    "turn_limit",
                    f"{ctx.definition.max_tool_turns} tool turns without a report",
                )
            if (stop := guard.after_tools(calls, results)) is not None:
                return finish(Outcome.FAILED, stop.error_class, stop.message)

    async def _control(
        self,
        ctx: AttemptContext,
        calls: list[ToolCall],
        results: list[ToolResult],
        result: AttemptResult,
        store: ExecutionStore,
    ) -> Outcome | Literal["invalid_report", "self_check"] | None:
        """Act on control tools. May replace an invalid report's result in ``results``."""
        for i, tool_result in enumerate(results):
            if tool_result.control == "ask":
                result.question = tool_result.content
                return Outcome.NEEDS_HUMAN_INPUT
            if tool_result.control == "request_change":
                made = sum(
                    1
                    for h in (ctx.spec or {}).get("change_requests") or []
                    if isinstance(h, dict) and h.get("kind") == "change"
                )
                if made >= followups.MAX_CHANGE_REQUESTS:
                    # Refused now, while the agent can still act on it: ending the attempt for a
                    # request the platform will refuse failed the task (a security review that
                    # found something new after every fix). What is left goes in its report.
                    results[i] = ToolResult(
                        calls[i].id,
                        calls[i].name,
                        {
                            "error": "change_requests_used",
                            "message": f"This task already made {made} change requests, the "
                            "most a task may make. Put what is left in task.report: list "
                            "each remaining finding under blockers (or warnings), and report "
                            "completed with what you did.",
                        },
                        is_error=True,
                        error_code="change_requests_used",
                    )
                    await store.message(
                        "tool_result",
                        results[i].content,
                        tool_name=calls[i].name,
                        tool_call_id=calls[i].id,
                        is_error=True,
                    )
                    continue
                result.change_request = tool_result.content
                return Outcome.CHANGE_REQUEST
            if tool_result.control == "report":
                report = tool_result.content
                actual = await changed_files(self.workspace, ctx.worktree)
                claimed = sorted(set(report.get("changed_files") or []))
                if claimed != actual:
                    results[i] = ToolResult(
                        calls[i].id,
                        calls[i].name,
                        {
                            "error": "invalid_report",
                            "message": "changed_files must equal your diff; correct it and "
                            "call task.report again",
                            "actual_changed_files": actual,
                        },
                        is_error=True,
                        error_code="invalid_report",
                    )
                    # The transcript records what the model was actually told.
                    await store.message(
                        "tool_result",
                        results[i].content,
                        tool_name=calls[i].name,
                        tool_call_id=calls[i].id,
                        is_error=True,
                    )
                    return "invalid_report"
                sources = await dependency_check.refused(
                    self.workspace, ctx.worktree, actual, report
                )
                if sources:
                    results[i] = ToolResult(
                        calls[i].id,
                        calls[i].name,
                        {
                            "error": "dependency_sources",
                            "message": dependency_check.message(sources),
                        },
                        is_error=True,
                        error_code="dependency_sources",
                    )
                    await store.message(
                        "tool_result",
                        results[i].content,
                        tool_name=calls[i].name,
                        tool_call_id=calls[i].id,
                        is_error=True,
                    )
                    return "self_check"  # handed back, not a failure: fixed in this attempt
                weakened = await self._integrity(ctx, result)
                if weakened:
                    results[i] = ToolResult(
                        calls[i].id,
                        calls[i].name,
                        {"error": "weakened_checks", "message": tamper.message(weakened)},
                        is_error=True,
                        error_code="weakened_checks",
                    )
                    await store.message(
                        "tool_result",
                        results[i].content,
                        tool_name=calls[i].name,
                        tool_call_id=calls[i].id,
                        is_error=True,
                    )
                    return "self_check"  # handed back like the readiness findings: no failure
                findings = await self._self_check(ctx, result)
                if findings:
                    results[i] = ToolResult(
                        calls[i].id,
                        calls[i].name,
                        {
                            "error": "readiness_findings",
                            "message": selfcheck.message(findings),
                        },
                        is_error=True,
                        error_code="readiness_findings",
                    )
                    await store.message(
                        "tool_result",
                        results[i].content,
                        tool_name=calls[i].name,
                        tool_call_id=calls[i].id,
                        is_error=True,
                    )
                    return "self_check"
                if result.test_integrity:
                    report = {**report, "test_integrity": result.test_integrity}
                result.report = report
                return Outcome.REPORTED
        return None

    async def _integrity(self, ctx: AttemptContext, result: AttemptResult) -> list[dict[str, Any]]:
        """The checks the task's diff weakens (:mod:`aifp.gates.tamper`), to hand back: the
        findings of its first report in this attempt. A later report is not held again; what it
        still weakens is kept on the result for the report. None for a role that writes no code,
        or when the diff cannot be read (the scan never stops a task)."""
        if ctx.definition.role not in selfcheck.SELF_CHECK_ROLES:
            return []
        try:
            _, diff, _ = await self.workspace.git(
                ctx.worktree.path,
                "diff",
                "--cached",
                "-U0",
                "--no-renames",
                "--no-color",
                ctx.worktree.base_commit,
            )
            findings = tamper.scan(diff)
        except (OSError, ValueError, WorkspaceError) as exc:
            log.warning("runtime.integrity_failed", task=ctx.task_key, error=str(exc))
            return []
        if result.integrity_asked:
            result.test_integrity = findings
            if findings:
                log.warning(
                    "runtime.checks_weakened",
                    task=ctx.task_key,
                    role=ctx.definition.role,
                    rules=[f["rule"] for f in findings],
                )
            return []
        result.integrity_asked = bool(findings)
        return findings

    async def _self_check(
        self, ctx: AttemptContext, result: AttemptResult
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """The readiness findings on the task's own lines, the first time it reports in this
        attempt (04 §10.8); none for a role that writes no code, in a migration, in a project
        that turned it off (``settings.readiness.self_check: false``), or when the check cannot
        run (it never stops a task)."""
        if result.self_checked or ctx.definition.role not in selfcheck.SELF_CHECK_ROLES:
            return []
        result.self_checked = True
        if ctx.run_kind == "migrate" or not ctx.self_check:
            return []
        try:
            _, diff, _ = await self.workspace.git(
                ctx.worktree.path,
                "diff",
                "--cached",
                "-U0",
                "--no-renames",
                "--no-color",
                ctx.worktree.base_commit,
            )
            changed = selfcheck.parse_diff(diff)
            if not changed:
                return []
            files = await asyncio.to_thread(selfcheck.read_tree, ctx.worktree.path)
            card = await asyncio.to_thread(assess.assess, files)
            findings = selfcheck.task_findings(card, changed, ctx.definition.role)
        except (OSError, ValueError, WorkspaceError) as exc:
            log.warning("runtime.self_check_failed", task=ctx.task_key, error=str(exc))
            return []
        result.self_check_findings = len(findings)
        if findings:
            log.info(
                "runtime.self_check",
                task=ctx.task_key,
                role=ctx.definition.role,
                findings=[c.get("id") for _, c in findings],
            )
        return findings


def _result_block(result: ToolResult) -> ContentBlock:
    """A tool result in the history: its JSON, and beside it the picture it carries, if any
    (``browser.check``'s screenshot, for a model that reads images)."""
    if result.image is None:
        return ContentBlock.of_tool_result(
            result.call_id, result.as_text(), is_error=result.is_error
        )
    return ContentBlock.of_tool_result_with_image(
        result.call_id,
        result.as_text(),
        media_type=result.image.media_type,
        data=result.image.data,
        is_error=result.is_error,
    )


def _block_json(block: ContentBlock) -> dict[str, Any]:
    out: dict[str, Any] = {"type": block.type}
    if block.text is not None:
        out["text"] = block.text
    if block.data is not None and block.type in {"tool_use", "tool_result"}:
        out["data"] = block.data
    if block.type in {"thinking", "opaque"}:
        out["redacted"] = True  # provider blocks are kept in the live history, not the transcript
    return out
