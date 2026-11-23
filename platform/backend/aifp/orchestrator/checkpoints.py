"""Checkpoints, final validation and the self-correction loop (08 §A15.4, §A16, §B5, §B6).

A plan checkpoint ``{name, after, gates}`` with gates is validated on the run-branch head once
every task in ``after`` is done; ``final`` once every task is done. State lives in
``execution_runs.summary["checkpoints"][name]``:

``pending → running → passed`` · ``running → debugging → pending`` (next cycle) · ``→ failed`` ·
``failed → superseded``.

A sprint's checkpoint that failed (its debugging cycles ran out) does not stop the build; when a
later checkpoint, or the final one, passes on the run branch that includes its code, the failed
one becomes ``superseded`` with ``by`` naming that checkpoint, and its known issue is resolved
(:func:`supersede`): the run's summary no longer shows an old failure the build has since
fixed. Only in a plan with a ``final`` checkpoint, which alone decides such a run.

- **The tick** (:func:`advance`) enqueues a ``gate_run`` job for a due checkpoint, one at a time
  per run in the plan's order (every checkpoint validates the run's one worktree: run at once,
  six sprint checkpoints shared its sandboxes and its files, and each one's end destroyed the
  others' sandboxes, while the host ran six copies of the same tests), turns a finished
  debugging task back into ``pending`` (or ``failed`` when the debugging task did not complete),
  and decides the run: a run whose final checkpoint has gates completes only after it ``passed``
  (08 §B6); any ``failed`` checkpoint fails the run with ``mandatory_gate_failed``.
- **The job** (:func:`gate_run`) first refreshes the project's summary and conventions in
  memory from the code index (:func:`aifp.orchestrator.remember.refresh_facts`) and commits the
  ``.ai-factory/`` projection on the run branch (14 §10, nothing when unchanged), runs the gates
  on the run worktree's head, then:

  - all ``pass``/``warn``: an immutable tag ``aif/cp/<run_no>/<name>`` and a ``project_versions``
    row (``integration``, or ``run_final`` for ``final``, which also fast-forwards ``main`` and
    sets the project's current version);
  - a mandatory gate ``not_run`` (no sandbox, no adapter, …): ``failed``: a pass is never
    claimed without evidence;
  - ``fail``: stop on the same failure fingerprint as the previous cycle (``stagnation``) or after
    :data:`MAX_DEBUG_CYCLES` debugging cycles (``iteration_limit``); otherwise insert a
    ``debugging`` task with the
    gate evidence and wait for it (08 §B5). It may change the files the evidence names and their
    neighbours in the code index (:mod:`aifp.orchestrator.grants`), or, when no file is named,
    the plan's owned paths;
  - ``error``: the job comes back later under the infrastructure policy, its delivery not
    counted (:func:`aifp.jobs.queue.defer`: 30 s doubling to 5 minutes, for up to an hour of
    such trouble in a row; then the checkpoint fails with the reason).

  Gates that already passed on the same commit at a checkpoint of the run, or on a commit of
  the run with the same tree (a merge commit that changes nothing), are not run again: their
  pass is stored for this checkpoint citing the same evidence
  (:func:`aifp.gates.runner.reusable`).

  The generated documentation (``docs/API.md``, ``docs/DATA_MODEL.md``,
  ``docs/RELEASE_NOTES.md``) is committed with the projection, before the gates. At the
  ``final`` checkpoint the release report is recorded after them, under the commit, for the
  export's ``delivery/`` folder (:mod:`aifp.orchestrator.release`, G-17).

  A failure (``fail`` or ``not_run``) opens a ``known_issue`` (``checkpoint:<name>``) in project
  memory; the checkpoint's next pass resolves it (14 §5), so later attempts see what is broken.
  A pass after debugging also keeps the pair as a ``learning``: the failure the last debugging
  task was made for (its fingerprint is in the task's ``spec.failure_fingerprint``) and what
  that task did (:func:`aifp.orchestrator.remember.checkpoint_fixed`).

A ``test`` run (13 §2.20) uses the same job to observe: its only checkpoint is ``final`` with the
chosen test gates, and the job writes no projection, tag, version or known issue and starts no
debugging; failing or missing gates fail the checkpoint, and with it the run.

Plans with gate-less checkpoints complete as before; the planner gives build plans default final
gates (``compile``, ``unit_tests``, ``backend_start``).
"""

from __future__ import annotations

import contextlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import memory, writers
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.events import service as events
from aifp.gates import webaudit
from aifp.gates.runner import GateOutcome, GateRunner, reusable
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError, TransientInfraError
from aifp.knowledge import service as knowledge_service
from aifp.orchestrator import projection, release, remember
from aifp.orchestrator.fingerprint import error_fingerprint
from aifp.orchestrator.grants import debug_grants
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.service import emit_run, wake
from aifp.orchestrator.states import SATISFIED_TASK, TERMINAL_TASK
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)
CHECKPOINT_JOB = "gate_run"
# 00 §3.5 set three; a large build fixes more at its checkpoints, and the same failure twice
# (stagnation) still stops the loop at once.
MAX_DEBUG_CYCLES = 5
# Gates whose failures become warnings after SOFT_STORY_CYCLES debugging cycles: the stories'
# browser tests (aifp.gates.e2e), which are written by an agent and can be wrong themselves.
SOFT_GATES = frozenset({"e2e_tests"})
SOFT_STORY_CYCLES = 2
# The browser audit (aifp.gates.webaudit): a checkpoint never counts it as missing when it could
# not run (no web app, no browser), and at a build's checkpoints it never blocks: what it finds is
# listed for review on the Delivery page. A test run that asks for it (POST /tests/run, which only
# observes) blocks on the accessibility impacts the worker is configured to block on.
OPTIONAL_GATES = frozenset(webaudit.GATES)
# The security gate at a build's or a feature's checkpoint: a credential or unsafe code in the
# tree blocks, and an advisory against a dependency is a warning listed for review. A new
# advisory against a package of the starter kit would otherwise fail every build until the kit
# is updated, and no task of the build can install another version. A modernize run that asked
# for the dependency check, and a test run, keep the gate's own verdict.
ADVISORY_AUDIT_KINDS = frozenset({"build", "feature"})
AUDIT_SOURCE = "dependency_audit"
DEFAULT_FINAL_GATES = ("compile", "unit_tests", "backend_start")
CHECKPOINT_INFRA_WAITS_S = (30.0,)  # in-delivery retries of a gate with infrastructure trouble


def coverage_enforced(run: ExecutionRun) -> bool:
    """Whether ``requirements_coverage`` may fail a checkpoint of this run.

    Always, except on an extend feature whose untouched code's test suites did not run at the
    baseline: there the platform cannot run the tests that would verify the stories, so their
    coverage is reported (built by the run's tasks, verified by no test) and never fails a
    delivery on a check the platform cannot make; and a story list with nothing coverage judges
    (constraints only) is not a missing gate. Found building full-stack-fastapi-template, whose
    backend tests the gates could not run."""
    if not (run.params or {}).get("extend"):
        return True
    baseline = ((run.summary or {}).get("baseline") or {}).get("gates") or {}
    return baseline.get("regression_tests") == "pass"


def story_verification(outcomes: list[Any]) -> dict[str, Any] | None:
    """What the checkpoint's browser tests proved, story by story; None when the checkpoint has
    no such gate. A story is ``verified`` when every test of it passed on a clean screen at this
    commit, and ``failing`` otherwise, also when the gate's failure was turned into a warning so
    the build could end: built is not verified. ``not_run`` says why nothing was proved."""
    outcome = next((o for o in outcomes if o.gate_type == "e2e_tests"), None)
    if outcome is None:
        return None
    metrics = outcome.metrics or {}
    stories = [str(s) for s in metrics.get("stories") or []]
    failing = [str(s) for s in metrics.get("failing_stories") or []]
    proof: dict[str, Any] = {
        "verified": [s for s in stories if s not in failing],
        "failing": failing,
    }
    if not stories:
        proof["not_run"] = str(outcome.reason or "no story test ran")[:300]
    return proof


def soften_audit(outcome: Any) -> bool:
    """Turn a failed ``security`` outcome whose blockers are all dependency advisories into a
    warning that lists them; True when it did. Any other blocker keeps the failure."""
    if outcome.gate_type != "security" or outcome.status != "fail" or not outcome.blockers:
        return False
    if any(b.get("source") != AUDIT_SOURCE for b in outcome.blockers):
        return False
    outcome.status = "warn"
    outcome.reason = (
        f"{len(outcome.blockers)} dependency advisory(ies) of high or critical severity; "
        "listed for review"
    )
    return True


def gated_checkpoints(run: ExecutionRun) -> list[dict[str, Any]]:
    return [c for c in (run.plan or {}).get("checkpoints", []) if c.get("gates")]


def supersede(run: ExecutionRun, states: dict[str, dict[str, Any]], passed: str) -> list[str]:
    """Mark the ``failed`` checkpoints before ``passed`` (in the plan's order; every other one
    when ``passed`` is ``final``) as ``superseded`` by it; returns their names. Nothing in a plan
    without a final checkpoint, where any failed checkpoint decides the run."""
    order = [c["name"] for c in gated_checkpoints(run)]
    if "final" not in order:
        return []
    earlier = (
        [n for n in order if n != "final"]
        if passed == "final"
        else order[: order.index(passed)]
        if passed in order
        else []
    )
    marked = []
    for name in earlier:
        state = states.get(name)
        if name != "final" and state is not None and state.get("status") == "failed":
            state.update(status="superseded", by=passed)
            marked.append(name)
    return marked


def _states(run: ExecutionRun) -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in ((run.summary or {}).get("checkpoints") or {}).items()}


def _save(run: ExecutionRun, states: dict[str, dict[str, Any]]) -> None:
    run.summary = {**(run.summary or {}), "checkpoints": states}


async def advance(
    session: AsyncSession, run: ExecutionRun, tasks: list[ExecutionTask], outcome: str
) -> str | None:
    """Move checkpoints along. Returns ``completed``/``failed``/``wait`` to override the plain
    outcome, or None when the plan has no gated checkpoints that matter now."""
    # A plan run only proposes a graph: nothing is built, so there is nothing to validate. Its
    # stored checkpoints (gates included) carry over to the build run made from it.
    checkpoints = gated_checkpoints(run) if run.kind != "plan" else []
    if not checkpoints:
        return None
    by_key = {t.task_key: t for t in tasks}
    states = _states(run)
    changed = False
    # 08 §A14: a gate job whose deliveries ran out fails its checkpoint; no pass without evidence.
    running = {
        f"{run.id}:{name}:{s['cycle']}": name
        for name, s in states.items()
        if s["status"] == "running"
    }
    for key, job in (
        await queue.dead_jobs(session, job_type=CHECKPOINT_JOB, keys=list(running))
    ).items():
        states[running[key]].update(
            status="failed", reason=f"the gate job stopped: {job.describe()}"
        )
        changed = True
    # One checkpoint's gates at a time: the others that are due wait their turn as pending. A
    # plan without a final checkpoint does not wait for its checkpoints to end the run, so its
    # due checkpoints all start at once, as before.
    has_final = any(c["name"] == "final" for c in checkpoints)
    busy = has_final and any(s.get("status") == "running" for s in states.values())
    for checkpoint in checkpoints:
        name = checkpoint["name"]
        state = states.setdefault(name, {"status": "pending", "cycle": 0})
        if state["status"] == "debugging":
            debug = by_key.get(state.get("debug_task", ""))
            if debug is not None and debug.status in TERMINAL_TASK:
                if debug.status in {"completed", "failed"}:
                    # A debugging task that ran out of attempts may still have fixed part of it:
                    # the gates run again, and the same failure again (stagnation) or the cycle
                    # limit ends the loop, not one task.
                    state["status"] = "pending"
                    if debug.status == "failed":
                        state["last_debug"] = "failed"
                else:
                    state.update(status="failed", reason=f"debugging task {debug.status}")
                changed = True
        if state["status"] == "pending":
            if name == "final":
                # Not while a sprint's checkpoint is still validating or being fixed: both would
                # work in the run's worktree, and a fix after the final tag would go unchecked.
                due = outcome == "completed" and not any(
                    s.get("status") in {"running", "debugging"}
                    for n, s in states.items()
                    if n != "final"
                )
            else:
                after = [by_key[k] for k in checkpoint.get("after", []) if k in by_key]
                due = bool(after) and all(t.status in SATISFIED_TASK for t in after)
            if due and not busy:
                busy = has_final
                await queue.enqueue(
                    session,
                    job_type=CHECKPOINT_JOB,
                    payload={"run_id": str(run.id), "checkpoint": name, "cycle": state["cycle"]},
                    organization_id=run.organization_id,
                    queue="gates",
                    dedupe_key=f"{run.id}:{name}:{state['cycle']}",
                    priority=80,
                )
                state["status"] = "running"
                changed = True
                await emit_run(session, run, "gate.started", checkpoint=name, cycle=state["cycle"])
    if changed:
        _save(run, states)
    # A checkpoint before the final one (a sprint's) that stays failing does not stop the build:
    # the final checkpoint checks everything again, with its own debugging cycles. Without a
    # final checkpoint, any failed one decides.
    deciding = {"final"} if has_final else set(states)
    if any(s["status"] == "failed" for n, s in states.items() if n in deciding):
        return "failed"
    if outcome == "completed" and has_final:
        return "completed" if states.get("final", {}).get("status") == "passed" else "wait"
    return None


async def _version(
    session: AsyncSession,
    run: ExecutionRun,
    *,
    kind: str,
    tag: str,
    commit: str,
    label: str,
    gate_summary: dict[str, str],
) -> UUID:
    existing = await session.scalar(
        text("SELECT id FROM project_versions WHERE project_id = :p AND git_ref = :r"),
        {"p": run.project_id, "r": tag},
    )
    if isinstance(existing, UUID):
        return existing
    number = await session.scalar(
        text("SELECT COALESCE(max(version_no), 0) + 1 FROM project_versions WHERE project_id = :p"),
        {"p": run.project_id},
    )
    version_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
            "git_ref, commit_sha, run_id, label, gate_summary, memory_snapshot) VALUES (:id, "
            ":org, :project, :no, :kind, :ref, :sha, :run, :label, CAST(:gates AS jsonb), "
            "CAST(:memory AS jsonb))"
        ),
        {
            "id": version_id,
            "org": run.organization_id,
            "project": run.project_id,
            "no": int(number or 1),
            "kind": kind,
            "ref": tag,
            "sha": commit,
            "run": run.id,
            "label": label,
            "gates": json.dumps(gate_summary),
            # The memory versions in effect at this commit (14 §11).
            "memory": json.dumps(await memory.snapshot(session, run.project_id)),
        },
    )
    await events.emit(
        session,
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        type="project.checkpoint_created",
        data={"version_id": str(version_id), "tag": tag, "commit": commit, "kind": kind},
    )
    return version_id


def _debug_task(
    run: ExecutionRun,
    name: str,
    cycle: int,
    failed: list[GateOutcome],
    owned: list[str],
    named: list[str],
) -> ExecutionTask:
    lines = [
        f"Checkpoint '{name}' failed on the run branch. Find the root cause and make the "
        "smallest fix so these gates pass:"
    ]
    for outcome in failed:
        for blocker in outcome.blockers[:10]:
            lines.append(f"- [{outcome.gate_type}] {blocker.get('summary', '')}")
            if blocker.get("excerpt"):
                lines.append("  " + str(blocker["excerpt"])[-600:].replace("\n", "\n  "))
    if named:
        lines.append("The evidence names: " + ", ".join(named[:20]))
    if any(o.gate_type == "e2e_tests" for o in failed):
        # The debugger used to fix a story it could not run; e2e.run runs it as the gate does.
        lines.append(
            "Reproduce each failing end-to-end test with e2e.run (its file and test name) before "
            "changing code, and run it again to confirm the fix."
        )
    return ExecutionTask(
        id=uuid7(),
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        task_key=f"debug-{name}-{cycle}",
        role="debugging",
        task_type="debug_failure",
        inserted_cause="debug",
        title=f"Fix the failing {', '.join(o.gate_type for o in failed)} gate at {name}"[:160],
        spec={
            "goal": "\n".join(lines)[:8000],
            "gate_results": [o.result_v2() for o in failed],
            "suspected_paths": named,
            "seq": 100_000 + cycle,
        },
        requirement_keys=[],
        owned_paths=owned,
        read_paths=[],
        gates=[o.gate_type for o in failed],
        priority=95,
        critical_path=1,
        is_mandatory=False,  # its checkpoint decides; a failed one never blocks the run
        status="pending",
    )


async def gate_run(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "gate_run jobs are organization-scoped"
        raise PermanentJobError(msg)
    org = job.organization_id
    run_id = UUID(str(job.payload["run_id"]))
    name = str(job.payload["checkpoint"])
    cycle = int(job.payload.get("cycle", 0))
    gates: GateRunner | None = ctx.services.get("gates")
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    if gates is None or workspace is None:
        msg = "this worker has no gate runner or workspace"
        raise PermanentJobError(msg)

    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        if run is None:
            return
        checkpoint = next((c for c in gated_checkpoints(run) if c["name"] == name), None)
        state = _states(run).get(name, {})
        base = int(state.get("cycle_base", 0))  # cycles since the run was (last) continued
        if checkpoint is None or state.get("status") != "running" or state.get("cycle") != cycle:
            log.info("checkpoint.stale_job", run_id=str(run_id), checkpoint=name)
            return
        project_id, run_no = run.project_id, run.run_no
        owned = sorted(
            {p for t in (run.plan or {}).get("tasks", []) for p in t.get("owned_paths", [])}
        )
        # A test run (13 §2.20) only observes: it writes nothing, tags nothing and fixes nothing.
        observing = run.kind == "test"
        enforced = coverage_enforced(run)
        extend = bool((run.params or {}).get("extend"))
        run_kind = run.kind
        if not observing:
            await remember.refresh_facts(session, workspace, run)  # before they are projected
        context = None if observing else await projection.gather(session, run)

    if context is not None:
        # `.ai-factory/` is projected before the gates, so the validated commit is the tagged one.
        await projection.write(ctx.app_sessions, workspace, org, run, context)
    # The generated documentation, in the commit the gates validate (G-17). At every checkpoint,
    # as the projection: checkpoints that come due together then still validate one head, and
    # the final one reuses what the last sprint's proved on it.
    generated = (
        await release.write_documents(ctx.app_sessions, workspace, org, run_id)
        if context is not None
        else None
    )
    head = await workspace.ensure_run_branch(org, project_id, run_no)
    # Results are bound to the commit's tree as well (G-18): a merge commit with the same files
    # as a validated commit reuses its results.
    tree = await workspace.tree_of(workspace.run_worktree(org, project_id, run_no), head)
    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        # Gates that passed on this commit or tree at a checkpoint of the run stand (evidence
        # cited).
        reuse = await reusable(session, run_id, head, checkpoint["gates"], tree)
    # A gate that hit infrastructure trouble runs again once within this delivery; still
    # failing, the job comes back later (below).
    outcomes = await gates.run_settled(
        waits=CHECKPOINT_INFRA_WAITS_S,
        organization_id=org,
        project_id=project_id,
        run_id=run_id,
        task_id=None,
        gates=list(checkpoint["gates"]),
        workdir=workspace.run_worktree(org, project_id, run_no),
        commit_sha=head,
        scope="final" if name == "final" else "checkpoint",
        attempt=cycle + 1,
        checkpoint_name=None if name == "final" else name,
        advisory=frozenset() if observing else OPTIONAL_GATES,
        reuse=reuse,
        tree_sha=tree,
    )
    errors = [o for o in outcomes if o.status == "error"]
    if errors:
        reasons = "; ".join(f"{o.gate_type}: {o.reason or 'error'}" for o in errors)
        msg = f"checkpoint {name}: a gate hit an infrastructure error ({reasons})"[:1000]
        # 08 §B3 rule 4: the job comes back later, its delivery not counted, for up to an hour
        # of such trouble in a row (aifp.jobs.queue.defer); a failing gate still decides.
        raise TransientInfraError(msg)
    if not enforced:
        for o in outcomes:
            if o.gate_type == "requirements_coverage" and o.status == "fail":
                o.status = "warn"
                o.reason = (
                    "the stories are built by the run's tasks, but the platform ran no tests of "
                    "this application that verify them: coverage is reported, not enforced"
                )
    if run_kind in ADVISORY_AUDIT_KINDS:
        for o in outcomes:
            if soften_audit(o):
                log.info("checkpoint.audit_listed", run=str(run_id), checkpoint=name)
    failed = [o for o in outcomes if o.status == "fail"]
    not_run = [
        o
        for o in outcomes
        if o.status == "not_run"
        and o.gate_type not in OPTIONAL_GATES
        and not (extend and o.gate_type == "requirements_coverage")
    ]
    if (
        failed
        and not observing
        and cycle - base >= SOFT_STORY_CYCLES
        and all(o.gate_type in SOFT_GATES for o in failed)
    ):
        # Only the stories in a browser still fail, after their debugging cycles. Their tests are
        # written by an agent and can be wrong themselves (a loose locator, data created after
        # the page loaded): the build is done, and what is left is a warning a person reads on
        # the Delivery page, not a delivery that never ends.
        for o in failed:
            o.status = "warn"
            o.reason = (
                f"{o.metrics.get('failed', len(o.blockers))} story test(s) still failing after "
                f"{cycle} debugging cycles; listed for review"
            )
        failed = []
    summary: dict[str, str] = {o.gate_type: o.status for o in outcomes}
    tag = f"aif/cp/{run_no}/{name}"
    main_sha: str | None = None
    # The release report of this check, whatever its result: stored under the commit (G-17).
    report = (
        await release.record(
            ctx.app_sessions,
            workspace,
            ctx.services.get("object_store"),
            org,
            run_id,
            head=head,
            outcomes=outcomes,
            passed=not failed and not not_run,
            story_proof=story_verification(outcomes),
            generated=generated,
        )
        if name == "final" and not observing
        else None
    )
    if not failed and not not_run and not observing:
        # An earlier attempt of this job may have tagged it already; tags are immutable.
        with contextlib.suppress(WorkspaceError):
            await workspace.tag(org, project_id, tag, head, f"Run {run_no} checkpoint {name}")
        if name == "final":
            try:
                main_sha = await workspace.fast_forward_main(org, project_id, run_no)
            except WorkspaceError as exc:
                log.warning(
                    "checkpoint.main_not_fast_forwarded", run_id=str(run_id), detail=str(exc)
                )

    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(
            select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
        )
        if run is None:
            return
        states = _states(run)
        state = states.get(name, {})
        if state.get("status") != "running" or state.get("cycle") != cycle:
            return
        state["gates"] = summary
        state["commit"] = head
        if report is not None:
            state["release"] = {
                "verdict": report["verdict"]["status"],
                "open_items": len(report["verdict"]["open_items"]),
            }
        if (proof := story_verification(outcomes)) is not None:
            state["stories"] = proof
        if observing:
            if failed or not_run:
                parts = [f"{o.gate_type}: {o.reason or o.status}" for o in (*failed, *not_run)]
                state.update(status="failed", reason="; ".join(parts)[:500])
            else:
                state["status"] = "passed"
            states[name] = state
            _save(run, states)
            await emit_run(
                session,
                run,
                "gate.completed",
                checkpoint=name,
                cycle=cycle,
                status=state["status"],
                gates=summary,
            )
            await wake(session, run.id)
            return
        await writers.lock(session, run.project_id)  # known issues (14 §5)
        issue = writers.IssueScope(run.organization_id, run.project_id, name, run_no)
        if not failed and not not_run:
            final = name == "final"
            await writers.resolve_issue(session, issue, commit=head)  # before the snapshot
            await remember.checkpoint_fixed(session, run, state)  # what fixed it, if it failed
            version = await _version(
                session,
                run,
                kind="run_final" if final else "integration",
                tag=tag,
                commit=head,
                label=f"Run {run_no} {name}",
                gate_summary=summary,
            )
            state.update(status="passed", version_id=str(version))
            # An earlier checkpoint that failed is fixed in this commit, which passed.
            for name_before in supersede(run, states, name):
                await writers.resolve_issue(
                    session,
                    writers.IssueScope(run.organization_id, run.project_id, name_before, run_no),
                    commit=head,
                )
            if final:
                run.checkpoint_end_id = version
                await session.execute(
                    text("UPDATE projects SET current_version_id = :v WHERE id = :p"),
                    {"v": version, "p": run.project_id},
                )
                state["main"] = main_sha
                mode = await session.scalar(
                    text("SELECT mode FROM projects WHERE id = :p"), {"p": run.project_id}
                )
                if mode == "extend":
                    # The next feature starts from this version: its knowledge base, built now
                    # with what changed since the last one (17 §4, E3).
                    await knowledge_service.request(
                        session, run.organization_id, run.project_id, head
                    )
        elif not_run and not failed:
            reasons = "; ".join(f"{o.gate_type}: {o.reason}" for o in not_run)
            state.update(status="failed", reason=f"mandatory gates not run ({reasons})")
            await writers.open_issue(
                session, issue, summary=state["reason"], gates=summary, commit=head
            )
        else:
            blockers = [b.get("summary", "") for o in failed for b in o.blockers]
            await writers.open_issue(
                session,
                issue,
                summary=f"checkpoint {name} failed: {', '.join(o.gate_type for o in failed)}",
                gates=summary,
                blockers=blockers,
                commit=head,
            )
            fingerprint = error_fingerprint(
                "checkpoint_failed",
                blockers[0] if blockers else failed[0].gate_type,
                gate_type=",".join(o.gate_type for o in failed),
                failing_tests=[
                    b["test_id"] for o in failed for b in o.blockers if b.get("test_id")
                ],
            )
            if fingerprint == state.get("fingerprint"):
                state.update(status="failed", reason="stagnation: the same failure again")
            elif cycle - int(state.get("cycle_base", 0)) >= MAX_DEBUG_CYCLES:
                state.update(
                    status="failed", reason=f"still failing after {cycle} debugging cycles"
                )
            else:
                grants, named = await debug_grants(
                    session,
                    workspace,
                    org_id=org,
                    project_id=project_id,
                    run_no=run_no,
                    head=head,
                    failed=failed,
                    owned=owned,
                )
                task = _debug_task(run, name, cycle + 1, failed, grants, named)
                # The task that fixes this failure is shown what fixed the same one before.
                task.spec = {**task.spec, "failure_fingerprint": fingerprint}
                session.add(task)
                await session.flush()
                await events.emit(
                    session,
                    organization_id=run.organization_id,
                    project_id=run.project_id,
                    run_id=run.id,
                    task_id=task.id,
                    type="task.created",
                    data={
                        "task_id": str(task.id),
                        "key": task.task_key,
                        "role": task.role,
                        "cause": "debug",
                    },
                )
                state.update(
                    status="debugging",
                    cycle=cycle + 1,
                    fingerprint=fingerprint,
                    debug_task=task.task_key,
                )
        states[name] = state
        _save(run, states)
        await emit_run(
            session,
            run,
            "gate.completed",
            checkpoint=name,
            cycle=cycle,
            status=state["status"],
            gates=summary,
        )
        await wake(session, run.id)


HANDLERS: dict[str, Handler] = {CHECKPOINT_JOB: gate_run}
