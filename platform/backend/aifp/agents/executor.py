"""TaskExecutor: the ``task_execute`` job (08 §A1, §A15.2; 04 §7).

1. **Claim the attempt.** The task must still be ``running`` with the dispatched attempt number and
   infra-retry count; otherwise the job is stale and exits (a cancelled or re-dispatched task).
2. **Record the execution:** an ``agent_executions`` row pinned to the role's definition version,
   playbook sha256 and manifest version; ``current_agent_execution_id`` on the task.
3. **Prepare the worktree** at the run-branch head; ``base_commit`` and ``worktree_ref`` go on the
   task. File leases are renewed every 20 s while the attempt runs (08 §A7.2).
4. **Run** the :class:`~aifp.agents.runtime.AgentRuntime`.
5. **Apply the outcome** (08 §A8, §A15.2):

   - a ``completed`` report: commit the worktree, merge into the run branch under the project's
     merge lock, record ``merged_commit``, complete the task, store the report and the diff as
     ``task_artifacts``, and write project memory from the report: the execution summary, its
     decisions and the role's learnings (14 §5, §9). A task that owns paths but changed nothing
     completes at its base commit;
   - a ``partial``/``blocked``/``failed`` report, ``turn_limit``, ``no_report``, ``output_invalid``,
     a refusal or a merge conflict: a counted failure with an error fingerprint;
   - ``human.ask``: a ``human_questions`` row and the task ``waiting`` (``human_input``);
   - ``task.request_change``: the task ``waiting`` (``change_request``), the request kept in
     ``last_error`` until change-request follow-ups exist;
   - provider trouble or a budget denial: an infrastructure retry (not counted);
   - cancellation: the execution is ``cancelled``; the orchestrator settles the task.

6. Finish the execution row (status, error, tokens, cost, route) and remove the worktree (its
   branch is kept).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.definitions import definition_id, load_definitions, seed_agent_definitions
from aifp.agents.playbooks import PlaybookLoader
from aifp.agents.runtime import AgentRuntime, AttemptContext, AttemptResult, Outcome
from aifp.agents.store import ExecutionStore
from aifp.context import writers
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.gates.runner import GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.gateway import LLMGateway
from aifp.orchestrator import service
from aifp.orchestrator.fingerprint import error_fingerprint
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, FileLease
from aifp.orchestrator.service import TASK_EXECUTE_JOB, AttemptOutcome
from aifp.orchestrator.states import InvalidTransitionError
from aifp.tools.gateway import LeaseHolder
from aifp.workspace.service import WorkspaceService, Worktree

log = get_logger(__name__)
LEASE_RENEW_S = 20.0
FAILED_REPORT = {"partial", "blocked", "failed"}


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
        self, org: UUID, run_id: UUID, task_id: UUID, attempt_no: int, infra_retry: int
    ) -> Outcome | None:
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
                log.info("executor.stale_job", task_id=str(task_id), attempt=attempt_no)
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
            }
            executions = await session.scalar(
                text("SELECT count(*) FROM agent_executions WHERE task_id = :t"), {"t": task_id}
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
                    "task_id, execution_no, attempt_no, attempt_kind, role, agent_definition_id, "
                    "definition_version, manifest_version, status, playbook_sha256, worker_id) "
                    "VALUES (:id, :org, :project, :run, :task, :no, :attempt, :kind, :role, :def, "
                    ":ver, :manifest, 'running', :sha, :worker)"
                ),
                {
                    "id": execution_id,
                    "org": org,
                    "project": project_id,
                    "run": run_id,
                    "task": task_id,
                    "no": int(executions or 0) + 1,
                    "attempt": attempt_no,
                    "kind": "initial" if attempt_no == 1 else "retry",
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

        worktree = await self.workspace.add_worktree(
            org,
            project_id,
            run_no=snapshot["run_no"],
            task_id=task_id,
            task_key=snapshot["task_key"],
            attempt=attempt_no,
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
        )
        store = ExecutionStore(self.sessions, org, project_id, run_id, task_id, execution_id)
        renew = asyncio.create_task(self._renew_leases(org, task_id))
        try:
            result = await self.runtime.run_attempt(
                ctx, store, lambda: self._cancelled(org, run_id)
            )
        finally:
            renew.cancel()
        attempt_commit = await self._apply(org, ctx, result, worktree)
        await self._finish_execution(org, execution_id, result, attempt_commit)
        await self.workspace.remove_worktree(org, project_id, worktree.path)
        return result.outcome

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
            else:
                return await self._complete(org, ctx, result, worktree)
        if result.outcome is Outcome.NEEDS_HUMAN_INPUT:
            await self._ask(org, ctx, result)
        elif result.outcome is Outcome.CHANGE_REQUEST:
            async with (
                self.sessions() as session,
                tenant_transaction(session, user_id=None, org_id=org),
            ):
                await session.execute(
                    text("UPDATE execution_tasks SET last_error = CAST(:e AS jsonb) WHERE id = :t"),
                    {"e": json.dumps({"change_request": result.change_request}), "t": ctx.task_id},
                )
            await self._outcome(
                org, ctx.task_id, AttemptOutcome("waiting", wait_reason="change_request")
            )
        elif result.outcome in {Outcome.INFRA, Outcome.BUDGET_DENIED}:
            await self._outcome(
                org,
                ctx.task_id,
                AttemptOutcome(
                    "infra", error_class=result.error_class, error={"message": result.error_message}
                ),
            )
        elif result.outcome is Outcome.FAILED:
            await self._failed(org, ctx, result)
        log.info(
            "executor.attempt_done", task=ctx.task_key, role=role, outcome=result.outcome.value
        )
        return None

    async def _failed(
        self,
        org: UUID,
        ctx: AttemptContext,
        result: AttemptResult,
        *,
        error: dict[str, Any] | None = None,
        fingerprint: str | None = None,
    ) -> None:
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
                retryable=error_class != "provider_refusal",
            ),
        )

    async def _ask(self, org: UUID, ctx: AttemptContext, result: AttemptResult) -> None:
        question = result.question or {}
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            await session.execute(
                text(
                    "INSERT INTO human_questions (id, organization_id, project_id, run_id, "
                    "task_id, agent_execution_id, question, options) "
                    "VALUES (:id, :org, :project, :run, :task, :exec, :q, CAST(:options AS jsonb))"
                ),
                {
                    "id": uuid7(),
                    "org": org,
                    "project": ctx.project_id,
                    "run": ctx.run_id,
                    "task": ctx.task_id,
                    "exec": ctx.execution_id,
                    "q": str(question.get("question") or "The agent needs your input.")[:4000],
                    "options": json.dumps(question.get("options") or []),
                },
            )
        await self._outcome(org, ctx.task_id, AttemptOutcome("waiting", wait_reason="human_input"))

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
        merged: str | None = worktree.base_commit if ctx.owned_paths else None
        diff = ""
        gates_passed: tuple[str, ...] = ()
        if self.gates is not None and ctx.gates:
            # The task's own gates run on the attempt commit before the merge (08 §A15.2 step 5).
            outcomes = await self.gates.run(
                organization_id=org,
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                task_id=ctx.task_id,
                gates=list(ctx.gates),
                workdir=worktree.path,
                commit_sha=commit or worktree.base_commit,
                attempt=ctx.attempt_no,
            )
            if any(o.status == "error" for o in outcomes):
                result.outcome, result.error_class = Outcome.INFRA, "sandbox_unavailable"
                result.error_message = "a gate hit an infrastructure error"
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
        if commit is not None:
            async with (
                self.sessions() as session,
                tenant_transaction(session, user_id=None, org_id=org),
            ):
                # The project's merge lock, held while git merges (08 §A15.2 step 6).
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                    {"k": f"merge:{ctx.project_id}"},
                )
                merge = await self.workspace.merge_attempt(
                    org, ctx.project_id, run_no=ctx.run_no, branch=worktree.branch, title=ctx.title
                )
            if not merge.merged:
                result.outcome, result.error_class = Outcome.FAILED, "tool_error"
                result.error_message = "merge conflict in " + ", ".join(merge.conflicts)
                await self._failed(org, ctx, result)
                return commit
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
        return commit

    async def _remember(
        self,
        org: UUID,
        ctx: AttemptContext,
        report: dict[str, Any],
        merged: str | None,
        gates_passed: tuple[str, ...],
    ) -> None:
        """Execution summary, decisions and role notes from the validated report (14 §5, §9)."""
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
        self, org: UUID, execution_id: UUID, result: AttemptResult, attempt_commit: str | None
    ) -> None:
        status = {
            Outcome.REPORTED: "reported",
            Outcome.NEEDS_HUMAN_INPUT: "needs_human_input",
            Outcome.CHANGE_REQUEST: "reported",
            Outcome.FAILED: "failed",
            Outcome.INFRA: "failed",
            Outcome.BUDGET_DENIED: "budget_denied",
            Outcome.CANCELLED: "cancelled",
        }[result.outcome]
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
                    WHERE agent_executions.id = :id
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
        executor = TaskExecutor(
            sessions=ctx.app_sessions,
            system_sessions=ctx.system_sessions,
            runtime=AgentRuntime(
                sessions=ctx.app_sessions,
                llm=gateway,
                workspace=workspace,
                playbooks=playbooks,
                sandboxes=ctx.services.get("sandboxes"),
                object_store=ctx.services.get("object_store"),
            ),
            workspace=workspace,
            gates=ctx.services.get("gates"),
        )
    await executor.execute(job.organization_id, run_id, task_id, attempt_no, infra_retry)


HANDLERS: dict[str, Handler] = {TASK_EXECUTE_JOB: task_execute}
