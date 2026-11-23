"""The false-pass audit (SM-07, E8.5, P8 slice 1): every ``pass`` the platform recorded has its
evidence stored. 02 SM-07 counts "gate/test ``pass`` results without stored evidence (exit code +
log/report ref), found by an automated audit query"; the target is 0 in every release.

The database already refuses a gate result that is not ``not_run``/``error`` without an evidence
exec (``ck_quality_gate_results__evidence``, the three judgement gates excepted). This audit checks
what a constraint cannot:

Gate results with ``status = 'pass'``:

- ``evidence_missing``: an evidence exec the result names is not in ``sandbox_execs``;
- ``evidence_unfinished``: an evidence exec is still ``running`` or was ``lost``;
- ``no_stored_output``: none of its execs kept any output (excerpt, log or object) and the result
  has no test run, report or log of its own;
- ``nonzero_exit``: the result's own exit code is not 0 (``regression_tests`` excepted: it passes
  with the baseline's known failures, and blocks on anything new);
- ``judgement_without_evidence``: ``requirements_coverage``, ``code_review``,
  ``security_review`` or ``security``
  (allowed to pass without an exec) with no exec, report, test run or metrics either.

Test runs with ``status = 'passed'``:

- ``nonzero_exit``: its exit code is not 0;
- ``failures_recorded``: failed or errored tests counted;
- ``counts_inconsistent``: ``tests_total`` missing or not passed + failed + skipped + errored;
- ``no_stored_output``: no report, log or exec.

It reads across organisations, so it runs with the system role (``python -m aifp.manage
false-pass-audit``, exit 1 on any finding), and it never changes anything.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

JUDGEMENT_GATES = frozenset(
    {"requirements_coverage", "code_review", "security_review", "security", "extend_rules"}
)
KNOWN_FAILURES_GATES = frozenset({"regression_tests"})

_GATES = """
SELECT g.id, g.organization_id, g.project_id, g.run_id, g.gate_type, g.created_at,
       g.evidence_exit_code, g.test_run_id, g.report_artifact_id, g.log_ref,
       cardinality(g.evidence_exec_ids) AS named,
       g.result -> 'metrics' AS metrics,
       (SELECT count(*) FROM sandbox_execs e WHERE e.id = ANY(g.evidence_exec_ids)) AS found,
       (SELECT count(*) FROM sandbox_execs e WHERE e.id = ANY(g.evidence_exec_ids)
          AND e.status IN ('running', 'lost')) AS unfinished,
       (SELECT count(*) FROM sandbox_execs e WHERE e.id = ANY(g.evidence_exec_ids)
          AND (e.output_excerpt IS NOT NULL OR e.log_ref IS NOT NULL
               OR e.stdout_object_key IS NOT NULL OR e.stderr_object_key IS NOT NULL)) AS kept
FROM quality_gate_results g
WHERE g.status = 'pass' AND (CAST(:since AS timestamptz) IS NULL OR g.created_at >= :since)
ORDER BY g.created_at
"""

_TEST_RUNS = """
SELECT t.id, t.organization_id, t.project_id, t.run_id, t.suite_kind, t.created_at,
       t.exit_code, t.tests_total, t.tests_passed, t.tests_failed, t.tests_skipped,
       t.tests_errored, t.report_artifact_id, t.log_ref, t.exec_id
FROM test_runs t
WHERE t.status = 'passed' AND (CAST(:since AS timestamptz) IS NULL OR t.created_at >= :since)
ORDER BY t.created_at
"""


@dataclass(frozen=True, slots=True)
class Finding:
    """One ``pass`` whose evidence is not what it should be."""

    kind: str  # "gate" or "test_run"
    id: UUID
    organization_id: UUID
    project_id: UUID
    run_id: UUID | None
    what: str  # the gate type or the suite kind
    rule: str
    detail: str
    created_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            k: str(v) if isinstance(v, (UUID, datetime)) else v for k, v in asdict(self).items()
        }


def _gate_findings(row: Any) -> list[tuple[str, str]]:
    own = row.test_run_id is not None or row.report_artifact_id is not None or bool(row.log_ref)
    if row.gate_type in JUDGEMENT_GATES and row.named == 0:
        if own or row.metrics not in (None, {}):
            return []
        return [("judgement_without_evidence", "no exec, report, test run or metrics")]
    found: list[tuple[str, str]] = []
    if row.found < row.named:
        found.append(("evidence_missing", f"{row.named - row.found} of {row.named} execs unknown"))
    if row.unfinished:
        found.append(("evidence_unfinished", f"{row.unfinished} execs running or lost"))
    if row.kept == 0 and not own:
        found.append(("no_stored_output", "no exec kept output; no test run, report or log"))
    code = row.evidence_exit_code
    if code is not None and code != 0 and row.gate_type not in KNOWN_FAILURES_GATES:
        found.append(("nonzero_exit", f"exit code {code}"))
    return found


def _test_run_findings(row: Any) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if row.exit_code != 0:
        found.append(("nonzero_exit", f"exit code {row.exit_code}"))
    if (row.tests_failed or 0) > 0 or (row.tests_errored or 0) > 0:
        failed = f"{row.tests_failed or 0} failed, {row.tests_errored or 0} errored"
        found.append(("failures_recorded", failed))
    counted = sum(
        int(n or 0)
        for n in (row.tests_passed, row.tests_failed, row.tests_skipped, row.tests_errored)
    )
    if row.tests_total is None or row.tests_total != counted:
        found.append(("counts_inconsistent", f"total {row.tests_total}, counted {counted}"))
    if row.report_artifact_id is None and not row.log_ref and row.exec_id is None:
        found.append(("no_stored_output", "no report, log or exec"))
    return found


async def false_passes(session: AsyncSession, since: datetime | None = None) -> list[Finding]:
    """Every recorded ``pass`` (since ``since``) without the evidence it needs: SM-07's count is
    the number of distinct results here."""
    findings: list[Finding] = []
    for row in await session.execute(text(_GATES), {"since": since}):
        for rule, detail in _gate_findings(row):
            findings.append(
                Finding(
                    "gate",
                    row.id,
                    row.organization_id,
                    row.project_id,
                    row.run_id,
                    row.gate_type,
                    rule,
                    detail,
                    row.created_at,
                )
            )
    for row in await session.execute(text(_TEST_RUNS), {"since": since}):
        for rule, detail in _test_run_findings(row):
            findings.append(
                Finding(
                    "test_run",
                    row.id,
                    row.organization_id,
                    row.project_id,
                    row.run_id,
                    row.suite_kind,
                    rule,
                    detail,
                    row.created_at,
                )
            )
    return findings


def false_pass_count(findings: list[Finding]) -> int:
    """SM-07: distinct results with a finding."""
    return len({(f.kind, f.id) for f in findings})
