"""TaskExecutor: the ``task_execute`` job (08 §A1, §A15.2; 04 §7).

1. **Claim the attempt.** The task must still be ``running`` with the dispatched attempt number and
   infra-retry count; otherwise the job is stale and exits (a cancelled or re-dispatched task).
   **Recovery (08 §A14, 14 §12.2):** if the task's current execution is still ``running``, the job
   came back after its lease expired and that worker is gone. The execution becomes
   ``interrupted``/``worker_lost``, uncommitted work in its worktree is saved as a ``[wip]`` commit
   on the attempt branch, and a ``continuation`` execution (same attempt number, not a retry)
   carries on in that worktree with a required L6 digest of what was already done. The first two
   losses of an attempt are free; the third becomes a counted ``worker_lost`` infrastructure
   retry. A stalled worker that wakes up after being replaced applies nothing (fencing on the
   task's current execution). **Checkpoints (07 §5.7):** an execution whose conversation
   outgrew its budget ends ``interrupted``/``context_full`` and continues the same way at once;
   the third time in one attempt is a counted ``context_overflow`` failure. **Task total
   (08 §A9):** a task that used its time across attempts fails with ``task_timeout`` before an
   attempt starts; otherwise the attempt is given the time left (:mod:`aifp.orchestrator.tasktime`).
2. **Record the execution:** an ``agent_executions`` row pinned to the role's definition version,
   playbook sha256 and manifest version; ``current_agent_execution_id`` on the task.
3. **Prepare the worktree** at the run-branch head; ``base_commit`` and ``worktree_ref`` go on the
   task. A retry whose previous committed attempt failed (its gates failed or could not run)
   gets that attempt's commit merged in on top, and the agent is told its earlier work is there
   (:meth:`TaskExecutor._carry_over`). File leases are renewed every 20 s while the attempt runs
   (08 §A7.2).
4. **Run** the :class:`~aifp.agents.runtime.AgentRuntime`.
5. **Apply the outcome** (08 §A8, §A15.2):

   - a ``completed`` report: commit the worktree and run the task's gates; then write the landing
     receipt (the report and the attempt commit on the execution), merge into the run branch
     under the project's merge lock, record ``merged_commit`` before any status change, store the
     report and the diff as ``task_artifacts``, write project memory from the report (the
     execution summary, its decisions and the role's learnings, 14 §5, §9) and complete the
     task. A task that owns paths but changed nothing completes at its base commit. **A job that
     comes back to an execution with a receipt** (its worker died while landing) finishes the
     landing without the model: a merge already made is found, not repeated (08 §A14);
   - a ``completed`` report whose diff needs a person's approval (a migration that destroys
     data of an earlier validated version, a major dependency upgrade in a feature, modernize
     or migrate run; :mod:`aifp.orchestrator.sensitive`): after the gates and the receipt,
     before the merge, the approvals are raised, the task waits (``approval``) with its attempt
     given back and the execution left open. Approved, the task's next job finds the receipt
     and lands it as above, without the model; rejected, the task fails with the reason
     (:mod:`aifp.orchestrator.approvals`);
   - a merge conflict: an ``integrator`` conflict-resolution task gets the attempt's diff and the
     task waits (``change_request``); it completes when the resolution merges (08 §A15.3). A
     merge that would leave the migrations with two Alembic heads is a conflict too
     (:mod:`aifp.workspace.alembic`). A conflict-resolution task that conflicts again is a
     counted failure;
   - a ``partial``/``blocked``/``failed`` report, ``turn_limit``, ``no_report``, ``output_invalid``
     or a refusal: a counted failure with an error fingerprint;
   - ``human.ask``: the task ``waiting`` (``human_input``) and its question, in one transaction
     (:mod:`aifp.orchestrator.questions`: the run's limit of open questions, defaults, expiry);
   - ``task.request_change``: follow-up tasks for the files' owners and the task ``waiting``
     (``change_request``) until they merge, then a new attempt that is not counted (04 §9.3,
     :mod:`aifp.orchestrator.followups`); an impossible request is a counted failure;
   - provider trouble or a budget denial: an infrastructure retry (not counted);
   - the run's model-call limit or the role's tokens for the run (07 §7.7, §7.2): the run pauses
     and the attempt is given back (:mod:`aifp.orchestrator.guards`);
   - cancellation: the execution is ``cancelled``; the orchestrator settles the task.

6. Finish the execution row (status, error, tokens, cost, route) and remove the worktree (its
   branch is kept). A job that finds its task already settled closes an execution its worker
   left open after applying the outcome.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.adapters import kits
from aifp.agents import dependency_check, sensitive_diff, transform
from aifp.agents.definitions import (
    AgentDef,
    definition_id,
    load_definitions,
    seed_agent_definitions,
)
from aifp.agents.playbooks import PlaybookLoader
from aifp.agents.runtime import (
    AgentRuntime,
    AttemptContext,
    AttemptResult,
    Outcome,
    changed_files,
)
from aifp.agents.session import ORG_SETTING, SessionBackend
from aifp.agents.session_runtime import SessionAgentRuntime
from aifp.agents.store import ExecutionStore
from aifp.brand import look as brand_look
from aifp.brand import service as brand_service
from aifp.context import memory, writers
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.documents import design_references
from aifp.events import service as events
from aifp.gates import contract, review, review_check
from aifp.gates.runner import GateRunner
from aifp.indexing import jobs as indexing_jobs
from aifp.integrations import jobs as integration_jobs
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.gateway import LLMGateway
from aifp.llm.types import BudgetDenied
from aifp.orchestrator import (
    approvals,
    budgets,
    followups,
    guards,
    questions,
    remember,
    service,
    tasktime,
)
from aifp.orchestrator.fingerprint import error_fingerprint
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, FileLease
from aifp.orchestrator.service import TASK_EXECUTE_JOB, AttemptOutcome
from aifp.orchestrator.states import InvalidTransitionError
from aifp.requirements import architecture, coverage
from aifp.requirements import document as written_requirements
from aifp.tools import design_map
from aifp.tools.gateway import LeaseHolder
from aifp.workspace.service import (
    MergeResult,
    WorkspaceService,
    Worktree,
    attempt_branch,
    run_branch,
)

log = get_logger(__name__)

LEASE_RENEW_S = 20.0
FAILED_REPORT = {"partial", "blocked", "failed"}
# Judges whose findings become a review gate result: blocking ones go to the files' owners.
REVIEWER_ROLES = frozenset({"code_review", "security"})
# Reviewers whose blocking findings stay blocking past the change-request limit.
STRICT_REVIEWERS = frozenset({"security"})
# Writers whose report is a review when it carries findings: the designer's review of built
# screens (playbooks/standards/screen_review.md), what it saw in the browser and could not fix
# in its own paths. Its other tasks (a design spec, a design system) report none.
REVIEWING_WRITERS = frozenset({"uiux"})
NOT_RETRYABLE = frozenset({"provider_refusal", tasktime.TASK_TIMEOUT})
# A strict reviewer's security finding still open after every round of fixes a task may ask
# for: the review has stopped making progress (``stagnation``), and retrying cannot help (a
# further change request is refused), so the task fails once with this reason.
REVIEW_UNRESOLVED = "review_unresolved"


def strict_findings(role: str, blockers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blockers that never soften: a strict reviewer's findings in the ``security``
    category. Its other findings (performance, correctness, ...) soften like any reviewer's."""
    if role not in STRICT_REVIEWERS:
        return []
    return [b for b in blockers if b.get("category") == "security"]


FREE_WORKER_LOSSES = 2  # 08 §A14: an attempt's first worker losses continue without counting
MAX_CONTEXT_CHECKPOINTS = 2  # 07 §5.7: continuations after a full history, per attempt
MAX_ARCHITECTURE_SUMMARY = 8000  # characters of the rendered architecture kept in memory
DIGEST_CALLS = 20
DIGEST_DIFF_CHARS = 6000


def is_review(role: str, report: dict[str, Any] | None) -> bool:
    """Whether a finished task's report goes through the review cycle (:meth:`_review`: its
    findings become the ``code_review`` gate result, blocking ones a change request to the
    files' owners): a reviewer's always, so a reviewer cannot pass by reporting no findings
    key; a reviewing writer's when it reports ``role_payload.findings``."""
    if role in REVIEWER_ROLES:
        return True
    payload = (report or {}).get("role_payload")
    return (
        role in REVIEWING_WRITERS
        and isinstance(payload, dict)
        and isinstance(payload.get("findings"), list)
    )


def _describe_call(name: str, content: Any) -> str:
    """``fs.write_new app/items.py`` for the continuation digest."""
    data = json.loads(content) if isinstance(content, str) else content
    args = (data or {}).get("input") or {}
    if not isinstance(args, dict):
        return name
    target = args.get("path") or args.get("source")
    if target:
        return f"{name} {target}"
    if isinstance(args.get("argv"), list):
        return f"{name} {' '.join(str(a) for a in args['argv'])[:160]}"
    if name == "task.report":
        return f"{name} ({args.get('status', '')})"
    return name


class TaskExecutor:
    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        system_sessions: async_sessionmaker[AsyncSession] | None,
        runtime: AgentRuntime,
        workspace: WorkspaceService,
        gates: GateRunner | None = None,
        worker_id: str = "worker",
    ) -> None:
        self.gates = gates
        self.sessions = sessions
        self.system_sessions = system_sessions
        self.runtime = runtime
        self.workspace = workspace
        self.worker_id = worker_id

    async def _definition_row(self, role: str, version: int, org: UUID) -> UUID:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            found = await definition_id(session, role, version)
        if found is not None:
            return found
        if self.system_sessions is None:
            msg = "agent definitions are not seeded (run `python -m aifp.manage seed`)"
            raise PermanentJobError(msg)
        async with self.system_sessions() as session, session.begin():
            await seed_agent_definitions(session, self.runtime.playbooks)
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            found = await definition_id(session, role, version)
        if found is None:
            msg = f"no agent definition for {role} v{version}"
            raise PermanentJobError(msg)
        return found

    async def execute(
        self,
        org: UUID,
        run_id: UUID,
        task_id: UUID,
        attempt_no: int,
        infra_retry: int,
        *,
        checkpoint_depth: int = 0,
    ) -> Outcome | None:
        if checkpoint_depth > MAX_CONTEXT_CHECKPOINTS + 1:
            # The preamble ends the attempt before this; reaching it means the checkpoint was lost.
            msg = f"task {task_id} kept filling its context without a recorded checkpoint"
            raise RuntimeError(msg)
        definitions = load_definitions()
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == task_id).with_for_update()
            )
            if (
                task is None
                or task.status != "running"
                or task.attempt_count != attempt_no
                or task.infra_retry_count != infra_retry
            ):
                closed = task is not None and await self._close_dangling(session, task, attempt_no)
                log.info(
                    "executor.stale_job", task_id=str(task_id), attempt=attempt_no, closed=closed
                )
                if closed and task is not None:
                    path = self.workspace.worktrees_dir(org, task.project_id) / (
                        f"{task_id}-a{attempt_no}"
                    )
                    if await asyncio.to_thread(path.is_dir):
                        await self.workspace.remove_worktree(org, task.project_id, path)
                return None
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
            assert run is not None
            definition = definitions.get(task.role)
            if definition is None:
                msg = f"no agent definition for role {task.role}"
                raise PermanentJobError(msg)
            snapshot: dict[str, Any] = {
                "project_id": task.project_id,
                "run_no": run.run_no,
                "task_key": task.task_key,
                "task_type": task.task_type,
                "title": task.title,
                "spec": dict(task.spec),
                "owned_paths": tuple(task.owned_paths),
                "gates": tuple(task.gates),
                "requirement_keys": tuple(task.requirement_keys),
                "complexity_score": task.complexity_score or 0,
                "last_error": task.last_error if attempt_no > 1 else None,
                "role": task.role,
                "base_commit": task.base_commit,
                "inserted_cause": task.inserted_cause,
                "run_kind": run.kind,
                # settings.readiness.self_check: false turns the task's own check off (04 §10.8).
                "self_check": (
                    (
                        (
                            await session.scalar(
                                text("SELECT settings FROM projects WHERE id = :p"),
                                {"p": task.project_id},
                            )
                            or {}
                        ).get("readiness")
                        or {}
                    ).get("self_check")
                    is not False
                ),
            }
            receipt = await self._receipt(session, task, attempt_no)
            lost = None if receipt is not None else await self._mark_lost(session, task, attempt_no)
            full = (
                None
                if receipt is not None or lost is not None
                else await self._checkpointed(session, task, attempt_no)
            )
            # 08 §A9: measured after a lost execution was closed above.
            snapshot["time_left_s"] = await tasktime.left_s(session, task)
            snapshot["time_out"] = tasktime.describe(task)
            executions = await session.scalar(
                text("SELECT count(*) FROM agent_executions WHERE task_id = :t"), {"t": task_id}
            )
            # The latest committed attempt of this task, if it failed: a retry carries it over.
            committed = (
                await session.execute(
                    text(
                        "SELECT attempt_no, attempt_commit, status FROM agent_executions "
                        "WHERE task_id = :t AND attempt_commit IS NOT NULL "
                        "ORDER BY execution_no DESC LIMIT 1"
                    ),
                    {"t": task_id},
                )
            ).first()
            snapshot["carry"] = (
                (int(committed[0]), str(committed[1]))
                if committed is not None
                and committed[2] == "failed"
                and task.owned_paths
                and not isinstance(task.spec.get("kit"), dict)
                else None
            )
            leases = await session.execute(
                select(FileLease.task_id, ExecutionTask.role, FileLease.path_glob)
                .join(ExecutionTask, ExecutionTask.id == FileLease.task_id)
                .where(
                    FileLease.project_id == task.project_id,
                    FileLease.released_at.is_(None),
                    FileLease.task_id != task_id,
                )
            )
            other_leases = tuple(LeaseHolder(r[0], r[1], r[2]) for r in leases)

        project_id = snapshot["project_id"]
        if receipt is not None:
            # The lost worker had passed its gates: finish the landing, do not run the model again.
            return await self._land_receipt(
                org, run_id, task_id, attempt_no, receipt, snapshot, definition
            )
        if snapshot["time_left_s"] <= 0:
            # 08 §A9: the task used its total time across attempts; no attempt starts.
            path = self.workspace.worktrees_dir(org, project_id) / f"{task_id}-a{attempt_no}"
            if await asyncio.to_thread(path.is_dir):
                await self.workspace.remove_worktree(org, project_id, path)
            message = snapshot["time_out"]
            await self._outcome(
                org,
                task_id,
                AttemptOutcome(
                    "failed",
                    error_class=tasktime.TASK_TIMEOUT,
                    error={"message": message},
                    fingerprint=error_fingerprint(tasktime.TASK_TIMEOUT, message),
                    retryable=False,
                ),
            )
            return Outcome.FAILED
        resumed: Worktree | None = None
        continuation: dict[str, Any] | None = None
        continues: UUID | None = None
        if lost is not None:
            continues, losses = lost
            resumed, continuation = await self._recover(
                org, task_id, attempt_no, continues, snapshot
            )
            if losses > FREE_WORKER_LOSSES:
                # 08 §A14: the first losses of an attempt are free; after that it is infra trouble.
                await self._outcome(
                    org,
                    task_id,
                    AttemptOutcome(
                        "infra",
                        error_class="worker_lost",
                        error={"message": f"the worker was lost {losses} times in this attempt"},
                    ),
                )
                return None
        elif full is not None:
            continues, checkpoints = full
            if checkpoints > MAX_CONTEXT_CHECKPOINTS:
                path = self.workspace.worktrees_dir(org, project_id) / f"{task_id}-a{attempt_no}"
                if await asyncio.to_thread(path.is_dir):
                    await self.workspace.remove_worktree(org, project_id, path)
                message = f"the conversation filled its context {checkpoints} times in this attempt"
                await self._outcome(
                    org,
                    task_id,
                    AttemptOutcome(
                        "failed",
                        error_class="context_overflow",
                        error={"message": message},
                        fingerprint=error_fingerprint("context_overflow", message),
                    ),
                )
                return Outcome.FAILED
            resumed, continuation = await self._recover(
                org, task_id, attempt_no, continues, snapshot
            )
            continuation["reason"] = "context_full"
        def_id = await self._definition_row(definition.role, definition.version, org)
        playbook = self.runtime.playbooks.render(definition.role)
        execution_id = uuid7()
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text(
                    "INSERT INTO agent_executions (id, organization_id, project_id, run_id, "
                    "task_id, execution_no, attempt_no, attempt_kind, "
                    "continues_agent_execution_id, role, agent_definition_id, "
                    "definition_version, manifest_version, status, playbook_sha256, worker_id) "
                    "VALUES (:id, :org, :project, :run, :task, :no, :attempt, :kind, :continues, "
                    ":role, :def, :ver, :manifest, 'running', :sha, :worker)"
                ),
                {
                    "id": execution_id,
                    "org": org,
                    "project": project_id,
                    "run": run_id,
                    "task": task_id,
                    "no": int(executions or 0) + 1,
                    "attempt": attempt_no,
                    "kind": "continuation"
                    if continues is not None
                    else ("initial" if attempt_no == 1 else "retry"),
                    "continues": continues,
                    "role": definition.role,
                    "def": def_id,
                    "ver": definition.version,
                    "manifest": playbook.manifest_version,
                    "sha": playbook.sha256,
                    "worker": self.worker_id,
                },
            )
            await session.execute(
                text("UPDATE execution_tasks SET current_agent_execution_id = :e WHERE id = :t"),
                {"e": execution_id, "t": task_id},
            )

        worktree = resumed or await self.workspace.add_worktree(
            org,
            project_id,
            run_no=snapshot["run_no"],
            task_id=task_id,
            task_key=snapshot["task_key"],
            attempt=attempt_no,
        )
        carried = (
            await self._carry_over(org, worktree, snapshot)
            if resumed is None and continuation is None and snapshot["carry"] is not None
            else None
        )
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text(
                    "UPDATE execution_tasks SET base_commit = :b, worktree_ref = :w WHERE id = :t"
                ),
                {
                    "b": worktree.base_commit,
                    "w": f"worktrees/{task_id}-a{attempt_no}",
                    "t": task_id,
                },
            )

        ctx = AttemptContext(
            organization_id=org,
            project_id=project_id,
            run_id=run_id,
            run_no=snapshot["run_no"],
            task_id=task_id,
            task_key=snapshot["task_key"],
            task_type=snapshot["task_type"],
            title=snapshot["title"],
            spec=snapshot["spec"],
            owned_paths=snapshot["owned_paths"],
            gates=snapshot["gates"],
            requirement_keys=snapshot["requirement_keys"],
            attempt_no=attempt_no,
            execution_id=execution_id,
            definition=definition,
            worktree=worktree,
            complexity_score=snapshot["complexity_score"],
            last_error=snapshot["last_error"],
            other_leases=other_leases,
            continuation=continuation,
            carried=carried,
            inserted_cause=snapshot["inserted_cause"],
            task_time_left_s=snapshot["time_left_s"],
            run_kind=snapshot["run_kind"],
            self_check=snapshot["self_check"],
        )
        store = ExecutionStore(self.sessions, org, project_id, run_id, task_id, execution_id)

        async def stop() -> bool:
            # Checked before every model call: a cancelled run, or a replaced (fenced) execution.
            if await self._cancelled(org, run_id):
                return True
            return not await self._still_current(org, task_id, execution_id)

        renew = asyncio.create_task(self._renew_leases(org, task_id))
        try:
            if ctx.task_type == "scaffold" and isinstance(ctx.spec.get("kit"), dict):
                result = await self._kit_attempt(ctx, store)  # V14: no model runs
            elif transform.is_section_task(ctx):
                # A section of a transformation dossier (18 §4): one structured answer over
                # what the platform read, in place of the tool loop. Nothing is written to git.
                result = await transform.attempt(
                    sessions=self.sessions,
                    gateway=self.runtime.llm,
                    workspace=self.workspace,
                    objects=self.runtime.object_store,
                    ctx=ctx,
                    execution=store,
                    cancelled=stop,
                )
            else:
                # A release build's requirements are approved: the platform writes them, for
                # tasks planned before this rule and re-planned ones too.
                written = (
                    await self._requirements_attempt(ctx, store)
                    if ctx.task_type == "extract_requirements"
                    or ctx.spec.get("document") == "requirements"
                    else None
                )
                result = written or await self.runtime.run_attempt(ctx, store, stop)
        finally:
            renew.cancel()
        if not await self._still_current(org, task_id, execution_id):
            # This worker stalled long enough for its job to be re-claimed, and a continuation
            # replaced it (08 §A14). Nothing is applied; the worktree belongs to the continuation.
            log.warning("executor.superseded", task_id=str(task_id), execution=str(execution_id))
            return None
        if result.outcome is Outcome.CONTEXT_FULL:
            # 07 §5.7: keep the work and continue from a checkpoint, in the same worktree.
            await self._finish_execution(org, execution_id, result, None)
            async with (
                self.sessions() as session,
                tenant_transaction(session, user_id=None, org_id=org),
            ):
                await events.emit(
                    session,
                    organization_id=org,
                    project_id=project_id,
                    run_id=run_id,
                    task_id=task_id,
                    type="agent.interrupted",
                    data={"agent_execution_id": str(execution_id), "reason": "context_full"},
                )
            return await self.execute(
                org, run_id, task_id, attempt_no, infra_retry, checkpoint_depth=checkpoint_depth + 1
            )
        attempt_commit = await self._apply(org, ctx, result, worktree)
        await self._finish_execution(org, execution_id, result, attempt_commit, held=result.held)
        await self.workspace.remove_worktree(org, project_id, worktree.path)
        return result.outcome

    async def _carry_over(
        self, org: UUID, worktree: Worktree, snapshot: dict[str, Any]
    ) -> dict[str, Any]:
        """A retry starts from the previous attempt's work: the commit of the task's latest
        committed attempt, when that attempt failed (its gates failed, or could not run), is
        merged onto the fresh worktree at the run-branch head (``WorkspaceService.carry_over``).
        A debugger that started again from the run branch redid, or lost, the fixes of the
        attempt before. What was carried, or that it could not be, is told to the agent."""
        attempt, commit = snapshot["carry"]
        files = await self.workspace.carry_over(
            worktree, commit, role=snapshot["role"], attempt=attempt
        )
        diff = ""
        head = await self.workspace.rev_parse(worktree.path, "HEAD") if files else None
        if head is not None:
            diff = await self.workspace.diff(
                org, snapshot["project_id"], worktree.base_commit, head
            )
            if len(diff) > DIGEST_DIFF_CHARS:
                diff = diff[:DIGEST_DIFF_CHARS] + "\n[truncated: read the files or use git.diff]"
        log.info(
            "executor.carried_over",
            task=snapshot["task_key"],
            attempt=attempt,
            commit=commit,
            carried=files is not None,
            files=len(files or []),
        )
        return {
            "attempt": attempt,
            "commit": commit,
            "carried": files is not None,
            "files_changed": files or [],
            "diff": diff,
        }

    async def _kit_attempt(self, ctx: AttemptContext, store: ExecutionStore) -> AttemptResult:
        """A ``starter-kit`` task (plan rule V14): the platform's starter kit, filled in with the
        project's name and roles, is the attempt's change. No model runs and no tokens are
        spent; the task's gates check the kit like any other change, and it merges the same
        way."""
        spec: dict[str, Any] = ctx.spec["kit"]
        kit = kits.load(str(spec.get("key") or ""))
        if kit is None:
            return AttemptResult(
                Outcome.FAILED,
                error_class="tool_error",
                error_message=f"the platform has no starter kit {spec.get('key')!r}",
            )
        # One part of the kit (kits.PARTS) for an application that takes only that part: a
        # migration's React app takes the design system, its backend is the source's port.
        part = str(spec["part"]) if spec.get("part") else None
        if part is not None and part not in kits.PARTS:
            return AttemptResult(
                Outcome.FAILED,
                error_class="tool_error",
                error_message=f"the {kit.name} has no part {part!r}",
            )
        given: dict[str, Any] = spec.get("values") or {}
        # The brand as it is now (Look and feel page): name, tagline, theme and logo, every
        # default filled in. The kit wears it without a model call.
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            look = await brand_service.look(
                session,
                ctx.project_id,
                name=str(given.get("app_name") or ""),
                tagline=str(given.get("tagline") or ""),
            )
            # A project built from design references (Figma, screenshots) takes no UI style.
            refs = await design_references.get(session, ctx.project_id)
            follows_references = bool(refs)
            # The screens of each Figma prototype are mapped now, while the first tasks run:
            # the screen-design task lists them (design.view) without waiting minutes for them.
            for item in refs.figma:
                if item.figma is None:
                    continue
                await design_map.queue(
                    session,
                    org_id=ctx.organization_id,
                    project_id=ctx.project_id,
                    file_key=item.figma.file_key,
                    node_id=item.figma.start_id or item.figma.node_id,
                )
        values = kits.variables(
            look.app_name,
            look.tagline or "",
            given.get("roles") or (),
            logo_path=look.logo_path,
            default_mode=look.theme.default_mode,
            highlights=look.highlights,
        )
        files = (
            kits.select(
                brand_look.apply(
                    kits.render(kit, values), look, follows_references=follows_references
                ),
                part,
            )
            or {}
        )
        written = await asyncio.to_thread(kits.write, ctx.worktree.path, files)
        changed = await changed_files(self.workspace, ctx.worktree)
        theme = f"the {look.theme.name} theme" + (
            "" if look.theme_chosen or look.customized else " (suggested)"
        )
        logo = {"upload": "the uploaded logo", "ai": "the chosen AI logo"}.get(
            look.logo_kind, "a monogram logo"
        )
        if part == "frontend":
            summary = (
                f"Started the React app from the {kit.name}'s design system (version "
                f"{kit.version}): {len(written)} files with the components, the styles and the "
                f"sign-in layout in {theme} with {logo}, and the build setup. No model was used."
            )
        else:
            summary = (
                f"Started the application from the {kit.name} (version {kit.version}): "
                f"{len(written)} files with authentication, users and the roles "
                f"{', '.join(values.roles)}, the database and migrations, the layout shell and "
                f"the design system in {theme} with {logo}, tests and the deployment files. No "
                "model was used."
            )
        await store.message("assistant", [{"type": "text", "text": summary}])
        log.info("executor.starter_kit", task=ctx.task_key, kit=kit.key, files=len(written))
        return AttemptResult(
            Outcome.REPORTED,
            report={"status": "completed", "summary": summary, "changed_files": changed},
        )

    async def _requirements_attempt(
        self, ctx: AttemptContext, store: ExecutionStore
    ) -> AttemptResult | None:
        """A release build's requirements task (:mod:`aifp.requirements.document`): the approved
        scope of the release written to ``docs/requirements.md``. No model runs. None outside a
        release build: the documents are read by the model as before."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            release = await session.scalar(
                text("SELECT params -> 'release' FROM execution_runs WHERE id = :r"),
                {"r": ctx.run_id},
            )
            body = (
                await written_requirements.render(session, ctx.project_id, release)
                if isinstance(release, int)
                else None
            )
        if body is None:
            return None
        target = ctx.worktree.path / written_requirements.PATH
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_text, body, "utf-8")
        changed = await changed_files(self.workspace, ctx.worktree)
        count = body.count("\n#### ")
        summary = (
            f"Wrote {written_requirements.PATH} from the approved scope of release {release}: "
            f"{count} features with their stories and acceptance criteria, and their "
            "traceability. No model was used."
        )
        await store.message("assistant", [{"type": "text", "text": summary}])
        log.info("executor.requirements", task=ctx.task_key, release=release, features=count)
        return AttemptResult(
            Outcome.REPORTED,
            report={"status": "completed", "summary": summary, "changed_files": changed},
        )

    async def _mark_lost(
        self, session: AsyncSession, task: ExecutionTask, attempt_no: int
    ) -> tuple[UUID, int] | None:
        """The task's current execution is still ``running`` while its job is being claimed again:
        the job lease expired, so the worker that ran it is gone (08 §A14). Mark it
        ``interrupted``/``worker_lost`` and return it with the losses so far on this attempt, when
        the attempt can be continued (the same attempt number)."""
        if task.current_agent_execution_id is None:
            return None
        previous = (
            await session.execute(
                text(
                    "SELECT id, attempt_no FROM agent_executions WHERE id = :e "
                    "AND status = 'running' FOR UPDATE"
                ),
                {"e": task.current_agent_execution_id},
            )
        ).first()
        if previous is None:
            return None
        await session.execute(
            text(
                "UPDATE agent_executions SET status = 'interrupted', error_class = 'worker_lost', "
                "completed_at = now() WHERE id = :e"
            ),
            {"e": previous[0]},
        )
        await events.emit(
            session,
            organization_id=task.organization_id,
            project_id=task.project_id,
            run_id=task.run_id,
            task_id=task.id,
            type="agent.interrupted",
            data={"agent_execution_id": str(previous[0]), "reason": "worker_lost"},
        )
        if previous[1] != attempt_no:
            return None
        losses = await session.scalar(
            text(
                "SELECT count(*) FROM agent_executions WHERE task_id = :t AND attempt_no = :a "
                "AND status = 'interrupted'"
            ),
            {"t": task.id, "a": attempt_no},
        )
        return previous[0], int(losses or 0)

    async def _checkpointed(
        self, session: AsyncSession, task: ExecutionTask, attempt_no: int
    ) -> tuple[UUID, int] | None:
        """The task's current execution when it ended ``context_full`` in this attempt (07 §5.7),
        with the number of such checkpoints in the attempt so far."""
        if task.current_agent_execution_id is None:
            return None
        found = await session.scalar(
            text(
                "SELECT id FROM agent_executions WHERE id = :e AND attempt_no = :a "
                "AND status = 'interrupted' AND error_class = 'context_full'"
            ),
            {"e": task.current_agent_execution_id, "a": attempt_no},
        )
        if found is None:
            return None
        checkpoints = await session.scalar(
            text(
                "SELECT count(*) FROM agent_executions WHERE task_id = :t AND attempt_no = :a "
                "AND error_class = 'context_full'"
            ),
            {"t": task.id, "a": attempt_no},
        )
        return found, int(checkpoints or 0)

    async def _receipt(
        self, session: AsyncSession, task: ExecutionTask, attempt_no: int
    ) -> tuple[UUID, str | None, dict[str, Any]] | None:
        """The current execution's landing receipt when its worker died after the gates passed:
        ``(execution, attempt commit, report)``; None otherwise (08 §A14)."""
        if task.current_agent_execution_id is None or task.base_commit is None:
            return None
        row = (
            await session.execute(
                text(
                    "SELECT id, attempt_commit, output FROM agent_executions WHERE id = :e "
                    "AND status = 'running' AND attempt_no = :a AND output IS NOT NULL FOR UPDATE"
                ),
                {"e": task.current_agent_execution_id, "a": attempt_no},
            )
        ).first()
        if row is None:
            return None
        commit = row[1].strip() if row[1] else None
        return row[0], commit, dict(row[2])

    async def _land_receipt(
        self,
        org: UUID,
        run_id: UUID,
        task_id: UUID,
        attempt_no: int,
        receipt: tuple[UUID, str | None, dict[str, Any]],
        snapshot: dict[str, Any],
        definition: AgentDef,
    ) -> Outcome:
        """Finish an attempt whose worker died while landing it (08 §A14 "worker dies during
        merge"): the merge is found or redone, then artifacts, memory and the outcome."""
        execution_id, commit, report = receipt
        project_id: UUID = snapshot["project_id"]
        base: str = snapshot["base_commit"]
        tree = await self.workspace.resume_worktree(
            org,
            project_id,
            run_no=snapshot["run_no"],
            task_id=task_id,
            task_key=snapshot["task_key"],
            attempt=attempt_no,
            base_commit=base,
        )
        worktree = tree or Worktree(
            path=self.workspace.worktrees_dir(org, project_id) / f"{task_id}-a{attempt_no}",
            branch=attempt_branch(snapshot["run_no"], snapshot["task_key"], attempt_no),
            base_commit=base,
        )
        ctx = AttemptContext(
            organization_id=org,
            project_id=project_id,
            run_id=run_id,
            run_no=snapshot["run_no"],
            task_id=task_id,
            task_key=snapshot["task_key"],
            task_type=snapshot["task_type"],
            title=snapshot["title"],
            spec=snapshot["spec"],
            owned_paths=snapshot["owned_paths"],
            gates=snapshot["gates"],
            requirement_keys=snapshot["requirement_keys"],
            attempt_no=attempt_no,
            execution_id=execution_id,
            definition=definition,
            worktree=worktree,
            inserted_cause=snapshot["inserted_cause"],
        )
        result = AttemptResult(outcome=Outcome.REPORTED, report=report)
        log.info("executor.landing_recovered", task_id=str(task_id), execution=str(execution_id))
        await self._land(org, ctx, result, worktree, commit, await self._gates_passed(ctx))
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            status = "failed" if result.outcome is Outcome.FAILED else "reported"
            await self._close(session, execution_id, status)
        if tree is not None:
            await self.workspace.remove_worktree(org, project_id, tree.path)
        return result.outcome

    async def _gates_passed(self, ctx: AttemptContext) -> tuple[str, ...]:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=ctx.organization_id),
        ):
            rows = await session.execute(
                text(
                    "SELECT DISTINCT gate_type FROM quality_gate_results WHERE task_id = :t "
                    "AND scope = 'task' AND attempt = :a AND status IN ('pass', 'warn') "
                    "ORDER BY gate_type"
                ),
                {"t": ctx.task_id, "a": ctx.attempt_no},
            )
            return tuple(str(r[0]) for r in rows)

    async def _close_dangling(
        self, session: AsyncSession, task: ExecutionTask, attempt_no: int
    ) -> bool:
        """The attempt's outcome was applied but its worker died before closing the execution
        (08 §A14): close it to match the task. Never touches another attempt's execution."""
        if task.status == "running" or task.current_agent_execution_id is None:
            return False
        attempt = await session.scalar(
            text("SELECT attempt_no FROM agent_executions WHERE id = :e AND status = 'running'"),
            {"e": task.current_agent_execution_id},
        )
        if attempt != attempt_no:
            return False
        if task.status == "completed" or (
            task.status == "waiting" and task.wait_reason == "change_request"
        ):
            status = "reported"
        elif task.status == "waiting":
            status = "needs_human_input"
        elif task.status == "cancelled":
            status = "cancelled"
        else:
            status = "failed"
        await self._close(session, task.current_agent_execution_id, status)
        return True

    @staticmethod
    async def _close(session: AsyncSession, execution_id: UUID, status: str) -> None:
        """Close a running execution with its usage totals, and release the task's pointer."""
        await session.execute(
            text(
                """
                UPDATE agent_executions SET status = :status,
                  completed_at = COALESCE(agent_executions.completed_at, now()),
                  input_tokens = u.input, output_tokens = u.output,
                  cache_read_input_tokens = u.cache_read,
                  cache_write_input_tokens = u.cache_write, cost_usd = u.cost
                FROM (SELECT COALESCE(sum(input_tokens), 0) AS input,
                             COALESCE(sum(output_tokens), 0) AS output,
                             COALESCE(sum(cache_read_input_tokens), 0) AS cache_read,
                             COALESCE(sum(cache_write_input_tokens), 0) AS cache_write,
                             COALESCE(sum(cost_usd), 0) AS cost
                      FROM model_usage WHERE agent_execution_id = :id) u
                WHERE agent_executions.id = :id AND agent_executions.status = 'running'
                """
            ),
            {"id": execution_id, "status": status},
        )
        await session.execute(
            text(
                "UPDATE execution_tasks SET current_agent_execution_id = NULL "
                "WHERE current_agent_execution_id = :e"
            ),
            {"e": execution_id},
        )

    async def _recover(
        self,
        org: UUID,
        task_id: UUID,
        attempt_no: int,
        interrupted: UUID,
        snapshot: dict[str, Any],
    ) -> tuple[Worktree | None, dict[str, Any]]:
        """Keep the interrupted attempt's work and describe it for the continuation (14 §12.2).

        Uncommitted changes in the attempt worktree become a ``[wip]`` commit on the attempt
        branch; the continuation runs in the same worktree against the original base commit, so
        the report is checked and the merge made over all of the attempt's work.
        """
        project_id: UUID = snapshot["project_id"]
        base: str | None = snapshot.get("base_commit")
        tree: Worktree | None = None
        if base:
            tree = await self.workspace.resume_worktree(
                org,
                project_id,
                run_no=snapshot["run_no"],
                task_id=task_id,
                task_key=snapshot["task_key"],
                attempt=attempt_no,
                base_commit=base,
            )
        wip: str | None = None
        files: list[str] = []
        diff = ""
        if tree is not None and base:
            wip = await self.workspace.commit_wip(
                tree,
                role=snapshot["role"],
                title=snapshot["title"],
                task_id=task_id,
                attempt=attempt_no,
                interrupted_execution_id=interrupted,
            )
            head = await self.workspace.rev_parse(tree.path, "HEAD")
            if head is not None and head != base:
                _, names, _ = await self.workspace.git(
                    tree.path, "diff", "--name-only", "--no-renames", base, head
                )
                files = sorted(line for line in names.splitlines() if line)
                diff = await self.workspace.diff(org, project_id, base, head)
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            if wip is not None:
                await session.execute(
                    text("UPDATE agent_executions SET wip_commit = :w WHERE id = :e"),
                    {"w": wip, "e": interrupted},
                )
            turns = await session.scalar(
                text(
                    "SELECT count(*) FROM agent_messages WHERE agent_execution_id = :e "
                    "AND type = 'assistant'"
                ),
                {"e": interrupted},
            )
            rows = await session.execute(
                text(
                    "SELECT tool_name, content FROM agent_messages WHERE agent_execution_id = :e "
                    "AND type = 'tool_call' ORDER BY seq DESC LIMIT :n"
                ),
                {"e": interrupted, "n": DIGEST_CALLS},
            )
            calls = [_describe_call(str(r[0]), r[1]) for r in rows][::-1]
        if len(diff) > DIGEST_DIFF_CHARS:
            diff = diff[:DIGEST_DIFF_CHARS] + "\n[truncated: read the files or use git.diff]"
        digest = {
            "execution_id": str(interrupted),
            "model_turns": int(turns or 0),
            "workspace_kept": tree is not None,
            "wip_commit": wip,
            "files_changed": files,
            "recent_tool_calls": calls,
            "diff": diff,
        }
        log.info(
            "executor.continuation",
            task_id=str(task_id),
            interrupted=str(interrupted),
            workspace_kept=tree is not None,
            files=len(files),
        )
        return tree, digest

    async def _still_current(self, org: UUID, task_id: UUID, execution_id: UUID) -> bool:
        """Fencing: only the task's current execution may apply an outcome (08 §A14)."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            current = await session.scalar(
                text("SELECT current_agent_execution_id FROM execution_tasks WHERE id = :t"),
                {"t": task_id},
            )
        return bool(current == execution_id)

    async def _cancelled(self, org: UUID, run_id: UUID) -> bool:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            row = (
                await session.execute(
                    select(ExecutionRun.cancel_requested_at, ExecutionRun.pause_mode).where(
                        ExecutionRun.id == run_id
                    )
                )
            ).one_or_none()
        return row is None or row[0] is not None or row[1] == "now"

    async def _renew_leases(self, org: UUID, task_id: UUID) -> None:
        while True:
            await asyncio.sleep(LEASE_RENEW_S)
            async with (
                self.sessions() as session,
                tenant_transaction(session, user_id=None, org_id=org),
            ):
                await session.execute(
                    text(
                        "UPDATE file_leases SET expires_at = now() + interval '60 seconds' "
                        "WHERE task_id = :t AND released_at IS NULL"
                    ),
                    {"t": task_id},
                )

    async def _outcome(
        self, org: UUID, task_id: UUID, outcome: AttemptOutcome, *, merged_commit: str | None = None
    ) -> None:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == task_id).with_for_update()
            )
            if task is None:
                return
            if merged_commit is not None:
                task.merged_commit = merged_commit
            try:
                await service.record_outcome(session, task, outcome)
            except InvalidTransitionError:
                log.info("executor.outcome_skipped", task_id=str(task_id), status=task.status)

    async def _apply(
        self, org: UUID, ctx: AttemptContext, result: AttemptResult, worktree: Worktree
    ) -> str | None:
        role = ctx.definition.role
        if result.outcome is Outcome.REPORTED and result.report is not None:
            status = result.report.get("status")
            if status == "needs_human_input":
                result.outcome, result.question = (
                    Outcome.NEEDS_HUMAN_INPUT,
                    {
                        "question": result.report.get("summary", ""),
                        "options": [],
                    },
                )
            elif status in FAILED_REPORT:
                blockers = "; ".join(result.report.get("blockers") or []) or result.report.get(
                    "summary", ""
                )
                result.error_class = "tool_error"
                result.error_message = f"report {status}: {blockers}"[:1000]
                await self._failed(org, ctx, result)
                return None
            elif is_review(role, result.report) and not transform.is_section_task(ctx):
                # A dossier section a reviewer role writes (security and compliance) is a
                # document, not a review of the run's code: it has no findings to gate on.
                return await self._review(org, ctx, result, worktree)
            else:
                return await self._complete(org, ctx, result, worktree)
        if result.outcome is Outcome.NEEDS_HUMAN_INPUT:
            await self._ask(org, ctx, result)
        elif result.outcome is Outcome.CHANGE_REQUEST:
            await self._request_change(org, ctx, result)
        elif result.outcome is Outcome.BUDGET_DENIED and result.denied is not None:
            await self._budget_denied(org, ctx, result.denied)
        elif result.outcome in {Outcome.CALL_LIMIT, Outcome.ROLE_LIMIT, Outcome.PROVIDER_QUOTA}:
            await self._run_limit(org, ctx, result)
        elif result.outcome in {Outcome.INFRA, Outcome.BUDGET_DENIED}:
            # Infrastructure (a provider or network blip, 08 §A8): the agent's work so far is
            # committed on the attempt branch, so the retry starts from it (carry-over) instead
            # of doing it again.
            kept = await self._keep_work(ctx, worktree)
            await self._outcome(
                org,
                ctx.task_id,
                AttemptOutcome(
                    "infra", error_class=result.error_class, error={"message": result.error_message}
                ),
            )
            log.info(
                "executor.attempt_done", task=ctx.task_key, role=role, outcome=result.outcome.value
            )
            return kept
        elif result.outcome is Outcome.FAILED:
            await self._failed(org, ctx, result)
        log.info(
            "executor.attempt_done", task=ctx.task_key, role=role, outcome=result.outcome.value
        )
        return None

    async def _keep_work(self, ctx: AttemptContext, worktree: Worktree) -> str | None:
        """Commit what the attempt changed (its attempt commit; None when nothing changed or
        the task owns no paths). Never fails the outcome."""
        if not ctx.owned_paths:
            return None
        try:
            return await self.workspace.commit_attempt(
                worktree,
                role=ctx.definition.role,
                title=ctx.title,
                task_id=ctx.task_id,
                attempt=ctx.attempt_no,
                agent_execution_id=ctx.execution_id,
            )
        except Exception as exc:  # keeping the work is best effort
            log.warning("executor.work_not_kept", task=ctx.task_key, error=type(exc).__name__)
            return None

    async def _review(
        self, org: UUID, ctx: AttemptContext, result: AttemptResult, worktree: Worktree
    ) -> str | None:
        """A reviewer's report becomes a review gate result (04 §11.5): ``code_review`` for
        the code reviewer, ``security_review`` for the security reviewer, whose findings have
        the same shape (04 §11.6). Each finding's quote is checked against the file at the
        reviewed commit, and the ones that would block get a second opinion that sees only the
        claim and the code (:mod:`aifp.gates.review`, :mod:`aifp.gates.review_check`). What
        still blocks goes to the files' owners as a change request; the review task waits for
        their fixes and then reviews again. The designer's review of built screens
        (:func:`is_review`; ``metrics.review`` says ``design``) goes the same way; its
        evidence is the screen it saw, so its findings are checked only for naming a
        file of the reviewed commit."""
        payload = (result.report or {}).get("role_payload") or {}
        try:
            findings = review.parse(payload)
        except review.InvalidFindingsError as exc:
            result.outcome, result.error_class = Outcome.FAILED, "output_invalid"
            result.error_message = f"the review report is invalid: {exc}"[:1000]
            await self._failed(org, ctx, result)
            return None
        role = ctx.definition.role
        design = role in REVIEWING_WRITERS
        sources = await self._reviewed_files(
            org, ctx.project_id, worktree.base_commit, [f.file for f in findings]
        )
        if design:
            findings = review.with_screen_evidence(findings, sources.get)
        else:
            findings = review.with_evidence(findings, sources.get)
            findings = await review_check.confirm(
                findings,
                llm=getattr(self.runtime, "llm", None),
                sources=sources,
                organization_id=org,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                agent_role=role,
            )
        outcome = review.outcome(
            findings,
            reviewed_commit=worktree.base_commit,
            gate_type=review.GATE_TYPES.get(role, "code_review"),
        )
        if design:
            outcome.metrics["review"] = "design"
        made = sum(
            1
            for h in (ctx.spec or {}).get("change_requests") or []
            if isinstance(h, dict) and h.get("kind") == "change"
        )
        unresolved: list[dict[str, Any]] = []
        if outcome.status == "fail" and made >= followups.MAX_CHANGE_REQUESTS:
            # The owners already fixed what this review asked for, as often as a task may ask: a
            # reviewer that finds something new after every fix would otherwise never let the
            # build finish (the 10-build load test saw a security reviewer block nine times,
            # the last six on a performance finding). What is left is recorded as a warning
            # (the Delivery page lists it), and the review is done. Only a security finding
            # from a strict reviewer stays blocking; a further change request would be refused,
            # so the task fails once with what is still open, for triage or a person.
            unresolved = strict_findings(ctx.definition.role, outcome.blockers)
            softened = [b for b in outcome.blockers if b not in unresolved]
            outcome.blockers = unresolved
            if softened:
                outcome.metrics["softened"] = softened
            if not unresolved:
                outcome.status = "warn"
                outcome.reason = (
                    f"{len(softened)} finding(s) left after {made} rounds of fixes; "
                    "recorded for the owners"
                )
            else:
                outcome.reason = (
                    f"{len(unresolved)} security finding(s) still open after {made} rounds of fixes"
                )
        runner = self.gates or GateRunner(self.sessions, None)
        await runner.record(
            organization_id=org,
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            commit_sha=worktree.base_commit,
            outcome=outcome,
            attempt=ctx.attempt_no,
        )
        if outcome.status != "fail":
            return await self._complete(org, ctx, result, worktree)
        if unresolved:
            result.outcome, result.error_class = Outcome.FAILED, "stagnation"
            result.error_message = (
                f"{outcome.reason}: "
                + "; ".join(f"{b['file']}: {b['summary']}" for b in unresolved)
            )[:1000]
            await self._failed(
                org, ctx, result, error={"reason": REVIEW_UNRESOLVED, "findings": unresolved},
                retryable=False,
            )  # fmt: skip
            return None
        log.info("executor.review_blocked", task=ctx.task_key, blocking=len(outcome.blockers))
        result.outcome = Outcome.CHANGE_REQUEST
        result.change_request = review.change_request(findings)
        await self._request_change(org, ctx, result)
        return None

    async def _reviewed_files(
        self, org: UUID, project_id: UUID, commit: str, paths: list[str]
    ) -> dict[str, str | None]:
        """The text of the files the findings name, at the reviewed commit (None for a path
        that is not a file there): what the findings' quotes are checked against."""
        wanted = list(dict.fromkeys(paths))
        found = await self.workspace.read_files(org, project_id, commit, wanted)
        return {
            path: found[path].decode("utf-8", "replace") if path in found else None
            for path in wanted
        }

    async def _failed(
        self,
        org: UUID,
        ctx: AttemptContext,
        result: AttemptResult,
        *,
        error: dict[str, Any] | None = None,
        fingerprint: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        """``retryable`` overrides what the error class says (:data:`NOT_RETRYABLE`)."""
        error_class = result.error_class or "tool_error"
        message = result.error_message or error_class
        await self._outcome(
            org,
            ctx.task_id,
            AttemptOutcome(
                "failed",
                error_class=error_class,
                error={"message": message, **(error or {})},
                fingerprint=fingerprint or error_fingerprint(error_class, message),
                retryable=error_class not in NOT_RETRYABLE if retryable is None else retryable,
            ),
        )

    async def _request_change(self, org: UUID, ctx: AttemptContext, result: AttemptResult) -> None:
        """Follow-up tasks for the files' owners; the task waits until they merge (04 §9.3)."""
        problem: str | None = None
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == ctx.run_id))
            if task is None or run is None:
                return
            try:
                created = await followups.request_change(
                    session, run, task, result.change_request or {}
                )
            except followups.ChangeRequestError as exc:
                problem = str(exc)
            else:
                try:
                    await service.record_outcome(
                        session, task, AttemptOutcome("waiting", wait_reason="change_request")
                    )
                except InvalidTransitionError:
                    log.info("executor.outcome_skipped", task_id=str(task.id), status=task.status)
                    return
                await service.wake(session, run.id)
                log.info(
                    "executor.change_requested",
                    task=ctx.task_key,
                    follow_ups=[t.task_key for t in created],
                )
        if problem is not None:
            result.outcome, result.error_class = Outcome.FAILED, "tool_error"
            result.error_message = f"change request not possible: {problem}"
            await self._failed(org, ctx, result)

    async def _conflict(
        self,
        org: UUID,
        ctx: AttemptContext,
        result: AttemptResult,
        conflicts: tuple[str, ...],
        diff: str,
        commit: str,
        *,
        reason: str | None = None,
    ) -> None:
        """A conflicting merge: an integrator resolves it; the task completes when that merges
        (08 §A15.3). The attempt branch is kept for the resolution's reference. ``reason`` is
        set when no text conflicted but the merge broke the migrations' revision graph."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == ctx.run_id))
            if task is None or run is None:
                return
            follow = await followups.open_conflict(
                session,
                run,
                task,
                conflicts=conflicts,
                diff=diff,
                attempt_commit=commit,
                report=result.report or {},
                reason=reason,
            )
            try:
                await service.record_outcome(
                    session, task, AttemptOutcome("waiting", wait_reason="change_request")
                )
            except InvalidTransitionError:
                log.info("executor.outcome_skipped", task_id=str(task.id), status=task.status)
                return
            await service.wake(session, run.id)
        log.info("executor.merge_conflict", task=ctx.task_key, resolution=follow.task_key)

    async def _budget_denied(self, org: UUID, ctx: AttemptContext, denied: BudgetDenied) -> None:
        """A budget refused the attempt's call (07 §7.6): the task blocks on its own budget, or
        the run is suspended and the attempt given back; one transaction, run row first."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == ctx.run_id).with_for_update()
            )
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            if run is None or task is None:
                return
            if task.status != "running":
                log.info("executor.outcome_skipped", task_id=str(task.id), status=task.status)
                return
            await budgets.on_attempt_denied(
                session, run, task, budgets.Denial.of(denied), execution_id=ctx.execution_id
            )

    async def _run_limit(self, org: UUID, ctx: AttemptContext, result: AttemptResult) -> None:
        """The run reached its model-call limit (07 §7.7), the role its tokens (07 §7.2), or the
        provider account its usage: the run pauses and the attempt is given back; one
        transaction, run row first."""
        message = result.error_message or result.outcome.value
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == ctx.run_id).with_for_update()
            )
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            if run is None or task is None:
                return
            if task.status != "running":
                log.info("executor.outcome_skipped", task_id=str(task.id), status=task.status)
                return
            await guards.on_attempt_limited(
                session,
                run,
                task,
                message,
                refusal=result.limited,
                quota=result.outcome is Outcome.PROVIDER_QUOTA,
            )

    async def _ask(self, org: UUID, ctx: AttemptContext, result: AttemptResult) -> None:
        """The task waits for a person (04 §9.4); the question and the wait commit together."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == ctx.run_id).with_for_update()
            )
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            if run is None or task is None:
                return
            try:
                await service.record_outcome(
                    session, task, AttemptOutcome("waiting", wait_reason="human_input")
                )
            except InvalidTransitionError:
                log.info("executor.outcome_skipped", task_id=str(task.id), status=task.status)
                return
            await questions.ask(
                session, run, task, request=result.question or {}, execution_id=ctx.execution_id
            )

    async def _complete(
        self, org: UUID, ctx: AttemptContext, result: AttemptResult, worktree: Worktree
    ) -> str | None:
        commit = await self.workspace.commit_attempt(
            worktree,
            role=ctx.definition.role,
            title=ctx.title,
            task_id=ctx.task_id,
            attempt=ctx.attempt_no,
            agent_execution_id=ctx.execution_id,
        )
        if commit is None:
            # A continuation whose work is all in the interrupted run's [wip] commit (14 §12.2).
            head = await self.workspace.rev_parse(worktree.path, "HEAD")
            if head is not None and head != worktree.base_commit:
                commit = head
        gates_passed: tuple[str, ...] = ()
        gaps: list[dict[str, Any]] = []  # api_contract blockers: follow-ups once landed
        if self.gates is not None and ctx.gates:
            # The task's own gates run on the attempt commit before the merge (08 §A15.2 step 5).
            # Its unit tests run for the stacks it touched: the paths it owns and changed.
            touched = set(ctx.owned_paths)
            if commit is not None and commit != worktree.base_commit:
                _, out, _ = await self.workspace.git(
                    worktree.path,
                    "diff",
                    "--name-only",
                    "--no-renames",
                    worktree.base_commit,
                    commit,
                    check=False,
                )
                touched.update(line for line in out.splitlines() if line)
            # Gates that hit infrastructure trouble run again within the attempt first
            # (GateRunner.run_settled): a busy minute of the sandbox host must not throw the
            # agent's work away.
            outcomes = await self.gates.run_settled(
                organization_id=org,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                gates=list(ctx.gates),
                workdir=worktree.path,
                commit_sha=commit or worktree.base_commit,
                attempt=ctx.attempt_no,
                touched=sorted(touched),
            )
            errors = [o for o in outcomes if o.status == "error"]
            if errors:
                reasons = "; ".join(f"{o.gate_type}: {o.reason or 'error'}" for o in errors)
                result.outcome, result.error_class = Outcome.INFRA, "sandbox_unavailable"
                result.error_message = f"a gate hit an infrastructure error ({reasons})"[:1000]
                await self._outcome(
                    org,
                    ctx.task_id,
                    AttemptOutcome(
                        "infra",
                        error_class="sandbox_unavailable",
                        error={"message": result.error_message},
                    ),
                )
                return commit
            failed = [o for o in outcomes if o.status == "fail"]
            # Routes the frontend calls but the backend lacks are not this task's fault: its
            # work lands, and the routes go to the backend modules' owners as follow-ups.
            gaps = [b for o in failed if o.gate_type == "api_contract" for b in o.blockers]
            if failed and all(o.gate_type == "api_contract" for o in failed):
                failed = []
            if failed:
                first = failed[0]
                summaries = [b.get("summary", "") for o in failed for b in o.blockers]
                result.outcome, result.error_class = Outcome.FAILED, "tool_error"
                result.error_message = (
                    f"gate {first.gate_type} failed: " + "; ".join(summaries[:5])
                )[:1000]
                await self._failed(
                    org,
                    ctx,
                    result,
                    error={"gates": [o.result_v2() for o in failed]},
                    fingerprint=error_fingerprint(
                        "gate_failed",
                        summaries[0] if summaries else first.gate_type,
                        gate_type=first.gate_type,
                        failing_tests=[b["test_id"] for b in first.blockers if b.get("test_id")],
                    ),
                )
                return commit
            gates_passed = tuple(o.gate_type for o in outcomes if o.status in {"pass", "warn"})
        if commit is not None and commit != worktree.base_commit and result.report is not None:
            # What the task's manifests bring in new, kept with its result (G-20): the record a
            # release report lists new dependencies from.
            added = await dependency_check.new_dependencies(self.workspace, worktree, commit)
            if added:
                result.report = {**result.report, "new_dependencies": added}
        # A change that needs a person's approval is held before any receipt exists: a job that
        # comes back to a receipt lands it, so the question must be asked first (G-14). If the
        # worker dies between the two, the approved task runs its attempt again and is not
        # asked twice for the same change.
        held = await self._hold_for_approval(org, ctx, result, worktree, commit)
        # The receipt (08 §A14): from here on a lost worker's job finishes this attempt from the
        # stored report and commit instead of running the model again.
        await self._write_receipt(org, ctx.execution_id, result.report or {}, commit)
        if held:
            return commit  # lands from the receipt once the change is approved
        await self._land(org, ctx, result, worktree, commit, gates_passed)
        if gaps:
            await self._contract_followups(org, ctx, gaps)
        return commit

    async def _hold_for_approval(
        self,
        org: UUID,
        ctx: AttemptContext,
        result: AttemptResult,
        worktree: Worktree,
        commit: str | None,
    ) -> bool:
        """Whether the attempt's diff needs an approval before it lands (G-14), raising it.

        Nothing is read for a project with no earlier validated version in a build run: a new
        project's first build never asks. Otherwise the changed migrations and manifests are
        judged (:mod:`aifp.agents.sensitive_diff`), and for what they find the approvals are
        raised and the task made to wait, in one transaction (run row, then task). The attempt
        is given back and its execution stays open with the receipt the caller writes next, so
        the approval's job lands this very commit."""
        if commit is None or commit == worktree.base_commit:
            return False
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == ctx.run_id))
            if run is None:
                return False
            context = await approvals.sensitive_context(session, run)
        if not context.applies:
            return False
        migrations, upgrades = await sensitive_diff.findings(
            self.workspace, worktree, commit, context
        )
        requests = approvals.task_approval_requests(
            context, migrations=migrations, upgrades=upgrades
        )
        if not requests:
            return False
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == ctx.run_id).with_for_update()
            )
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            if run is None or task is None or task.status != "running":
                return False  # settled meanwhile (cancelled, fenced): the landing decides
            pending = await approvals.request_task_approvals(
                session, run, task, requests, execution_id=ctx.execution_id
            )
            if not pending:
                return False  # approved for this task before: it lands
            kinds = sorted({kind for kind, _, _ in requests})
            await service.record_outcome(
                session,
                task,
                AttemptOutcome(
                    "waiting",
                    wait_reason="approval",
                    error_class=approvals.APPROVAL_REQUIRED,
                    error={
                        "message": "waiting for approval: " + ", ".join(kinds),
                        "approval_ids": [str(a) for a in pending],
                    },
                    counted=False,
                ),
            )
        result.held = True
        log.info(
            "executor.held_for_approval",
            task=ctx.task_key,
            approvals=len(pending),
            kinds=kinds,
        )
        return True

    async def _contract_followups(
        self, org: UUID, ctx: AttemptContext, gaps: list[dict[str, Any]]
    ) -> None:
        """The backend routes the frontend calls but nobody built, as follow-up tasks for the
        modules' owners (:mod:`aifp.gates.contract`). The task itself has landed."""
        request = contract.change_request_from_blockers(gaps)
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == ctx.run_id).with_for_update()
            )
            task = await session.scalar(
                select(ExecutionTask).where(ExecutionTask.id == ctx.task_id).with_for_update()
            )
            if run is None or task is None:
                return
            try:
                created = await followups.request_change(session, run, task, request)
            except followups.ChangeRequestError as exc:
                log.warning("executor.contract_followups_skipped", task=ctx.task_key, why=str(exc))
                return
            await service.wake(session, run.id)
        log.info(
            "executor.contract_followups",
            task=ctx.task_key,
            missing=len(gaps),
            follow_ups=[t.task_key for t in created],
        )

    async def _land(
        self,
        org: UUID,
        ctx: AttemptContext,
        result: AttemptResult,
        worktree: Worktree,
        commit: str | None,
        gates_passed: tuple[str, ...],
    ) -> None:
        """Merge, artifacts, memory and the completed outcome (08 §A15.2 steps 6-7).

        Every step can run again after a lost worker: the merge is recorded on the task before
        the status changes and is found again if it happened, artifacts are stored once per
        execution, memory writes of the same content are no-ops, and the outcome applies once."""
        merged = worktree.base_commit if ctx.owned_paths else None
        diff = ""
        if commit is not None:
            merge = await self._merge(org, ctx, worktree.branch, commit)
            if merge is None:
                return  # fenced: another execution owns the task now
            if not merge.merged:
                if ctx.inserted_cause == "conflict_resolution":
                    # A resolution that conflicts again retries on the newer run-branch head.
                    result.outcome, result.error_class = Outcome.FAILED, "tool_error"
                    result.error_message = (
                        merge.reason or "merge conflict in " + ", ".join(merge.conflicts)
                    )[:1000]
                    await self._failed(org, ctx, result)
                    return
                diff = await self.workspace.diff(org, ctx.project_id, worktree.base_commit, commit)
                await self._artifacts(org, ctx, result.report or {}, diff)
                await self._conflict(
                    org, ctx, result, merge.conflicts, diff, commit, reason=merge.reason
                )
                return
            merged = merge.commit
            diff = await self.workspace.diff(org, ctx.project_id, worktree.base_commit, commit)
        await self._artifacts(org, ctx, result.report or {}, diff)
        await self._remember(org, ctx, result.report or {}, merged, gates_passed)
        await self._outcome(
            org,
            ctx.task_id,
            AttemptOutcome("completed", result=result.report),
            merged_commit=merged,
        )

    async def _merge(
        self, org: UUID, ctx: AttemptContext, branch: str, commit: str
    ) -> MergeResult | None:
        """Merge the attempt under the project's merge lock (08 §A15.2 step 6) and record the
        merge commit on the task before any status change (the two-step write, 08 §A14).

        An attempt that already landed is not merged again: its recorded merge commit, or where
        git shows it entered the run branch. None when this execution no longer owns the task."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"merge:{ctx.project_id}"},
            )
            row = (
                await session.execute(
                    text(
                        "SELECT status, current_agent_execution_id, merged_commit "
                        "FROM execution_tasks WHERE id = :t"
                    ),
                    {"t": ctx.task_id},
                )
            ).one_or_none()
            if row is None or row[0] != "running" or row[1] != ctx.execution_id:
                log.warning("executor.merge_fenced", task_id=str(ctx.task_id))
                return None
            if row[2] is not None:
                return MergeResult(True, row[2])
            landed = await self.workspace.merged_at(
                org, ctx.project_id, run_no=ctx.run_no, commit=commit
            )
            merge = (
                MergeResult(True, landed)
                if landed is not None
                else await self.workspace.merge_attempt(
                    org, ctx.project_id, run_no=ctx.run_no, branch=branch, title=ctx.title
                )
            )
            if merge.merged:
                await session.execute(
                    text(
                        "UPDATE execution_tasks SET merged_commit = :m "
                        "WHERE id = :t AND current_agent_execution_id = :e"
                    ),
                    {"m": merge.commit, "t": ctx.task_id, "e": ctx.execution_id},
                )
                await indexing_jobs.request_update(  # 14 §7.3: index every merge
                    session,
                    organization_id=org,
                    project_id=ctx.project_id,
                    ref=run_branch(ctx.run_no),
                )
        return merge

    async def _write_receipt(
        self, org: UUID, execution_id: UUID, report: dict[str, Any], commit: str | None
    ) -> None:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text(
                    "UPDATE agent_executions SET output = CAST(:o AS jsonb), attempt_commit = :c "
                    "WHERE id = :e AND status = 'running'"
                ),
                {"o": json.dumps(report), "c": commit, "e": execution_id},
            )

    async def _remember(
        self,
        org: UUID,
        ctx: AttemptContext,
        report: dict[str, Any],
        merged: str | None,
        gates_passed: tuple[str, ...],
    ) -> None:
        """Execution summary, decisions and role notes from the validated report (14 §5, §9),
        and, when this attempt landed after the task's gates had failed, what fixed them."""
        facts = writers.TaskFacts(
            task_id=ctx.task_id,
            task_key=ctx.task_key,
            title=ctx.title,
            role=ctx.definition.role,
            run_no=ctx.run_no,
            merged_commit=merged,
            gates_passed=gates_passed,
            agent_execution_id=ctx.execution_id,
        )
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await writers.record_completion(
                session,
                organization_id=org,
                project_id=ctx.project_id,
                facts=facts,
                report=report,
            )
            await remember.retry_fixed(
                session,
                organization_id=org,
                project_id=ctx.project_id,
                task_id=ctx.task_id,
                task_key=ctx.task_key,
                last_error=ctx.last_error,
                report=report,
                gates_passed=gates_passed,
                agent_execution_id=ctx.execution_id,
            )
            # Traceability (08 §B4): the task implements the requirements it was planned for.
            await coverage.link_task(
                session,
                organization_id=org,
                project_id=ctx.project_id,
                task_id=ctx.task_id,
                requirement_keys=ctx.requirement_keys,
                agent_execution_id=ctx.execution_id,
            )
            # The architect's spec becomes the project's architecture and its summary (14 §4).
            spec = (
                architecture.parse(report.get("role_payload"))
                if ctx.definition.role == "architect"
                else None
            )
            if spec is not None:
                stored, new = await architecture.record(
                    session,
                    organization_id=org,
                    project_id=ctx.project_id,
                    spec=spec,
                    agent_execution_id=ctx.execution_id,
                )
                if new:
                    await memory.put(
                        session,
                        organization_id=org,
                        project_id=ctx.project_id,
                        kind=MemoryKind.ARCHITECTURE_SUMMARY,
                        content=architecture.markdown(stored)[:MAX_ARCHITECTURE_SUMMARY],
                        owner_role="architect",
                        source_refs=[
                            {
                                "type": "architecture",
                                "id": str(stored.id),
                                "version": stored.version,
                            }
                        ],
                        created_by_agent_execution_id=ctx.execution_id,
                    )

    async def _artifacts(
        self, org: UUID, ctx: AttemptContext, report: dict[str, Any], diff: str
    ) -> None:
        rows = [
            (
                "task_report",
                "report.json",
                "application/json",
                json.dumps(report, sort_keys=True, ensure_ascii=False),
            )
        ]
        if diff:
            rows.append(("diff", "changes.diff", "text/x-diff", diff[:65536]))
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            stored = await session.scalar(
                text(
                    "SELECT 1 FROM task_artifacts WHERE agent_execution_id = :e "
                    "AND type = 'task_report' LIMIT 1"
                ),
                {"e": ctx.execution_id},
            )
            if stored:  # a recovered attempt landing again (08 §A14): stored once per execution
                return
            for kind, name, media, body in rows:
                data = body.encode("utf-8")
                await session.execute(
                    text(
                        "INSERT INTO task_artifacts (id, organization_id, project_id, run_id, "
                        "task_id, agent_execution_id, type, name, media_type, inline_content, "
                        "size_bytes, sha256, metadata) VALUES (:id, :org, :project, :run, :task, "
                        ":exec, :type, :name, :media, :body, :size, :sha, CAST(:meta AS jsonb))"
                    ),
                    {
                        "id": uuid7(),
                        "org": org,
                        "project": ctx.project_id,
                        "run": ctx.run_id,
                        "task": ctx.task_id,
                        "exec": ctx.execution_id,
                        "type": kind,
                        "name": name,
                        "media": media,
                        "body": body,
                        "size": len(data),
                        "sha": hashlib.sha256(data).digest(),
                        "meta": json.dumps(
                            {"truncated": len(body) >= 65536} if kind == "diff" else {}
                        ),
                    },
                )

    async def _finish_execution(
        self,
        org: UUID,
        execution_id: UUID,
        result: AttemptResult,
        attempt_commit: str | None,
        *,
        held: bool = False,
    ) -> None:
        """``held``: the attempt waits for an approval before it lands. Its figures are stored
        and its clock stopped (the wait is not the task's time), but it stays ``running`` and
        the task's current execution, which is what the receipt path looks for."""
        status = {
            Outcome.REPORTED: "reported",
            Outcome.NEEDS_HUMAN_INPUT: "needs_human_input",
            Outcome.CHANGE_REQUEST: "reported",
            Outcome.FAILED: "failed",
            Outcome.INFRA: "failed",
            Outcome.BUDGET_DENIED: "budget_denied",
            Outcome.CALL_LIMIT: "cancelled",
            Outcome.ROLE_LIMIT: "cancelled",
            Outcome.PROVIDER_QUOTA: "cancelled",
            Outcome.CONTEXT_FULL: "interrupted",
            Outcome.CANCELLED: "cancelled",
        }[result.outcome]
        if held:
            status = "running"
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text(
                    """
                    UPDATE agent_executions SET status = :status, error_class = :error_class,
                      error = CAST(:error AS jsonb), error_fingerprint = :fp,
                      output = CAST(:output AS jsonb),
                      tool_turns = :turns, tool_calls = :calls, cost_usd = :cost,
                      model_config_id = :model, tier = :tier, effort = :effort,
                      route_decision = CAST(:route AS jsonb),
                      context_manifest = CAST(:manifest AS jsonb),
                      attempt_commit = :commit, completed_at = now(),
                      input_tokens = u.input, output_tokens = u.output,
                      cache_read_input_tokens = u.cache_read,
                      cache_write_input_tokens = u.cache_write
                    FROM (SELECT COALESCE(sum(input_tokens), 0) AS input,
                                 COALESCE(sum(output_tokens), 0) AS output,
                                 COALESCE(sum(cache_read_input_tokens), 0) AS cache_read,
                                 COALESCE(sum(cache_write_input_tokens), 0) AS cache_write
                          FROM model_usage WHERE agent_execution_id = :id) u
                    WHERE agent_executions.id = :id AND agent_executions.status = 'running'
                    """
                ),
                {
                    "id": execution_id,
                    "status": status,
                    "error_class": result.error_class if status != "reported" else None,
                    "error": json.dumps({"message": result.error_message})
                    if result.error_message
                    else None,
                    "fp": error_fingerprint(result.error_class, result.error_message or "")
                    if result.error_class
                    else None,
                    "output": json.dumps(result.report) if result.report is not None else None,
                    "turns": result.tool_turns,
                    "calls": result.tool_calls,
                    "cost": result.cost_usd,
                    "model": result.model_config_id,
                    "tier": result.tier,
                    "effort": result.effort,
                    "route": json.dumps(result.route) if result.route else None,
                    "manifest": json.dumps(result.manifest),
                    "commit": attempt_commit,
                },
            )
            if status not in {"interrupted", "running"}:
                # A checkpoint stays current until its continuation, a held attempt until its
                # approval is decided.
                await session.execute(
                    text(
                        "UPDATE execution_tasks SET current_agent_execution_id = NULL "
                        "WHERE current_agent_execution_id = :e"
                    ),
                    {"e": execution_id},
                )


async def task_execute(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "task_execute jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        run_id = UUID(str(job.payload["run_id"]))
        task_id = UUID(str(job.payload["task_id"]))
        attempt_no = int(job.payload["attempt_no"])
        infra_retry = int(job.payload.get("infra_retry", 0))
    except (KeyError, ValueError, TypeError) as exc:
        msg = "task_execute payload needs run_id, task_id and attempt_no"
        raise PermanentJobError(msg) from exc
    executor: TaskExecutor | None = ctx.services.get("task_executor")
    if executor is None:
        gateway: LLMGateway | None = ctx.services.get("llm_gateway")
        workspace: WorkspaceService | None = ctx.services.get("workspace")
        if gateway is None or workspace is None:
            msg = "this worker cannot run agents (no LLM gateway or workspace configured)"
            raise PermanentJobError(msg)
        playbooks: PlaybookLoader | None = ctx.services.get("playbooks")
        parts: dict[str, Any] = {
            "sessions": ctx.app_sessions,
            "llm": gateway,
            "workspace": workspace,
            "playbooks": playbooks,
            "sandboxes": ctx.services.get("sandboxes"),
            "object_store": ctx.services.get("object_store"),
            "plugins": ctx.services.get("plugins"),  # organization plugin tools (FR-PLG-03)
            # The organization's Figma sign-in, for design.view (a project's Figma references).
            "figma_token": lambda org: integration_jobs.figma_token(ctx, org),
        }
        backend: SessionBackend | None = ctx.services.get("session_backend")
        if backend is not None:
            # The worker offers sessions; an organization can still choose its API key.
            async with (
                ctx.app_sessions() as session,
                tenant_transaction(session, user_id=None, org_id=job.organization_id),
            ):
                chosen = await session.scalar(
                    text("SELECT settings->>:key FROM organizations WHERE id = :id"),
                    {"key": ORG_SETTING, "id": job.organization_id},
                )
            if chosen == "api":
                backend = None
        executor = TaskExecutor(
            sessions=ctx.app_sessions,
            system_sessions=ctx.system_sessions,
            # AIFP_AGENT_BACKEND=claude_session: the attempt's model turns come from a session.
            runtime=AgentRuntime(**parts)
            if backend is None
            else SessionAgentRuntime(backend=backend, **parts),
            workspace=workspace,
            gates=ctx.services.get("gates"),
        )
    await executor.execute(job.organization_id, run_id, task_id, attempt_no, infra_retry)


HANDLERS: dict[str, Handler] = {TASK_EXECUTE_JOB: task_execute}
