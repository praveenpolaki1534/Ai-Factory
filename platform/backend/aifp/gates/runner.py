"""GateRunner v0 (08 §B1-B3, 10 E3.8): ``install``, ``compile``, ``unit_tests``, ``backend_start``.

Status comes from evidence only (08 §B3):

- ``pass``: the command ran with exit code 0 and, for test gates, the parsed report has at least
  one test and no failures or errors;
- ``fail``: it ran and exited non-zero, or the report has failures or errors;
- ``not_run``: it did not run: no sandbox backend, no adapter for the stack, a failed
  prerequisite (``compile`` before tests and start), no tests collected, or an install on the
  unisolated local backend (installs need the egress proxy of a real sandbox);
- ``error``: infrastructure trouble (timeout); retried under the infra policy, never handed to
  the debugging agent as a code problem.

Every executed command is a ``sandbox_execs`` row; every result is a ``quality_gate_results``
row bound to the commit it ran on, plus ``test_runs`` / ``test_results`` for test gates. Gates
the runner does not know yet (``db_migration``, ``frontend_start``, ``api_tests`` …) report
``not_run`` until their slice.
"""

from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.adapters import detect
from aifp.adapters.base import TechnologyAdapter, TestReport, parse_junit
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.sandbox.client import ExecResult
from aifp.sandbox.service import SandboxRef, SandboxService

Status = Literal["pass", "warn", "fail", "not_run", "error"]
ORDER = ("install", "compile", "unit_tests", "backend_start")
NEEDS_COMPILE = frozenset({"unit_tests", "backend_start"})
TIMEOUTS = {"install": 1200, "compile": 900, "unit_tests": 900, "backend_start": 120}
START_PROBE_S = 90.0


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
    command: list[str] = field(default_factory=list)
    duration_ms: int | None = None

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


def _probe(url: str) -> int:
    """GET the dev server's health path; the URL is always 127.0.0.1 on a port we chose."""
    try:
        with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - fixed loopback URL
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tail_blocker(gate: str, output: str) -> dict[str, Any]:
    lines = [line for line in output.strip().splitlines() if line.strip()]
    return {
        "id": f"{gate}-1",
        "severity": "error",
        "summary": (lines[-1] if lines else gate)[:300],
        "excerpt": "\n".join(lines[-20:])[-2000:],
    }


class GateRunner:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        sandboxes: SandboxService | None,
        *,
        probe_timeout_s: float = START_PROBE_S,
    ) -> None:
        self.sessions = sessions
        self.sandboxes = sandboxes
        self.probe_timeout_s = probe_timeout_s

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
    ) -> list[GateOutcome]:
        wanted = [g for g in ORDER if g in gates] + [g for g in gates if g not in ORDER]
        outcomes: list[GateOutcome] = []
        adapter = detect(workdir)
        ref: SandboxRef | None = None
        if self.sandboxes is not None and adapter is not None:
            ref = await self.sandboxes.open(
                organization_id=organization_id,
                project_id=project_id,
                workdir=workdir,
                kind="task" if scope == "task" else "gate",
                run_id=run_id,
                task_id=task_id,
            )
        try:
            for gate in wanted:
                outcome = await self._one(gate, adapter, ref, outcomes, scope)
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

    async def _one(
        self,
        gate: str,
        adapter: TechnologyAdapter | None,
        ref: SandboxRef | None,
        done: list[GateOutcome],
        scope: str,
    ) -> GateOutcome:
        if self.sandboxes is None or ref is None:
            reason = (
                "no sandbox backend is configured"
                if self.sandboxes is None
                else ("no technology adapter matches this project")
            )
            return GateOutcome(gate, "not_run", reason=reason)
        assert adapter is not None
        if gate in NEEDS_COMPILE and any(
            o.gate_type == "compile" and o.status == "fail" for o in done
        ):
            return GateOutcome(gate, "not_run", reason="prerequisite compile failed")
        if gate == "install":
            command = adapter.install_cmd()
            if command is None or not self.sandboxes.client.isolated:
                return GateOutcome(
                    gate,
                    "not_run",
                    reason="installs run only in an isolated sandbox with the egress proxy",
                )
            return await self._command(gate, ref, command, scope)
        if gate == "compile":
            return await self._command(gate, ref, adapter.compile_cmd(), scope)
        if gate == "unit_tests":
            return await self._tests(ref, adapter, scope)
        if gate == "backend_start":
            return await self._start(ref, adapter, scope)
        return GateOutcome(gate, "not_run", reason=f"the {gate} gate is not implemented yet")

    async def _command(
        self, gate: str, ref: SandboxRef, argv: list[str], scope: str
    ) -> GateOutcome:
        assert self.sandboxes is not None
        exec_id, result = await self.sandboxes.exec(
            ref,
            argv,
            origin="gate",
            timeout_s=TIMEOUTS.get(gate, 900),
            gate_type=gate,
            gate_scope=scope,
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
        return outcome

    async def _tests(self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str) -> GateOutcome:
        assert self.sandboxes is not None
        with tempfile.TemporaryDirectory(prefix="aifp-report-") as tmp:
            report_path = Path(tmp) / "junit.xml"
            command = adapter.test_cmd(report_path)
            exec_id, result = await self.sandboxes.exec(
                ref,
                command.argv,
                origin="gate",
                timeout_s=TIMEOUTS["unit_tests"],
                gate_type="unit_tests",
                gate_scope=scope,
            )
            report = parse_junit(report_path)
        outcome = GateOutcome(
            "unit_tests",
            "pass",
            exec_ids=[exec_id],
            exit_code=result.exit_code,
            command=command.argv,
            duration_ms=result.duration_ms,
            report=report,
        )
        outcome.metrics = {"framework": command.framework}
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
                outcome.blockers = [_tail_blocker("unit_tests", result.output_tail)]
            return outcome
        failing = [c for c in report.cases if c.status in {"failed", "error"}]
        if result.exit_code != 0 or failing:
            outcome.status = "fail"
            outcome.blockers = [
                {
                    "id": f"unit-{i + 1}",
                    "severity": "error",
                    "file": c.file_path,
                    "summary": f"{c.test_id} {c.status}: {(c.failure_message or '').strip()[:200]}",
                    "test_id": c.test_id,
                }
                for i, c in enumerate(failing[:20])
            ] or [_tail_blocker("unit_tests", result.output_tail)]
        return outcome

    async def _start(self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str) -> GateOutcome:
        assert self.sandboxes is not None
        port = _free_port()
        argv = adapter.dev_cmd(port)
        exec_id = await self.sandboxes.record_start(
            ref,
            argv,
            origin="gate",
            timeout_s=TIMEOUTS["backend_start"],
            gate_type="backend_start",
            gate_scope=scope,
        )
        client = self.sandboxes.client
        handle = await client.start_service(ref.workdir, "backend", argv, port=port)
        started = time.perf_counter()
        status_code: int | None = None
        last_error = ""
        url = f"http://127.0.0.1:{port}{adapter.health_path}"
        while time.perf_counter() - started < self.probe_timeout_s:
            process = handle.process
            if process is not None and process.returncode is not None:
                last_error = f"the server exited with code {process.returncode}"
                break
            try:
                status_code = await asyncio.to_thread(_probe, url)
                if status_code == 200:
                    break
            except OSError as exc:  # refused while starting, timeouts
                last_error = type(exc).__name__
            await asyncio.sleep(0.5)
        stderr = b""
        if handle.process is not None and handle.process.stderr is not None:
            await client.stop_service(handle)
            stderr = await handle.process.stderr.read()
        else:
            await client.stop_service(handle)
        duration = round((time.perf_counter() - started) * 1000)
        await self.sandboxes.record_end(
            ref,
            exec_id,
            ExecResult(
                status="killed",
                exit_code=None,
                stdout="",
                stderr=stderr.decode("utf-8", "replace")[-8000:],
                duration_ms=duration,
            ),
        )
        outcome = GateOutcome(
            "backend_start",
            "pass",
            exec_ids=[exec_id],
            command=argv,
            duration_ms=duration,
            metrics={"probe": adapter.health_path, "status_code": status_code},
        )
        if status_code != 200:
            outcome.status = "fail"
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            outcome.blockers = [
                {
                    "id": "start-1",
                    "severity": "error",
                    "summary": f"the backend did not become healthy: {detail}",
                    "excerpt": stderr.decode("utf-8", "replace")[-2000:],
                }
            ]
        return outcome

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
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org),
        ):
            test_run_id = None
            report = outcome.report
            if outcome.gate_type == "unit_tests" and outcome.exec_ids:
                test_run_id = uuid7()
                await session.execute(
                    text(
                        "INSERT INTO test_runs (id, organization_id, project_id, run_id, task_id, "
                        "exec_id, suite_kind, framework, command, commit_sha, status, exit_code, "
                        "tests_total, tests_passed, tests_failed, tests_skipped, tests_errored, "
                        "duration_ms, started_at, completed_at) VALUES (:id, :org, :project, :run, "
                        ":task, :exec, 'unit', :framework, :command, :sha, :status, :code, :total, "
                        ":passed, :failed, :skipped, :errored, :ms, now(), now())"
                    ),
                    {
                        "id": test_run_id,
                        "org": org,
                        "project": project,
                        "run": run_id,
                        "task": task_id,
                        "exec": outcome.exec_ids[0],
                        "framework": outcome.metrics.get("framework", "pytest"),
                        "command": outcome.command,
                        "sha": commit_sha,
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
                            "test_id, name, file_path, status, duration_ms, failure_message) "
                            "VALUES (:org, :project, :run, :tid, :name, :file, :status, :ms, :msg)"
                        ),
                        {
                            "org": org,
                            "project": project,
                            "run": test_run_id,
                            "tid": case.test_id[:500],
                            "name": case.name[:500],
                            "file": case.file_path,
                            "status": case.status,
                            "ms": case.duration_ms,
                            "msg": case.failure_message,
                        },
                    )
            await session.execute(
                text(
                    "INSERT INTO quality_gate_results (id, organization_id, project_id, run_id, "
                    "task_id, gate_type, scope, checkpoint_name, status, blocking, is_mandatory, "
                    "result, evidence_exec_ids, evidence_exit_code, test_run_id, commit_sha, "
                    "attempt) VALUES (:id, :org, :project, :run, :task, :gate, :scope, "
                    ":checkpoint, :status, :blocking, "
                    ":mandatory, CAST(:result AS jsonb), CAST(:execs AS uuid[]), :code, :test_run, "
                    ":sha, :attempt)"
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
                    "attempt": attempt,
                },
            )
