"""The false-pass audit (SM-07, P8 slice 1): a real gate's pass carries its evidence and the audit
finds nothing; a pass forged against each rule (an unknown exec, an exit code that is not 0, a
judgement gate with nothing behind it, test runs passed with failures, wrong counts or nothing
stored) is found and named. Real PostgreSQL, the system role (the audit reads every tenant)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.ids import uuid7
from aifp.core.settings import Settings
from aifp.gates.audit import false_pass_count, false_passes
from aifp.gates.runner import GateRunner
from aifp.manage import _false_pass_audit
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)

APP = "from fastapi import FastAPI\n\napp = FastAPI()\n"


async def gate_row(w: World, gate: str, *, execs: list[str], code: int | None) -> str:
    """A gate result recorded as ``pass``, as the runner writes one, with chosen evidence."""
    gate_id = str(uuid7())
    result = {"schema_version": 2, "gate_type": gate, "status": "pass", "blocking": False,
              "blockers": [], "evidence": {"exit_code": code}, "metrics": {}}  # fmt: skip
    await owner_sql(
        w.owner_url,
        "INSERT INTO quality_gate_results (id, organization_id, project_id, run_id, gate_type, "
        "scope, checkpoint_name, status, blocking, is_mandatory, result, evidence_exec_ids, "
        "evidence_exit_code, commit_sha) VALUES (:id, :o, :p, :r, :g, 'checkpoint', 'audit', "
        "'pass', false, true, CAST(:result AS jsonb), CAST(:execs AS uuid[]), :code, :sha)",
        {"id": gate_id, "o": w.org, "p": w.project, "r": w.run_id, "g": gate,
         "result": json.dumps(result), "execs": execs, "code": code, "sha": "9" * 40},
    )  # fmt: skip
    return gate_id


@pytest.mark.forges_passes
async def test_running_passes_have_their_evidence_and_forged_ones_are_found(
    world: World,  # noqa: F811 - fixture
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811 - fixture
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    w = world
    since = datetime.now(UTC)
    target = tmp_path / "target"
    (target / "app").mkdir(parents=True)
    (target / "app" / "__init__.py").write_text("", encoding="utf-8")
    (target / "app" / "main.py").write_text(APP, encoding="utf-8")
    runner = GateRunner(w.sessions, SandboxService(w.sessions, LocalProcessSandbox()))
    [compiled] = await runner.run(
        organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
        gates=["compile"], workdir=target, commit_sha="9" * 40, scope="final",
    )  # fmt: skip
    assert compiled.status == "pass", compiled.reason
    async with system_sessions() as session, session.begin():
        assert await false_passes(session, since) == []  # SM-07 = 0 on a real run

    real_exec = str(compiled.exec_ids[0])
    missing = await gate_row(w, "compile", execs=[str(uuid4())], code=0)
    nonzero = await gate_row(w, "unit_tests", execs=[real_exec], code=1)
    tolerated = await gate_row(w, "regression_tests", execs=[real_exec], code=1)
    empty_judgement = await gate_row(w, "code_review", execs=[], code=None)
    failed_run, wrong_counts, nothing_kept = (str(uuid7()) for _ in range(3))
    for run_id, total, passed, failed, exec_id in (
        (failed_run, 3, 2, 1, real_exec),
        (wrong_counts, 5, 3, 0, real_exec),
        (nothing_kept, 1, 1, 0, None),
    ):
        await owner_sql(
            w.owner_url,
            "INSERT INTO test_runs (id, organization_id, project_id, run_id, suite_kind, "
            "framework, command, status, exit_code, tests_total, tests_passed, tests_failed, "
            "tests_skipped, tests_errored, exec_id, commit_sha) VALUES (:id, :o, :p, :r, 'unit', "
            "'pytest', ARRAY['pytest'], 'passed', 0, :total, :passed, :failed, 0, 0, :exec, :sha)",
            {"id": run_id, "o": w.org, "p": w.project, "r": w.run_id, "total": total,
             "passed": passed, "failed": failed, "exec": exec_id, "sha": "9" * 40},
        )  # fmt: skip

    async with system_sessions() as session, session.begin():
        findings = await false_passes(session, since)
    found = sorted((f.kind, str(f.id), f.rule) for f in findings)
    assert found == sorted([
        ("gate", missing, "evidence_missing"),
        ("gate", missing, "no_stored_output"),
        ("gate", nonzero, "nonzero_exit"),
        ("gate", empty_judgement, "judgement_without_evidence"),
        ("test_run", failed_run, "failures_recorded"),
        ("test_run", wrong_counts, "counts_inconsistent"),
        ("test_run", nothing_kept, "no_stored_output"),
    ])  # fmt: skip
    assert tolerated not in {str(f.id) for f in findings}  # known failures: regression passes
    assert false_pass_count(findings) == 6
    assert {f.organization_id for f in findings} == {w.org}
    assert findings[0].as_dict()["kind"] in {"gate", "test_run"}

    # The operator command: one JSON line per finding and the count; exit 1 for CI.
    system = os.environ.get("AIFP_TEST_DATABASE_SYSTEM_URL")
    assert system is not None
    monkeypatch.setenv("AIFP_DATABASE_SYSTEM_URL", system)
    assert await _false_pass_audit(Settings(), since) == 1
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[-1] == {"sm_07_false_passes": 6}
    assert {line["rule"] for line in lines[:-1]} >= {"nonzero_exit", "counts_inconsistent"}
