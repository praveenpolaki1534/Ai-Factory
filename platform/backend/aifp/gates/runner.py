"""GateRunner (08 §B1-B3, 10 E3.8, E4.6): ``install``, ``compile``, ``db_migration``,
``unit_tests``, ``backend_start``, ``api_tests``, ``integration_tests`` and the computed
``requirements_coverage``.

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
reports ``not_run``.
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.adapters import detect
from aifp.adapters.base import SuiteKind, TechnologyAdapter, TestReport, parse_junit
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.gates import markers
from aifp.requirements import coverage
from aifp.sandbox.client import ExecResult, SandboxUnavailableError, ServiceHandle
from aifp.sandbox.service import SandboxRef, SandboxService

Status = Literal["pass", "warn", "fail", "not_run", "error"]
ORDER = (
    "install",
    "compile",
    "db_migration",
    "unit_tests",
    "backend_start",
    "api_tests",
    "integration_tests",
)
NEEDS_COMPILE = frozenset(
    {"db_migration", "unit_tests", "backend_start", "api_tests", "integration_tests"}
)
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
}
MIGRATION_STEPS = ("upgrade", "downgrade", "reapply")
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
    test_exec_id: UUID | None = None  # the command that produced ``report``
    command: list[str] = field(default_factory=list)
    duration_ms: int | None = None
    # test id -> requirement keys from the tests' markers (08 §B4), for unit_tests
    requirement_keys: dict[str, list[str]] = field(default_factory=dict)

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
                try:
                    if gate == "requirements_coverage":
                        outcome = await self._coverage(
                            organization_id, project_id, run_id, commit_sha
                        )
                    else:
                        outcome = await self._one(gate, adapter, ref, outcomes, scope)
                except SandboxUnavailableError as exc:  # infrastructure, not a verdict (08 §B3)
                    outcome = GateOutcome(gate, "error", reason=f"sandbox unavailable: {exc}")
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
            if command is None or not self.sandboxes.client.egress:
                return GateOutcome(
                    gate,
                    "not_run",
                    reason="installs run only in an isolated sandbox with the egress proxy",
                )
            return await self._command(gate, ref, command, scope, egress=adapter.egress_profile)
        if gate == "compile":
            return await self._command(gate, ref, adapter.compile_cmd(), scope)
        if gate == "unit_tests":
            return await self._tests(
                ref, adapter, scope, "unit_tests", await self._database_env(ref, adapter)
            )
        if gate == "api_tests":
            return await self._api_tests(ref, adapter, scope)
        if gate == "integration_tests":
            return await self._integration_tests(ref, adapter, scope)
        if gate == "backend_start":
            return await self._start(ref, adapter, scope)
        if gate == "db_migration":
            return await self._migration(ref, adapter, scope)
        return GateOutcome(gate, "not_run", reason=f"the {gate} gate is not implemented yet")

    async def _command(
        self, gate: str, ref: SandboxRef, argv: list[str], scope: str, egress: str | None = None
    ) -> GateOutcome:
        assert self.sandboxes is not None
        exec_id, result = await self.sandboxes.exec(
            ref,
            argv,
            origin="gate",
            timeout_s=TIMEOUTS.get(gate, 900),
            gate_type=gate,
            gate_scope=scope,
            egress=egress,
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

    async def _database_env(self, ref: SandboxRef, adapter: TechnologyAdapter) -> dict[str, str]:
        """A new empty database for one gate, as the adapter's environment; empty when the
        backend has no database service."""
        assert self.sandboxes is not None
        server = await self.sandboxes.client.database(ref.workdir)
        return adapter.database_env(server) if server is not None else {}

    async def _migration(
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str
    ) -> GateOutcome:
        """Up to head, down one, up again on a fresh database (08 §B2)."""
        assert self.sandboxes is not None
        plan = await asyncio.to_thread(adapter.migration, ref.workdir)
        if plan is None:
            return GateOutcome("db_migration", "not_run", reason="the project has no migrations")
        name = f".aifp-db-{uuid7().hex}.sqlite3"
        env = await self._database_env(ref, adapter)
        server = bool(env)
        if not env:
            env = {plan.env_key: f"sqlite:///./{name}"}
        outcome = GateOutcome(
            "db_migration",
            "pass",
            command=plan.up,
            metrics={"tool": plan.tool, "database": "postgres" if server else "sqlite"},
        )
        duration = 0
        try:
            for step, argv in zip(MIGRATION_STEPS, (plan.up, plan.down_one, plan.up), strict=True):
                exec_id, result = await self.sandboxes.exec(
                    ref,
                    argv,
                    origin="gate",
                    timeout_s=TIMEOUTS["db_migration"],
                    gate_type="db_migration",
                    gate_scope=scope,
                    env=env,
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
        self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str, gate: str
    ) -> tuple[dict[str, str], list[UUID], GateOutcome | None]:
        """A new database with the migrations applied, as a deployment would have it (08 §D):
        its environment, the migration's exec, and the gate's outcome when the migration failed.
        Without a database service the environment is empty and nothing runs."""
        assert self.sandboxes is not None
        env = await self._database_env(ref, adapter)
        plan = await asyncio.to_thread(adapter.migration, ref.workdir) if env else None
        if plan is None:
            return env, [], None
        exec_id, result = await self.sandboxes.exec(
            ref,
            plan.up,
            origin="gate",
            timeout_s=TIMEOUTS["db_migration"],
            gate_type=gate,
            gate_scope=scope,
            env=env,
        )
        if result.status == "exited" and result.exit_code == 0:
            return env, [exec_id], None
        failed = GateOutcome(
            gate,
            "fail" if result.status == "exited" else "error",
            exec_ids=[exec_id],
            exit_code=result.exit_code,
            command=plan.up,
            duration_ms=result.duration_ms,
            metrics={"database": "postgres"},
        )
        if result.status == "exited":
            blocker = _tail_blocker(gate, result.output_tail)
            blocker["id"] = "start-migrate"
            blocker["summary"] = f"the migrations failed: {blocker['summary']}"[:300]
            failed.blockers = [blocker]
        else:
            failed.reason = f"migrations {result.status}"
        return env, [exec_id], failed

    async def _healthy(
        self, handle: ServiceHandle, adapter: TechnologyAdapter
    ) -> tuple[int | None, str]:
        """Wait for the started server: its last health status and what went wrong, if anything."""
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
            ref.workdir, "backend", argv, port=port, env=env or None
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

    async def _tests(
        self,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        gate: str,
        env: dict[str, str],
    ) -> GateOutcome:
        """Run the gate's suite with a JUnit report; ``env`` carries the database and, for the
        API suite, the server address."""
        assert self.sandboxes is not None
        database = any(k != "APP_BASE_URL" for k in env)
        # The report is written inside the workspace, by a relative path: the command may run in
        # a container that shares only the workspace with this worker (08 Part C).
        name = f".aifp-junit-{uuid7().hex}.xml"
        report_path = ref.workdir / name
        command = adapter.test_cmd(Path(name), SUITES[gate])
        try:
            exec_id, result = await self.sandboxes.exec(
                ref,
                command.argv,
                origin="gate",
                timeout_s=TIMEOUTS[gate],
                gate_type=gate,
                gate_scope=scope,
                env=env or None,
            )
            report = await asyncio.to_thread(parse_junit, report_path)
            marked = await asyncio.to_thread(markers.scan, ref.workdir)
        finally:
            await asyncio.to_thread(report_path.unlink, missing_ok=True)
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

    async def _start(self, ref: SandboxRef, adapter: TechnologyAdapter, scope: str) -> GateOutcome:
        assert self.sandboxes is not None
        port = _free_port()
        argv = adapter.dev_cmd(port)
        env, migrated, failed = await self._migrated(ref, adapter, scope, "backend_start")
        if failed is not None:
            return failed
        exec_id = await self.sandboxes.record_start(
            ref,
            argv,
            origin="gate",
            timeout_s=TIMEOUTS["backend_start"],
            gate_type="backend_start",
            gate_scope=scope,
        )
        client = self.sandboxes.client
        handle = await client.start_service(
            ref.workdir, "backend", argv, port=port, env=env or None
        )
        started = time.perf_counter()
        status_code: int | None = None
        last_error = ""
        try:
            status_code, last_error = await self._healthy(handle, adapter)
        finally:
            output = await client.stop_service(handle)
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
            "backend_start",
            "pass",
            exec_ids=[*migrated, exec_id],
            command=argv,
            duration_ms=duration,
            metrics={"probe": adapter.health_path, "status_code": status_code},
        )
        if env:
            outcome.metrics["database"] = "postgres"
        if status_code != 200:
            outcome.status = "fail"
            detail = last_error or f"{adapter.health_path} answered {status_code}"
            outcome.blockers = [
                {
                    "id": "start-1",
                    "severity": "error",
                    "summary": f"the backend did not become healthy: {detail}",
                    "excerpt": output[-2000:],
                }
            ]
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
            if outcome.gate_type in SUITES and outcome.test_exec_id is not None:
                test_run_id = uuid7()
                await session.execute(
                    text(
                        "INSERT INTO test_runs (id, organization_id, project_id, run_id, task_id, "
                        "exec_id, suite_kind, framework, command, commit_sha, status, exit_code, "
                        "tests_total, tests_passed, tests_failed, tests_skipped, tests_errored, "
                        "duration_ms, started_at, completed_at) VALUES (:id, :org, :project, :run, "
                        ":task, :exec, :suite, :framework, :command, :sha, :status, :code, :total, "
                        ":passed, :failed, :skipped, :errored, :ms, now(), now())"
                    ),
                    {
                        "id": test_run_id,
                        "org": org,
                        "project": project,
                        "run": run_id,
                        "task": task_id,
                        "exec": outcome.test_exec_id,
                        "suite": SUITES[outcome.gate_type],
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
                            "test_id, name, file_path, status, duration_ms, failure_message, "
                            "requirement_keys) VALUES (:org, :project, :run, :tid, :name, :file, "
                            ":status, :ms, :msg, CAST(:keys AS text[]))"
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
                            "keys": markers.keys_for(case.test_id, outcome.requirement_keys),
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
