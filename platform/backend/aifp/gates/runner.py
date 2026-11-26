"""GateRunner (08 §B1-B3, 10 E3.8, E4.6): ``install``, ``compile``, ``db_migration``,
``unit_tests``, ``backend_start``, ``api_tests``, ``integration_tests``, ``frontend_start``,
``build`` and the computed ``requirements_coverage``.

Status comes from evidence only (08 §B3):

- ``pass``: the command ran with exit code 0 and, for test gates, the parsed report has at least
  one test and no failures or errors;
- ``fail``: it ran and exited non-zero, or the report has failures or errors;
- ``not_run``: it did not run: no sandbox backend, no adapter for the stack, a failed
  prerequisite (``compile`` before tests and start), no tests collected, or an install on the
  unisolated local backend (installs need the egress proxy of a real sandbox);
- ``error``: infrastructure trouble (timeout, an unavailable or lost sandbox); retried under the
  infra policy, never handed to the debugging agent as a code problem. A step whose sandbox the
  runner lost while it ran (a command polled in a sandbox it no longer has, or a sandbox made
  again under the step, so it ran without what the install put in the old one) runs again in a
  new sandbox, once per run of the gates, after the install is repeated there.

Every executed command is a ``sandbox_execs`` row; every result is a ``quality_gate_results``
row bound to the commit it ran on, plus ``test_runs`` / ``test_results`` for test gates. Gates
the runner does not know yet (``frontend_start``, ``api_tests`` …) report ``not_run`` until
their slice.

``db_migration`` applies the adapter's migrations to a fresh database, takes the last one back
and applies it again, so a migration that cannot be reversed or re-applied fails the gate. On
the container runner the database is a new empty PostgreSQL database in the sandbox's sidecar
(08 §C5). On a backend without a database service (local development) it is a new SQLite file
inside the workspace, removed afterwards. The URL reaches the tool through the adapter's
variable, and ``metrics.database`` records which one was used.

Where the backend has a database service, ``unit_tests`` and ``backend_start`` each get a new
empty PostgreSQL database in the adapter's environment (08 §C5). ``backend_start`` applies the
migrations to it first, as a deployment would; a failing migration fails the gate before the
server starts.

``api_tests`` runs the adapter's API suite against a started backend: migrations applied to a
new database, the dev server healthy, and its address in ``APP_BASE_URL``. ``integration_tests``
runs the integration suite with the migrated database and no server. A project without the suite
reports ``not_run``. ``equivalence`` replays a migration run's golden cases on the started
backend the same way (:mod:`aifp.gates.equivalence`); a run without golden cases reports
``not_run``.

``regression_tests`` (15 §18) runs every test suite the project has: the backend's unit, API and
integration suites and the frontend's tests. A run started with ``baseline=True`` records them
as the untouched code's results (``test_runs.is_baseline``), whatever passes or fails; any later
``regression_tests`` of the same run compares the suites with that baseline test by test
(:mod:`aifp.gates.regression`): a test that passed and fails now, a passing test that is gone
or skipped, and a new test that fails each block, while tests that failed before are known
failures.

A project may have a backend stack at its root and a frontend stack at the root or in a
conventional directory (:mod:`aifp.adapters`). ``install`` and ``compile`` run for both, each
in its own directory and sandbox image. ``frontend_start`` starts the frontend's dev server and
expects ``GET /`` to answer 200; ``build`` runs its production build and records the size of
``dist/``, which is removed again when the gate created it. The other gates belong to the
backend; in a frontend-only project ``unit_tests`` runs the frontend's suite.

At task scope ``unit_tests`` runs the suites of the stacks the task touched only
(:func:`touched_stacks`, from the paths it changed and owns): a backend task runs the backend's
suite, a frontend task the frontend's, and a task that touched both, or whose paths say nothing
clear, runs both. A backend task was failed by a frontend test nobody had touched. Checkpoints
and the final scope always run every suite.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.adapters import Stack, detect, frontend
from aifp.adapters.base import (
    SuiteKind,
    TechnologyAdapter,
    TestReport,
    read_report,
    report_files,
    uses_database_service,
    worker_cmd,
)
from aifp.adapters.config_env import example_env
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.exports import rules
from aifp.gates import (
    contract,
    e2e,
    equivalence,
    logscan,
    markers,
    regression,
    scanners,
    security,
    webaudit,
)
from aifp.migration import dataload, effects, golden, incremental, recording, snapshot, visual
from aifp.migration.ui import SCREENS_DIR  # where planning commits the source's pages
from aifp.requirements import coverage
from aifp.sandbox.client import ExecResult, SandboxUnavailableError, ServiceHandle
from aifp.sandbox.runner import SandboxLostError
from aifp.sandbox.service import SandboxRef, SandboxService

log = get_logger(__name__)

Status = Literal["pass", "warn", "fail", "not_run", "error"]
ORDER = (
    "install",
    "compile",
    "db_migration",
    "unit_tests",
    "backend_start",
    "api_tests",
    "integration_tests",
    "regression_tests",
    "frontend_start",
    "build",
    "runtime",
    "api_contract",
    "equivalence",
    "visual_parity",
    "e2e_tests",
    "accessibility",
    "performance",
    "security",
    "extend_rules",
)
FRONTEND_GATES = frozenset({"frontend_start", "build"})
# An extend project's change held to the extend rules (17 §5.3): ``evaluate(...)`` of
# aifp.knowledge.checks, given to the runner by the worker (the gates cannot import it).
ExtendRulesCheck = Callable[..., Awaitable[dict[str, Any]]]
NEEDS_COMPILE = frozenset(
    {
        "db_migration",
        "unit_tests",
        "backend_start",
        "api_tests",
        "integration_tests",
        "regression_tests",
        "frontend_start",
        "build",
        "runtime",
        "api_contract",
        "equivalence",
        "visual_parity",
        "e2e_tests",
        "accessibility",
        "performance",
    }
)
MAX_GOLDEN_BYTES = 32 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024  # the source's seed data (P6 slice 9)
# test gate -> the suite it runs (test_runs.suite_kind)
SUITES: dict[str, SuiteKind] = {
    "unit_tests": "unit",
    "api_tests": "api",
    "integration_tests": "integration",
}
TIMEOUTS = {
    "install": 1200,
    "compile": 900,
    "db_migration": 600,
    "unit_tests": 900,
    "backend_start": 120,
    "api_tests": 900,
    "integration_tests": 1200,
    "frontend_start": 120,
    "build": 900,
    "runtime": 300,
    "security": 600,
    "api_contract": 300,
    "visual_parity": 600,
    "equivalence": 900,
    "e2e_tests": 1500,  # the web app's build, the backend's start and every story in a browser
    "accessibility": 1200,  # the web app served and audited once for both browser audit gates
    "performance": 1200,
}
WEB_AUDIT_TIMEOUT_S = 600  # the browser companion: sign-in, then every main page measured
# Gates whose names the database's gate checks do not list: their commands are recorded without a
# gate type and their results are kept in the run's summary (aifp.gates.webaudit).
UNSTORED_GATES = frozenset(webaudit.GATES)


# Gates whose pass on a commit stands for the same gate at a later checkpoint of the run on the
# same commit (their commands and environment do not depend on the checkpoint). Not the browser
# gates (a release's final checkpoint records its stories), nor the regression comparison.
REUSABLE_GATES = frozenset(
    {
        "compile",
        "db_migration",
        "unit_tests",
        "backend_start",
        "api_tests",
        "integration_tests",
        "frontend_start",
        "build",
        "runtime",
        "api_contract",
        "security",
    }
)


def reuse_match(
    row_commit: str | None, row_tree: str | None, commit_sha: str, tree_sha: str | None
) -> Literal["commit", "tree"] | None:
    """Why a stored pass stands for a gate on ``commit_sha``: it ran on that very commit, or on
    another commit whose tree (every file's content and path) is the same, which is what a merge
    commit that changes nothing has (G-18). None when it is evidence about other code. A result
    stored before trees were recorded has no tree and matches by commit only."""
    if row_commit is not None and row_commit == commit_sha:
        return "commit"
    if tree_sha and row_tree and row_tree == tree_sha:
        return "tree"
    return None


async def reusable(
    session: AsyncSession,
    run_id: UUID,
    commit_sha: str,
    gates: Iterable[str],
    tree_sha: str | None = None,
) -> dict[str, GateOutcome]:
    """The gates among ``gates`` that already passed on ``commit_sha`` at a checkpoint of the run
    (:data:`REUSABLE_GATES`; their latest pass), as outcomes citing that evidence. A run's
    sprint checkpoints that came due together validated the same head one after another, and a
    checkpoint whose job came back after infrastructure trouble ran its passed gates again: one
    build ran 37 checkpoint unit test runs.

    With ``tree_sha`` (the commit's tree, ``git rev-parse <commit>^{tree}``) a pass on another
    commit of the run with the same tree stands too (:func:`reuse_match`): the gates' commands
    read the files, not the history."""
    wanted = sorted(REUSABLE_GATES.intersection(gates))
    if not wanted:
        return {}
    rows = await session.execute(
        text(
            "SELECT DISTINCT ON (gate_type) id, gate_type, status, result, evidence_exec_ids, "
            "evidence_exit_code, test_run_id, commit_sha, tree_sha FROM quality_gate_results "
            "WHERE run_id = :r AND (commit_sha = :sha OR "
            "(CAST(:tree AS text) IS NOT NULL AND tree_sha = CAST(:tree AS text))) "
            "AND scope IN ('checkpoint', 'final') AND status = 'pass' "
            "AND gate_type = ANY(:gates) ORDER BY gate_type, created_at DESC"
        ),
        {"r": run_id, "sha": commit_sha, "tree": tree_sha, "gates": wanted},
    )
    found: dict[str, GateOutcome] = {}
    for row in rows:
        row_commit = getattr(row, "commit_sha", None)
        match = reuse_match(row_commit, getattr(row, "tree_sha", None), commit_sha, tree_sha)
        if match is None:
            continue
        result = row.result if isinstance(row.result, dict) else {}
        evidence = result.get("evidence") or {}
        found[row.gate_type] = GateOutcome(
            row.gate_type,
            "pass",
            blockers=list(result.get("blockers") or []),
            exec_ids=list(row.evidence_exec_ids or []),
            exit_code=row.evidence_exit_code,
            metrics={
                **(result.get("metrics") or {}),
                "reused_from": str(row.id),
                **({"reused_by": "tree", "reused_commit": row_commit} if match == "tree" else {}),
            },
            reason="passed on this commit at an earlier checkpoint of the run"
            if match == "commit"
            else f"passed on commit {str(row_commit)[:12]} of the run, whose tree is identical",
            command=list(evidence.get("command") or []),
            duration_ms=evidence.get("duration_ms"),
            test_run_ids=[row.test_run_id] if row.test_run_id is not None else [],
        )
    return found


def _exec_gate(gate: str, scope: str) -> tuple[str | None, str | None]:
    """The gate type and scope a gate's command is recorded under in ``sandbox_execs``."""
    return (None, None) if gate in UNSTORED_GATES else (gate, scope)


# A recorded run (the phase demo) plays every test at a person's pace, with a title card and
# captions: about three times as long. The runner's own limit is an hour.
RECORDED_E2E_TIMEOUT = 3300
MIGRATION_STEPS = ("upgrade", "downgrade", "reapply")
START_PROBE_S = 90.0
# run_settled: the gates that hit infrastructure trouble run again after these waits.
INFRA_GATE_WAITS_S = (30.0, 90.0)
SQLITE_PREFIX = ".aifp-db-"
# The SQLite file a gate made, in whatever form the stack names it (Migration.sqlite_url).
SQLITE_FILE = re.compile(re.escape(SQLITE_PREFIX) + r"[0-9a-f]{32}\.sqlite3")
# `runtime`: the health path must keep answering after the server came up.
RUNTIME_PROBES = 3
RUNTIME_PROBE_GAP_S = 0.5


@dataclass
class SourceRun:
    """What :meth:`GateRunner.run_source` found: the recorded answers (or why not), and the
    framework's route listing as printed (or why not), with the tool that printed it."""

    answers: dict[str, dict[str, Any]] | None = None
    reason: str | None = None
    routes: str | None = None
    routes_reason: str | None = None
    tool: str | None = None
    # Screenshots of the source's pages (P6 UI slice 2): ``{key, path, status, title,
    # console_errors, png, error}`` per page, ``png`` the picture's bytes; or why none were taken.
    shots: list[dict[str, Any]] | None = None
    shots_reason: str | None = None
    # The source's own seed data (P6 slice 8): its database after the seeder ran, read back
    # table by table (``{table, columns, key, total, rows, truncated}``); or why not.
    snapshot: list[dict[str, Any]] | None = None
    snapshot_reason: str | None = None
    # The cases built from that seed data and recorded with the others (P6 slice 10).
    seeded_cases: list[dict[str, Any]] = field(default_factory=list)
    # The tail of the source server's own output when it answered 500 or more: why it failed.
    source_log: str | None = None


@dataclass
class GateOutcome:
    gate_type: str
    status: Status
    blockers: list[dict[str, Any]] = field(default_factory=list)
    exec_ids: list[UUID] = field(default_factory=list)
    exit_code: int | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None
    report: TestReport | None = None
    test_exec_id: UUID | None = None  # the command that produced ``report``
    command: list[str] = field(default_factory=list)
    duration_ms: int | None = None
    # test id -> requirement keys from the tests' markers (08 §B4), for unit_tests
    requirement_keys: dict[str, list[str]] = field(default_factory=dict)
    # test runs a gate stored itself (``regression_tests``: one per suite); the first is linked
    test_run_ids: list[UUID] = field(default_factory=list)
    # the suites a test gate ran one per stack (:func:`_merged`): each is stored as its own run
    suites: list[GateOutcome] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return self.status == "fail"

    def result_v2(self) -> dict[str, Any]:
        """The canonical gate result v2 (00 §3.4)."""
        result: dict[str, Any] = {
            "schema_version": 2,
            "gate_type": self.gate_type,
            "status": self.status,
            "blocking": self.blocking,
            "blockers": self.blockers,
            "affected_files": sorted({b["file"] for b in self.blockers if b.get("file")}),
            "evidence": {
                "command": self.command,
                "exit_code": self.exit_code,
                "duration_ms": self.duration_ms,
                "exec_refs": [f"exec_{e}" for e in self.exec_ids],
            },
            "metrics": self.metrics,
        }
        if self.reason:
            result["reason"] = self.reason
        if self.status == "fail":
            result["suggested_next"] = {"role": "debugging", "reason": "A gate failed on evidence."}
        return result


@dataclass(frozen=True, slots=True)
class _Bound:
    """What a stored result belongs to: the run, the task (or none) and the commit."""

    org: UUID
    project: UUID
    run_id: UUID
    task_id: UUID | None
    commit_sha: str


@dataclass(frozen=True, slots=True)
class ExecTags:
    """How a gate's commands are recorded in ``sandbox_execs``: as the gate's (origin ``gate``
    with its type and scope), or as an agent's tool call that reuses the gate's machinery
    (``e2e.run``: origin ``agent_tool`` and the attempt's execution, no gate type, so nothing
    that reads gate evidence mistakes a debugger's run for the checkpoint's)."""

    origin: Literal["gate", "agent_tool"] = "gate"
    agent_execution_id: UUID | None = None

    def of(self, gate: str, scope: str) -> dict[str, Any]:
        if self.origin == "gate":
            gate_type, gate_scope = _exec_gate(gate, scope)
            return {"origin": "gate", "gate_type": gate_type, "gate_scope": gate_scope}
        return {
            "origin": self.origin,
            "gate_type": None,
            "gate_scope": None,
            "agent_execution_id": self.agent_execution_id,
        }


GATE_TAGS = ExecTags()
NO_BROWSER = "end-to-end tests need the sandbox-runner's browser image"
E2E_LOG_CHARS = 6000  # the end of the backend's log an e2e.run keeps
# A background worker that cannot import its code or reach its database ends at once: how long
# the browser gates wait before they look whether it still runs.
WORKER_SETTLE_S = 2.0
# Object keys of the screenshots kept of failing end-to-end tests (a checkpoint's and an
# e2e.run's), and of the pictures a browser.check took.
E2E_RUN_PARTS = ("e2e-runs",)
BROWSER_CHECK_PARTS = ("browser-checks",)
BROWSER_RESULT_FILE = "result.json"  # what the runner's browser script writes (sandbox_runner)
MAX_BROWSER_SHOT_BYTES = 1_500_000  # a viewport-sized PNG is far smaller
NO_BROWSER_LOOK = "the browser needs the sandbox-runner's browser image"


@dataclass
class E2eWatch:
    """What an ``e2e.run`` keeps of a run besides its outcome: the harness's results, the
    screenshots that end the failing tests (stored before the run's folder is removed) and the
    end of the backend's log, where a failing request says why."""

    results: list[dict[str, Any]] | None = None
    shots: dict[str, str] = field(default_factory=dict)
    server_log: str = ""


@dataclass
class _WebApp:
    """The web app a browser gate opens (``e2e_tests``, the browser audit): built, with the
    backend serving the build on ``port`` and the administrator it seeded. ``early`` is the gate's
    outcome when it could not be served; the rest is what the cleanup needs."""

    dist: Path
    early: GateOutcome | None = None
    handle: ServiceHandle | None = None
    port: int = 0
    email: str = ""
    password: str = ""
    argv: list[str] = field(default_factory=list)
    exec_ids: list[UUID] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    server_id: UUID | None = None
    output: str = ""
    # The application's background worker beside the backend, when the stack has one
    # (adapters.base.worker_cmd): its service, its exec record, its output once stopped, and why
    # it is not running when it did not start.
    worker: ServiceHandle | None = None
    worker_id: UUID | None = None
    worker_output: str = ""
    worker_exit: int | None = None  # its exit code when it ended by itself
    worker_problem: str | None = None


# `regression_tests`: the checkpoint name the untouched code's results are stored under (15 §14).
BASELINE_CHECKPOINT = "baseline"


def _suite_results(
    outcome: GateOutcome,
) -> tuple[dict[str, regression.Result] | None, str | None]:
    """A suite run's results by test id: ``{}`` when the suite has no tests, None with the
    reason when it could not run."""
    report = outcome.report
    if report is not None and report.total > 0:
        return (
            regression.index(
                # stored ids are cut at 500 characters; the compared ones are too
                regression.Result(c.test_id[:500], c.status, c.file_path, c.failure_message)
                for c in report.cases
            ),
            None,
        )
    if outcome.status == "not_run":
        return {}, None
    reason = outcome.reason or next((b.get("summary") for b in outcome.blockers), None)
    return None, str(reason or "the suite did not run")


async def _insert_test_run(
    session: AsyncSession,
    bound: _Bound,
    suite: str,
    outcome: GateOutcome,
    *,
    baseline: bool = False,
    framework: str | None = None,
) -> UUID:
    """A ``test_runs`` row for ``outcome``'s command and a ``test_results`` row per test.
    ``framework`` names it when the outcome's metrics do not (the story tests' harness)."""
    test_run_id = uuid7()
    report = outcome.report
    await session.execute(
        text(
            "INSERT INTO test_runs (id, organization_id, project_id, run_id, task_id, "
            "exec_id, suite_kind, is_baseline, framework, command, commit_sha, status, exit_code, "
            "tests_total, tests_passed, tests_failed, tests_skipped, tests_errored, "
            "duration_ms, started_at, completed_at) VALUES (:id, :org, :project, :run, "
            ":task, :exec, :suite, :baseline, :framework, :command, :sha, :status, :code, "
            ":total, :passed, :failed, :skipped, :errored, :ms, now(), now())"
        ),
        {
            "id": test_run_id,
            "org": bound.org,
            "project": bound.project,
            "run": bound.run_id,
            "task": bound.task_id,
            "exec": outcome.test_exec_id,
            "suite": suite,
            "baseline": baseline,
            "framework": framework or outcome.metrics.get("framework", "pytest"),
            "command": outcome.command,
            "sha": bound.commit_sha,
            "status": {"pass": "passed", "fail": "failed", "error": "error"}.get(
                outcome.status, "failed" if outcome.exit_code else "passed"
            ),
            "code": outcome.exit_code,
            "total": report.total if report else None,
            "passed": report.passed if report else None,
            "failed": report.failed if report else None,
            "skipped": report.skipped if report else None,
            "errored": report.errored if report else None,
            "ms": outcome.duration_ms,
        },
    )
    for case in report.cases if report else ():
        await session.execute(
            text(
                "INSERT INTO test_results (organization_id, project_id, test_run_id, "
                "test_id, name, file_path, status, duration_ms, failure_message, "
                "requirement_keys) VALUES (:org, :project, :run, :tid, :name, :file, "
                ":status, :ms, :msg, CAST(:keys AS text[]))"
            ),
            {
                "org": bound.org,
                "project": bound.project,
                "run": test_run_id,
                "tid": case.test_id[:500],
                "name": case.name[:500],
                "file": case.file_path,
                "status": case.status,
                "ms": case.duration_ms,
                "msg": case.failure_message,
                "keys": markers.keys_for(case.test_id, outcome.requirement_keys),
            },
        )
    return test_run_id


def _recorded(
    outcome: GateOutcome,
    results: dict[str, dict[str, regression.Result] | None],
    reasons: dict[str, str],
    stored: dict[str, str],
) -> GateOutcome:
    """The baseline's ``regression_tests`` result: what was recorded, per suite. Failing tests
    are known failures (``warn``), never a verdict on the untouched code."""
    counts: dict[str, dict[str, int]] = {}
    known: list[str] = []
    for name, found in results.items():
        if found is None:
            continue
        statuses = [r.status for r in found.values()]
        counts[name] = {
            "total": len(statuses),
            "passed": statuses.count("passed"),
            "failed": sum(1 for s in statuses if s in regression.FAILING),
            "skipped": statuses.count("skipped"),
        }
        known += [r.test_id for r in found.values() if r.status in regression.FAILING]
    total = sum(c["total"] for c in counts.values())
    outcome.metrics.update(
        recorded={n: i for n, i in stored.items() if results.get(n) is not None},
        suites=counts,
        tests_total=total,
        tests_passed=sum(c["passed"] for c in counts.values()),
        tests_failed=len(known),
    )
    if reasons:
        outcome.metrics["unavailable"] = reasons
    if known:
        outcome.metrics["known"] = known[: regression.MAX_LISTED]
        outcome.status = "warn"
        outcome.reason = (
            f"{total} tests recorded; {len(known)} fail on the untouched code and are known "
            "failures"
        )
    elif total:
        outcome.reason = f"{total} tests recorded as the baseline"
    else:
        outcome.status = "warn"
        outcome.reason = (
            "the untouched code has no tests: the regression check can only show that new "
            "tests pass"
        )
    for name, reason in reasons.items():
        outcome.reason += f"; the {name} suite did not run: {reason}"
    return outcome


def _tracked_files(workdir: Path) -> dict[str, bytes]:
    """The files git tracks in ``workdir`` (the committed tree, not build outputs or installs),
    up to ``security.MAX_FILES`` text-scannable ones."""
    listed = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=workdir,
        capture_output=True,
        check=False,
        timeout=60,
        env={k: v for k, v in os.environ.items() if k in {"PATH", "SYSTEMROOT", "TEMP", "TMP"}}
        | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"},
    )
    files: dict[str, bytes] = {}
    if listed.returncode != 0:
        return files
    for name in listed.stdout.split(b"\0"):
        if not name or len(files) >= security.MAX_FILES:
            continue
        path = name.decode("utf-8", "replace")
        target = workdir / path
        try:
            if target.is_symlink() or not target.is_file():
                continue
            if target.stat().st_size > rules.MAX_SCANNED_BYTES:
                continue
            files[path] = target.read_bytes()
        except OSError:
            continue
    return files


def _failures(output: str, limit: int = 4000) -> str:
    """What a server said about its failures: each ``fail:``/``error`` line (ASP.NET Core's and most
    loggers' marks) or exception line with the few lines after it, else the output's tail."""
    lines = output.splitlines()
    picked: list[str] = []
    for index, line in enumerate(lines):
        lowered = line.lstrip().lower()
        if lowered.startswith(("fail:", "error", "crit:")) or "exception:" in lowered:
            picked += [*lines[index : index + 5], "..."]
    text = "\n".join(picked) if picked else output
    return text[-limit:]


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def _read_text(path: Path) -> str:
    return path.read_text("utf-8", "replace") if path.is_file() else ""


def _read_json(path: Path) -> dict[str, Any] | None:
    """A JSON object a gate's sandbox command wrote into the workspace; None when it is not."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _measure(directory: Path) -> tuple[int, int]:
    """Files and bytes under a build output directory (0, 0 when it does not exist)."""
    files = size = 0
    if directory.is_dir():
        for path in directory.rglob("*"):
            if path.is_file():
                files += 1
                size += path.stat().st_size
    return files, size


def _merged(gate: str, parts: list[GateOutcome]) -> GateOutcome:
    """One outcome for a gate that ran once per stack: it fails when any part failed."""
    if not parts:
        return GateOutcome(gate, "not_run", reason="no stack has a command for this gate")
    if len(parts) == 1:
        return parts[0]
    worst = next(
        (s for s in ("error", "fail") if any(p.status == s for p in parts)), parts[0].status
    )
    blamed = next((p for p in parts if p.status == worst), parts[0])
    # A test gate's suites (the backend's and the frontend's) keep their reports: each is stored
    # as its own test run with its requirement markers. Merged away, a full-stack project's
    # checkpoint stored no test results at all, and requirement coverage found "tests passed:
    # 0/0" for every requirement however many marked tests had passed.
    suites = [p for s in parts for p in (s.suites or [s]) if p.test_exec_id is not None]
    metrics: dict[str, Any] = {}
    for part in parts:
        for key, value in part.metrics.items():
            if key.startswith("tests_") and isinstance(value, int):
                metrics[key] = metrics.get(key, 0) + value
    frameworks = [str(p.metrics["framework"]) for p in parts if p.metrics.get("framework")]
    if frameworks:
        metrics["framework"] = "+".join(frameworks)
    return GateOutcome(
        gate,
        worst,
        blockers=[b for p in parts for b in p.blockers],
        exec_ids=[e for p in parts for e in p.exec_ids],
        exit_code=blamed.exit_code,
        metrics=metrics,
        reason=blamed.reason,
        command=blamed.command,
        duration_ms=sum(p.duration_ms or 0 for p in parts),
        requirement_keys={k: v for p in parts for k, v in p.requirement_keys.items()},
        suites=suites,
    )


_JS_TEST_SUFFIXES = (".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.tsx")


Area = Literal["backend", "frontend"]
_GLOB_START = frozenset("*?[{")


def touched_stacks(paths: Iterable[str], front: Stack | None) -> frozenset[Area] | None:
    """The stacks a task touched, from the paths it changed and the globs it owns: a path in
    the frontend's directory is the frontend's, any other is the backend's (which lives at the
    root). None when that cannot be told: no paths, a glob that does not start with a
    directory, or no frontend in a directory of its own."""
    if front is None or front.root == ".":
        return None
    prefix = front.root.rstrip("/") + "/"
    found: set[Area] = set()
    for raw in paths:
        path = raw.strip().replace("\\", "/").removeprefix("./")
        if not path:
            continue
        if path[0] in _GLOB_START:
            return None
        found.add("frontend" if path == front.root or path.startswith(prefix) else "backend")
    return frozenset(found) or None


def _has_js_tests(root: Path) -> bool:
    """Whether a frontend has any Vitest test file, outside installed and built files."""
    for directory, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {"node_modules", "dist", ".git"}]
        if any(name.endswith(_JS_TEST_SUFFIXES) for name in files):
            return True
        if directory.count(os.sep) - str(root).count(os.sep) > 8:
            dirs[:] = []
    return False


def _why(what: str, outcome: GateOutcome) -> str:
    """Why a recording step stopped, with the step's first blocker or reason."""
    detail = outcome.blockers[0].get("summary") if outcome.blockers else outcome.reason
    return f"{what}: {detail}"[:300] if detail else what


MAX_SHOT_BYTES = 4 * 1024 * 1024
SHOT_NAME = re.compile(r"[0-9]{4}[.]png")
PNG_SIGNATURE = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])


def _read_shots(folder: Path) -> list[dict[str, Any]] | None:
    """The browser's ``results.json`` with each picture's bytes (``png``); None without it."""
    try:
        results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(results, list):
        return None
    out: list[dict[str, Any]] = []
    for entry in results[:30]:
        if not isinstance(entry, dict):
            continue
        shot = {k: entry.get(k) for k in ("key", "path", "status", "title", "error")}
        shot["console_errors"] = [str(e)[:300] for e in entry.get("console_errors") or []][:20]
        # The page measured: its main elements' boxes and computed styles (P6 UI slice 3).
        shot["outline"] = [o for o in entry.get("outline") or [] if isinstance(o, dict)][:80]
        name = str(entry.get("file") or "")
        picture = folder / name
        data = picture.read_bytes() if SHOT_NAME.fullmatch(name) and picture.is_file() else b""
        ok = data.startswith(PNG_SIGNATURE) and len(data) <= MAX_SHOT_BYTES
        shot["png"] = data if ok else None
        out.append(shot)
    return out


def _source_screens(workdir: Path) -> dict[str, dict[str, Any]]:
    """The source's pages as a browser measured them, committed by migration planning (P6 UI
    slice 3): ``{screen id: {path, title, outline}}``."""
    folder = workdir / SCREENS_DIR
    out: dict[str, dict[str, Any]] = {}
    for item in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        path = str(data.get("path") or "")
        outline = data.get("outline")
        if path.startswith("/") and isinstance(outline, list) and outline:
            out[item.stem] = {"path": path, "title": data.get("title"), "outline": outline}
    return out


def _write_requests(folder: Path, cases: list[dict[str, Any]], base: str, relative: str) -> None:
    """One curl configuration per case (and its JSON body), for :data:`recording.RECORD_SCRIPT`."""
    folder.mkdir(parents=True, exist_ok=True)
    for index, case in enumerate(cases):
        config, body = recording.curl_config(case, base, relative, index)
        (folder / f"{index:04d}.cfg").write_text(config, encoding="utf-8")
        if body is not None:
            (folder / f"{index:04d}.json").write_bytes(body)


def _worker_noted(app: _WebApp, outcome: GateOutcome) -> GateOutcome:
    """A browser gate's outcome with the background worker's state: whether it ran beside the
    backend and, when it did not, why, in the reason (stories built on its jobs cannot pass
    without it, and whoever debugs them needs to know)."""
    if app.worker_id is None:
        return outcome  # the stack has no worker
    outcome.metrics["worker"] = "failed" if app.worker_problem else "started"
    if app.worker_problem:
        outcome.reason = "; ".join(r for r in (outcome.reason, app.worker_problem) if r)
    return outcome


# A line that says what went wrong. The last line of a failed command is not always one:
# Composer (like every Symfony Console tool) ends with the command's usage synopsis, so a failed
# install was reported as "install [--prefer-source] [--prefer-dist] ..." instead of its error.
_PROBLEM_LINE = re.compile(
    r"error|fail|exception|denied|refused|could not|cannot|can't|not found|fatal|timed out"
    r"|\bERR!|\b[45]\d\d\b",
    re.IGNORECASE,
)
_USAGE_LINE = re.compile(r"^\s*[\w:-]+ (\[-[^\]]+\] ?){3,}")  # `install [--a] [--b] [--c] ...`


def _problem_summary(lines: list[str]) -> str | None:
    """The last line, among the last 40, that names a problem; ``None`` when none does."""
    for line in reversed(lines[-40:]):
        if _PROBLEM_LINE.search(line) and not _USAGE_LINE.match(line):
            return line.strip()
    return None


# A registry that could not be reached, as pip, npm, Composer, Maven, Gradle and NuGet say it:
# no DNS answer, a connection reset or timed out, or the egress proxy answering 502/503/504
# because the internet was gone. A refusal by the proxy's allowlist (403) is not one of them:
# asking again would only be refused again.
_NETWORK_TROUBLE = re.compile(
    r"Tunnel connection failed: 50[234]|\b50[234] (Service Unavailable|Bad Gateway|Gateway Time)"
    r"|Temporary failure in name resolution|Name or service not known|Could not resolve host"
    r"|No such host is known|UnknownHostException|\b(ENOTFOUND|EAI_AGAIN|ECONNRESET|ETIMEDOUT)\b"
    r"|socket hang up|NewConnectionError|ReadTimeoutError|Read timed out|Connection reset"
    r"|Connect(ion)? timed out|curl error (6|7|28|35|52|56)\b(?!.*response 4\d\d)",
    re.IGNORECASE,
)


def _network_trouble(output: str) -> str | None:
    """The line of a failed download command that says the network was the trouble, or None."""
    for line in reversed(output.strip().splitlines()[-60:]):
        if _NETWORK_TROUBLE.search(line):
            return line.strip()
    return None


def _tail_blocker(gate: str, output: str) -> dict[str, Any]:
    lines = [line for line in output.strip().splitlines() if line.strip()]
    summary = _problem_summary(lines) or (lines[-1] if lines else gate)
    return {
        "id": f"{gate}-1",
        "severity": "error",
        "summary": summary[:300],
        "excerpt": "\n".join(lines[-20:])[-2000:],
    }


class GateRunner:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        sandboxes: SandboxService | None,
        *,
        probe_timeout_s: float = START_PROBE_S,
        store: ObjectStore | None = None,
        accessibility_blocking: frozenset[str] = webaudit.DEFAULT_BLOCKING_IMPACTS,
        extend_rules: ExtendRulesCheck | None = None,
        scanner_image: str | None = None,
    ) -> None:
        self.sessions = sessions
        self.sandboxes = sandboxes
        self.probe_timeout_s = probe_timeout_s
        self.store = store  # large artifacts the gates read (a migration's golden cases)
        # The sandbox image key of the pinned scanners (aifp.gates.scanners); None = not run.
        self.scanner_image = scanner_image or None
        # commit -> its tree hash, told by the callers that have the repository (bind_tree): a
        # commit's tree never changes, so what is known stays true for the runner's life.
        self._trees: dict[str, str] = {}
        # The axe-core impacts that fail `accessibility` where it may block (AIFP setting).
        self.accessibility_blocking = accessibility_blocking
        self.extend_rules = extend_rules

    def bind_tree(self, commit_sha: str, tree_sha: str | None) -> None:
        """Tell the runner the tree of a commit its gates run on (``git rev-parse
        <commit>^{tree}``): every result stored for that commit carries it (G-18), which lets a
        later commit with the same tree reuse the result (:func:`reusable`). Anything that is not
        a 40-digit hash is ignored: the column stays null and reuse falls back to the commit."""
        if tree_sha and re.fullmatch(r"[0-9a-f]{40}", tree_sha):
            if len(self._trees) >= 4096:
                self._trees.clear()
            self._trees[commit_sha] = tree_sha

    async def run(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        run_id: UUID,
        task_id: UUID | None,
        gates: list[str],
        workdir: Path,
        commit_sha: str,
        scope: Literal["task", "checkpoint", "final"] = "task",
        attempt: int = 1,
        checkpoint_name: str | None = None,
        baseline: bool = False,
        advisory: frozenset[str] = frozenset(),
        touched: Iterable[str] = (),
        reuse: Mapping[str, GateOutcome] | None = None,
        tree_sha: str | None = None,
    ) -> list[GateOutcome]:
        """Run ``gates`` on ``workdir`` and store each result. With ``baseline``, the test suites
        ``regression_tests`` runs are recorded as the untouched code's (15 §14). The gates in
        ``advisory`` report what they find without blocking (the browser audit at a build's
        checkpoints). ``touched`` are the paths a task changed and owns: at task scope its unit
        tests run for those stacks only (:func:`touched_stacks`). ``reuse`` are outcomes that
        stand for a gate without running it (:func:`reusable`: passed on the same commit in an
        earlier checkpoint of the run); they are stored for this run of the gates too.
        ``tree_sha`` is the commit's tree, stored with every result (:meth:`bind_tree`)."""
        self.bind_tree(commit_sha, tree_sha)
        reuse = reuse or {}
        wanted = [g for g in ORDER if g in gates] + [g for g in gates if g not in ORDER]
        outcomes: list[GateOutcome] = []
        adapter = await asyncio.to_thread(detect, workdir)
        front = await asyncio.to_thread(frontend, workdir)
        areas = touched_stacks(touched, front) if scope == "task" else None
        # Every gate run gets a new sandbox, and what an earlier one installed is gone with it.
        # A gate that imports or starts the project needs its dependencies first, whether or
        # not the plan listed `install` for this task (a Node `compile` needs node_modules too).
        needs_install = set(NEEDS_COMPILE)
        adapters = [adapter, front.adapter if front is not None else None]
        if any(a is not None and a.image.startswith("node") for a in adapters):
            needs_install.add("compile")
        if (
            "install" not in wanted
            and needs_install.intersection(g for g in wanted if g not in reuse)
            and self.sandboxes is not None
            and self.sandboxes.client.egress
        ):
            wanted.insert(0, "install")
        ref: SandboxRef | None = None
        web: dict[str, GateOutcome] | None = None  # one browser audit for both of its gates

        async def open_sandbox() -> SandboxRef | None:
            if self.sandboxes is None or (adapter is None and front is None):
                return None
            return await self.sandboxes.open(
                organization_id=organization_id,
                project_id=project_id,
                workdir=workdir,
                kind="task" if scope == "task" else "gate",
                run_id=run_id,
                task_id=task_id,
            )

        async def one(gate: str) -> GateOutcome:
            nonlocal web
            if gate == "requirements_coverage" and scope == "task":
                # Coverage is the run's: one task does not implement and test every
                # requirement (a requirements task planned with it failed on the
                # features nobody had built yet). Its checkpoints compute it.
                return GateOutcome(
                    gate,
                    "warn",
                    reason="requirements coverage is checked at the run's checkpoints, "
                    "not on one task",
                )
            if gate == "requirements_coverage":
                return await self._coverage(organization_id, project_id, run_id, commit_sha)
            if gate == "code_review":
                return await self._reviews(organization_id, project_id, run_id)
            if gate == "extend_rules":
                return await self._extend_rules(
                    _Bound(organization_id, project_id, run_id, task_id, commit_sha),
                    workdir,
                    scope,
                )
            if gate == "security":
                return await self._security(workdir, adapter, front, ref, scope)
            if gate == "visual_parity":
                return await self._visual_parity(ref, front, scope, outcomes)
            if gate == "e2e_tests":
                return await self._e2e_tests(
                    _Bound(organization_id, project_id, run_id, task_id, commit_sha),
                    adapter,
                    front,
                    ref,
                    scope,
                    outcomes,
                    # A release's final checkpoint records the phase's demo.
                    record=scope == "final",
                )
            if gate in webaudit.GATES:
                if web is None:
                    web = await self._web_audit(
                        adapter, front, ref, scope, outcomes, advisory=advisory
                    )
                return web[gate]
            if gate == "equivalence":
                return await self._equivalence(
                    organization_id, run_id, adapter, ref, scope, outcomes, checkpoint_name
                )
            if gate == "regression_tests":
                return await self._regression(
                    _Bound(organization_id, project_id, run_id, task_id, commit_sha),
                    adapter,
                    front,
                    ref,
                    scope,
                    outcomes,
                    baseline=baseline,
                )
            return await self._one(gate, adapter, front, ref, outcomes, scope, areas=areas)

        def losses() -> int:
            count = getattr(self.sandboxes.client, "losses", None) if self.sandboxes else None
            return int(count(workdir)) if callable(count) else 0

        async def run_gate(gate: str) -> tuple[GateOutcome, bool]:
            """The gate's outcome, and whether its sandbox was lost while it ran: a command
            polled in a sandbox the runner no longer has, or a sandbox made again under it
            (then the gate ran without what the earlier gates installed)."""
            before = losses()
            try:
                outcome = await one(gate)
            except SandboxLostError as exc:  # infrastructure, not a verdict (08 §B3)
                return GateOutcome(gate, "error", reason=f"sandbox lost: {exc}"), True
            except SandboxUnavailableError as exc:
                return GateOutcome(gate, "error", reason=f"sandbox unavailable: {exc}"), False
            return outcome, losses() > before and outcome.status in {"fail", "error"}

        refreshed = False  # a lost sandbox is replaced once per run of the gates
        # No sandbox to be had (the organization's quota or the host stayed full): every gate
        # that needs one is an infrastructure error, for the caller's infrastructure policy.
        unavailable: SandboxUnavailableError | None = None
        try:
            ref = await open_sandbox() if any(g not in reuse for g in wanted) else None
        except SandboxUnavailableError as exc:
            ref, unavailable = None, exc
        try:
            for gate in wanted:
                if gate in reuse:
                    outcomes.append(reuse[gate])
                    await self._persist(
                        checkpoint_name, organization_id, project_id, run_id, task_id, scope,
                        attempt, commit_sha, reuse[gate],
                    )  # fmt: skip
                    continue
                if unavailable is not None:
                    outcome = GateOutcome(
                        gate, "error", reason=f"sandbox unavailable: {unavailable}"
                    )
                    outcomes.append(outcome)
                    continue
                outcome, lost = await run_gate(gate)
                if lost and not refreshed and self.sandboxes is not None:
                    # The runner lost the sandbox under the gate (restarted, reaped, evicted):
                    # the gate starts over in a new one, once, with the dependencies the
                    # earlier install put in the lost sandbox installed again.
                    refreshed = True
                    log.warning(
                        "gates.sandbox_lost", run_id=str(run_id), gate=gate, reason=outcome.reason
                    )
                    if ref is not None:
                        await self.sandboxes.close(ref)
                        ref = None
                    try:
                        ref = await open_sandbox()
                    except SandboxUnavailableError as exc:
                        unavailable = exc
                        outcome = GateOutcome(gate, "error", reason=f"sandbox unavailable: {exc}")
                        outcomes.append(outcome)
                        continue
                    web = None
                    ready = True
                    if gate != "install" and any(o.gate_type == "install" for o in outcomes):
                        installed, lost = await run_gate("install")
                        if installed.status != "pass":
                            ready = False
                            outcome = GateOutcome(
                                gate,
                                "error",
                                reason="the sandbox was lost and its dependencies could not be "
                                f"installed again: {installed.reason or installed.status}",
                            )
                    if ready:
                        outcome, lost = await run_gate(gate)
                if lost and outcome.status != "error":
                    outcome = GateOutcome(
                        gate, "error", reason=f"the sandbox was lost again: {outcome.reason}"
                    )
                outcomes.append(outcome)
                await self._persist(
                    checkpoint_name,
                    organization_id,
                    project_id,
                    run_id,
                    task_id,
                    scope,
                    attempt,
                    commit_sha,
                    outcome,
                )
        finally:
            if ref is not None and self.sandboxes is not None:
                await self.sandboxes.close(ref)
        return outcomes

    async def run_settled(
        self, *, waits: tuple[float, ...] = INFRA_GATE_WAITS_S, **gate_run: Any
    ) -> list[GateOutcome]:
        """:meth:`run`, then the gates that hit infrastructure trouble (``error``: a busy or
        restarted sandbox host) once more after each of ``waits``, until none is left; each
        gate's outcome is its last. A task's attempt whose gates could not run used to be thrown
        away whole (the agent's work done again later) for one busy minute of the sandbox host;
        a checkpoint's job, delivered again from its start."""
        outcomes = await self.run(**gate_run)
        for wait in waits:
            errors = [o.gate_type for o in outcomes if o.status == "error"]
            if not errors:
                break
            log.info(
                "gates.retry_after_infra",
                run_id=str(gate_run.get("run_id")),
                gates=errors,
                wait_s=wait,
            )
            await asyncio.sleep(wait)
            again = {o.gate_type: o for o in await self.run(**{**gate_run, "gates": errors})}
            outcomes = [again.get(o.gate_type, o) for o in outcomes]
        return outcomes

    async def _one(
        self,
        gate: str,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        ref: SandboxRef | None,
        done: list[GateOutcome],
        scope: str,
        *,
        areas: frozenset[Area] | None = None,
    ) -> GateOutcome:
        if self.sandboxes is None or ref is None:
            reason = (
                "no sandbox backend is configured"
                if self.sandboxes is None
                else ("no technology adapter matches this project")
            )
            return GateOutcome(gate, "not_run", reason=reason)
        if gate in NEEDS_COMPILE and any(
            o.gate_type == "compile" and o.status == "fail" for o in done
        ):
            return GateOutcome(gate, "not_run", reason="prerequisite compile failed")
        stacks = [Stack(adapter)] if adapter is not None else []
        stacks += [front] if front is not None else []
        if gate == "install":
            if not self.sandboxes.client.egress:
                return GateOutcome(
                    gate,
                    "not_run",
                    reason="installs run only in an isolated sandbox with the egress proxy",
                )
            return _merged(
                gate,
                [
                    await self._command(
                        gate,
                        ref,
                        command,
                        scope,
                        egress=stack.adapter.egress_profile,
                        cwd=stack.root,
                        image=stack.adapter.image,
                    )
                    for stack in stacks
                    if (command := stack.adapter.install_cmd(stack.path(ref.workdir))) is not None
                ],
            )
        if gate == "compile":
            return _merged(
                gate,
                [
                    await self._command(
                        gate,
                        ref,
                        stack.adapter.compile_cmd(),
                        scope,
                        cwd=stack.root,
                        image=stack.adapter.image,
                    )
                    for stack in stacks
                ],
            )
        if gate in FRONTEND_GATES:
            if front is None:
                return GateOutcome(gate, "not_run", reason="the project has no frontend")
            if gate == "build":
                return await self._build(ref, front, scope)
            return await self._start(ref, front.adapter, scope, stack=front)
        if adapter is None:
            if gate == "unit_tests" and front is not None:  # a frontend-only project
                return await self._tests(ref, front.adapter, scope, gate, {}, stack=front)
            return GateOutcome(gate, "not_run", reason="the project has no backend")
        if gate == "unit_tests":
            # A full-stack project's frontend tests are unit tests too; a frontend without test
            # files is not a failure of this gate (vitest exits non-zero when it finds none).
            front_tests = front is not None and await asyncio.to_thread(
                _has_js_tests, front.path(ref.workdir)
            )
            # At task scope, the stacks the task touched (``areas``; None: every stack). A
            # frontend task whose frontend has no tests still runs the backend's, as before.
            run_front = front_tests and (areas is None or "frontend" in areas)
            run_back = areas is None or "backend" in areas or not run_front
            parts = []
            if run_back:
                env = await self._database_env(ref, adapter)
                parts.append(await self._tests(ref, adapter, scope, "unit_tests", env))
            if run_front and front is not None:
                parts.append(await self._tests(ref, front.adapter, scope, gate, {}, stack=front))
            outcome = _merged(gate, parts)
            if areas is not None:
                ran = [
                    name for name, yes in (("backend", run_back), ("frontend", run_front)) if yes
                ]
                outcome.metrics["stacks"] = ran
                outcome.metrics["untouched_stacks"] = sorted(
                    {"backend", "frontend"} - set(areas) - set(ran)
                )
            return outcome
        if gate == "api_tests":
            return await self._api_tests(ref, adapter, scope)
        if gate == "integration_tests":
            return await self._integration_tests(ref, adapter, scope)
        if gate == "backend_start":
            return await self._start(ref, adapter, scope)
        if gate == "db_migration":
            return await self._migration(ref, adapter, scope)
        if gate == "runtime":
            return await self._runtime(ref, adapter, scope)
        if gate == "api_contract":
            return await self._contract(ref, adapter, front, scope)
        return GateOutcome(gate, "not_run", reason=f"the {gate} gate is not implemented yet")

    async def _command(
        self,
        gate: str,
        ref: SandboxRef,
        argv: list[str],
        scope: str,
        egress: str | None = None,
        cwd: str = ".",
        image: str | None = None,
        *,
        tags: ExecTags = GATE_TAGS,
    ) -> GateOutcome:
        assert self.sandboxes is not None
        exec_id, result = await self.sandboxes.exec(
            ref,
            argv,
            timeout_s=TIMEOUTS.get(gate, 900),
            egress=egress,
            cwd=cwd,
            image=image,
            **tags.of(gate, scope),
        )
        outcome = GateOutcome(
            gate,
            "pass",
            exec_ids=[exec_id],
            exit_code=result.exit_code,
            command=argv,
            duration_ms=result.duration_ms,
        )
        if result.status != "exited":
            outcome.status, outcome.reason = "error", f"command {result.status}"
        elif result.exit_code != 0:
            outcome.status = "fail"
            outcome.blockers = [_tail_blocker(gate, result.output_tail)]
            trouble = _network_trouble(result.output_tail) if egress is not None else None
            if trouble is not None:
                # A download that could not reach its registry (a dropped connection, DNS, the
                # proxy's 503) is infrastructure: asked again after a wait, never counted
                # against the task. Counted, a minute without internet used up an install's
                # attempts ("No matching distribution found") and stopped the whole run.
                outcome.status, outcome.reason = "error", f"network trouble: {trouble}"[:300]
        return outcome

    async def _build(self, ref: SandboxRef, front: Stack, scope: str) -> GateOutcome:
        """The frontend's production build (08 §B2); its output directory (``dist/``,
        ``.next/``) is measured, then removed when this gate created it, so build output never
        reaches the repository."""
        argv = front.adapter.build_cmd()
        if argv is None:
            return GateOutcome("build", "not_run", reason="the frontend has no build step")
        dist = front.path(ref.workdir) / front.adapter.build_dir
        existed = await asyncio.to_thread(dist.exists)
        try:
            outcome = await self._command(
                "build", ref, argv, scope, cwd=front.root, image=front.adapter.image
            )
            if outcome.status == "pass":
                files, size = await asyncio.to_thread(_measure, dist)
                outcome.metrics = {"dist_files": files, "dist_bytes": size}
        finally:
            if not existed:
                await asyncio.to_thread(shutil.rmtree, dist, True)
        return outcome

    async def _database_env(self, ref: SandboxRef, adapter: TechnologyAdapter) -> dict[str, str]:
        """A new empty database for one gate, as the adapter's environment; empty when the
        backend has no database service."""
        assert self.sandboxes is not None
        if not uses_database_service(adapter):
            return {}
        server = await self.sandboxes.client.database(ref.workdir, image=adapter.image)
        return adapter.database_env(server) if server is not None else {}

    async def _migration(
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str
    ) -> GateOutcome:
        """Up to head, down one, up again on a fresh database (08 §B2). A tool with no
        downgrade is applied twice: the second run must find nothing to do and succeed."""
        assert self.sandboxes is not None
        plan = await asyncio.to_thread(adapter.migration, ref.workdir)
        if plan is None:
            return GateOutcome("db_migration", "not_run", reason="the project has no migrations")
        name = f"{SQLITE_PREFIX}{uuid7().hex}.sqlite3"
        env = await self._database_env(ref, adapter)
        server = bool(env)
        if not env:
            if not plan.sqlite:
                return GateOutcome(
                    "db_migration",
                    "not_run",
                    reason=f"{plan.tool} migrations need a database service; this sandbox has none",
                    metrics={"tool": plan.tool},
                )
            env = {plan.env_key: plan.sqlite_url.format(name=name)}
        outcome = GateOutcome(
            "db_migration",
            "pass",
            command=plan.up,
            metrics={"tool": plan.tool, "database": "postgres" if server else "sqlite"},
        )
        steps = list(zip(MIGRATION_STEPS, (plan.up, plan.down_one, plan.up), strict=True))
        if plan.down_one is None:
            outcome.metrics["downgrade"] = "unsupported"
        duration = 0
        try:
            for step, argv in steps:
                if argv is None:
                    continue
                exec_id, result = await self.sandboxes.exec(
                    ref,
                    argv,
                    origin="gate",
                    timeout_s=TIMEOUTS["db_migration"],
                    gate_type="db_migration",
                    gate_scope=scope,
                    env=env,
                    image=adapter.image,  # the stack's own tools (alembic, artisan, prisma)
                )
                outcome.exec_ids.append(exec_id)
                outcome.exit_code = result.exit_code
                duration += result.duration_ms or 0
                if result.status != "exited":
                    outcome.status, outcome.reason = "error", f"{step} {result.status}"
                    break
                if result.exit_code != 0:
                    blocker = _tail_blocker("db_migration", result.output_tail)
                    blocker["id"] = f"db_migration-{step}"
                    blocker["summary"] = f"{step} failed: {blocker['summary']}"[:300]
                    outcome.status, outcome.blockers = "fail", [blocker]
                    outcome.command = argv
                    break
                outcome.metrics[step] = "ok"
        finally:
            for suffix in ("", "-journal", "-wal", "-shm"):
                await asyncio.to_thread((ref.workdir / f"{name}{suffix}").unlink, missing_ok=True)
        outcome.duration_ms = duration
        return outcome

    async def _migrated(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        gate: str,
        *,
        tags: ExecTags = GATE_TAGS,
    ) -> tuple[dict[str, str], list[UUID], GateOutcome | None]:
        """A new database with the migrations applied, as a deployment would have it (08 §D):
        its environment, the migration's exec, and the gate's outcome when the migration failed.
        Without a database service a project with migrations gets a SQLite file in its work
        directory (the caller removes it with ``_drop_sqlite``); a project without migrations
        gets nothing."""
        assert self.sandboxes is not None
        env = await self._database_env(ref, adapter)
        plan = await asyncio.to_thread(adapter.migration, ref.workdir)
        if plan is None or (not env and not plan.sqlite):
            return env, [], None
        database = "postgres"
        if not env:
            env = {
                plan.env_key: plan.sqlite_url.format(name=f"{SQLITE_PREFIX}{uuid7().hex}.sqlite3")
            }
            database = "sqlite"
        exec_id, result = await self.sandboxes.exec(
            ref,
            plan.up,
            timeout_s=TIMEOUTS["db_migration"],
            env=env,
            image=adapter.image,
            **tags.of(gate, scope),
        )
        if result.status == "exited" and result.exit_code == 0:
            return env, [exec_id], None
        await self._drop_sqlite(ref, env)
        failed = GateOutcome(
            gate,
            "fail" if result.status == "exited" else "error",
            exec_ids=[exec_id],
            exit_code=result.exit_code,
            command=plan.up,
            duration_ms=result.duration_ms,
            metrics={"database": database},
        )
        if result.status == "exited":
            blocker = _tail_blocker(gate, result.output_tail)
            blocker["id"] = "start-migrate"
            blocker["summary"] = f"the migrations failed: {blocker['summary']}"[:300]
            failed.blockers = [blocker]
        else:
            failed.reason = f"migrations {result.status}"
        return env, [exec_id], failed

    @staticmethod
    async def _drop_sqlite(ref: SandboxRef, env: dict[str, str]) -> None:
        """Remove the SQLite file ``_migrated`` made for a gate, with its journal files."""
        for value in env.values():
            found = SQLITE_FILE.search(value)
            if found is None:
                continue
            name = found.group(0)
            for suffix in ("", "-journal", "-wal", "-shm"):
                await asyncio.to_thread((ref.workdir / f"{name}{suffix}").unlink, missing_ok=True)

    @staticmethod
    def _sqlite_file(ref: SandboxRef, env: dict[str, str]) -> Path | None:
        """The SQLite file ``_migrated`` made for this work directory, when it made one."""
        for value in env.values():
            found = SQLITE_FILE.search(value)
            if found is not None:
                return ref.workdir / found.group(0)
        return None

    @staticmethod
    def _database_kind(env: dict[str, str]) -> str | None:
        if not env:
            return None
        sqlite = any(v.startswith("sqlite:") or SQLITE_FILE.search(v) for v in env.values())
        return "sqlite" if sqlite else "postgres"

    async def _healthy(
        self, handle: ServiceHandle, adapter: TechnologyAdapter, *, any_answer: bool = False
    ) -> tuple[int | None, str]:
        """Wait for the started server: its last health status and what went wrong, if anything.
        With ``any_answer`` (the source application, whose routes are its own) any answer below
        500 is being up: a real application rarely has the health route the gates require of a
        generated one, and a 404 there still says the server runs."""
        assert self.sandboxes is not None
        client = self.sandboxes.client
        started = time.perf_counter()
        status_code: int | None = None
        last_error = ""
        while time.perf_counter() - started < self.probe_timeout_s:
            exited = await client.service_exit(handle)
            if exited is not None:
                last_error = f"the server exited with code {exited}"
                break
            status_code = await client.probe(handle, adapter.health_path)
            if (
                status_code is not None
                and status_code < 500
                and (any_answer or getattr(adapter, "health_any_answer", False))
            ):
                # A stack whose probe path sits behind sign-in (Spring Boot's /): answering at
                # all, without a server error, is being up.
                status_code = 200
            if status_code == 200:
                break
            if status_code is None:
                last_error = "the server is not answering"
            await asyncio.sleep(0.5)
        return status_code, last_error

    async def _integration_tests(
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str
    ) -> GateOutcome:
        gate = "integration_tests"
        if not await asyncio.to_thread(adapter.has_tests, ref.workdir, "integration"):
            return GateOutcome(gate, "not_run", reason="the project has no integration tests")
        env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
        if failed is not None:
            return failed
        outcome = await self._tests(ref, adapter, scope, gate, env)
        outcome.exec_ids = [*migrated, *outcome.exec_ids]
        return outcome

    async def _api_tests(
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str
    ) -> GateOutcome:
        """The API suite against a started backend and its migrated database (08 §B2)."""
        assert self.sandboxes is not None
        gate = "api_tests"
        if not await asyncio.to_thread(adapter.has_tests, ref.workdir, "api"):
            return GateOutcome(gate, "not_run", reason="the project has no API tests")
        env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
        if failed is not None:
            return failed
        port = _free_port()
        argv = adapter.dev_cmd(port)
        server_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            "backend",
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "dev")} or None,
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, ref.workdir),
        )
        started = time.perf_counter()
        output = ""
        outcome: GateOutcome | None = None
        try:
            status_code, last_error = await self._healthy(handle, adapter)
            if status_code == 200:
                suite_env = {**env, "APP_BASE_URL": f"http://127.0.0.1:{port}"}
                outcome = await self._tests(ref, adapter, scope, gate, suite_env)
        finally:
            output = await client.stop_service(handle)
            await self._drop_sqlite(ref, env)
            await self.sandboxes.record_end(
                ref,
                server_id,
                ExecResult(
                    status="killed",
                    exit_code=None,
                    stdout="",
                    stderr=output[-8000:],
                    duration_ms=round((time.perf_counter() - started) * 1000),
                ),
            )
        if outcome is None:
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            return GateOutcome(
                gate,
                "fail",
                exec_ids=[*migrated, server_id],
                command=argv,
                metrics={"probe": adapter.health_path, "status_code": status_code},
                blockers=[
                    {
                        "id": "api-start",
                        "severity": "error",
                        "summary": f"the backend did not become healthy: {detail}",
                        "excerpt": output[-2000:],
                    }
                ],
            )
        outcome.exec_ids = [*migrated, server_id, *outcome.exec_ids]
        return outcome

    async def _contract(
        self, ref: SandboxRef, adapter: TechnologyAdapter, front: Stack | None, scope: str
    ) -> GateOutcome:
        """Every API call the frontend makes has a backend route (:mod:`aifp.gates.contract`).

        The routes come from the started backend's OpenAPI document, read by a short script in
        the sandbox; a backend that publishes none, or a non-Python one, is ``not_run``."""
        assert self.sandboxes is not None
        gate = "api_contract"
        if front is None:
            return GateOutcome(gate, "not_run", reason="the project has no frontend")
        if not adapter.image.startswith("python"):
            return GateOutcome(gate, "not_run", reason="routes are read from Python backends only")
        env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
        if failed is not None:
            return failed
        port = _free_port()
        argv = adapter.dev_cmd(port)
        server_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            "backend",
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "dev")} or None,
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, ref.workdir),
        )
        started = time.perf_counter()
        name = f".aifp-routes-{uuid7().hex}.json"
        listed: dict[str, Any] | None = None
        exec_ids: list[UUID] = [*migrated, server_id]
        last_error, status_code = "", None
        try:
            status_code, last_error = await self._healthy(handle, adapter)
            if status_code == 200:
                script = ["python", "-c", contract.ROUTES_SCRIPT, f"http://127.0.0.1:{port}", name]
                exec_id, _ = await self.sandboxes.exec(
                    ref,
                    script,
                    origin="gate",
                    timeout_s=60,
                    gate_type=gate,
                    gate_scope=scope,
                    image=adapter.image,
                )
                exec_ids.append(exec_id)
                listed = await asyncio.to_thread(_read_json, ref.workdir / name)
        finally:
            await asyncio.to_thread((ref.workdir / name).unlink, missing_ok=True)
            output = await client.stop_service(handle)
            await self._drop_sqlite(ref, env)
            await self.sandboxes.record_end(
                ref,
                server_id,
                ExecResult(
                    status="killed",
                    exit_code=None,
                    stdout="",
                    stderr=output[-8000:],
                    duration_ms=round((time.perf_counter() - started) * 1000),
                ),
            )
        if listed is None:
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            return GateOutcome(
                gate,
                "fail",
                exec_ids=exec_ids,
                command=argv,
                blockers=[
                    {
                        "id": "contract-start",
                        "severity": "error",
                        "summary": f"the backend did not become healthy: {detail}",
                        "excerpt": output[-2000:],
                    }
                ],
            )
        if not listed.get("found"):
            return GateOutcome(
                gate, "not_run", exec_ids=exec_ids, reason="the backend publishes no OpenAPI"
            )
        routes = [
            contract.Route(str(m), str(p))
            for m, p in listed.get("routes") or []
            if isinstance(m, str) and isinstance(p, str)
        ]
        prefix = "" if front.root in {"", "."} else f"{front.root}/"
        gaps, checked = await asyncio.to_thread(
            contract.check,
            front.path(ref.workdir),
            routes,
            repo_root=ref.workdir,
            front_prefix=prefix,
        )
        outcome = GateOutcome(
            gate,
            "fail" if gaps else "pass",
            exec_ids=exec_ids,
            command=argv,
            duration_ms=round((time.perf_counter() - started) * 1000),
            metrics={"calls_checked": checked, "routes": len(routes), "missing": len(gaps)},
        )
        outcome.blockers = [
            {
                "id": f"contract-{i + 1}",
                "severity": "error",
                "file": g.call.file,
                "line": g.call.line,
                "summary": f"{g.label} has no backend route",
                "target": g.target,
            }
            for i, g in enumerate(gaps)
        ]
        return outcome

    async def _cut_over_through(
        self, organization_id: UUID, run_id: UUID, module: str
    ) -> list[str]:
        """``module`` and the modules cut over before it, from the order planned with the run."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            found = await session.scalar(
                text(
                    "SELECT mapping_summary -> 'cutover' -> 'order' FROM migration_jobs "
                    "WHERE run_id = :r"
                ),
                {"r": run_id},
            )
        order = [str(e.get("key")) for e in found or [] if isinstance(e, dict)]
        return order[: order.index(module) + 1] if module in order else [module]

    async def _known_differences(self, organization_id: UUID, run_id: UUID) -> list[dict[str, Any]]:
        """The known differences approved with the dossier the migration started from."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            found = await session.scalar(
                text(
                    "SELECT params -> 'migration' -> 'dossier' -> 'known_differences' "
                    "FROM execution_runs WHERE id = :r"
                ),
                {"r": run_id},
            )
        return [d for d in found or [] if isinstance(d, dict)]

    async def _golden(self, organization_id: UUID, run_id: UUID) -> list[dict[str, Any]] | None:
        """The run's golden cases: its newest ``golden_cases`` artifact, None when it has none."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            row = (
                await session.execute(
                    text(
                        "SELECT inline_content, object_key FROM task_artifacts WHERE run_id = :r "
                        "AND type = 'golden_cases' ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"r": run_id},
                )
            ).one_or_none()
        if row is None:
            return None
        content = row.inline_content
        if content is None:
            if self.store is None or row.object_key is None:
                return None
            content = (await self.store.read_head(row.object_key, MAX_GOLDEN_BYTES)).decode()
        return golden.from_jsonl(content)

    async def _seed_snapshot(
        self, organization_id: UUID, run_id: UUID
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The source's seed data the run kept (P6 slice 8): its rows and metadata, or None."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            row = (
                await session.execute(
                    text(
                        "SELECT inline_content, object_key, metadata FROM task_artifacts "
                        "WHERE run_id = :r AND type = :kind AND name = :name "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"r": run_id, "kind": snapshot.ARTIFACT_KIND, "name": snapshot.ARTIFACT_NAME},
                )
            ).one_or_none()
        if row is None:
            return None
        content = row.inline_content
        if content is None:
            if self.store is None or row.object_key is None:
                return None
            content = (await self.store.read_head(row.object_key, MAX_SNAPSHOT_BYTES)).decode()
        return json.loads(content), dict(row.metadata or {})

    async def _load_seed(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        env: dict[str, str],
        seed: tuple[list[dict[str, Any]], dict[str, Any]],
        scope: str,
    ) -> tuple[dict[str, Any], UUID | None]:
        """The seed data loaded into the target's migrated database and verified there
        (:mod:`aifp.migration.dataload`): the script's result, and its exec."""
        assert self.sandboxes is not None
        tables, meta = seed
        plan = await asyncio.to_thread(adapter.migration, ref.workdir)
        key = plan.env_key if plan is not None else "DATABASE_URL"
        if key not in env:
            return {"error": "the target has no migrated database to load the seed data into"}, None
        token = uuid7().hex
        args_name = dataload.ARGS_FILE.format(token=token)
        out_name = dataload.OUT_FILE.format(token=token)
        document = dataload.args_document(tables, list(meta.get("entity_tables") or []))
        try:
            await asyncio.to_thread((ref.workdir / args_name).write_text, document, "utf-8")
            exec_id, result = await self.sandboxes.exec(
                ref,
                ["python", "-c", dataload.LOAD_SCRIPT, key, args_name, out_name],
                origin="gate",
                timeout_s=TIMEOUTS["db_migration"],
                gate_type="equivalence",
                gate_scope=scope,
                env=env,
                image=adapter.image,
            )
            found = await asyncio.to_thread(_read_json, ref.workdir / out_name)
        finally:
            for name in (args_name, out_name):
                await asyncio.to_thread((ref.workdir / name).unlink, missing_ok=True)
        if found is None:
            tail = result.output_tail.strip()[-400:]
            return {"error": f"the loader did not finish: {tail or result.status}"}, exec_id
        return found, exec_id

    async def _equivalence(
        self,
        organization_id: UUID,
        run_id: UUID,
        adapter: TechnologyAdapter | None,
        ref: SandboxRef | None,
        scope: str,
        done: list[GateOutcome],
        checkpoint_name: str | None = None,
    ) -> GateOutcome:
        """The migration's golden cases replayed on the started target (15 §5.9,
        :mod:`aifp.gates.equivalence`). At a cut-over checkpoint of an incremental migration
        (15 §10) only the cases of the modules cut over so far are replayed: the others are
        not written yet."""
        gate = "equivalence"
        cases = await self._golden(organization_id, run_id)
        if not cases:
            return GateOutcome(gate, "not_run", reason="the run has no golden cases")
        module = incremental.module_of_checkpoint(checkpoint_name)
        if module is not None:
            cases = equivalence.for_cutover(
                cases, await self._cut_over_through(organization_id, run_id, module)
            )
            if not cases:
                return GateOutcome(
                    gate, "not_run", reason=f"the {module} module has no golden cases"
                )
        if self.sandboxes is None or ref is None:
            return GateOutcome(gate, "not_run", reason="no sandbox backend is configured")
        if adapter is None:
            return GateOutcome(gate, "not_run", reason="the project has no backend")
        if any(o.gate_type == "compile" and o.status == "fail" for o in done):
            return GateOutcome(gate, "not_run", reason="prerequisite compile failed")
        if not adapter.image.startswith("python"):
            return GateOutcome(gate, "not_run", reason="cases are replayed on Python targets only")
        env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
        if failed is not None:
            return failed
        # The source's seed data in the target before it starts, and the copy verified (P6
        # slice 9, 15 §5.6): a difference is a blocker like a differing answer.
        seed = await self._seed_snapshot(organization_id, run_id)
        loaded: dict[str, Any] | None = None
        if seed is not None:
            loaded, load_exec = await self._load_seed(ref, adapter, env, seed, scope)
            migrated = [*migrated, *([load_exec] if load_exec is not None else [])]
        port = _free_port()
        argv = adapter.dev_cmd(port)
        server_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            "backend",
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "dev")} or None,
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, ref.workdir),
        )
        started = time.perf_counter()
        token = uuid7().hex
        cases_name, out_name = f".aifp-cases-{token}.json", f".aifp-eq-{token}.json"
        replay: dict[str, Any] | None = None
        exec_ids: list[UUID] = [*migrated, server_id]
        last_error, status_code, replay_tail = "", None, ""
        try:
            await asyncio.to_thread(
                (ref.workdir / cases_name).write_text, json.dumps(cases), "utf-8"
            )
            status_code, last_error = await self._healthy(handle, adapter)
            if status_code == 200:
                # With seed data, the replay also reads the entities' tables around every
                # write made as the seeded user (P6 slice 12): their effects.
                plan = await asyncio.to_thread(adapter.migration, ref.workdir)
                key = plan.env_key if plan is not None else "DATABASE_URL"
                tables = list(seed[1].get("entity_tables") or []) if seed else []
                read = [key, json.dumps(tables)] if tables and key in env else []
                script = ["python", "-c", equivalence.REPLAY_SCRIPT, f"http://127.0.0.1:{port}",
                          cases_name, out_name, *read]  # fmt: skip
                exec_id, result = await self.sandboxes.exec(
                    ref,
                    script,
                    origin="gate",
                    timeout_s=TIMEOUTS[gate],
                    gate_type=gate,
                    gate_scope=scope,
                    env=env or None,
                    image=adapter.image,
                )
                exec_ids.append(exec_id)
                replay_tail = result.output_tail
                replay = await asyncio.to_thread(_read_json, ref.workdir / out_name)
        finally:
            for name in (cases_name, out_name):
                await asyncio.to_thread((ref.workdir / name).unlink, missing_ok=True)
            output = await client.stop_service(handle)
            await self._drop_sqlite(ref, env)
            await self.sandboxes.record_end(
                ref,
                server_id,
                ExecResult(
                    status="killed",
                    exit_code=None,
                    stdout="",
                    stderr=output[-8000:],
                    duration_ms=round((time.perf_counter() - started) * 1000),
                ),
            )
        duration = round((time.perf_counter() - started) * 1000)
        if status_code != 200:
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            return GateOutcome(
                gate,
                "fail",
                exec_ids=exec_ids,
                command=argv,
                duration_ms=duration,
                blockers=[
                    {
                        "id": "equivalence-start",
                        "severity": "error",
                        "summary": f"the backend did not become healthy: {detail}",
                        "excerpt": output[-2000:],
                    }
                ],
            )
        if replay is None:
            return GateOutcome(
                gate,
                "error",
                exec_ids=exec_ids,
                command=argv,
                duration_ms=duration,
                reason=f"the replay did not finish: {replay_tail.strip()[-300:]}",
            )
        equivalence.with_effects(replay)
        verdicts = golden.evaluate(cases, replay)
        # Differences a person approved with the transformation dossier are reported, not failed.
        known = await self._known_differences(organization_id, run_id)
        verdicts, waived = equivalence.waive(verdicts, known)
        outcome = GateOutcome(
            gate,
            "pass",
            exec_ids=exec_ids,
            command=argv,
            duration_ms=duration,
            metrics=equivalence.metrics(verdicts),
            blockers=equivalence.blockers(verdicts, ref.workdir),
        )
        if known:
            outcome.metrics["known_differences"] = waived
        if seed is not None and loaded is not None:
            outcome.metrics["data"] = dataload.metrics(loaded, seed[1].get("snapshot_id"))
            outcome.blockers.extend(dataload.blockers(loaded))
        missing = outcome.metrics["endpoints_total"] - outcome.metrics["endpoints_recorded"]
        if outcome.blockers:
            outcome.status = "fail"
        elif outcome.metrics["runtime_cases"] == 0:
            outcome.status, outcome.reason = "warn", equivalence.NOT_RUN_REASON
        elif missing:
            # 15 §5.9: every in-scope endpoint needs a runtime case; the others only have static
            # ones (a route, or requests the source answered only for a signed-in user).
            outcome.status = "warn"
            outcome.reason = (
                f"{missing} of {outcome.metrics['endpoints_total']} endpoints have no case "
                "recorded on the source, only static ones"
            )
        if outcome.status == "warn" and outcome.metrics["unverified"]:
            outcome.reason = (outcome.reason or "") + (
                f"; {outcome.metrics['unverified']} cases could not be checked "
                "(the target publishes no OpenAPI document)"
            )
        if outcome.status == "pass" and outcome.metrics["unverified"]:
            outcome.status = "warn"
            outcome.reason = (
                f"{outcome.metrics['unverified']} cases could not be checked "
                "(the target publishes no OpenAPI document)"
            )
        await self._record_equivalence(organization_id, run_id, outcome)
        return outcome

    async def run_source(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        run_id: UUID,
        workdir: Path,
        cases: list[dict[str, Any]] | None = None,
        introspect: bool = False,
        pages: list[dict[str, str]] | None = None,
        seed: bool = False,
        seeded_cases: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
        effect_tables: list[str] | None = None,
    ) -> SourceRun:
        """The source application in ``workdir``, installed in its own sandbox image once:

        - with ``introspect``, its routes as its framework lists them (15 §5.2), when the
          adapter can list them (:mod:`aifp.analysis.introspection`);
        - with ``cases``, what it answers to the golden cases' requests (15 §5.8,
          :mod:`aifp.migration.recording`): built and started as a deployment runs it, on a
          freshly migrated empty database;
        - with ``pages`` (``{key, path}``), screenshots of them in that same session, by the
          runner's browser companion (P6 UI slice 2);
        - with ``seed``, its own seeder run on that database before anything is sent, and the
          seeded rows read back (P6 slices 8 and 10, 15 §5.6/§5.8): the data a migration
          carries, and the data the cases are recorded on; ``seeded_cases`` builds the cases
          only that data can answer (``golden.seeded``), recorded with the others.

        Nothing it does is a gate result: the recording's commands are the ``equivalence``
        gate's evidence, the listing's the orchestrator's. Each part says why it did not happen."""
        result = SourceRun()
        wanted = [c for c in cases or [] if recording.recordable(c)]

        def stop(reason: str) -> SourceRun:
            if cases is not None and result.answers is None:
                result.reason = result.reason or reason
            if introspect and result.routes is None:
                result.routes_reason = result.routes_reason or reason
            if pages and result.shots is None:
                result.shots_reason = result.shots_reason or reason
            if seed and result.snapshot is None:
                result.snapshot_reason = result.snapshot_reason or reason
            return result

        if cases is not None and not wanted:
            result.reason = "no case sends a request"
        adapter = await asyncio.to_thread(detect, workdir)
        lister = getattr(adapter, "introspect_cmd", None) if adapter is not None else None
        if introspect and adapter is not None and lister is None:
            result.routes_reason = "the framework's route listing is not available for this stack"
        if self.sandboxes is None:
            return stop("no sandbox backend is configured")
        if adapter is None:
            return stop("no adapter runs the source application")
        seed_cmd = getattr(adapter, "seed_cmd", None) if seed else None
        seeder: list[str] | None = seed_cmd(workdir) if seed_cmd is not None else None
        if seed and adapter is not None and seeder is None:
            result.snapshot_reason = "the source has no seeder the platform runs"
        if not wanted and not pages and seeder is None and (not introspect or lister is None):
            return stop("nothing to do")
        install = adapter.install_cmd(workdir)
        if install is not None and not self.sandboxes.client.egress:
            return stop("installing the source's dependencies needs the egress proxy")
        gate, scope = "equivalence", "checkpoint"
        ref = await self.sandboxes.open(
            organization_id=organization_id,
            project_id=project_id,
            workdir=workdir,
            kind="gate",
            run_id=run_id,
            task_id=None,
        )
        try:
            if install is not None:
                installed = await self._command(
                    "install", ref, install, scope, egress=adapter.egress_profile,
                    image=adapter.image,
                )  # fmt: skip
                if installed.status != "pass":
                    return stop(_why("the dependencies could not be installed", installed))
            # A stack that cannot start without its database (Spring Boot) lists its routes
            # once the database is migrated; the others list them right after the install.
            late = (
                introspect
                and lister is not None
                and bool(getattr(adapter, "introspect_with_database", False))
            )
            if introspect and lister is not None and not late:
                result.routes, result.routes_reason = await self._list_routes(ref, adapter, lister)
                result.tool = str(getattr(adapter, "introspection_tool", "") or "") or None
            if not wanted and not pages and not late and seeder is None:
                return result
            build = adapter.build_cmd()
            if build is not None:
                built = await self._command(gate, ref, build, scope, image=adapter.image)
                if built.status != "pass":
                    return stop(_why("the production build failed", built))
            env, _, failed = await self._migrated(ref, adapter, scope, gate)
            if failed is not None:
                return stop(_why("the migrations failed", failed))
            if late:
                result.routes, result.routes_reason = await self._list_routes(
                    ref, adapter, lister, env
                )
                result.tool = str(getattr(adapter, "introspection_tool", "") or "") or None
                if not wanted and not pages and seeder is None:
                    await self._drop_sqlite(ref, env)
                    return result
            if seeder is not None:
                result.snapshot, result.snapshot_reason = await self._seeded(
                    ref, adapter, env, seeder, scope
                )
                if result.snapshot is not None and seeded_cases is not None and cases is not None:
                    result.seeded_cases = seeded_cases(result.snapshot)
                    wanted = [*wanted, *(c for c in result.seeded_cases if recording.recordable(c))]
            if wanted or pages:
                served = await self._serve(
                    ref, adapter, env, wanted, pages or [], scope, effect_tables or []
                )
                result.answers, served_reason, result.shots, result.shots_reason = served[:4]
                result.source_log = served[4]
                if cases is not None and result.answers is None:
                    result.reason = result.reason or served_reason
            await self._drop_sqlite(ref, env)
            return result
        except SandboxUnavailableError as exc:
            return stop(f"the sandbox was unavailable: {exc}")
        finally:
            await self.sandboxes.close(ref)

    async def _seeded(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        env: dict[str, str],
        seeder: list[str],
        scope: str,
    ) -> tuple[list[dict[str, Any]] | None, str | None]:
        """The source's seeder run on its migrated database, and the rows it left, read back
        by the sandbox-runner (P6 slice 8); or None and why not."""
        assert self.sandboxes is not None
        url = next(
            (v for v in env.values() if v.startswith(("postgres://", "postgresql://"))), None
        )
        file = self._sqlite_file(ref, env)
        if url is None and file is None:
            return None, "reading the seed data needs the sandbox's database service"
        _, seeded = await self.sandboxes.exec(
            ref,
            seeder,
            origin="gate",
            timeout_s=TIMEOUTS["db_migration"],
            gate_type="equivalence",
            gate_scope=scope,
            env={**env, **adapter.service_env(0, "prod")},
            image=adapter.image,
        )
        if seeded.status != "exited" or seeded.exit_code != 0:
            tail = seeded.output_tail.strip()[-300:]
            return None, f"the seeder failed: {tail or seeded.status}"
        try:
            if (
                url is None and file is not None
            ):  # a SQLite file in the work directory (P6 slice 14)
                tables: list[dict[str, Any]] | None = await asyncio.to_thread(
                    snapshot.read_sqlite, file
                )
            else:
                assert url is not None
                tables = await self.sandboxes.client.snapshot(ref.workdir, url, adapter.image)
        except (SandboxUnavailableError, RuntimeError, ValueError, KeyError, sqlite3.Error) as exc:
            return None, f"the seeded database could not be read: {exc}"[:300]
        if tables is None:
            return None, "reading the seed data needs the sandbox's database service"
        return tables, None

    async def _list_routes(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        lister: Any,
        database: dict[str, str] | None = None,
    ) -> tuple[str | None, str | None]:
        """The framework's route listing, as it printed it; or None and why not. ``database``:
        the migrated database's environment, for a stack that lists by starting itself."""
        assert self.sandboxes is not None
        name = f".aifp-routes-{uuid7().hex}.json"
        env = {**(database or {}), **adapter.service_env(0, "prod")}
        try:
            _, result = await self.sandboxes.exec(
                ref,
                lister(name),
                origin="orchestrator",
                timeout_s=TIMEOUTS["compile"],
                env=env or None,
                image=adapter.image,
            )
            path = ref.workdir / name
            text_ = await asyncio.to_thread(
                lambda: path.read_text("utf-8", "replace") if path.is_file() else ""
            )
        finally:
            await asyncio.to_thread((ref.workdir / name).unlink, missing_ok=True)
        if result.status != "exited" or result.exit_code != 0 or not text_.strip():
            tail = result.output_tail.strip()[-300:]
            return None, f"the route listing failed: {tail or result.status}"
        return text_, None

    async def _serve(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        env: dict[str, str],
        cases: list[dict[str, Any]],
        pages: list[dict[str, str]],
        scope: str,
        effect_tables: list[str] | None = None,
    ) -> tuple[
        dict[str, dict[str, Any]] | None,
        str | None,
        list[dict[str, Any]] | None,
        str | None,
        str | None,
    ]:
        """The source started once: the golden cases' answers recorded and the pages
        photographed, each with why it did not happen; and the server's output when it answered
        500 or more."""
        assert self.sandboxes is not None
        gate = "equivalence"
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        argv = adapter.prod_cmd(port)
        client = self.sandboxes.client
        server_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope
        )
        handle = await client.start_service(
            ref.workdir,
            "backend",
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "prod")},
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, ref.workdir),
        )
        started = time.perf_counter()
        folder = f".aifp-rec-{uuid7().hex}"
        shots_folder = f".aifp-shots-{uuid7().hex}"
        answers: dict[str, dict[str, Any]] | None = None
        reason: str | None = None
        shots: list[dict[str, Any]] | None = None
        shots_reason: str | None = None
        try:
            # The source is not ours: up is answering at all, not our health route's 200.
            status_code, last_error = await self._healthy(handle, adapter, any_answer=True)
            if status_code != 200:
                reason = shots_reason = "the source did not start: " + (
                    last_error or f"{adapter.health_path} answered {status_code}"
                )
            if status_code == 200 and pages:
                shots, shots_reason = await self._screenshots(
                    ref, adapter, port, pages, shots_folder
                )
            signing = [c for c in cases if c.get("kind") in recording.SESSION_KINDS]
            cases = [c for c in cases if recording.plain(c)]
            if status_code == 200 and cases:
                await asyncio.to_thread(_write_requests, ref.workdir / folder, cases, base, folder)
                _, result = await self.sandboxes.exec(
                    ref,
                    ["sh", "-c", recording.RECORD_SCRIPT, "record", folder],
                    origin="gate",
                    timeout_s=TIMEOUTS[gate],
                    gate_type=gate,
                    gate_scope=scope,
                    image=adapter.image,
                )
                if result.status != "exited":
                    reason = f"the recording {result.status}"
                else:
                    answers = await asyncio.to_thread(
                        recording.read_answers, ref.workdir / folder, cases, base
                    )
            if status_code == 200 and signing:
                signed = await self._sign_ins(
                    ref, adapter, base, signing, folder, scope, env, effect_tables or []
                )
                answers = {**(answers or {}), **signed}
        finally:
            output = await client.stop_service(handle)
            await asyncio.to_thread(shutil.rmtree, ref.workdir / folder, True)
            await asyncio.to_thread(shutil.rmtree, ref.workdir / shots_folder, True)
            await self._drop_sqlite(ref, env)
            await self.sandboxes.record_end(
                ref,
                server_id,
                ExecResult(
                    status="killed", exit_code=None, stdout="", stderr=output[-8000:],
                    duration_ms=round((time.perf_counter() - started) * 1000),
                ),
            )  # fmt: skip
        if status_code != 200 and output.strip():
            # What the server itself said: the reason a person can act on.
            tail = " ".join(output.strip().splitlines()[-6:])[-400:]
            reason = shots_reason = f"{reason}; its output: {tail}"
        failed = any(int(a.get("status") or 0) >= 500 for a in (answers or {}).values())
        return answers, reason, shots, shots_reason, _failures(output) if failed else None

    async def _sign_ins(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        base: str,
        cases: list[dict[str, Any]],
        folder: str,
        scope: str,
        env: dict[str, str] | None = None,
        effect_tables: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """The sign-in cases sent to the running source, one session each
        (:data:`recording.SIGN_IN_SCRIPT`): whether the probe was refused after the attempt.
        A request made as the seeded user also gets what it did to ``effect_tables`` (P6
        slice 12, :mod:`aifp.migration.effects`), read through the runner before and after."""
        assert self.sandboxes is not None
        answers: dict[str, dict[str, Any]] = {}
        url = next(
            (v for v in (env or {}).values() if v.startswith(("postgres://", "postgresql://"))),
            None,
        )

        file = self._sqlite_file(ref, env or {})

        async def read() -> dict[str, dict[str, Any]] | None:
            if (url is None and file is None) or not effect_tables:
                return None
            assert self.sandboxes is not None
            try:
                if url is None and file is not None:
                    tables: list[dict[str, Any]] | None = await asyncio.to_thread(
                        snapshot.read_sqlite, file
                    )
                else:
                    assert url is not None
                    tables = await self.sandboxes.client.snapshot(ref.workdir, url, adapter.image)
            except (SandboxUnavailableError, RuntimeError, ValueError, KeyError, sqlite3.Error):
                return None
            return effects.reading(tables, effect_tables) if tables is not None else None

        last = await read() if any(c["kind"] == "signed_in" for c in cases) else None
        target = ref.workdir / folder
        await asyncio.to_thread(target.mkdir, 0o777, True, True)  # the recording may have made it
        await asyncio.to_thread(target.chmod, 0o777)
        for index, case in enumerate(cases):
            stem = f"{folder}/sign-{index:02d}"
            files = {
                f"{stem}.creds.json": json.dumps(
                    (case["session"] if case["kind"] == "signed_in" else case["request"]).get(
                        "json"
                    )
                    or {}
                ),
                f"{stem}.probe.json": json.dumps(
                    (case["request"] if case["kind"] == "signed_in" else case["probe"]).get("json")
                    or {}
                ),
            }
            for name, body in files.items():
                await asyncio.to_thread((ref.workdir / name).write_text, body, "utf-8")
            # A sign-in posts its own request and probes; a signed-in case signs in with its
            # session and sends its request (recording.SIGNED_SCRIPT).
            signed_in = case["kind"] == "signed_in"
            login = case["session"] if signed_in else case["request"]
            probe = case["request"] if signed_in else case["probe"]
            script = recording.SIGNED_SCRIPT if signed_in else recording.SIGN_IN_SCRIPT
            # The source's own sign-in can fail now and then (a 419 from a session the
            # built-in server lost): such an attempt is no answer, so it is tried once more in a
            # fresh session; a failure that stays is reported, never recorded (recording.merge).
            for attempt in (1, 2):
                await asyncio.to_thread((ref.workdir / f"{stem}.jar").unlink, missing_ok=True)
                _, done = await self.sandboxes.exec(
                    ref,
                    ["sh", "-c", script, "sign-in", base,
                     str(login.get("page") or ""), str(login["path"]), f"{stem}.creds.json",
                     str(probe["method"]), str(probe["path"]), f"{stem}.probe.json",
                     f"{stem}.out", f"{stem}.jar", str(login.get("token") or "")],
                    origin="gate",
                    timeout_s=TIMEOUTS["equivalence"],
                    gate_type="equivalence",
                    gate_scope=scope,
                    image=adapter.image,
                )  # fmt: skip
                if done.status != "exited":
                    answer: dict[str, Any] = {"error": f"the sign-in {done.status}"}
                elif signed_in:
                    meta = await asyncio.to_thread(_read_text, ref.workdir / f"{stem}.out.meta")
                    raw = await asyncio.to_thread(_read_bytes, ref.workdir / f"{stem}.out.body")
                    answer = recording.answer_of(meta, raw, base)
                    login_text = await asyncio.to_thread(
                        _read_text, ref.workdir / f"{stem}.out.login"
                    )
                    code = login_text.strip()
                    answer["login_status"] = int(code) if code.isdigit() else None
                else:
                    answer = recording.sign_in_answer(
                        await asyncio.to_thread(_read_text, ref.workdir / f"{stem}.out")
                    )
                if attempt == 2 or not recording.sign_in_failed(case, answer):
                    break
            if signed_in and "error" not in answer:
                now = await read()
                if last is not None and now is not None:
                    answer["db_effects"] = effects.diff(last, now)
                last = now
            answers[case["case_id"]] = answer
        return answers

    async def _screenshots(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        port: int,
        pages: list[dict[str, str]],
        folder: str,
    ) -> tuple[list[dict[str, Any]] | None, str | None]:
        """The pages photographed by the runner's browser companion, with the pictures read
        back from the workspace (the caller removes the folder)."""
        assert self.sandboxes is not None
        target = ref.workdir / folder
        await asyncio.to_thread(target.mkdir, 0o777, True)
        # The companion writes as the sandbox's user, not the worker's; mkdir's mode is masked.
        await asyncio.to_thread(target.chmod, 0o777)
        answer = await self.sandboxes.client.browse(
            ref.workdir, adapter.image, port=port, pages=pages, out_dir=folder
        )
        if answer is None:
            return None, "screenshots need the sandbox-runner's browser image"
        if answer.get("timed_out"):
            return None, "the screenshots took too long"
        results = await asyncio.to_thread(_read_shots, ref.workdir / folder)
        if results is None:
            tail = str(answer.get("output_tail") or "").strip()[-300:]
            return None, f"the browser did not finish: {tail or answer.get('exit_code')}"
        return results, None

    async def _visual_parity(
        self, ref: SandboxRef | None, front: Stack | None, scope: str, done: list[GateOutcome]
    ) -> GateOutcome:
        """The migrated screens against the source's (P6 UI slice 4, :mod:`aifp.migration.visual`):
        the frontend started as in development, each page the source showed opened at the same
        path and measured by the browser companion, and the measurements compared."""
        gate = "visual_parity"
        if self.sandboxes is None or ref is None:
            return GateOutcome(gate, "not_run", reason="no sandbox backend is configured")
        sources = await asyncio.to_thread(_source_screens, ref.workdir)
        if not sources:
            return GateOutcome(gate, "not_run", reason="no page of the source was measured")
        if front is None:
            return GateOutcome(gate, "not_run", reason="the project has no frontend")
        if any(o.gate_type == "compile" and o.status == "fail" for o in done):
            return GateOutcome(gate, "not_run", reason="prerequisite compile failed")
        adapter = front.adapter
        port = _free_port()
        argv = adapter.dev_cmd(port)
        exec_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope,
            cwd=front.root,
        )  # fmt: skip
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            "frontend",
            argv,
            port=port,
            env=adapter.service_env(port, "dev") or None,
            cwd=front.root,
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, front.path(ref.workdir)),
        )
        started = time.perf_counter()
        folder = f".aifp-shots-{uuid7().hex}"
        shots: list[dict[str, Any]] | None = None
        reason: str | None = None
        try:
            status_code, last_error = await self._healthy(handle, adapter)
            if status_code != 200:
                reason = "the frontend did not start: " + (
                    last_error or f"{adapter.health_path} answered {status_code}"
                )
            else:
                pages = [{"key": key, "path": src["path"]} for key, src in sources.items()]
                shots, reason = await self._screenshots(ref, adapter, port, pages, folder)
        finally:
            output = await client.stop_service(handle)
            await asyncio.to_thread(shutil.rmtree, ref.workdir / folder, True)
            await self.sandboxes.record_end(
                ref,
                exec_id,
                ExecResult(
                    status="killed", exit_code=None, stdout="", stderr=output[-8000:],
                    duration_ms=round((time.perf_counter() - started) * 1000),
                ),
            )  # fmt: skip
        duration = round((time.perf_counter() - started) * 1000)
        if shots is None:
            # The comparison could not be made: infrastructure, not a verdict on the screens.
            return GateOutcome(gate, "error", exec_ids=[exec_id], command=argv,
                               duration_ms=duration, reason=reason)  # fmt: skip
        outcome = GateOutcome(gate, "pass", exec_ids=[exec_id], command=argv,
                              duration_ms=duration)  # fmt: skip
        by_key = {str(s.get("key")): s for s in shots}
        compared: dict[str, list[str]] = {}
        for key, source in sources.items():
            shot = by_key.get(key) or {}
            if shot.get("error") or (shot.get("status") or 0) >= 400:
                found = shot.get("error") or f"the page answered {shot.get('status')}"
                differences = [f"{source['path']} does not open as a page: {found}"]
            else:
                differences = [
                    visual.describe(d)
                    for d in visual.compare(source["outline"], shot.get("outline") or [])
                ]
            compared[key] = differences
            if differences:
                outcome.blockers.append({
                    "id": f"visual-{key}",
                    "severity": "error",
                    "summary": f"{source['title'] or key} ({source['path']}) differs from the "
                               f"source: {'; '.join(differences[:3])}"[:300],
                    "excerpt": "\n".join([
                        f"Screen {key} at {source['path']}, as the source shows it: "
                        f"{SCREENS_DIR}/{key}.png (every element in {SCREENS_DIR}/{key}.json).",
                        *differences,
                    ])[:2000],
                    "file": f"{front.root.rstrip('/')}/src/styles" if front.root != "."
                    else "src/styles",
                })  # fmt: skip
        outcome.metrics = {
            "screens": len(sources),
            "equal": sum(1 for d in compared.values() if not d),
            "differences": {k: v[:10] for k, v in compared.items() if v},
        }
        if outcome.blockers:
            outcome.status = "fail"
        return outcome

    async def _serve_web_app(
        self,
        app: _WebApp,
        gate: str,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        front: Stack,
        scope: str,
        *,
        tags: ExecTags = GATE_TAGS,
    ) -> GateOutcome | None:
        """Build the web app and start the backend on a new migrated database serving that build
        (``FRONTEND_DIST``: one origin for the screens and the API, as production has behind its
        proxy) with a new administrator. Fills ``app``; returns the gate's outcome when the app
        cannot be served, None when ``GET /`` answers."""
        assert self.sandboxes is not None
        client = self.sandboxes.client
        build = front.adapter.build_cmd()
        if build is None:
            return GateOutcome(gate, "warn", reason="the web app has no build step")
        built = await self._command(
            gate, ref, build, scope, cwd=front.root, image=front.adapter.image, tags=tags
        )
        app.exec_ids += built.exec_ids
        if built.status != "pass":
            for blocker in built.blockers:
                blocker["summary"] = f"the web app did not build: {blocker['summary']}"[:300]
            built.reason = built.reason and f"the web app's build: {built.reason}"
            return built
        app.env, migrated, failed = await self._migrated(ref, adapter, scope, gate, tags=tags)
        app.exec_ids += migrated
        if failed is not None:
            return failed
        app.email, app.password = e2e.admin()
        app.port = _free_port()
        app.argv = adapter.dev_cmd(app.port)
        app.server_id = await self.sandboxes.record_start(
            ref, app.argv, timeout_s=TIMEOUTS[gate], **tags.of(gate, scope)
        )
        app.exec_ids.append(app.server_id)
        example = await asyncio.to_thread(example_env, ref.workdir)
        # Application settings travel with the example file's (the runner passes the platform's
        # own env keys only): one origin, the API serving the build (the starter kit's
        # FRONTEND_DIST), the administrator the browser signs in as, and no sign-in rate limit
        # in the way of a story per test.
        config = {
            **example,
            "FRONTEND_DIST": app.dist.relative_to(ref.workdir).as_posix(),
            "ADMIN_EMAIL": app.email,
            "ADMIN_PASSWORD": app.password,
            "AUTH_RATE_LIMIT": e2e.RATE_LIMIT,
            # Every limit a feature sets itself too (the kit's RATE_LIMIT_SCALE).
            "RATE_LIMIT_SCALE": e2e.RATE_LIMIT_SCALE,
        }
        app.handle = await client.start_service(
            ref.workdir,
            "backend",
            app.argv,
            port=app.port,
            env={**app.env, **adapter.service_env(app.port, "dev")} or None,
            image=adapter.image,
            config_env=config,
        )
        status_code, last_error = await self._healthy(app.handle, adapter)
        if status_code != 200:
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            prefix = "e2e" if gate == "e2e_tests" else "audit"
            # What the server logged says why it did not start: the debugger needs it.
            app.output = await client.stop_service(app.handle)
            app.handle = None
            down: dict[str, Any] = {
                "id": f"{prefix}-start", "severity": "error",
                "summary": f"the backend did not start: {detail}"[:300],
            }  # fmt: skip
            logged = [line for line in app.output.strip().splitlines() if line.strip()]
            if logged:
                down["excerpt"] = "\n".join(logged[-20:])[-2000:]
            return GateOutcome(
                gate, "fail", exec_ids=list(app.exec_ids), command=app.argv, blockers=[down]
            )
        served = await client.probe(app.handle, "/")
        if served != 200:
            # A backend that does not serve the build (a stack without the starter kit's
            # FRONTEND_DIST): its screens cannot be opened on one origin. What it logged says
            # why.
            app.output = await client.stop_service(app.handle)
            app.handle = None
            tail = " ".join(app.output.strip().splitlines()[-4:])[-300:]
            return GateOutcome(
                gate, "warn", exec_ids=list(app.exec_ids),
                reason=f"the backend does not serve the built web app (FRONTEND_DIST): "
                       f"GET / answered {served}" + (f"; its log: {tail}" if tail else ""),
            )  # fmt: skip
        await self._start_worker(app, gate, ref, adapter, scope, config, tags=tags)
        return None

    async def _start_worker(
        self,
        app: _WebApp,
        gate: str,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        config: dict[str, str],
        *,
        tags: ExecTags = GATE_TAGS,
    ) -> None:
        """The application's background worker beside the served backend, when the stack has
        one (:func:`~aifp.adapters.base.worker_cmd`): a second service in the same sandbox with
        the backend's environment, database and settings, so that what a request queues (a bulk
        import) is done while the browser waits for it. Without it a story built on a job could
        never pass. A worker that does not start, or ends at once, leaves the gate running
        without it; ``app.worker_problem`` says why."""
        assert self.sandboxes is not None
        argv = await asyncio.to_thread(worker_cmd, adapter, ref.workdir)
        if argv is None:
            return
        client = self.sandboxes.client
        app.worker_id = await self.sandboxes.record_start(
            ref, argv, timeout_s=TIMEOUTS[gate], **tags.of(gate, scope)
        )
        app.exec_ids.append(app.worker_id)
        try:
            app.worker = await client.start_service(
                ref.workdir,
                "worker",
                argv,
                port=_free_port(),  # the runner asks every service for one; a worker serves none
                env={**app.env, **adapter.service_env(app.port, "dev")} or None,
                image=adapter.image,
                config_env=config,
            )
        except (SandboxUnavailableError, RuntimeError, OSError) as exc:
            app.worker_problem = f"the background worker did not start: {exc}"[:300]
            return
        await asyncio.sleep(WORKER_SETTLE_S)
        exited = await client.service_exit(app.worker)
        if exited is not None:
            app.worker_output = await client.stop_service(app.worker)
            app.worker, app.worker_exit = None, exited
            tail = " ".join(app.worker_output.strip().splitlines()[-4:])[-300:]
            app.worker_problem = f"the background worker exited with code {exited}" + (
                f"; its log: {tail}" if tail else ""
            )

    @contextlib.asynccontextmanager
    async def _web_app(
        self,
        gate: str,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        front: Stack,
        scope: str,
        *,
        tags: ExecTags = GATE_TAGS,
    ) -> AsyncIterator[_WebApp]:
        """The web app served for a browser gate (:meth:`_serve_web_app`) while the block runs;
        ``early`` says why when it is not. Afterwards the server is stopped and its exec ended,
        the gate's SQLite file and a build the gate made are removed, whatever happened."""
        assert self.sandboxes is not None
        dist = front.path(ref.workdir) / front.adapter.build_dir
        app = _WebApp(dist=dist)
        existed = await asyncio.to_thread(dist.exists)
        started = time.perf_counter()
        try:
            app.early = await self._serve_web_app(app, gate, ref, adapter, front, scope, tags=tags)
            yield app
        finally:
            client = self.sandboxes.client
            if app.worker is not None:
                app.worker_output = await client.stop_service(app.worker)
            if app.worker_id is not None:
                await self.sandboxes.record_end(
                    ref,
                    app.worker_id,
                    ExecResult(
                        status="killed" if app.worker_exit is None else "exited",
                        exit_code=app.worker_exit, stdout="", stderr=app.worker_output[-8000:],
                        duration_ms=round((time.perf_counter() - started) * 1000),
                    ),
                )  # fmt: skip
            if app.handle is not None:
                app.output = await client.stop_service(app.handle)
            if app.server_id is not None:
                await self.sandboxes.record_end(
                    ref,
                    app.server_id,
                    ExecResult(
                        status="killed", exit_code=None, stdout="", stderr=app.output[-8000:],
                        duration_ms=round((time.perf_counter() - started) * 1000),
                    ),
                )  # fmt: skip
            await self._drop_sqlite(ref, app.env)
            if not existed:
                await asyncio.to_thread(shutil.rmtree, dist, True)

    async def _e2e_tests(
        self,
        bound: _Bound,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        ref: SandboxRef | None,
        scope: str,
        done: list[GateOutcome],
        *,
        record: bool = False,
        tests_dir: str = e2e.TESTS_DIR,
        timeout_s: int | None = None,
        tags: ExecTags = GATE_TAGS,
        watch: E2eWatch | None = None,
    ) -> GateOutcome:
        """The project's end-to-end tests in a browser (:mod:`aifp.gates.e2e`): the web app
        built, the backend started on a new migrated database serving it (:meth:`_web_app`), and
        every story's test run by the runner's harness; with ``record``, kept as the phase's
        demo.

        Only tests that ran and failed fail the gate. What keeps them from running (no tests yet,
        no web app, no browser image, a harness that did not finish) is a ``warn`` with its
        reason: the stories were not checked in a browser, and the checkpoint says so, but a
        delivery never stops on the browser's infrastructure.

        The screenshot each failing test stopped on is kept in the object store and named in
        its blocker (``screenshot``) and in ``metrics.screenshots``, at every checkpoint. The
        gate's own results (not an agent's ``e2e.run``) are also its test report, with each
        test's story as its requirement key: :meth:`_persist` stores them as the checkpoint's
        ``e2e`` test run, which ``requirements_coverage`` reads.

        ``e2e.run`` reuses all of it (:meth:`e2e_for_tool`): ``tests_dir`` narrows the run to
        a selection, ``timeout_s`` bounds the browser, ``tags`` records the commands as the
        agent's and ``watch`` keeps the results, the failing tests' screenshots and the
        backend's log for the agent."""
        gate = "e2e_tests"
        if self.sandboxes is None or ref is None:
            return GateOutcome(gate, "warn", reason="no sandbox backend is configured")
        if adapter is None or front is None:
            reason = "end-to-end tests need a backend and a web app"
            return GateOutcome(gate, "warn", reason=reason)
        if not await asyncio.to_thread(e2e.has_tests, ref.workdir, tests_dir):
            return GateOutcome(
                gate, "warn", reason="the project has no end-to-end tests (e2e/test_*.py)"
            )
        if any(o.gate_type == "compile" and o.status == "fail" for o in done):
            return GateOutcome(gate, "not_run", reason="prerequisite compile failed")
        if front.adapter.build_cmd() is None:
            return GateOutcome(gate, "warn", reason="the web app has no build step")
        client = self.sandboxes.client
        folder = f".aifp-e2e-{uuid7().hex}"
        started = time.perf_counter()
        served: _WebApp | None = None
        try:
            async with self._web_app(gate, ref, adapter, front, scope, tags=tags) as app:
                served = app
                if app.early is not None:
                    return app.early
                noted = functools.partial(_worker_noted, app)
                exec_ids = list(app.exec_ids)
                target = ref.workdir / folder
                await asyncio.to_thread(target.mkdir, 0o777, True, True)
                # The companion writes as its own user.
                await asyncio.to_thread(target.chmod, 0o777)
                answer = await client.e2e(
                    ref.workdir, adapter.image, port=app.port, out_dir=folder, record=record,
                    tests_dir=tests_dir, admin_email=app.email, admin_password=app.password,
                    timeout_s=timeout_s or (RECORDED_E2E_TIMEOUT if record else TIMEOUTS[gate]),
                )  # fmt: skip
                duration = round((time.perf_counter() - started) * 1000)
                if answer is None:
                    return noted(GateOutcome(gate, "warn", exec_ids=exec_ids, reason=NO_BROWSER))
                results = await asyncio.to_thread(e2e.read_results, target)
                if answer.get("timed_out"):
                    # The harness saves after every test: the finished tests still make the demo.
                    timed = GateOutcome(
                        gate, "warn", exec_ids=exec_ids, duration_ms=duration,
                        reason="the end-to-end tests took too long"
                        + (f" ({len(results)} finished)" if results else ""),
                    )  # fmt: skip
                    if record and self.store is not None and results:
                        await e2e.store_demo(
                            self.store, bound.org, bound.project, bound.run_id, target, results,
                            {"commit": bound.commit_sha, "status": "incomplete",
                             "recorded_at": datetime.now(UTC).isoformat()},
                        )  # fmt: skip
                        timed.metrics["demo"] = True
                    return noted(timed)
                if results is None:
                    tail = str(answer.get("output_tail") or "").strip()[-400:]
                    return noted(GateOutcome(
                        gate, "warn", exec_ids=exec_ids, duration_ms=duration,
                        reason="the browser harness did not finish: "
                               f"{tail or answer.get('exit_code')}",
                    ))  # fmt: skip
                status, blockers, metrics = e2e.judge(results)
                outcome = GateOutcome(
                    gate, status, exec_ids=exec_ids, command=["e2e", *app.argv],
                    duration_ms=duration, metrics=metrics, blockers=blockers,
                )  # fmt: skip
                if status == "not_run":
                    outcome.status, outcome.reason = "warn", "no end-to-end test ran"
                kept = await self._keep_shots(bound, target, results) if blockers else {}
                shown = e2e.attach_shots(results, outcome.blockers, kept)
                if shown:
                    outcome.metrics["screenshots"] = shown
                if watch is not None:
                    watch.results = results
                    watch.shots = kept
                elif results:
                    outcome.report, outcome.requirement_keys = e2e.test_report(results)
                    # The stored test run's evidence (aifp.gates.audit): the harness has no
                    # exit code of its own, so the verdict stands for it, and the run points at
                    # the last command of the application it ran against, whose output is kept.
                    outcome.exit_code = 0 if status == "pass" else 1
                    outcome.test_exec_id = exec_ids[-1] if exec_ids else None
                if record and self.store is not None and results:
                    await e2e.store_demo(
                        self.store, bound.org, bound.project, bound.run_id, target, results,
                        {"commit": bound.commit_sha, "status": status,
                         "recorded_at": datetime.now(UTC).isoformat()},
                    )  # fmt: skip
                    outcome.metrics["demo"] = True
                return noted(outcome)
        finally:
            if watch is not None and served is not None:
                log_text = served.output
                if served.worker_output.strip():
                    log_text += "\n--- the background worker ---\n" + served.worker_output
                watch.server_log = log_text[-E2E_LOG_CHARS:]
            await asyncio.to_thread(shutil.rmtree, ref.workdir / folder, True)

    async def _web_audit(
        self,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        ref: SandboxRef | None,
        scope: str,
        done: list[GateOutcome],
        *,
        advisory: frozenset[str] = frozenset(),
    ) -> dict[str, GateOutcome]:
        """``accessibility`` and ``performance`` (:mod:`aifp.gates.webaudit`) from one audit:
        the web app served as for ``e2e_tests`` (:meth:`_web_app`), then the runner's browser
        companion signs in as the administrator and audits the app's main pages.

        These gates never stop a delivery by not running: whatever keeps the audit from running
        (no web app, no browser, a backend that does not serve the build, the runner's
        infrastructure) makes both ``not_run`` with the reason, and a checkpoint does not count
        them as missing (:data:`aifp.orchestrator.checkpoints.OPTIONAL_GATES`). In ``advisory``,
        ``accessibility`` blocks on nothing."""

        def neither(reason: str, exec_ids: list[UUID] | None = None) -> dict[str, GateOutcome]:
            return {
                gate: GateOutcome(gate, "not_run", reason=reason[:500], exec_ids=exec_ids or [])
                for gate in webaudit.GATES
            }

        if self.sandboxes is None:
            return neither("no sandbox backend is configured")
        if adapter is None or front is None or ref is None:
            return neither("the browser audit needs a backend and a web app")
        if any(o.gate_type == "compile" and o.status == "fail" for o in done):
            return neither("prerequisite compile failed")
        client = self.sandboxes.client
        folder = f".aifp-audit-{uuid7().hex}"
        started = time.perf_counter()
        try:
            async with self._web_app(webaudit.ACCESSIBILITY, ref, adapter, front, scope) as app:
                exec_ids = list(app.exec_ids)
                if app.early is not None:
                    early = app.early
                    why = early.reason or next(
                        (str(b.get("summary")) for b in early.blockers), early.status
                    )
                    return neither(f"the web app could not be served: {why}", exec_ids)
                target = ref.workdir / folder
                await asyncio.to_thread(target.mkdir, 0o777, True, True)
                # The companion writes as its own user.
                await asyncio.to_thread(target.chmod, 0o777)
                answer = await client.audit(
                    ref.workdir, adapter.image, port=app.port, out_dir=folder,
                    max_pages=webaudit.MAX_PAGES, admin_email=app.email,
                    admin_password=app.password, timeout_s=WEB_AUDIT_TIMEOUT_S,
                )  # fmt: skip
                duration = round((time.perf_counter() - started) * 1000)
                if answer is None:
                    return neither("the browser audit needs the sandbox-runner's browser image")
                if answer.get("timed_out"):
                    return neither("the browser audit took too long", exec_ids)
                results = await asyncio.to_thread(webaudit.read_results, target)
                if results is None:
                    tail = str(answer.get("output_tail") or "").strip()[-400:]
                    return neither(
                        f"the browser audit did not finish: {tail or answer.get('exit_code')}",
                        exec_ids,
                    )
                command = ["audit", *app.argv]
        except Exception as exc:  # these gates never fail a checkpoint by not running
            log.warning("gates.web_audit_failed", error=f"{type(exc).__name__}: {exc}"[:500])
            return neither(f"the browser audit could not run: {type(exc).__name__}: {exc}")
        finally:
            await asyncio.to_thread(shutil.rmtree, ref.workdir / folder, True)
        blocking = (
            frozenset() if webaudit.ACCESSIBILITY in advisory else self.accessibility_blocking
        )
        verdicts = {
            webaudit.ACCESSIBILITY: webaudit.judge_accessibility(results, blocking=blocking),
            webaudit.PERFORMANCE: webaudit.judge_performance(results),
        }
        return {
            gate: GateOutcome(
                gate,
                status,
                blockers=blockers,
                metrics=metrics,
                reason=reason,
                exec_ids=exec_ids,
                command=command,
                duration_ms=duration,
            )
            for gate, (status, blockers, metrics, reason) in verdicts.items()
        }

    async def _keep_shots(
        self, bound: _Bound, folder: Path, results: list[dict[str, Any]]
    ) -> dict[str, str]:
        """The screenshot that ends each failing test (where it stopped), kept in the object
        store before the run's folder is removed: screenshot name -> object key. Empty without a
        store."""
        if self.store is None:
            return {}
        kept: dict[str, str] = {}
        run = uuid7().hex
        failing = [r for r in results if r.get("status") != "pass"][: e2e.MAX_BLOCKERS]
        for result in failing:
            shot = e2e.last_shot(result)
            if shot is None:
                continue
            path = folder / shot
            if path.parent != folder or not await asyncio.to_thread(path.is_file):
                continue
            key = project_key(bound.org, bound.project, *E2E_RUN_PARTS, run, shot)
            await self.store.put_file(key, path, content_type="image/png")
            kept[shot] = key
        return kept

    async def e2e_for_tool(
        self,
        ref: SandboxRef,
        *,
        files: list[str],
        tests: list[str],
        timeout_s: int,
        agent_execution_id: UUID | None,
    ) -> dict[str, Any]:
        """``e2e.run`` (:mod:`aifp.tools.e2e_tools`): the work directory's end-to-end tests, all
        or the chosen ``files`` and ``tests``, exactly as the ``e2e_tests`` gate runs them (the
        web app built, the backend started on a new migrated database serving it, the runner's
        browser harness), in the attempt's own sandbox ``ref``, recorded as the agent's commands.

        Returns plain data for the tool layer: ``results`` (the harness's, each ``file`` naming
        the project's test file) with ``shots`` and ``server_log`` when tests ran; otherwise
        ``results`` None with the ``reason`` and ``problems`` (blockers) that kept them from
        running, and ``infrastructure`` when that was the platform's trouble, not the code's.
        A selection that names a missing file or test is ``{"error": ...}`` with what exists."""
        workdir = ref.workdir
        try:
            selection = await asyncio.to_thread(e2e.select, workdir, files, tests)
        except e2e.SelectionError as exc:
            return {"error": "not_found", "message": exc.message, "available": exc.available}
        adapter = await asyncio.to_thread(detect, workdir)
        front = await asyncio.to_thread(frontend, workdir)
        watch = E2eWatch()
        # Nothing is stored under the run with record=False; the bound names the project.
        bound = _Bound(ref.organization_id, ref.project_id, ref.run_id or uuid7(), ref.task_id, "")
        try:
            outcome = await self._e2e_tests(
                bound, adapter, front, ref, "task", [],
                tests_dir=selection.tests_dir, timeout_s=timeout_s,
                tags=ExecTags("agent_tool", agent_execution_id), watch=watch,
            )  # fmt: skip
        finally:
            if selection.narrowed:
                await asyncio.to_thread(shutil.rmtree, workdir / selection.tests_dir, True)
        answer: dict[str, Any] = {
            "exec_refs": [str(e) for e in outcome.exec_ids],
            "duration_ms": outcome.duration_ms,
            "server_log": watch.server_log,
        }
        if watch.results:
            for result in watch.results:
                result["file"] = selection.source_of(str(result.get("file") or ""))
            return {**answer, "results": watch.results, "shots": watch.shots}
        return {
            **answer,
            "results": None,
            "reason": outcome.reason
            or "; ".join(str(b.get("summary") or "") for b in outcome.blockers)
            or "no end-to-end test ran",
            "problems": outcome.blockers,
            "infrastructure": outcome.status == "error" or outcome.reason == NO_BROWSER,
        }

    async def browser_for_tool(
        self,
        ref: SandboxRef,
        *,
        steps: list[dict[str, Any]],
        viewport: str,
        sign_in: bool,
        timeout_s: int,
        agent_execution_id: UUID | None,
    ) -> dict[str, Any]:
        """``browser.check`` (:mod:`aifp.tools.browser_tools`): the work directory's web
        application served exactly as for the ``e2e_tests`` gate (:meth:`_web_app`: built, the
        backend on a new migrated database with a seeded administrator, its worker beside it),
        in the attempt's own sandbox ``ref``, and the runner's browser script carrying out
        ``steps`` in it once, recorded as the agent's commands.

        Returns plain data for the tool layer: ``result`` (the script's: the steps, the screen
        at the end as an outline, what the page and the application reported) with ``shot``
        (the picture's PNG bytes, when a step took one) and ``shot_key`` (where it is kept)
        and ``server_log``; otherwise ``result`` None with the ``reason`` and ``problems``
        that kept the application from being served or the browser from running, and
        ``infrastructure`` when that was the platform's trouble, not the code's. The seeded
        administrator's password never leaves this method."""
        gate = "e2e_tests"  # the application is served as for the gate, under its time limit
        tags = ExecTags("agent_tool", agent_execution_id)
        answer: dict[str, Any] = {"result": None, "exec_refs": [], "infrastructure": False}
        if self.sandboxes is None:
            return {**answer, "reason": "no sandbox backend is configured", "infrastructure": True}
        workdir = ref.workdir
        adapter = await asyncio.to_thread(detect, workdir)
        front = await asyncio.to_thread(frontend, workdir)
        if adapter is None or front is None or front.adapter.build_cmd() is None:
            reason = "the browser needs a backend and a web app with a build step"
            return {**answer, "reason": reason}
        client = self.sandboxes.client
        folder = f".aifp-browser-{uuid7().hex}"
        started = time.perf_counter()
        served: _WebApp | None = None
        try:
            async with self._web_app(gate, ref, adapter, front, "task", tags=tags) as app:
                served = app
                answer["exec_refs"] = [str(e) for e in app.exec_ids]
                if app.early is not None:
                    early = app.early
                    answer.update(
                        reason=early.reason
                        or "; ".join(str(b.get("summary") or "") for b in early.blockers)
                        or "the application could not be served",
                        problems=early.blockers,
                        infrastructure=early.status == "error",
                    )
                else:
                    target = workdir / folder
                    await asyncio.to_thread(target.mkdir, 0o777, True, True)
                    # The companion writes as its own user.
                    await asyncio.to_thread(target.chmod, 0o777)
                    done = await client.browser(
                        workdir, adapter.image, port=app.port, out_dir=folder, steps=steps,
                        viewport=viewport, sign_in=sign_in, admin_email=app.email,
                        admin_password=app.password, timeout_s=timeout_s,
                    )  # fmt: skip
                    result = await asyncio.to_thread(_read_json, target / BROWSER_RESULT_FILE)
                    if done is None:
                        answer.update(reason=NO_BROWSER_LOOK, infrastructure=True)
                    elif result is None:
                        tail = str(done.get("output_tail") or "").strip()[-400:]
                        answer.update(
                            reason="the browser took too long"
                            if done.get("timed_out")
                            else f"the browser did not finish: {tail or done.get('exit_code')}",
                            infrastructure=not done.get("timed_out"),
                        )
                    else:
                        # The seeded password is test data, and still not the agent's to read.
                        clean = json.dumps(result).replace(app.password, "«redacted:test-admin»")
                        answer["result"] = json.loads(clean)
                        shot = result.get("screenshot")
                        if isinstance(shot, str):
                            answer.update(await self._keep_browser_shot(ref, target, shot))
        finally:
            await asyncio.to_thread(shutil.rmtree, workdir / folder, True)
        if served is not None:
            log_text = served.output
            if served.worker_output.strip():
                log_text += "\n--- the background worker ---\n" + served.worker_output
            answer["server_log"] = log_text[-E2E_LOG_CHARS:]
        answer["duration_ms"] = round((time.perf_counter() - started) * 1000)
        return answer

    async def _keep_browser_shot(self, ref: SandboxRef, folder: Path, name: str) -> dict[str, Any]:
        """The picture a ``browser.check`` took: its bytes for the model (``shot``) and, with an
        object store, where it is kept (``shot_key``). Empty when the script did not leave a
        file of a sane size in its own folder."""
        path = folder / name
        if path.parent != folder or not await asyncio.to_thread(path.is_file):
            return {}
        size = (await asyncio.to_thread(path.stat)).st_size
        if not 0 < size <= MAX_BROWSER_SHOT_BYTES:
            return {}
        kept: dict[str, Any] = {"shot": await asyncio.to_thread(path.read_bytes)}
        if self.store is not None:
            key = project_key(
                ref.organization_id, ref.project_id, *BROWSER_CHECK_PARTS, uuid7().hex, name
            )
            await self.store.put_file(key, path, content_type="image/png")
            kept["shot_key"] = key
        return kept

    async def _record_equivalence(
        self, organization_id: UUID, run_id: UUID, outcome: GateOutcome
    ) -> None:
        """The latest replay's summary on the migration job (13 §2.17, equivalence summary)."""
        metrics = {k: v for k, v in outcome.metrics.items() if k != "cases"}
        summary = {"status": outcome.status, "reason": outcome.reason, **metrics}
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            await session.execute(
                text(
                    "UPDATE migration_jobs SET equivalence_summary = equivalence_summary "
                    "|| CAST(:s AS jsonb) WHERE run_id = :r"
                ),
                {"r": run_id, "s": json.dumps(summary)},
            )

    async def _tests(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        gate: str,
        env: dict[str, str],
        stack: Stack | None = None,
    ) -> GateOutcome:
        """Run the gate's suite with a JUnit report; ``env`` carries the database and, for the
        API suite, the server address. ``stack`` is the frontend when the suite is its own."""
        assert self.sandboxes is not None
        stack = stack or Stack(adapter)
        database = any(k != "APP_BASE_URL" for k in env)
        # The report is written inside the workspace, by a relative path: the command may run in
        # a container that shares only the workspace with this worker (08 Part C).
        name = f".aifp-junit-{uuid7().hex}.xml"
        report_path = stack.path(ref.workdir) / name
        command = adapter.test_cmd(Path(name), SUITES[gate])
        try:
            exec_id, result = await self.sandboxes.exec(
                ref,
                command.argv,
                origin="gate",
                timeout_s=TIMEOUTS[gate],
                gate_type=gate,
                gate_scope=scope,
                env={**env, **command.env} or None,
                cwd=stack.root,
                image=stack.adapter.image,
            )
            report = await asyncio.to_thread(read_report, report_path, stack.path(ref.workdir))
            marked = await asyncio.to_thread(markers.scan, ref.workdir)
        finally:
            for written in await asyncio.to_thread(report_files, report_path):
                await asyncio.to_thread(written.unlink, missing_ok=True)
        outcome = GateOutcome(
            gate,
            "pass",
            exec_ids=[exec_id],
            exit_code=result.exit_code,
            command=command.argv,
            duration_ms=result.duration_ms,
            report=report,
            test_exec_id=exec_id,
        )
        outcome.metrics = {"framework": command.framework}
        if database:
            outcome.metrics["database"] = "postgres"
        outcome.requirement_keys = marked
        if result.status != "exited":
            outcome.status, outcome.reason = "error", f"command {result.status}"
            return outcome
        if report is not None:
            outcome.metrics.update(
                tests_total=report.total,
                tests_failed=report.failed,
                tests_errored=report.errored,
                tests_skipped=report.skipped,
            )
        if report is None or report.total == 0:
            if result.exit_code == 0 or result.exit_code == 5:  # pytest 5 = no tests collected
                outcome.status, outcome.reason = "not_run", "no tests were collected"
            else:
                outcome.status = "fail"
                outcome.blockers = [_tail_blocker(gate, result.output_tail)]
            return outcome
        failing = [c for c in report.cases if c.status in {"failed", "error"}]
        if result.exit_code != 0 or failing:
            outcome.status = "fail"
            outcome.blockers = [
                {
                    "id": f"{SUITES[gate]}-{i + 1}",
                    "severity": "error",
                    "file": c.file_path,
                    "summary": f"{c.test_id} {c.status}: {(c.failure_message or '').strip()[:200]}",
                    "test_id": c.test_id,
                }
                for i, c in enumerate(failing[:20])
            ] or [_tail_blocker(gate, result.output_tail)]
        return outcome

    async def _start(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        stack: Stack | None = None,
    ) -> GateOutcome:
        """Start the dev server and expect its health path to answer 200: the backend (after
        its migrations) or, with ``stack``, the frontend."""
        assert self.sandboxes is not None
        gate = "backend_start" if stack is None else "frontend_start"
        name = "backend" if stack is None else "frontend"
        port = _free_port()
        argv = adapter.dev_cmd(port)
        env: dict[str, str] = {}
        migrated: list[UUID] = []
        if stack is None:
            env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
            if failed is not None:
                return failed
        exec_id = await self.sandboxes.record_start(
            ref,
            argv,
            origin="gate",
            timeout_s=TIMEOUTS[gate],
            gate_type=gate,
            gate_scope=scope,
            cwd=stack.root if stack is not None else ".",
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            name,
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "dev")} or None,
            cwd=stack.root if stack is not None else ".",
            image=adapter.image,
            config_env=await asyncio.to_thread(
                example_env, stack.path(ref.workdir) if stack is not None else ref.workdir
            ),
        )
        started = time.perf_counter()
        status_code: int | None = None
        last_error = ""
        try:
            status_code, last_error = await self._healthy(handle, adapter)
        finally:
            output = await client.stop_service(handle)
            await self._drop_sqlite(ref, env)
        duration = round((time.perf_counter() - started) * 1000)
        await self.sandboxes.record_end(
            ref,
            exec_id,
            ExecResult(
                status="killed",
                exit_code=None,
                stdout="",
                stderr=output[-8000:],
                duration_ms=duration,
            ),
        )
        outcome = GateOutcome(
            gate,
            "pass",
            exec_ids=[*migrated, exec_id],
            command=argv,
            duration_ms=duration,
            metrics={"probe": adapter.health_path, "status_code": status_code},
        )
        if env:
            outcome.metrics["database"] = self._database_kind(env)
        if status_code != 200:
            outcome.status = "fail"
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            outcome.blockers = [
                {
                    "id": "start-1",
                    "severity": "error",
                    "summary": f"the {name} did not become healthy: {detail}",
                    "excerpt": output[-2000:],
                }
            ]
        return outcome

    async def _runtime(
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str
    ) -> GateOutcome:
        """The backend as a deployment runs it (08 §B2 ``runtime``, basic): a new database with
        the migrations applied, the production start command, a health path that keeps answering
        200, and no error lines in the server's log. The frontend and in-browser parts
        arrive with the preview runtime."""
        assert self.sandboxes is not None
        gate = "runtime"
        port = _free_port()
        argv = adapter.prod_cmd(port)
        # A stack with a production build (a compiled Node server) is built first: the start
        # command runs the build's output.
        built: list[UUID] = []
        build = adapter.build_cmd()
        output_dir = ref.workdir / adapter.build_dir
        had_output = await asyncio.to_thread(output_dir.exists)
        if build is not None:
            built_outcome = await self._command(gate, ref, build, scope, image=adapter.image)
            if built_outcome.status != "pass":
                if built_outcome.blockers:
                    blocker = built_outcome.blockers[0]
                    blocker["id"] = "runtime-build"
                    blocker["summary"] = f"the production build failed: {blocker['summary']}"[:300]
                if not had_output:
                    await asyncio.to_thread(shutil.rmtree, output_dir, True)
                return built_outcome
            built = built_outcome.exec_ids
        env, migrated, failed = await self._migrated(ref, adapter, scope, gate)
        if failed is not None:
            if build is not None and not had_output:
                await asyncio.to_thread(shutil.rmtree, output_dir, True)
            return failed
        exec_id = await self.sandboxes.record_start(
            ref, argv, origin="gate", timeout_s=TIMEOUTS[gate], gate_type=gate, gate_scope=scope
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir,
            "backend",
            argv,
            port=port,
            env={**env, **adapter.service_env(port, "prod")} or None,
            image=adapter.image,
            config_env=await asyncio.to_thread(example_env, ref.workdir),
        )
        started = time.perf_counter()
        status_code: int | None = None
        last_error = ""
        probes_ok = 0
        try:
            status_code, last_error = await self._healthy(handle, adapter)
            while status_code == 200 and probes_ok < RUNTIME_PROBES:
                await asyncio.sleep(RUNTIME_PROBE_GAP_S)
                exited = await client.service_exit(handle)
                if exited is not None:
                    status_code, last_error = None, f"the server exited with code {exited}"
                    break
                status_code = await client.probe(handle, adapter.health_path)
                if status_code == 200:
                    probes_ok += 1
        finally:
            output = await client.stop_service(handle)
            await self._drop_sqlite(ref, env)
        duration = round((time.perf_counter() - started) * 1000)
        await self.sandboxes.record_end(
            ref,
            exec_id,
            ExecResult(
                status="killed", exit_code=None, stdout="", stderr=output[-8000:],
                duration_ms=duration,
            ),
        )  # fmt: skip
        if build is not None and not had_output:
            # Build output never reaches the repository.
            await asyncio.to_thread(shutil.rmtree, output_dir, True)
        errors = logscan.error_lines(output)
        outcome = GateOutcome(
            gate,
            "pass",
            exec_ids=[*built, *migrated, exec_id],
            command=argv,
            duration_ms=duration,
            metrics={
                "mode": "production",
                "built": build is not None,
                "probe": adapter.health_path,
                "status_code": status_code,
                "probes_ok": probes_ok,
                "error_lines": len(errors),
            },
        )
        if env:
            outcome.metrics["database"] = self._database_kind(env)
        if status_code != 200:
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            outcome.blockers.append(
                {
                    "id": "runtime-health",
                    "severity": "error",
                    "summary": f"the backend did not stay healthy in production mode: {detail}",
                    "excerpt": output[-2000:],
                }
            )
        for index, finding in enumerate(errors, start=1):
            outcome.blockers.append(
                {
                    "id": f"runtime-log-{index}",
                    "severity": "error",
                    "summary": f"the server log reports a failure: {finding.text}"[:300],
                    "rule": finding.rule,
                    "line": finding.line,
                }
            )
        if outcome.blockers:
            outcome.status = "fail"
        return outcome

    async def _coverage(
        self, org: UUID, project: UUID, run_id: UUID, commit_sha: str
    ) -> GateOutcome:
        """``requirements_coverage`` (08 §B4): computed from links and test evidence, no command."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            result = await coverage.compute(
                session,
                organization_id=org,
                project_id=project,
                run_id=run_id,
                commit_sha=commit_sha,
            )
        outcome = GateOutcome("requirements_coverage", result.status, metrics=dict(result.totals))
        if result.status == "not_run":
            outcome.reason = "the project has no requirements in scope"
        elif result.status in {"fail", "warn"}:
            outcome.blockers = result.blockers
        return outcome

    async def _security(
        self,
        workdir: Path,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        ref: SandboxRef | None,
        scope: str,
    ) -> GateOutcome:
        """``security``, basic (08 §B2): a secret scan of the tracked files, always; each
        stack's dependency audit where the sandbox can reach the advisory database; and the
        pinned scanners (Semgrep, gitleaks, :mod:`aifp.gates.scanners`) where their image is
        configured and the sandbox host has it. A scanner that was configured and could not run
        is recorded as not run, as an audit is, and the gate is then at most ``warn``."""
        files = await asyncio.to_thread(_tracked_files, workdir)
        secrets, secret_warnings = security.split_secrets(security.scan_files(files), files)
        outcome = GateOutcome("security", "pass", blockers=secrets)
        code_blockers, code_warnings = security.scan_code(files)
        code_warnings = [*secret_warnings, *code_warnings]
        outcome.metrics = {
            "files_scanned": len(files),
            "secret_findings": len(outcome.blockers),
            "secret_warnings": len(secret_warnings),
            "code_findings": len(code_blockers),
            "code_warnings": code_warnings[:20],
            "audits": [],
        }
        outcome.blockers += code_blockers
        stacks = [Stack(adapter)] if adapter is not None else []
        stacks += [front] if front is not None else []
        warnings: list[dict[str, Any]] = [*code_warnings]
        skipped: list[str] = []
        for stack in stacks:
            planned = stack.adapter.audit_cmd(stack.path(workdir))
            if planned is None:
                continue
            tool, argv = planned
            if self.sandboxes is None or ref is None or not self.sandboxes.client.egress:
                audit = security.Audit(
                    tool, ran=False, reason="the sandbox cannot reach the advisory database"
                )
            else:
                exec_id, result = await self.sandboxes.exec(
                    ref,
                    argv,
                    origin="gate",
                    timeout_s=TIMEOUTS["security"],
                    gate_type="security",
                    gate_scope=scope,
                    egress=stack.adapter.egress_profile,
                    cwd=stack.root,
                    image=stack.adapter.image,
                )
                outcome.exec_ids.append(exec_id)
                outcome.command = argv
                outcome.exit_code = result.exit_code
                if result.status != "exited":
                    audit = security.Audit(tool, ran=False, reason=f"the audit {result.status}")
                else:
                    # Audit tools exit non-zero when they find something: the report decides.
                    audit = security.PARSERS[tool](result.stdout)
            outcome.metrics["audits"].append(
                {
                    "tool": tool,
                    "ran": audit.ran,
                    "reason": audit.reason,
                    "blocking": len(audit.blockers),
                    "warnings": len(audit.warnings),
                }
            )
            outcome.blockers += audit.blockers
            warnings += audit.warnings
            if not audit.ran:
                skipped.append(f"{tool}: {audit.reason}")
        unscanned: list[str] = []
        scanner_warnings: list[dict[str, Any]] = []
        outcome.metrics["scanners"] = []
        for scan in await self._scanners(ref, scope, outcome):
            outcome.metrics["scanners"].append(
                {
                    "tool": scan.tool,
                    "ran": scan.ran,
                    "reason": scan.reason,
                    "blocking": len(scan.blockers),
                    "warnings": len(scan.warnings),
                }
            )
            # Findings in the code: they block like the gate's own checks (never softened).
            outcome.blockers += scan.blockers
            scanner_warnings += scan.warnings
            if not scan.ran and self.scanner_image:
                unscanned.append(f"{scan.tool}: {scan.reason}")
        outcome.metrics["scanner_warnings"] = scanner_warnings[:20]
        for index, blocker in enumerate(outcome.blockers, start=1):
            blocker.setdefault("id", f"sec-{index}")
        outcome.blockers = outcome.blockers[: security.MAX_BLOCKERS]
        outcome.metrics["dependency_warnings"] = warnings[:20]
        if outcome.blockers:
            outcome.status = "fail"
        elif warnings or scanner_warnings or skipped or unscanned:
            outcome.status = "warn"
        reasons = []
        if skipped:
            reasons.append("dependency audit not run (" + "; ".join(skipped) + ")")
        if unscanned:
            reasons.append("scanners not run (" + "; ".join(unscanned) + ")")
        if reasons:
            outcome.reason = "; ".join(reasons)
        return outcome

    async def _extend_rules(self, bound: _Bound, workdir: Path, scope: str) -> GateOutcome:
        """``extend_rules`` (17 §5.3): the run's whole change against the untouched code, so a
        checkpoint's; a task sees only its own part. The verdict is the check's, computed from
        the diff alone (aifp.knowledge.checks)."""
        gate = "extend_rules"
        if scope == "task":
            return GateOutcome(
                gate, "warn", reason="the extend rules are checked at the run's checkpoints"
            )
        if self.extend_rules is None:
            return GateOutcome(gate, "not_run", reason="this worker has no extend-rules check")
        verdict = await self.extend_rules(
            organization_id=bound.org,
            project_id=bound.project,
            run_id=bound.run_id,
            workdir=workdir,
            commit_sha=bound.commit_sha,
        )
        return GateOutcome(
            gate,
            verdict.get("status", "error"),
            blockers=list(verdict.get("blockers") or []),
            metrics=dict(verdict.get("metrics") or {}),
            reason=verdict.get("reason"),
        )

    async def _scanners(
        self, ref: SandboxRef | None, scope: str, outcome: GateOutcome
    ) -> list[security.Audit]:
        """Semgrep and gitleaks on the work directory, in the scanners' own image without
        network (G-21). Each is a :class:`security.Audit`: ran with its findings, or not run
        with the reason (no image configured, the sandbox host does not list it, the sandbox
        could not run it, no readable report). Their commands are evidence of the gate."""
        image = self.scanner_image

        def none(reason: str) -> list[security.Audit]:
            return [scanners.not_run(tool, reason) for tool in scanners.SCANNERS]

        if not image:
            return none("no scanner image is configured (AIFP_SECURITY_SCANNER_IMAGE)")
        if self.sandboxes is None or ref is None:
            return none("no sandbox to run the scanners in")
        usage = getattr(self.sandboxes.client, "usage", None)
        health = await usage() if callable(usage) else None
        listed = health.get("images") if isinstance(health, dict) else None
        if not isinstance(listed, list) or image not in listed:
            return none(f"the sandbox host does not have the {image} image")
        found: list[security.Audit] = []
        for tool, argv in scanners.SCANNERS.items():
            try:
                exec_id, result = await self.sandboxes.exec(
                    ref,
                    argv,
                    origin="gate",
                    timeout_s=TIMEOUTS["security"],
                    gate_type="security",
                    gate_scope=scope,
                    image=image,
                )
            except (SandboxUnavailableError, SandboxLostError, RuntimeError, ValueError) as exc:
                # An optional scan never turns the gate into infrastructure trouble.
                found.append(scanners.not_run(tool, f"its sandbox could not run it: {exc}"[:300]))
                continue
            outcome.exec_ids.append(exec_id)
            outcome.command = argv
            if result.status != "exited":
                found.append(scanners.not_run(tool, f"the scan {result.status}"))
            else:
                # Scanners exit non-zero when they find something: the report decides.
                found.append(scanners.PARSERS[tool](result.stdout))
        return found

    async def _reviews(self, org: UUID, project: UUID, run_id: UUID) -> GateOutcome:
        """``code_review`` at a checkpoint: the run's reviews, each at its latest verdict: the
        code reviewer's (``code_review``) and the security reviewer's (``security_review``,
        recorded under its own gate type so the two can be told apart). It fails while a
        review still has blocking findings, and does not run when nothing was reviewed. The
        verdicts were computed from the reviewers' findings (04 §11.5)."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            rows = (
                await session.execute(
                    text(
                        "SELECT DISTINCT ON (g.task_id) g.status, g.result, t.task_key "
                        "FROM quality_gate_results g JOIN execution_tasks t ON t.id = g.task_id "
                        "WHERE g.project_id = :p AND g.run_id = :r "
                        "AND g.gate_type IN ('code_review', 'security_review') "
                        "AND g.scope = 'task' ORDER BY g.task_id, g.created_at DESC, g.id DESC"
                    ),
                    {"p": project, "r": run_id},
                )
            ).all()
        if not rows:
            return GateOutcome("code_review", "not_run", reason="no code review ran in this run")
        statuses = [r.status for r in rows]
        status: Status = "fail" if "fail" in statuses else "warn" if "warn" in statuses else "pass"
        outcome = GateOutcome(
            "code_review",
            status,
            metrics={
                "reviews": len(rows),
                "failing": statuses.count("fail"),
                "with_warnings": statuses.count("warn"),
                "review_tasks": sorted(r.task_key for r in rows),
            },
        )
        for row in rows:
            if row.status != "fail":
                continue
            for blocker in (row.result.get("blockers") or [])[:10]:
                if isinstance(blocker, dict):
                    outcome.blockers.append({**blocker, "review_task": row.task_key})
        return outcome

    async def _regression(
        self,
        bound: _Bound,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        ref: SandboxRef | None,
        scope: str,
        done: list[GateOutcome],
        *,
        baseline: bool,
    ) -> GateOutcome:
        """``regression_tests`` (15 §18): every suite runs. With ``baseline`` the results are
        recorded as the untouched code's; otherwise they are compared with the run's baseline
        test by test (:mod:`aifp.gates.regression`)."""
        gate = "regression_tests"
        outcome = GateOutcome(gate, "pass", metrics={"baseline": baseline})
        if self.sandboxes is None or ref is None:
            outcome.status = "not_run"
            outcome.reason = (
                "no sandbox backend is configured"
                if self.sandboxes is None
                else "no technology adapter matches this project"
            )
            return outcome
        if any(o.gate_type == "compile" and o.status == "fail" for o in done):
            outcome.status, outcome.reason = "not_run", "prerequisite compile failed"
            return outcome
        before: dict[str, dict[str, regression.Result] | None] = {}
        if not baseline:
            recorded = await self._baseline_results(bound.org, bound.run_id)
            if recorded is None:
                outcome.status = "not_run"
                outcome.reason = "the run recorded no baseline to compare with"
                return outcome
            before = recorded
        results: dict[str, dict[str, regression.Result] | None] = {}
        reasons: dict[str, str] = {}
        details: dict[str, str] = {}
        stored: dict[str, str] = {}
        for name in await self._suite_names(ref, adapter, front, before):
            part = await self._suite(name, ref, adapter, front, scope)
            outcome.exec_ids += part.exec_ids
            outcome.duration_ms = (outcome.duration_ms or 0) + (part.duration_ms or 0)
            outcome.command = outcome.command or part.command
            if part.status == "error":  # infrastructure, retried (08 §B3)
                outcome.status, outcome.reason = "error", f"the {name} suite: {part.reason}"
                return outcome
            if part.test_exec_id is not None:
                stored[name] = str(await self._store_test_run(bound, name, part, baseline))
            results[name], why = _suite_results(part)
            if why is not None:
                reasons[name] = why
                details[name] = str(next((b.get("excerpt") for b in part.blockers), "") or "")
        outcome.test_run_ids = [UUID(i) for i in stored.values()]
        if not outcome.exec_ids:
            outcome.status, outcome.reason = "not_run", "no test suite could run on this project"
            return outcome
        if baseline:
            return _recorded(outcome, results, reasons, stored)
        diffs = [
            regression.compare(
                name,
                before.get(name, {}),
                found,
                unavailable=reasons.get(name),
                detail=details.get(name),
            )
            for name, found in results.items()
        ]
        outcome.status, outcome.reason = regression.verdict(diffs)
        if outcome.status == "fail":
            outcome.blockers = regression.blockers(diffs)
        outcome.metrics.update(regression.metrics(diffs), test_runs=stored)
        return outcome

    async def _suite_names(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        before: dict[str, dict[str, regression.Result] | None],
    ) -> list[str]:
        """The suites the project has now, then any the baseline had that are gone: they run
        anyway, so their tests count as removed."""
        names: list[str] = []
        if adapter is not None:
            names.append("unit")  # a unit suite is always tried
            kinds: tuple[SuiteKind, ...] = ("api", "integration")
            for kind in kinds:
                if await asyncio.to_thread(adapter.has_tests, ref.workdir, kind):
                    names.append(kind)
        if front is not None and await asyncio.to_thread(_has_js_tests, front.path(ref.workdir)):
            names.append("frontend")
        return names + [n for n in before if n not in names]

    async def _suite(
        self,
        name: str,
        ref: SandboxRef,
        adapter: TechnologyAdapter | None,
        front: Stack | None,
        scope: str,
    ) -> GateOutcome:
        if name == "unit" and adapter is not None:
            env = await self._database_env(ref, adapter)
            return await self._tests(ref, adapter, scope, "unit_tests", env)
        if name == "api" and adapter is not None:
            return await self._api_tests(ref, adapter, scope)
        if name == "integration" and adapter is not None:
            return await self._integration_tests(ref, adapter, scope)
        if name == "frontend" and front is not None:
            return await self._tests(ref, front.adapter, scope, "unit_tests", {}, stack=front)
        return GateOutcome(
            "regression_tests", "not_run", reason=f"the project has no {name} suite any more"
        )

    async def _store_test_run(
        self, bound: _Bound, suite: str, outcome: GateOutcome, baseline: bool
    ) -> UUID:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=bound.org),
        ):
            return await _insert_test_run(session, bound, suite, outcome, baseline=baseline)

    async def _baseline_results(
        self, org: UUID, run_id: UUID
    ) -> dict[str, dict[str, regression.Result] | None] | None:
        """The run's baseline by suite: the results by test id, or None for a suite that could
        not run on the untouched code. None when the run recorded no baseline."""
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            metrics = await session.scalar(
                text(
                    "SELECT result->'metrics' FROM quality_gate_results WHERE run_id = :r "
                    "AND gate_type = 'regression_tests' AND checkpoint_name = :c "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"r": run_id, "c": BASELINE_CHECKPOINT},
            )
            if not isinstance(metrics, dict) or not metrics.get("baseline"):
                return None
            recorded = {str(k): str(v) for k, v in (metrics.get("recorded") or {}).items()}
            out: dict[str, dict[str, regression.Result] | None] = {n: {} for n in recorded}
            for name in metrics.get("unavailable") or {}:
                out[str(name)] = None
            suite_of = {v: k for k, v in recorded.items()}
            rows = await session.execute(
                text(
                    "SELECT test_run_id, test_id, status, file_path, failure_message "
                    "FROM test_results WHERE test_run_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": list(recorded.values())},
            )
            for row in rows:
                bucket = out.get(suite_of.get(str(row.test_run_id), ""))
                if bucket is not None:
                    bucket[row.test_id] = regression.Result(
                        row.test_id, row.status, row.file_path, row.failure_message
                    )
        return out

    async def record(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        run_id: UUID,
        task_id: UUID | None,
        commit_sha: str,
        outcome: GateOutcome,
        scope: Literal["task", "checkpoint", "final"] = "task",
        attempt: int = 1,
        checkpoint_name: str | None = None,
    ) -> None:
        """Store the result of a gate that ran outside ``run`` (the ``code_review`` gate, whose
        evidence is the reviewer's report rather than a command)."""
        await self._persist(
            checkpoint_name,
            organization_id,
            project_id,
            run_id,
            task_id,
            scope,
            attempt,
            commit_sha,
            outcome,
        )

    async def _keep_in_summary(
        self,
        checkpoint_name: str | None,
        org: UUID,
        run_id: UUID,
        task_id: UUID | None,
        scope: str,
        attempt: int,
        commit_sha: str,
        outcome: GateOutcome,
    ) -> None:
        """The result of a gate the database's gate checks do not list (the browser audit), kept
        in the run's summary (``web_gates``, newest last, the last :data:`webaudit.MAX_KEPT`)
        with the fields a ``quality_gate_results`` row has, so the gate API serves it like the
        others. The run row is locked, as every writer of its summary locks it."""
        record = {
            "id": str(uuid7()),
            "run_id": str(run_id),
            "task_id": str(task_id) if task_id else None,
            "gate_type": outcome.gate_type,
            "scope": scope,
            "checkpoint_name": checkpoint_name,
            "status": outcome.status,
            "blocking": outcome.blocking,
            "is_mandatory": False,
            "attempt": attempt,
            "evidence_exit_code": outcome.exit_code,
            "evidence_exec_ids": [str(e) for e in outcome.exec_ids],
            "commit_sha": commit_sha,
            "tree_sha": self._trees.get(commit_sha),
            "created_at": datetime.now(UTC).isoformat(),
            "result": outcome.result_v2(),
        }
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            kept = await session.scalar(
                text("SELECT summary -> :key FROM execution_runs WHERE id = :r FOR UPDATE"),
                {"r": run_id, "key": webaudit.SUMMARY_KEY},
            )
            records = [r for r in kept if isinstance(r, dict)] if isinstance(kept, list) else []
            records = [*records, record][-webaudit.MAX_KEPT :]
            await session.execute(
                text(
                    "UPDATE execution_runs SET summary = jsonb_set(COALESCE(summary, '{}'), "
                    "CAST(:path AS text[]), CAST(:kept AS jsonb)) WHERE id = :r"
                ),
                {
                    "r": run_id,
                    "path": [webaudit.SUMMARY_KEY],
                    "kept": json.dumps(records, default=str),
                },
            )

    async def _persist(
        self,
        checkpoint_name: str | None,
        org: UUID,
        project: UUID,
        run_id: UUID,
        task_id: UUID | None,
        scope: str,
        attempt: int,
        commit_sha: str,
        outcome: GateOutcome,
    ) -> None:
        if outcome.gate_type in UNSTORED_GATES:
            await self._keep_in_summary(
                checkpoint_name, org, run_id, task_id, scope, attempt, commit_sha, outcome
            )
            return
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            # A gate that stored its own test runs links the first; a test gate stores its one,
            # or one per stack when it ran a suite per stack (the first is linked).
            test_run_id = outcome.test_run_ids[0] if outcome.test_run_ids else None
            if test_run_id is None and outcome.gate_type in SUITES:
                for suite in outcome.suites or [outcome]:
                    if suite.test_exec_id is None:
                        continue
                    stored = await _insert_test_run(
                        session,
                        _Bound(org, project, run_id, task_id, commit_sha),
                        SUITES[outcome.gate_type],
                        suite,
                    )
                    test_run_id = test_run_id or stored
            elif (
                test_run_id is None
                and outcome.gate_type == "e2e_tests"
                and outcome.report is not None
            ):
                # The stories proved in a browser, with their requirement keys: evidence for
                # `requirements_coverage`. The run's verdict is the tests' own, whatever the
                # checkpoint made of the gate.
                failed = outcome.report.failed + outcome.report.errored
                test_run_id = await _insert_test_run(
                    session,
                    _Bound(org, project, run_id, task_id, commit_sha),
                    "e2e",
                    dataclasses.replace(outcome, status="fail" if failed else "pass"),
                    framework=e2e.FRAMEWORK,
                )
            await session.execute(
                text(
                    "INSERT INTO quality_gate_results (id, organization_id, project_id, run_id, "
                    "task_id, gate_type, scope, checkpoint_name, status, blocking, is_mandatory, "
                    "result, evidence_exec_ids, evidence_exit_code, test_run_id, commit_sha, "
                    "tree_sha, attempt) VALUES (:id, :org, :project, :run, :task, :gate, :scope, "
                    ":checkpoint, :status, :blocking, "
                    ":mandatory, CAST(:result AS jsonb), CAST(:execs AS uuid[]), :code, :test_run, "
                    ":sha, :tree, :attempt)"
                ),
                {
                    "id": uuid7(),
                    "org": org,
                    "project": project,
                    "run": run_id,
                    "task": task_id,
                    "gate": outcome.gate_type,
                    "scope": scope,
                    "checkpoint": checkpoint_name,
                    "status": outcome.status,
                    "blocking": outcome.blocking,
                    "mandatory": True,
                    "result": json.dumps(outcome.result_v2()),
                    "execs": [str(e) for e in outcome.exec_ids],
                    "code": outcome.exit_code,
                    "test_run": test_run_id,
                    "sha": commit_sha,
                    "tree": self._trees.get(commit_sha),
                    "attempt": attempt,
                },
            )
