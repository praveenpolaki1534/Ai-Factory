"""The ``test_reports`` export (FR-DEL-03, E9.1, P9 slice 5): what the gates and test runs recorded
for one checkpoint's commit, as files for a ZIP.

- ``TEST_REPORT.md``: the gates (type, scope, checkpoint, status, blockers) and the test runs
  (suite, framework, command, status, exit code, counts, coverage, duration) with their failed
  tests;
- ``test-report.json``: the same, structured;
- ``output/<n>-<suite>.txt``: each test run's console output (its stored stdout, else the kept
  excerpt), at most ``MAX_OUTPUT_BYTES`` each.

Only rows of the commit are read, through the tenant's own session. The export job then puts
these files through the same secret scan as source files: test output can print a credential.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore

MAX_OUTPUT_BYTES = 256 * 1024
MAX_FAILURES = 200
MAX_BLOCKERS = 20


def _number(value: Any) -> float | int | None:
    if value is None:
        return None
    return int(value) if float(value).is_integer() else float(value)


async def files(
    session: AsyncSession,
    store: ObjectStore,
    project_id: UUID,
    commit: str,
    *,
    version_no: int | None,
) -> dict[str, bytes]:
    params = {"p": project_id, "sha": commit}
    gates = [
        {
            "gate_type": row.gate_type,
            "scope": row.scope,
            "checkpoint": row.checkpoint_name,
            "status": row.status,
            "blocking": row.blocking,
            "attempt": row.attempt,
            "blockers": [
                str(b.get("summary", ""))[:500]
                for b in (row.blockers or [])[:MAX_BLOCKERS]
                if isinstance(b, dict)
            ],
            "recorded_at": row.created_at.isoformat(),
        }
        for row in await session.execute(
            text(
                "SELECT gate_type, scope, checkpoint_name, status, blocking, attempt, "
                "result -> 'blockers' AS blockers, created_at FROM quality_gate_results "
                "WHERE project_id = :p AND commit_sha = :sha ORDER BY created_at, gate_type"
            ),
            params,
        )
    ]
    runs = (
        await session.execute(
            text(
                "SELECT t.id, t.suite_kind, t.is_baseline, t.framework, t.command, t.status, "
                "t.exit_code, t.tests_total, t.tests_passed, t.tests_failed, t.tests_skipped, "
                "t.tests_errored, t.coverage_line_pct, t.duration_ms, t.created_at, "
                "e.stdout_object_key, e.output_excerpt FROM test_runs t "
                "LEFT JOIN sandbox_execs e ON e.id = t.exec_id "
                "WHERE t.project_id = :p AND t.commit_sha = :sha ORDER BY t.created_at"
            ),
            params,
        )
    ).all()
    failures: dict[UUID, list[dict[str, Any]]] = {}
    if runs:
        for row in await session.execute(
            text(
                "SELECT test_run_id, name, file_path, status, failure_message FROM test_results "
                "WHERE test_run_id = ANY(:ids) AND status IN ('failed', 'error') "
                "ORDER BY test_run_id, name LIMIT :limit"
            ),
            {"ids": [r.id for r in runs], "limit": MAX_FAILURES},
        ):
            failures.setdefault(row.test_run_id, []).append(
                {
                    "name": row.name,
                    "file": row.file_path,
                    "status": row.status,
                    "message": (row.failure_message or "")[:2000] or None,
                }
            )

    out: dict[str, bytes] = {}
    test_runs: list[dict[str, Any]] = []
    for number, row in enumerate(runs, start=1):
        output: bytes | None = None
        if row.stdout_object_key:
            output = await store.read_head(row.stdout_object_key, MAX_OUTPUT_BYTES)
        elif row.output_excerpt:
            output = row.output_excerpt.encode("utf-8")[:MAX_OUTPUT_BYTES]
        name = f"output/{number:02d}-{row.suite_kind}.txt" if output else None
        if name and output:
            out[name] = output
        test_runs.append(
            {
                "suite": row.suite_kind,
                "baseline": row.is_baseline,
                "framework": row.framework,
                "command": " ".join(row.command or []),
                "status": row.status,
                "exit_code": row.exit_code,
                "total": row.tests_total,
                "passed": row.tests_passed,
                "failed": row.tests_failed,
                "skipped": row.tests_skipped,
                "errored": row.tests_errored,
                "coverage_line_pct": _number(row.coverage_line_pct),
                "duration_ms": row.duration_ms,
                "recorded_at": row.created_at.isoformat(),
                "failures": failures.get(row.id, []),
                "output": name,
            }
        )
    report = {"commit": commit, "version_no": version_no, "gates": gates, "test_runs": test_runs}
    out["test-report.json"] = json.dumps(report, indent=2).encode("utf-8")
    out["TEST_REPORT.md"] = markdown(report).encode("utf-8")
    return out


def _cell(value: Any) -> str:
    return "-" if value is None or value == "" else str(value).replace("|", "\\|")


def markdown(report: dict[str, Any]) -> str:
    version = f"v{report['version_no']}" if report.get("version_no") else "the checkpoint"
    lines = [
        f"# Test report of {version}",
        "",
        f"Commit `{report['commit']}`.",
        "",
        "## Gates",
        "",
    ]
    if report["gates"]:
        lines += ["| Gate | Scope | Checkpoint | Status | Blocking |", "|---|---|---|---|---|"]
        lines += [
            f"| {_cell(g['gate_type'])} | {_cell(g['scope'])} | {_cell(g['checkpoint'])} | "
            f"{_cell(g['status'])} | {'yes' if g['blocking'] else 'no'} |"
            for g in report["gates"]
        ]
        for gate in report["gates"]:
            if gate["blockers"]:
                lines += ["", f"**{gate['gate_type']}** blockers:", ""]
                lines += [f"- {b}" for b in gate["blockers"]]
    else:
        lines.append("No gate ran on this commit.")
    lines += ["", "## Test runs", ""]
    if not report["test_runs"]:
        lines.append("No test run recorded on this commit.")
    for run in report["test_runs"]:
        counts = ", ".join(
            f"{run[k]} {k}" for k in ("passed", "failed", "skipped", "errored") if run[k]
        )
        lines += [
            f"### {run['suite']} ({_cell(run['framework'])}): {run['status']}",
            "",
            f"- Command: `{run['command']}`",
            f"- Exit code: {_cell(run['exit_code'])}",
            f"- Tests: {_cell(run['total'])} ({counts or 'no counts'})",
        ]
        if run["coverage_line_pct"] is not None:
            lines.append(f"- Line coverage: {run['coverage_line_pct']} %")
        if run["duration_ms"] is not None:
            lines.append(f"- Duration: {run['duration_ms'] / 1000:.1f} s")
        if run["output"]:
            lines.append(f"- Output: `{run['output']}`")
        if run["failures"]:
            lines += ["", "Failed tests:", ""]
            lines += [
                f"- `{f['name']}`"
                + (f": {f['message'].splitlines()[0][:300]}" if f["message"] else "")
                for f in run["failures"]
            ]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
