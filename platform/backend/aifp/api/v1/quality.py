"""Test runs and quality gate results (13 §2.20). Read-only.

- **Gates** ``GET /gates`` (``project:view``): the latest result per gate type of one run
  (``run_id``; the project's latest run by default), or every result of that run, newest first,
  with ``history=true`` (pages of ``limit`` ≤ 500). Items carry the verdict and the number of
  blockers, not the evidence. The browser audit's ``accessibility`` and ``performance`` results
  are kept in the run's summary (:mod:`aifp.gates.webaudit`) and served here like the others.
- **Gate detail** ``GET /gates/{gate_result_id}`` (``project:view_code``): the stored gate result
  v2 (00 §3.4) with its evidence references. The blockers quote file paths, log lines and test
  output, so it needs the same permission as the code.
- **Findings** ``GET /findings`` (``project:view``): what the checks of one run found, as one
  flat list (:mod:`aifp.gates.findings`): the reviewers' findings, the blockers of the gates
  that failed or warned, and the checks a task weakened. Filters ``severity``, ``task_id`` and
  ``source`` (``gate`` for every gate); pages of ``limit`` ≤ 500. ``status`` is null when the stored
  results do not say whether a finding is open, fixed or only listed.
- **Test runs** ``GET /tests`` (``project:view``): newest first; filters ``run_id``,
  ``suite_kind`` and ``status``. ``GET /tests/{test_run_id}`` returns one.
- **Results** ``GET /tests/{test_run_id}/results`` (``project:view_code``): per-test results in the
  order they were recorded; ``status`` filter (``failed`` also returns ``error``, the two a
  person fixes).

Every status here was written by the gate runner from exit codes and parsed reports (03 §2);
nothing is computed in this module (a finding's ``status`` is derived from those stored verdicts
by :func:`aifp.gates.findings.collect`). Not served yet: ``GET /tests/{id}/report``.
``POST /tests/run`` (the ``test`` run kind) is in :mod:`aifp.api.v1.runs`.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import Page
from aifp.core.db import tenant_transaction
from aifp.core.errors import not_found
from aifp.core.pagination import DEFAULT_LIMIT, decode_cursor, encode_cursor, invalid_cursor
from aifp.gates import findings, webaudit
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["quality"])

MAX_PAGE = 500
GateStatus = Literal["pass", "warn", "fail", "not_run", "error"]
GateScope = Literal["task", "checkpoint", "final"]
TestRunStatus = Literal["queued", "running", "passed", "failed", "error", "cancelled", "timed_out"]
SuiteKind = Literal["unit", "api", "integration", "e2e", "regression", "equivalence", "frontend"]
TestStatus = Literal["passed", "failed", "skipped", "error"]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
FindingSeverity = Literal["error", "warning", "info"]
FindingStatus = Literal["open", "fixed", "listed"]
# The gate results of one run read for its findings; a run records a few hundred.
MAX_FINDING_ROWS = 5000


class GateOut(BaseModel):
    id: UUID
    run_id: UUID
    task_id: UUID | None
    gate_type: str
    scope: GateScope
    checkpoint_name: str | None
    status: GateStatus
    blocking: bool
    is_mandatory: bool
    attempt: int
    blockers_count: int
    summary: str | None
    evidence_exit_code: int | None
    test_run_id: UUID | None
    commit_sha: str | None
    created_at: datetime


class GateDetailOut(GateOut):
    result: dict[str, Any]
    evidence_exec_ids: list[UUID]
    log_ref: str | None
    report_artifact_id: UUID | None


class FindingOut(BaseModel):
    id: str
    source: str
    severity: FindingSeverity
    confidence: str | None
    category: str | None
    file: str | None
    line: int | None
    summary: str
    suggested_fix: str | None
    task_id: UUID | None
    task_key: str | None
    status: FindingStatus | None
    gate_result_id: UUID | None
    commit_sha: str | None
    extra: dict[str, Any]


class TestRunOut(BaseModel):
    id: UUID
    run_id: UUID | None
    task_id: UUID | None
    suite_kind: SuiteKind
    is_baseline: bool
    framework: str
    command: list[str]
    commit_sha: str | None
    status: TestRunStatus
    exit_code: int | None
    tests_total: int | None
    tests_passed: int | None
    tests_failed: int | None
    tests_skipped: int | None
    tests_errored: int | None
    coverage_line_pct: float | None
    duration_ms: int | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class TestResultOut(BaseModel):
    id: int
    test_id: str
    name: str
    file_path: str | None
    status: TestStatus
    flaky: bool
    duration_ms: int | None
    failure_message: str | None
    requirement_keys: list[str]


_GATE_COLUMNS = (
    "id, run_id, task_id, gate_type, scope, checkpoint_name, status, blocking, is_mandatory, "
    "attempt, result, evidence_exit_code, test_run_id, commit_sha, created_at"
)
_TEST_RUN_COLUMNS = (
    "id, run_id, task_id, suite_kind, is_baseline, framework, command, commit_sha, status, "
    "exit_code, tests_total, tests_passed, tests_failed, tests_skipped, tests_errored, "
    "coverage_line_pct, duration_ms, started_at, completed_at, created_at"
)


def _blockers(result: dict[str, Any]) -> list[dict[str, Any]]:
    blockers = result.get("blockers")
    return [b for b in blockers if isinstance(b, dict)] if isinstance(blockers, list) else []


def _gate_fields(row: Any) -> dict[str, Any]:
    result: dict[str, Any] = row.result
    blockers = _blockers(result)
    first = blockers[0].get("summary") if blockers else None
    return {
        "id": row.id,
        "run_id": row.run_id,
        "task_id": row.task_id,
        "gate_type": row.gate_type,
        "scope": row.scope,
        "checkpoint_name": row.checkpoint_name,
        "status": row.status,
        "blocking": row.blocking,
        "is_mandatory": row.is_mandatory,
        "attempt": row.attempt,
        "blockers_count": len(blockers),
        "summary": first[:500] if isinstance(first, str) else None,
        "evidence_exit_code": row.evidence_exit_code,
        "test_run_id": row.test_run_id,
        "commit_sha": row.commit_sha,
        "created_at": row.created_at,
    }


def _kept_fields(record: Any) -> dict[str, Any] | None:
    """The fields of a gate result kept in a run's summary (the browser audit's), as a row's;
    None for anything malformed, which is skipped rather than failing the page."""
    if not isinstance(record, dict) or not isinstance(record.get("result"), dict):
        return None
    try:
        result: dict[str, Any] = record["result"]
        blockers = _blockers(result)
        first = blockers[0].get("summary") if blockers else None
        task = record.get("task_id")
        return {
            "id": UUID(str(record["id"])),
            "run_id": UUID(str(record["run_id"])),
            "task_id": UUID(str(task)) if task else None,
            "gate_type": str(record["gate_type"]),
            "scope": record["scope"],
            "checkpoint_name": record.get("checkpoint_name"),
            "status": record["status"],
            "blocking": bool(record.get("blocking")),
            "is_mandatory": bool(record.get("is_mandatory")),
            "attempt": int(record.get("attempt") or 1),
            "blockers_count": len(blockers),
            "summary": first[:500] if isinstance(first, str) else result.get("reason"),
            "evidence_exit_code": record.get("evidence_exit_code"),
            "test_run_id": None,
            "commit_sha": record.get("commit_sha"),
            "created_at": datetime.fromisoformat(str(record["created_at"])),
        }
    except (KeyError, TypeError, ValueError):
        return None


async def _kept(db: DbDep, project_id: UUID, run_id: UUID) -> list[dict[str, Any]]:
    """The gate results a run keeps in its summary, oldest first, as rows' fields."""
    records = await db.scalar(
        text("SELECT summary -> :key FROM execution_runs WHERE project_id = :p AND id = :r"),
        {"key": webaudit.SUMMARY_KEY, "p": project_id, "r": run_id},
    )
    if not isinstance(records, list):
        return []
    return [f for f in map(_kept_fields, records) if f is not None]


async def _kept_records(
    db: DbDep, project_id: UUID, run_id: UUID
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The same kept results with their stored result, for the findings."""
    records = await db.scalar(
        text("SELECT summary -> :key FROM execution_runs WHERE project_id = :p AND id = :r"),
        {"key": webaudit.SUMMARY_KEY, "p": project_id, "r": run_id},
    )
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for record in records if isinstance(records, list) else []:
        fields = _kept_fields(record)
        if fields is not None:
            out.append((fields, record["result"]))
    return out


def _test_run(row: Any) -> TestRunOut:
    coverage = row.coverage_line_pct
    return TestRunOut(
        id=row.id,
        run_id=row.run_id,
        task_id=row.task_id,
        suite_kind=row.suite_kind,
        is_baseline=row.is_baseline,
        framework=row.framework,
        command=list(row.command),
        commit_sha=row.commit_sha,
        status=row.status,
        exit_code=row.exit_code,
        tests_total=row.tests_total,
        tests_passed=row.tests_passed,
        tests_failed=row.tests_failed,
        tests_skipped=row.tests_skipped,
        tests_errored=row.tests_errored,
        coverage_line_pct=float(coverage) if coverage is not None else None,
        duration_ms=row.duration_ms,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
    )


async def _view(db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission) -> None:
    require(await load_access(db, user_id=user_id, project_id=project_id), permission)


def _before(cursor: str | None) -> UUID | None:
    """Rows are keyed by UUIDv7, so the id orders them by creation time."""
    if cursor is None:
        return None
    value = decode_cursor(cursor).get("before")
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise invalid_cursor() from exc


@router.get("/projects/{project_id}/gates", response_model=Page[GateOut])
async def list_gates(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    history: bool = False,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[GateOut]:
    before = _before(cursor)
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        if run_id is None:
            run_id = await db.scalar(
                text(
                    "SELECT id FROM execution_runs WHERE project_id = :p "
                    "ORDER BY run_no DESC LIMIT 1"
                ),
                {"p": project_id},
            )
        if run_id is None:
            return Page(items=[])
        if history:
            rows = (
                await db.execute(
                    text(
                        f"SELECT {_GATE_COLUMNS} FROM quality_gate_results "  # noqa: S608
                        "WHERE project_id = :p AND run_id = :r "
                        "AND (CAST(:before AS uuid) IS NULL OR id < CAST(:before AS uuid)) "
                        "ORDER BY id DESC LIMIT :n"
                    ),
                    {"p": project_id, "r": run_id, "before": before, "n": limit + 1},
                )
            ).all()
            kept = [
                k for k in await _kept(db, project_id, run_id) if not before or k["id"] < before
            ]
            fields = sorted(
                [*(_gate_fields(r) for r in rows), *kept], key=lambda f: f["id"], reverse=True
            )
            more = len(fields) > limit
            fields = fields[:limit]
            return Page(
                items=[GateOut(**f) for f in fields],
                next_cursor=encode_cursor({"before": str(fields[-1]["id"])}) if more else None,
            )
        rows = (
            await db.execute(
                text(
                    f"SELECT DISTINCT ON (gate_type) {_GATE_COLUMNS} "  # noqa: S608
                    "FROM quality_gate_results WHERE project_id = :p AND run_id = :r "
                    "ORDER BY gate_type, created_at DESC, id DESC"
                ),
                {"p": project_id, "r": run_id},
            )
        ).all()
        latest = {k["gate_type"]: k for k in await _kept(db, project_id, run_id)}
    items = [GateOut(**_gate_fields(r)) for r in rows]
    items += [
        GateOut(**f) for f in latest.values() if f["gate_type"] not in {i.gate_type for i in items}
    ]
    return Page(items=sorted(items, key=lambda i: i.gate_type))


@router.get("/projects/{project_id}/gates/{gate_result_id}", response_model=GateDetailOut)
async def get_gate(
    project_id: UUID, gate_result_id: UUID, db: DbDep, principal: PrincipalDep
) -> GateDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        row = (
            await db.execute(
                text(
                    f"SELECT {_GATE_COLUMNS}, evidence_exec_ids, log_ref, "  # noqa: S608
                    "report_artifact_id FROM quality_gate_results "
                    "WHERE project_id = :p AND id = :id"
                ),
                {"p": project_id, "id": gate_result_id},
            )
        ).one_or_none()
        if row is None:
            return await _kept_detail(db, project_id, gate_result_id)
    return GateDetailOut(
        **_gate_fields(row),
        result=row.result,
        evidence_exec_ids=list(row.evidence_exec_ids),
        log_ref=row.log_ref,
        report_artifact_id=row.report_artifact_id,
    )


async def _kept_detail(db: DbDep, project_id: UUID, gate_result_id: UUID) -> GateDetailOut:
    """A gate result kept in a run's summary (the browser audit's), with its stored result."""
    records = await db.scalar(
        text(
            "SELECT summary -> :key FROM execution_runs WHERE project_id = :p "
            "AND summary -> :key @> CAST(:probe AS jsonb) LIMIT 1"
        ),
        {
            "key": webaudit.SUMMARY_KEY,
            "p": project_id,
            "probe": json.dumps([{"id": str(gate_result_id)}]),
        },
    )
    for record in records if isinstance(records, list) else []:
        fields = _kept_fields(record)
        if fields is not None and fields["id"] == gate_result_id:
            execs = [UUID(str(e)) for e in record.get("evidence_exec_ids") or []]
            return GateDetailOut(
                **fields,
                result=record["result"],
                evidence_exec_ids=execs,
                log_ref=None,
                report_artifact_id=None,
            )
    raise not_found()


def _finding_row(fields: dict[str, Any], result: dict[str, Any], task: Any = None) -> Any:
    return findings.GateRow(
        id=fields["id"],
        gate_type=fields["gate_type"],
        scope=fields["scope"],
        checkpoint_name=fields["checkpoint_name"],
        status=fields["status"],
        result=result,
        commit_sha=fields["commit_sha"],
        task_id=fields["task_id"],
        task_key=task.task_key if task is not None else None,
        task_role=task.task_role if task is not None else None,
    )


def _offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    value = decode_cursor(cursor).get("offset")
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise invalid_cursor()
    return value


@router.get("/projects/{project_id}/findings", response_model=Page[FindingOut])
async def list_findings(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    severity: FindingSeverity | None = None,
    source: Annotated[str | None, Query(max_length=80)] = None,
    task_id: UUID | None = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[FindingOut]:
    offset = _offset(cursor)
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        run = (
            await db.execute(
                text(
                    "SELECT id, summary -> 'checkpoints' AS checkpoints FROM execution_runs "
                    "WHERE project_id = :p AND (CAST(:r AS uuid) IS NULL OR id = CAST(:r AS uuid)) "
                    "ORDER BY run_no DESC LIMIT 1"
                ),
                {"p": project_id, "r": run_id},
            )
        ).one_or_none()
        if run is None:
            return Page(items=[])
        # The newest results when a run has more than are read; they are put oldest first below.
        rows = (
            await db.execute(
                text(
                    "SELECT g.id, g.task_id, g.gate_type, g.scope, g.checkpoint_name, g.status, "
                    "g.result, g.commit_sha, t.task_key, t.role AS task_role "
                    "FROM quality_gate_results g LEFT JOIN execution_tasks t ON t.id = g.task_id "
                    "WHERE g.project_id = :p AND g.run_id = :r ORDER BY g.id DESC LIMIT :n"
                ),
                {"p": project_id, "r": run.id, "n": MAX_FINDING_ROWS},
            )
        ).all()
        kept = await _kept_records(db, project_id, run.id)
        reports = (
            await db.execute(
                text(
                    "SELECT id, task_key, result -> 'test_integrity' AS entries "
                    "FROM execution_tasks WHERE project_id = :p AND run_id = :r "
                    "AND jsonb_typeof(result -> 'test_integrity') = 'array' ORDER BY id"
                ),
                {"p": project_id, "r": run.id},
            )
        ).all()
    gate_rows = [
        *(
            _finding_row(
                {
                    "id": r.id,
                    "gate_type": r.gate_type,
                    "scope": r.scope,
                    "checkpoint_name": r.checkpoint_name,
                    "status": r.status,
                    "commit_sha": r.commit_sha,
                    "task_id": r.task_id,
                },
                r.result,
                r,
            )
            for r in reversed(rows)
        ),
        # The browser audit's results, kept in the run's summary, oldest first as stored.
        *(_finding_row(fields, result) for fields, result in kept),
    ]
    found = findings.collect(
        gate_rows,
        [findings.TaskReport(r.id, r.task_key, r.entries) for r in reports],
        run.checkpoints if isinstance(run.checkpoints, dict) else None,
    )
    found = [
        f for f in found if findings.matches(f, severity=severity, source=source, task_id=task_id)
    ]
    page = found[offset : offset + limit]
    more = offset + limit < len(found)
    return Page(
        items=[
            FindingOut(
                id=f.id,
                source=f.source,
                severity=f.severity,
                confidence=f.confidence,
                category=f.category,
                file=f.file,
                line=f.line,
                summary=f.summary,
                suggested_fix=f.suggested_fix,
                task_id=f.task_id,
                task_key=f.task_key,
                status=f.status,
                gate_result_id=f.gate_result_id,
                commit_sha=f.commit_sha,
                extra=f.extra,
            )
            for f in page
        ],
        next_cursor=encode_cursor({"offset": offset + limit}) if more else None,
    )


@router.get("/projects/{project_id}/tests", response_model=Page[TestRunOut])
async def list_test_runs(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    suite_kind: SuiteKind | None = None,
    status: TestRunStatus | None = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[TestRunOut]:
    before = _before(cursor)
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        rows = (
            await db.execute(
                text(
                    f"SELECT {_TEST_RUN_COLUMNS} FROM test_runs "  # noqa: S608
                    "WHERE project_id = :p "
                    "AND (CAST(:r AS uuid) IS NULL OR run_id = CAST(:r AS uuid)) "
                    "AND (CAST(:suite AS text) IS NULL OR suite_kind = :suite) "
                    "AND (CAST(:status AS text) IS NULL OR status = :status) "
                    "AND (CAST(:before AS uuid) IS NULL OR id < CAST(:before AS uuid)) "
                    "ORDER BY id DESC LIMIT :n"
                ),
                {
                    "p": project_id,
                    "r": run_id,
                    "suite": suite_kind,
                    "status": status,
                    "before": before,
                    "n": limit + 1,
                },
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page(
        items=[_test_run(r) for r in rows],
        next_cursor=encode_cursor({"before": str(rows[-1].id)}) if more else None,
    )


@router.get("/projects/{project_id}/tests/{test_run_id}", response_model=TestRunOut)
async def get_test_run(
    project_id: UUID, test_run_id: UUID, db: DbDep, principal: PrincipalDep
) -> TestRunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    f"SELECT {_TEST_RUN_COLUMNS} FROM test_runs "  # noqa: S608
                    "WHERE project_id = :p AND id = :id"
                ),
                {"p": project_id, "id": test_run_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    return _test_run(row)


@router.get(
    "/projects/{project_id}/tests/{test_run_id}/results", response_model=Page[TestResultOut]
)
async def list_test_results(
    project_id: UUID,
    test_run_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status: TestStatus | None = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[TestResultOut]:
    after = 0
    if cursor is not None:
        value = decode_cursor(cursor).get("after")
        if not isinstance(value, int):
            raise invalid_cursor()
        after = value
    # `failed` asks for what needs fixing: assertion failures and errors alike.
    statuses = ["failed", "error"] if status == "failed" else [status] if status else None
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        known = await db.scalar(
            text("SELECT 1 FROM test_runs WHERE project_id = :p AND id = :id"),
            {"p": project_id, "id": test_run_id},
        )
        if known is None:
            raise not_found()
        rows = (
            await db.execute(
                text(
                    "SELECT id, test_id, name, file_path, status, flaky, duration_ms, "
                    "failure_message, requirement_keys FROM test_results "
                    "WHERE project_id = :p AND test_run_id = :run AND id > :after "
                    "AND (CAST(:statuses AS text[]) IS NULL "
                    "OR status = ANY(CAST(:statuses AS text[]))) "
                    "ORDER BY id LIMIT :n"
                ),
                {
                    "p": project_id,
                    "run": test_run_id,
                    "after": after,
                    "statuses": statuses,
                    "n": limit + 1,
                },
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page(
        items=[
            TestResultOut(
                id=r.id,
                test_id=r.test_id,
                name=r.name,
                file_path=r.file_path,
                status=r.status,
                flaky=r.flaky,
                duration_ms=r.duration_ms,
                failure_message=r.failure_message,
                requirement_keys=list(r.requirement_keys),
            )
            for r in rows
        ],
        next_cursor=encode_cursor({"after": rows[-1].id}) if more else None,
    )
