"""The change report of a ``modernize`` or ``feature`` run (15 §20, FR-MOD-08): what the run
changed and the evidence that it kept the rest, built from what the run recorded, without a model
call.

- **Summary**: the request (a modernize run's operations), the tasks, the files and lines.
- **Files**: each changed file with its change, its lines and the task whose commit changed it
  last (the ``Task:`` trailer of agent commits, 08 §A15.2). A file no task changed belongs to the
  platform (the project context it writes before the final gates).
- **Database changes**: the migration files the run added, changed or removed.
- **API changes** and **feature inventory**: the contract diff and the inventory of 15 §18-19 are
  not built; the report says so instead of claiming either.
- **Regression results**: each gate on the untouched code (a modernize run's baseline, 15 §14)
  and at the end, and the test comparison of ``regression_tests``.
- **Security and review**: the final ``security`` and ``code_review`` gates.
- **Known issues and next steps**: gates that failed or did not run at the end, why a run failed,
  and the checks an operation would need that the platform does not have yet.

A report built while the run goes on is a ``progress`` report; once it ended, ``final``. The
worker stores the final report once, as a ``change_report`` artifact holding the sections and the
Markdown, which the reports API serves (13 §2.24). It is not committed to the repository: the
final checkpoint has moved ``main`` by then.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.migration.operations import LABELS
from aifp.workspace import reader
from aifp.workspace.paths import glob_matches
from aifp.workspace.service import WorkspaceError, WorkspaceService, run_branch

REPORT_JOB = "change_report"
RUN_KINDS = frozenset({"modernize", "feature"})
ENDED = frozenset({"completed", "failed", "cancelled"})
# The checkpoint a modernize run stores its baseline under (aifp.gates.runner.BASELINE_CHECKPOINT;
# the gates sit above this package, so the name is repeated and a test keeps them equal).
BASELINE = "baseline"
MAX_FILES = 500
GATE_ORDER = (
    "install",
    "compile",
    "db_migration",
    "backend_start",
    "runtime",
    "unit_tests",
    "api_tests",
    "integration_tests",
    "regression_tests",
    "frontend_start",
    "build",
    "api_contract",
    "security",
    "code_review",
    "requirements_coverage",
    "extend_rules",
)
# What an operation would need checked that the platform cannot check yet (15 §16, §18).
UNCHECKED: dict[str, str] = {
    "performance_optimization": "Speed was not measured: the performance smoke of 15 §18 is not "
    "built yet.",
    "ui_modernization": "Screens were not checked end to end, visually or for accessibility: "
    "those checks are not built yet.",
    "backend_modernization": "The API contract was not compared with the untouched code's: the "
    "contract diff is not built yet.",
    "database_optimization": "Migrations were not checked for destructive changes: review them "
    "before deploying.",
    "architecture_improvements": "Layering rules were not checked: the layering check is not "
    "built yet.",
}
UPGRADES = frozenset({"framework_upgrade", "dependency_upgrade"})
_TASK = re.compile(r"^Task:\s*(\S+)\s*$", re.MULTILINE)


@dataclass
class FileChange:
    path: str
    status: str  # added, modified or deleted
    added: int | None = None
    removed: int | None = None
    task: str | None = None  # the task key; None when only the platform's commits changed it
    # Inside the paths the approved plan's tasks owned (FR-MOD-06); a task added during the run
    # (debugging, a change request) or the platform may change files outside them.
    planned: bool = True
    cause: str | None = None  # how the changing task joined the run, when not with the plan


@dataclass
class ChangeInputs:
    run: dict[str, Any]
    tasks: list[dict[str, Any]]
    base: str | None
    head: str | None
    files: list[FileChange] = field(default_factory=list)
    files_total: int = 0
    before: dict[str, dict[str, Any]] = field(default_factory=dict)  # the untouched code's gates
    after: dict[str, dict[str, Any]] = field(default_factory=dict)  # the final checkpoint's gates
    cost_usd: float = 0.0
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def _gate(row: Any) -> dict[str, Any]:
    result = row.result or {}
    return {
        "status": row.status,
        "reason": result.get("reason"),
        "metrics": result.get("metrics") or {},
        "blockers": [str(b.get("summary") or "") for b in result.get("blockers") or []][:5],
    }


async def _gather(session: AsyncSession, run_id: UUID) -> ChangeInputs | None:
    row = (
        await session.execute(
            text(
                "SELECT id, organization_id, project_id, run_no, kind, status, params, summary, "
                "error, failure_reason, started_at, completed_at FROM execution_runs "
                "WHERE id = :r"
            ),
            {"r": run_id},
        )
    ).one_or_none()
    if row is None or row.kind not in RUN_KINDS:
        return None
    run = dict(row._mapping)
    run["params"] = run["params"] or {}
    run["summary"] = run["summary"] or {}
    tasks = [
        dict(t._mapping)
        for t in await session.execute(
            text(
                "SELECT id, task_key, title, role, task_type, status, owned_paths, "
                "inserted_cause FROM execution_tasks WHERE run_id = :r "
                "ORDER BY created_at, task_key"
            ),
            {"r": run_id},
        )
    ]
    base: str | None = (run["summary"].get("baseline") or {}).get("commit_sha")
    version = run["params"].get("base_version_id")
    if base is None and version:  # a feature run starts from the project's checkpoint
        base = await session.scalar(
            text("SELECT commit_sha FROM project_versions WHERE id = CAST(:v AS uuid)"),
            {"v": str(version)},
        )
    before = {
        r.gate_type: _gate(r)
        for r in await session.execute(
            text(
                "SELECT DISTINCT ON (gate_type) gate_type, status, result FROM "
                "quality_gate_results WHERE run_id = :r AND checkpoint_name = :c "
                "ORDER BY gate_type, created_at DESC"
            ),
            {"r": run_id, "c": BASELINE},
        )
    }
    after = {
        r.gate_type: _gate(r)
        for r in await session.execute(
            text(
                "SELECT DISTINCT ON (gate_type) gate_type, status, result FROM "
                "quality_gate_results WHERE run_id = :r AND scope = 'final' "
                "ORDER BY gate_type, created_at DESC"
            ),
            {"r": run_id},
        )
    }
    cost = await session.scalar(
        text("SELECT COALESCE(SUM(cost_usd), 0) FROM model_usage WHERE run_id = :r"),
        {"r": run_id},
    )
    return ChangeInputs(
        run=run,
        tasks=tasks,
        base=str(base) if base else None,
        head=None,
        before=before,
        after=after,
        cost_usd=float(cost or 0),
    )


async def _owners(
    workspace: WorkspaceService, org: UUID, project: UUID, base: str, head: str
) -> dict[str, str]:
    """Path -> the task id of the newest agent commit that changed it (merges left out)."""
    repo = workspace.repo_dir(org, project)
    _, out, _ = await workspace.git(
        repo, "log", "--no-merges", "--format=%x1e%B%x1f", "--name-only", f"{base}..{head}"
    )
    owners: dict[str, str] = {}
    for record in out.split("\x1e"):
        body, _, names = record.partition("\x1f")
        found = _TASK.search(body)
        if found is None:
            continue
        for name in names.splitlines():
            path = name.strip()
            if path:
                owners.setdefault(path, found.group(1))
    return owners


async def collect(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    org: UUID,
    run_id: UUID,
) -> ChangeInputs | None:
    """What the report says: the run's records, then its run branch against where it started.
    None for a run that is not a modernize or feature run."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        inputs = await _gather(session, run_id)
    if inputs is None:
        return None
    run = inputs.run
    repo = workspace.repo_dir(org, run["project_id"])
    try:
        inputs.head = await workspace.rev_parse(repo, f"refs/heads/{run_branch(run['run_no'])}")
    except WorkspaceError:
        inputs.head = None
    if inputs.base is None or inputs.head is None:
        return inputs
    by_id = {str(t["id"]): t for t in inputs.tasks}
    # The approved plan's paths: what its tasks owned (the impact the plan approval showed).
    planned_globs = [
        str(g)
        for t in inputs.tasks
        if (t.get("inserted_cause") or "plan") == "plan"
        for g in t.get("owned_paths") or []
    ]
    changes = await reader.changes(workspace, org, run["project_id"], inputs.base, inputs.head)
    counts = await reader.line_counts(workspace, org, run["project_id"], inputs.base, inputs.head)
    owners = await _owners(workspace, org, run["project_id"], inputs.base, inputs.head)
    inputs.files_total = len(changes)
    for change in sorted(changes, key=lambda c: c.path)[:MAX_FILES]:
        added, removed = counts.get(change.path, (None, None))
        task = by_id.get(owners.get(change.path, ""))
        cause = str(task.get("inserted_cause") or "plan") if task else None
        inputs.files.append(
            FileChange(
                change.path,
                change.status,
                added,
                removed,
                str(task["task_key"]) if task else None,
                planned=any(glob_matches(g, change.path) for g in planned_globs),
                cause=cause if cause != "plan" else None,
            )
        )
    return inputs


def _is_migration(path: str) -> bool:
    lowered = path.lower()
    return (
        "/migrations/" in f"/{lowered}"
        or lowered.startswith("alembic/")
        or "/alembic/versions/" in f"/{lowered}"
        or lowered.endswith(".sql")
    )


def _status_text(gate: dict[str, Any] | None) -> str:
    if gate is None:
        return "not run"
    status = str(gate["status"]).replace("_", " ")
    return status


def _known_issues(inputs: ChangeInputs, operations: list[str]) -> list[str]:
    run = inputs.run
    issues: list[str] = []
    if run["status"] == "failed":
        problems = [str(p) for p in ((run.get("error") or {}).get("problems") or [])][:5]
        issues.append(
            f"The run failed ({run.get('failure_reason') or 'no reason recorded'})"
            + (": " + "; ".join(problems) if problems else ".")
        )
    elif run["status"] == "cancelled":
        issues.append("The run was cancelled before it finished.")
    for gate, result in inputs.after.items():
        if result["status"] in {"fail", "not_run", "error"}:
            detail = result.get("reason") or "; ".join(result.get("blockers") or [])
            issues.append(
                f"`{gate}` {_status_text(result)} at the end" + (f": {detail}" if detail else ".")
            )
    if inputs.before and not inputs.after and run["status"] in ENDED:
        issues.append("The final checkpoint did not run, so nothing proves the end state.")
    outside = [f for f in inputs.files if not f.planned and not f.path.startswith(PLATFORM_DIR)]
    if outside:
        issues.append(
            f"{len(outside)} changed file{'' if len(outside) == 1 else 's'} outside the approved "
            "plan's paths: see the list and its reasons, and review them."
        )
    for op in operations:
        if op in UNCHECKED:
            issues.append(f"{LABELS.get(op, op)}: {UNCHECKED[op]}")
    if UPGRADES.intersection(operations) and "install" not in {**inputs.before, **inputs.after}:
        issues.append(
            "Dependencies were not installed in the sandbox (no package registry access there): "
            "the tests ran with the platform's own packages, so the new versions were not "
            "exercised. Install and test them before deploying."
        )
    issues.append(
        "The API contract diff and the feature inventory of 15 §18-19 are not built yet; the "
        "regression check is the evidence that existing behaviour still works."
    )
    return issues


def build(inputs: ChangeInputs) -> tuple[dict[str, Any], str]:
    """The report's sections as JSON, and as Markdown."""
    run = inputs.run
    params = run["params"]
    operations = [str(o) for o in params.get("operations") or []]
    tasks_done = sum(1 for t in inputs.tasks if t["status"] == "completed")
    counted = [f for f in inputs.files if f.added is not None]
    started, ended = run.get("started_at"), run.get("completed_at")
    duration = (ended - started).total_seconds() if started and ended else None
    summary = {
        "run_no": run["run_no"],
        "kind": run["kind"],
        "status": run["status"],
        "operations": operations,
        "tasks_total": len(inputs.tasks),
        "tasks_completed": tasks_done,
        "files_changed": inputs.files_total,
        "files_added": sum(1 for f in inputs.files if f.status == "added"),
        "files_modified": sum(1 for f in inputs.files if f.status == "modified"),
        "files_deleted": sum(1 for f in inputs.files if f.status == "deleted"),
        "lines_added": sum(f.added or 0 for f in counted),
        "lines_removed": sum(f.removed or 0 for f in counted),
        # Files outside the approved plan's paths, the platform's own context left out.
        "files_outside_plan": sum(
            1 for f in inputs.files if not f.planned and not f.path.startswith(PLATFORM_DIR)
        ),
        "cost_usd": round(inputs.cost_usd, 4),
        "duration_s": round(duration) if duration is not None else None,
    }
    names = sorted(
        {*inputs.before, *inputs.after},
        key=lambda g: (GATE_ORDER.index(g) if g in GATE_ORDER else len(GATE_ORDER), g),
    )
    tests_before = (inputs.before.get("regression_tests") or {}).get("metrics") or {}
    tests_after = (inputs.after.get("regression_tests") or {}).get("metrics") or {}
    body: dict[str, Any] = {
        "kind": "final" if run["status"] in ENDED else "progress",
        "generated_at": inputs.generated_at.isoformat(),
        "summary": summary,
        "request": str(params.get("prompt") or ""),
        "commits": {"base": inputs.base, "head": inputs.head},
        "files": [
            {
                "path": f.path,
                "status": f.status,
                "added": f.added,
                "removed": f.removed,
                "task": f.task,
            }
            for f in inputs.files
        ],
        "files_truncated": inputs.files_total > len(inputs.files),
        "outside_plan": [
            {"path": f.path, "task": f.task, "reason": _outside_reason(f)}
            for f in inputs.files
            if not f.planned
        ],
        "database": [
            {"path": f.path, "status": f.status} for f in inputs.files if _is_migration(f.path)
        ],
        "regression": {
            "baseline": bool(inputs.before),
            "gates": [
                {
                    "gate": g,
                    "before": (inputs.before.get(g) or {}).get("status"),
                    "after": (inputs.after.get(g) or {}).get("status"),
                    "after_reason": (inputs.after.get(g) or {}).get("reason"),
                }
                for g in names
            ],
            "tests_before": {
                k: tests_before.get(k)
                for k in ("tests_total", "tests_passed", "tests_failed")
                if k in tests_before
            },
            "tests_after": {
                k: v for k, v in tests_after.items() if k not in {"suites", "test_runs"}
            },
        },
        "security": inputs.after.get("security"),
        "code_review": inputs.after.get("code_review"),
        "known_issues": _known_issues(inputs, operations),
        # E4 (17 §5.4): the delivery summary of an extend project's feature.
        "extend_rules": inputs.after.get("extend_rules"),
        "remaining": [
            {"task": t["task_key"], "title": t["title"], "status": t["status"]}
            for t in inputs.tasks
            if t["status"] not in DONE_TASKS
        ],
        "push": run["summary"].get("push"),
        "extend": bool(params.get("extend")),
    }
    return body, _markdown(body)


# Tasks that need nothing more (execution_tasks.status).
DONE_TASKS = frozenset({"completed", "skipped"})


PLATFORM_DIR = ".ai-factory/"
# How a task outside the approved plan joined the run (execution_tasks.inserted_cause).
CAUSES = {
    "debug": "debugging a failed gate",
    "change_request": "a change request",
    "replan": "a re-plan",
    "conflict_resolution": "resolving a merge conflict",
    "dependency": "a dependency",
    "final_validation": "the final validation",
    "system": "the platform",
}


def _outside_reason(change: FileChange) -> str:
    """Why a file outside the approved plan's paths changed (FR-MOD-06: exceptions justified)."""
    if change.task is None:
        if change.path.startswith(PLATFORM_DIR):
            return "written by the platform (the project context)"
        return "changed by a commit no task made"
    if change.cause:
        why = CAUSES.get(change.cause, change.cause)
        return f"changed by {change.task}, added during the run ({why})"
    return f"changed by {change.task} outside the paths the plan gave it"


def _lines(added: int | None, removed: int | None) -> str:
    return "binary" if added is None else f"+{added} -{removed}"


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "not finished"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes / 60:.1f} h"


def _tests_sentence(before: dict[str, Any], after: dict[str, Any]) -> str:
    if not after:
        return "The regression check did not run at the end."
    known = int(after.get("known_failures") or 0)
    return (
        f"{after.get('baseline_passed', 0)} tests passed on the untouched code: "
        f"{after.get('still_passing', 0)} still pass, {after.get('regressed', 0)} fail now, "
        f"{after.get('removed', 0)} were removed or skipped. "
        f"{after.get('new_tests', 0)} new tests ({after.get('new_failing', 0)} failing). "
        f"{known} known failure{'' if known == 1 else 's'} as before; "
        f"{after.get('fixed', 0)} fixed."
        + (f" ({before.get('tests_total', 0)} tests recorded before the change.)" if before else "")
    )


def _markdown(body: dict[str, Any]) -> str:
    s = body["summary"]
    commits = body["commits"]
    labels = [LABELS.get(o, o) for o in s["operations"]]
    out = [f"# Change report: run #{s['run_no']} ({s['kind']})", ""]
    if labels:
        out += [", ".join(labels) + ".", ""]
    out += [
        f"Base `{(commits['base'] or 'unknown')[:7]}` → result "
        f"`{(commits['head'] or 'none')[:7]}` · Status: {s['status']} · Model cost: "
        f"${s['cost_usd']:.2f} · Duration: {_duration(s['duration_s'])}"
        + (" · Progress report: the run is still going." if body["kind"] == "progress" else ""),
        "",
        "## Summary of changes",
        "",
    ]
    request = body["request"].strip().splitlines()
    if request:
        out.append(f"- Request: {request[0]}")
    out += [
        f"- Tasks: {s['tasks_completed']} of {s['tasks_total']} completed.",
        f"- Files: {s['files_changed']} changed ({s['files_added']} added, "
        f"{s['files_modified']} modified, {s['files_deleted']} deleted), "
        f"+{s['lines_added']} -{s['lines_removed']} lines.",
        "",
        "## Files",
        "",
    ]
    if body["files"]:
        out += ["| File | Change | Task | Lines |", "|---|---|---|---|"]
        out += [
            f"| `{f['path']}` | {f['status']} | {f['task'] or 'platform'} | "
            f"{_lines(f['added'], f['removed'])} |"
            for f in body["files"]
        ]
        if body["files_truncated"]:
            out.append(f"\n{s['files_changed'] - len(body['files'])} more files are not listed.")
    else:
        out.append("No file changed.")
    out += ["", "## Files outside the approved plan", ""]
    if body["outside_plan"]:
        out += ["| File | Why |", "|---|---|"]
        out += [f"| `{o['path']}` | {o['reason']} |" for o in body["outside_plan"]]
    else:
        out.append("Every changed file is inside the paths the approved plan's tasks owned.")
    out += ["", "## Database changes", ""]
    if body["database"]:
        out += [f"- `{d['path']}` ({d['status']})" for d in body["database"]]
        out.append("")
        out.append("Destructive changes are not detected yet: review these before deploying.")
    else:
        out.append("No migration file changed.")
    rules = body.get("extend_rules")
    metrics = (rules or {}).get("metrics") or {}
    out += ["", "## API changes", ""]
    if rules is not None and "removed_endpoints" in metrics:
        removed = metrics.get("removed_endpoints") or []
        out.append(
            "Endpoints the untouched code served and the result no longer does: "
            + (", ".join(f"`{e}`" for e in removed) if removed else "none")
            + " (the extend rules compared them)."
        )
    else:
        out.append(
            "Not compared: the API contract diff against the untouched code (15 §18) is not "
            "built yet. The regression check below runs the existing tests, including those "
            "that call the API."
        )
    out += [
        "",
        "## Feature inventory",
        "",
        "Not recorded: the feature inventory (15 §19) is not built yet. No feature was removed "
        "on purpose unless the request asked for it; the regression check is the evidence.",
        "",
        "## Regression results",
        "",
    ]
    regression = body["regression"]
    if regression["gates"]:
        first = "Untouched code" if regression["baseline"] else "Before (not recorded)"
        out += [f"| Gate | {first} | After the change |", "|---|---|---|"]
        out += [
            f"| {g['gate']} | {_status_text({'status': g['before']}) if g['before'] else '-'} | "
            f"{_status_text({'status': g['after']}) if g['after'] else 'not run'} |"
            for g in regression["gates"]
        ]
        out.append("")
    if not regression["baseline"]:
        out.append(
            "This run did not record the untouched code's results (it was started without a "
            "baseline); its final checkpoint ran the project's tests again."
        )
        out.append("")
    out.append(_tests_sentence(regression["tests_before"], regression["tests_after"]))
    out += ["", "## Security and review", ""]
    for name, gate in (("Security", body["security"]), ("Code review", body["code_review"])):
        if gate is None:
            out.append(f"- {name}: not run at the end.")
        else:
            reason = f" ({gate['reason']})" if gate.get("reason") else ""
            out.append(f"- {name}: {_status_text(gate)}{reason}.")
    if rules is not None:
        out += ["", "## Extend rules", ""]
        reason = f" ({rules['reason']})" if rules.get("reason") else ""
        out.append(f"- {_status_text(rules)}{reason}.")
        out += [f"- {b}" for b in rules.get("blockers") or []]
        libraries = metrics.get("new_ui_libraries") or []
        out.append(
            "- UI libraries added: " + (", ".join(libraries) if libraries else "none") + "; "
            f"existing migrations edited: {metrics.get('migrations_edited', 0)}."
        )
    remaining = body.get("remaining") or []
    out += ["", "## Remaining tasks", ""]
    if remaining:
        out += ["| Task | Status |", "|---|---|"]
        out += [f"| {t['title'] or t['task']} | {t['status']} |" for t in remaining]
    else:
        out.append("None: every task of the run is done.")
    out += ["", "## Getting the result", ""]
    push = body.get("push") or {}
    if push.get("status") == "pushed":
        link = f" ({push['compare_url']})" if push.get("compare_url") else ""
        out.append(f"- Pushed to the branch `{push.get('branch')}` of the source repository{link}.")
    elif push.get("status"):
        out.append(f"- Push to the source repository: {push['status']}. {push.get('error') or ''}")
    out.append("- Preview it on the Live Preview page, and download it as a ZIP from Delivery.")
    if body.get("extend"):
        out.append(
            "- The code is on the project's `main`; its knowledge base is refreshed for the next "
            "feature, and the change can be pushed to a branch of the source repository."
        )
    out += ["", "## Known issues and next steps", ""]
    out += [f"- {issue}" for issue in body["known_issues"]]
    return "\n".join(out) + "\n"
