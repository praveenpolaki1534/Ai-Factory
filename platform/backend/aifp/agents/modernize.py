"""A ``modernize`` run (15 Part B, 04 §14.2; P6): improve an existing codebase without losing
what it does.

1. **Baseline** (15 §14), before the planner: the run branch starts at the project's current
   commit, the untouched code, and the gate runner records what it passes there: compile,
   migrations, start, runtime, the frontend's dev server and build, and every test suite
   (``regression_tests`` with ``baseline=True``: the results become the reference, failing
   tests included as known failures). The results go to the run's gate results under the
   checkpoint ``baseline`` and, summarised, to ``run.summary["baseline"]``. Code without a stack
   the platform can build and test in a sandbox fails planning with the reason: the untouched
   code could not be measured, so nothing could prove the changes preserve it.
2. **Plan**: the LLM planner gets the operations the user chose, with the rules of each (15 §16),
   the baseline and the existing files. Like a feature run, the plan starts with an impact
   analysis that every implementation task follows (V10).
3. **Gates** (:func:`with_gate_policy`): the modernized code must pass what the untouched code
   passed, plus ``regression_tests`` (15 §18) whenever there are tests (the untouched code had a
   suite, or the plan writes tests): every test that passed still passes, none is removed or
   skipped, and new tests pass. Test gates the planner put on tasks and checkpoints run as
   ``regression_tests``, so known failures never block the run. A gate the untouched code
   failed is not required at the end, unless an operation is there to fix it (``security``).
4. The plan waits for approval by default (08 §A12); the approval shows the operations and the
   baseline.
5. **Change report** (15 §20): when a modernize or feature run completes or fails, the tick
   queues a ``change_report`` job (:func:`write_change_report`) that stores the report built by
   :mod:`aifp.migration.change_report` once, as a ``change_report`` artifact.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.adapters import detect, frontend
from aifp.agents import analysis as analysis_run
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.gates.runner import BASELINE_CHECKPOINT, GateOutcome, GateRunner
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.migration import change_report
from aifp.migration.operations import LABELS as LABELS
from aifp.migration.operations import OPERATIONS as OPERATIONS
from aifp.migration.operations import Operation as Operation
from aifp.orchestrator import service
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import ValidatedPlan
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)

# The allowlist of 13 §2.17 and the names people read live with the migration engine
# (aifp.migration.operations, re-exported above); what each operation asks of the plan (15 §16)
# is here.
RULES: dict[str, str] = {
    "code_refactoring": (
        "refactor the hotspots: long functions, duplicated code, unclear names, dead code, "
        "missing types. Behaviour stays exactly the same; where tests are thin, plan a "
        "`generate_tests` task that locks the behaviour first. Patch files, never rewrite a "
        "module wholesale."
    ),
    "framework_upgrade": (
        "upgrade the framework one major version at a time, never skipping one, following its "
        "official upgrade guide, and adapt the code to the new APIs. One task per manifest "
        "(task_type `scaffold`; role backend_dev for requirements.txt or pyproject.toml, "
        "frontend_dev for package.json) changes the versions, and every other task depends on it."
    ),
    "dependency_upgrade": (
        "upgrade the dependencies: one task per manifest (task_type `scaffold`; role backend_dev "
        "for requirements.txt or pyproject.toml, frontend_dev for package.json) changes the "
        "versions, and every other task depends on it. Then adapt the code where an upgrade "
        "changed an API."
    ),
    "performance_optimization": (
        "find and fix the slow paths: N+1 queries, missing indexes, repeated work, missing "
        "caching. Responses stay the same."
    ),
    "ui_modernization": (
        "modernize the screens: a consistent design system (tokens and shared components), "
        "responsive layouts, accessible markup, loading, empty and error states. Every route, "
        "screen, field and action stays."
    ),
    "backend_modernization": (
        "layer the backend (routes, services, data access), add type hints, consistent "
        "validation and error handling. The API contract stays the same: paths, methods, "
        "status codes and response shapes."
    ),
    "database_optimization": (
        "add the missing indexes and constraints with reversible migrations (role database). "
        "Nothing destructive: no dropped table or column, no data loss."
    ),
    "security_improvements": (
        "fix security weaknesses: input validation, authentication and authorization checks, "
        "secrets in code (move them to environment variables and list them in "
        "`.env.example`), CORS and security headers, vulnerable dependencies. The `security` "
        "gate runs at the end."
    ),
    "architecture_improvements": (
        "improve module boundaries and dependency direction step by step, never in one big "
        "restructure; public interfaces stay stable."
    ),
    "add_features": (
        "add the features the user's notes and documents describe, following the code's "
        "existing conventions, each with tests."
    ),
    "implement_missing": (
        "implement what the user's notes and documents describe that the code lacks; the "
        "impact analysis lists each gap first."
    ),
    "improve_testing": (
        "add tests: characterization tests of today's behaviour first, then unit tests of the "
        "untested modules (role testing, task_type `generate_tests`). No production code "
        "changes except small seams that make code testable."
    ),
    "generate_docs": (
        "write the missing documentation (role documentation, task_type `generate_docs`): a "
        "README with setup, run and test commands, an API reference from the routes, and an "
        "architecture overview under `docs/`."
    ),
}
# Operations whose result the `security` gate checks at the end, even where the untouched code
# failed it: fixing what it finds is their point (15 §16 rows 2, 3 and 8).
SECURITY_OPERATIONS = frozenset(
    {"security_improvements", "dependency_upgrade", "framework_upgrade"}
)
# What the baseline records (15 §14). `install` is added by the gate runner where a sandbox can
# reach package registries.
BASELINE_GATES = (
    "compile",
    "db_migration",
    "backend_start",
    "runtime",
    "frontend_start",
    "build",
    "regression_tests",
)
KEPT_GATES = ("compile", "db_migration", "backend_start", "runtime", "frontend_start", "build")
TEST_GATES = frozenset({"unit_tests", "api_tests", "integration_tests"})
MAX_KNOWN_LISTED = 15
MAX_NOTES = 20_000


def needs_baseline(kind: str | None, params: dict[str, Any] | None) -> bool:
    """Whether a run records the untouched code's baseline before planning and is held to it:
    every modernize run, and a feature run started with ``regression.require_baseline_pass``
    (always on an ``extend`` project, 17 §5.2)."""
    if kind == "modernize":
        return True
    return kind == "feature" and bool(((params or {}).get("regression") or {}).get("baseline"))


# What a plan held to a baseline must keep (shared by modernize and baselined feature runs).
BASELINE_RULES = (
    "- The platform recorded the untouched code's results (below). At the end every test "
    "that passed must still pass, no test may be deleted, renamed or skipped, and every new "
    "test must pass. Tests that already failed are known failures: leave them unless the "
    "request is about them.",
    "- Use the gate `regression_tests` (not `unit_tests`) on tasks that change code or "
    "tests: it runs every suite and compares it with the recorded results.",
)


def baseline_lines(baseline: dict[str, Any] | None, operations: Sequence[str]) -> list[str]:
    """The untouched code's recorded results for the planner's brief; empty before they are."""
    if not baseline:
        return []
    commit = str(baseline.get("commit_sha") or "")[:12]
    kept = [g for g in final_gates(baseline, list(operations)) if g != "regression_tests"]
    return [
        "",
        f"Results of the untouched code (commit {commit}), recorded before planning:",
        f"- gates: {_gate_line(baseline)}",
        f"- tests: {_tests_line(baseline)}",
        "- the final checkpoint runs what the untouched code passed: "
        + (", ".join(kept) or "no gate")
        + "; and `regression_tests` whenever the code has tests",
    ]


def request_text(operations: Sequence[str], notes: str | None) -> str:
    """The run's request (``params.prompt``): what to improve, then the user's notes."""
    labels = ", ".join(LABELS[o].lower() for o in operations)
    text = f"Modernize this existing codebase: {labels}."
    if notes and notes.strip():
        text += "\n\n" + notes.strip()[:MAX_NOTES]
    return text


def _gate_line(baseline: dict[str, Any]) -> str:
    statuses: dict[str, str] = baseline.get("gates") or {}
    reasons: dict[str, str] = baseline.get("reasons") or {}
    parts = []
    for gate, status in statuses.items():
        if gate == "regression_tests":
            continue
        text = status.replace("_", " ")
        if status != "pass" and reasons.get(gate):
            text += f" ({reasons[gate][:160]})"
        parts.append(f"{gate}: {text}")
    return "; ".join(parts) or "no gate could run"


def _tests_line(baseline: dict[str, Any]) -> str:
    tests: dict[str, Any] = baseline.get("tests") or {}
    suites: dict[str, dict[str, int]] = tests.get("suites") or {}
    total = int(tests.get("total") or 0)
    if not total:
        line = "no tests"
    else:
        per_suite = ", ".join(f"{name} {c.get('total', 0)}" for name, c in suites.items())
        failed = int(tests.get("failed") or 0)
        line = f"{total} ({per_suite}): {int(tests.get('passed') or 0)} pass, {failed} fail"
        known: list[str] = tests.get("known") or []
        if known:
            listed = ", ".join(known[:MAX_KNOWN_LISTED])
            more = (
                f" and {len(known) - MAX_KNOWN_LISTED} more"
                if len(known) > MAX_KNOWN_LISTED
                else ""
            )
            line += f" (known failures: {listed}{more})"
    for name, reason in (tests.get("unavailable") or {}).items():
        line += f"; the {name} suite did not run: {str(reason)[:160]}"
    return line


def brief_text(params: dict[str, Any], baseline: dict[str, Any] | None) -> str:
    """The planner's brief for a modernize run: the operations with their rules, the scope, the
    baseline and the rules every modernization plan follows."""
    operations = [o for o in params.get("operations") or [] if o in RULES]
    options: dict[str, Any] = params.get("options") or {}
    lines = ["This run modernizes an existing, working codebase (listed below). Operations:"]
    for op in operations:
        rule = RULES[op]
        if op == "framework_upgrade" and (options.get("framework_upgrade") or {}).get("target"):
            rule += f" Target: {options['framework_upgrade']['target']}."
        if op == "dependency_upgrade":
            allow = bool((options.get("dependency_upgrade") or {}).get("allow_major"))
            rule += (
                " Major versions may be crossed, one at a time."
                if allow
                else " Stay within the current major versions: minor and patch upgrades only."
            )
        if op == "improve_testing":
            target = (options.get("improve_testing") or {}).get("target_line_coverage_pct")
            if target:
                rule += f" Aim for {int(target)}% line coverage."
        lines.append(f"- {LABELS[op]}: {rule}")
    scope = [str(p) for p in params.get("scope_paths") or []]
    if scope:
        lines += ["", "Only these paths may change (new files included): " + ", ".join(scope)]
    lines += [
        "",
        "Rules for a modernization plan:",
        "- Start with one `impact_analysis` task (role architect) that reads the code the "
        "operations touch and writes `docs/architecture/impact-modernization.md`: what changes, "
        "what must not, and the risks. Every implementation task depends on it.",
        "- Preserve every feature: no endpoint, screen, field or behaviour is removed unless the "
        "request asks for it. Public API paths, methods, status codes and response shapes stay "
        "the same.",
        "- Change only what the operations need. A task owns only the paths it changes or adds; "
        "never scaffold a new project.",
        *BASELINE_RULES,
        "- End with a `generate_docs` task (role documentation) that writes "
        "`docs/MODERNIZATION.md`: what changed for each operation and why, and how to run and "
        "test the project.",
    ]
    lines += baseline_lines(baseline, operations)
    return "\n".join(lines)


def final_gates(
    baseline: dict[str, Any], operations: list[str], *, writes_tests: bool = False
) -> tuple[str, ...]:
    """The final checkpoint of a modernize run: the gates the untouched code passed, ``security``
    when an operation is about it and the stack has a scanner, and ``regression_tests`` whenever
    there are tests to run: the untouched code had a suite, or the plan writes tests. (Code
    without any suite gives the gate nothing to run, and a gate that does not run fails a
    checkpoint.)"""
    statuses: dict[str, str] = baseline.get("gates") or {}
    gates = [g for g in KEPT_GATES if statuses.get(g) in {"pass", "warn"}]
    security = statuses.get("security")
    if security in {"pass", "warn"} or (
        security == "fail" and SECURITY_OPERATIONS.intersection(operations)
    ):
        gates.append("security")
    if (
        statuses.get("regression_tests") in {"pass", "warn"}
        or writes_tests
        or "improve_testing" in operations
    ):
        gates.append("regression_tests")
    return tuple(gates)


def with_gate_policy(plan: ValidatedPlan, run: ExecutionRun) -> ValidatedPlan:
    """The modernize gates (module docstring, step 3) on every task and checkpoint."""
    baseline: dict[str, Any] = (run.summary or {}).get("baseline") or {}
    operations = [str(o) for o in run.params.get("operations") or []]
    writes_tests = any(
        t.task_type == "generate_tests"
        or TEST_GATES.union({"regression_tests"}).intersection(t.gates)
        for t in plan.tasks
    )
    final = final_gates(baseline, operations, writes_tests=writes_tests)
    if run.params.get("extend"):
        # An extend project's change is also held to the extend rules (17 §5.3, E4), and its
        # stories get their coverage: built by the run's tasks, verified by tests. Without it they
        # stayed "not implemented" after a completed run (found building
        # full-stack-fastapi-template). Whether coverage blocks: checkpoints.coverage_enforced.
        final = (*final, "requirements_coverage", "extend_rules")
    # Tasks that write tests check them with the regression gate even when the final checkpoint
    # has nothing to compare (code without tests). The extend rules and the coverage are the
    # whole run's, never a task's.
    allowed = frozenset(final) - {"extend_rules", "requirements_coverage"} | {
        "install",
        "code_review",
        "regression_tests",
    }

    def mapped(gates: tuple[str, ...]) -> tuple[str, ...]:
        out: list[str] = []
        for gate in gates:
            name = "regression_tests" if gate in TEST_GATES else gate
            if name in allowed and name not in out:
                out.append(name)
        return tuple(out)

    tasks = tuple(t.model_copy(update={"gates": mapped(t.gates)}) for t in plan.tasks)
    checkpoints = tuple(
        c.model_copy(update={"gates": final if c.name == "final" else mapped(c.gates)})
        for c in plan.checkpoints
    )
    label = "Modernize" if run.kind == "modernize" else "Feature with baseline"
    note = (
        f"{label}: the final checkpoint runs what the untouched code passed and the regression "
        f"check ({', '.join(final)}); test gates run as regression_tests."
    )
    return replace(plan, tasks=tasks, checkpoints=checkpoints, notes=(*plan.notes, note))


# What code the platform cannot build or test yet looks like, for the reason planning fails.
_LOOKS_LIKE = (
    ("composer.json", "PHP without Laravel", None),
    # ASP.NET Core runs when its web project is at the root (P7); other .NET layouts do not yet.
    ("*.csproj", ".NET without an ASP.NET Core web project at its root", None),
    ("*.sln", ".NET without an ASP.NET Core web project at its root", None),
    ("pom.xml", "Java", "jdk21"),
    ("build.gradle", "Java", "jdk21"),
    ("manage.py", "Django (Python)", None),
)
SUPPORTED = "Laravel, ASP.NET Core, FastAPI, Express, NestJS, Next.js or React with Vite"


def unsupported_reason(workdir: Path, purpose: str = "Modernizing") -> str:
    """Why planning stops for code without a stack the platform can build and test."""
    head = (
        f"{purpose} needs code the platform can build and test in a sandbox ({SUPPORTED}), "
        "so the changes can be compared with the untouched code"
    )
    for pattern, name, image in _LOOKS_LIKE:
        if any(workdir.glob(pattern)):
            if image:
                return (
                    f"{head}. This project looks like {name}; its sandbox image ({image}) is "
                    "not available yet."
                )
            return f"{head}. This project looks like {name}, which has no adapter yet."
    return f"{head}. None of them was found in this project."


def baseline_record(
    commit: str, backend: str | None, front: str | None, outcomes: list[GateOutcome]
) -> dict[str, Any]:
    """``run.summary["baseline"]``: the commit, the stack, each gate's status (with the reason
    when it did not pass) and the recorded tests."""
    record: dict[str, Any] = {
        "commit_sha": commit,
        "recorded_at": datetime.now(UTC).isoformat(),
        "stack": {"backend": backend, "frontend": front},
        "gates": {o.gate_type: o.status for o in outcomes},
        "reasons": {
            o.gate_type: (o.reason or "")[:300] for o in outcomes if o.status != "pass" and o.reason
        },
    }
    tests = next((o for o in outcomes if o.gate_type == "regression_tests"), None)
    if tests is not None:
        metrics = tests.metrics
        record["tests"] = {
            "total": int(metrics.get("tests_total") or 0),
            "passed": int(metrics.get("tests_passed") or 0),
            "failed": int(metrics.get("tests_failed") or 0),
            "suites": metrics.get("suites") or {},
            "known": list(metrics.get("known") or []),
            "unavailable": metrics.get("unavailable") or {},
        }
    return record


async def ensure_baseline(ctx: JobContext, job: Job, run_id: UUID) -> bool:
    """Record the untouched code's results before the planner runs (15 §14). True when planning
    may go on; False when the run ended (it is finished already, or planning failed here)."""
    from aifp.agents.planner import apply_plan

    org = job.organization_id
    assert org is not None
    sessions = ctx.app_sessions
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    gates: GateRunner | None = ctx.services.get("gates")
    if workspace is None or gates is None:
        msg = "this worker has no workspace or gate runner"
        raise PermanentJobError(msg)

    async def fail(problems: list[str]) -> None:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            run = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
            )
            if run is not None:
                await apply_plan(session, run, None, problems)

    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        if run is None or run.status in TERMINAL_RUN:
            return False
        if run.plan_version != 0 or (run.summary or {}).get("baseline"):
            return True  # recorded by an earlier delivery of this job
        project_id, run_no = run.project_id, run.run_no
        operations = [str(o) for o in run.params.get("operations") or []]
        verb, purpose = (
            ("modernize", "Modernizing") if run.kind == "modernize" else ("change", "Extending")
        )
        await service.emit_run(session, run, "run.baseline_started")
    try:
        head = await workspace.ensure_run_branch(org, project_id, run_no)
    except WorkspaceError as exc:
        log.warning("modernize.no_branch", run_id=str(run_id), error=str(exc))
        await fail([f"The project's code could not be checked out: it has no commit to {verb}."])
        return False
    workdir = workspace.run_worktree(org, project_id, run_no)
    backend = await asyncio.to_thread(detect, workdir)
    front = await asyncio.to_thread(frontend, workdir)
    if backend is None and front is None:
        await fail([await asyncio.to_thread(unsupported_reason, workdir, purpose)])
        return False
    wanted = [*BASELINE_GATES]
    if SECURITY_OPERATIONS.intersection(operations):
        wanted.append("security")
    outcomes = await gates.run(
        organization_id=org,
        project_id=project_id,
        run_id=run_id,
        task_id=None,
        gates=wanted,
        workdir=workdir,
        commit_sha=head,
        scope="checkpoint",
        checkpoint_name=BASELINE_CHECKPOINT,
        baseline=True,
    )
    broken = [o for o in outcomes if o.status == "error"]
    if broken:
        reason = "; ".join(f"{o.gate_type}: {o.reason}" for o in broken)
        if job.attempts < job.max_attempts:
            msg = f"the baseline hit an infrastructure error: {reason}"
            raise RuntimeError(msg)  # retried with backoff (08 §B3 rule 4)
        await fail([f"The untouched code could not be measured: {reason}"[:500]])
        return False
    record = baseline_record(
        head,
        getattr(backend, "key", None),
        getattr(getattr(front, "adapter", None), "key", None),
        outcomes,
    )
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(
            select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
        )
        if run is None or run.status in TERMINAL_RUN:
            return False
        run.summary = {**(run.summary or {}), "baseline": record}
        await service.emit_run(
            session,
            run,
            "run.baseline_recorded",
            commit=head,
            gates=record["gates"],
            tests=record.get("tests"),
        )
    log.info("modernize.baseline", run_id=str(run_id), gates=record["gates"])
    return True


async def store_change_report(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    workspace: WorkspaceService,
    org: UUID,
    run_id: UUID,
) -> UUID | None:
    """The final change report of a modernize or feature run (15 §20), stored once as a
    ``change_report`` artifact: the sections and the Markdown, as JSON. Returns its id; None when
    it exists already or the run has nothing to report."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        if await session.scalar(
            text(
                "SELECT 1 FROM task_artifacts WHERE run_id = :r AND type = 'change_report' LIMIT 1"
            ),
            {"r": run_id},
        ):
            return None
    inputs = await change_report.collect(sessions, workspace, org, run_id)
    if inputs is None:
        return None
    body, markdown = change_report.build(inputs)
    report_id = await analysis_run.store_report(
        sessions,
        store,
        org,
        inputs.run["project_id"],
        run_id,
        json.dumps({"body": body, "markdown": markdown}, default=str),
        {**body["summary"], "kind": body["kind"]},
        kind="change_report",
        name=f"change-report-run-{inputs.run['run_no']}.json",
    )
    log.info("modernize.change_report", run_id=str(run_id), files=body["summary"]["files_changed"])
    return report_id


async def write_change_report(job: Job, ctx: JobContext) -> None:
    """``change_report``: the report of a modernize or feature run that ended (15 §20)."""
    store: ObjectStore | None = ctx.services.get("object_store")
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    if job.organization_id is None or store is None or workspace is None:
        msg = "change_report jobs are organization-scoped and need the object store and workspace"
        raise PermanentJobError(msg)
    await store_change_report(
        ctx.app_sessions, store, workspace, job.organization_id, UUID(str(job.payload["run_id"]))
    )


HANDLERS: dict[str, Handler] = {change_report.REPORT_JOB: write_change_report}
