"""The change conversation: what people asked to change in a built application, and what came of it.

- ``GET /projects/{id}/changes``: the project's ``feature`` runs, oldest first (the latest 50):
  the request as it was written, the run's state, its tasks done and failed, what it spent, its
  outcome (each completed task's summary and the files it changed), the plan waiting for
  approval and the questions waiting for an answer (``project:view``).

A change is asked for with ``POST /projects/{id}/features`` (:mod:`aifp.api.v1.runs`): the
planner reads the existing code and puts an impact analysis first, the final checkpoint runs
the regression tests, and the plan waits for approval unless the project skips it. Plans are
approved and questions answered with the inbox routes (:mod:`aifp.api.v1.inbox`).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import ResponseModel
from aifp.core.db import tenant_transaction
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["changes"])

MAX_SUMMARIES = 8
MAX_FILES = 40


class ChangeOut(ResponseModel):
    run_id: UUID
    run_no: int
    request: str = Field(description="What the person asked for, as written.")
    status: str
    phase: str | None
    failure_reason: str | None
    created_at: datetime
    completed_at: datetime | None
    tasks_total: int
    tasks_done: int
    tasks_failed: int
    spent_usd: str
    summaries: list[str] = Field(description="What each completed task reported, in order.")
    changed_files: list[str]
    approval_id: UUID | None = Field(description="The plan waiting for approval, if any.")
    approval_payload_sha256: str | None
    questions_open: int


class ChangeListOut(ResponseModel):
    items: list[ChangeOut]


@router.get("/projects/{project_id}/changes", response_model=ChangeListOut)
async def list_changes(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ChangeListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        require(
            await load_access(db, user_id=principal.user_id, project_id=project_id),
            ProjectPermission.VIEW,
        )
        runs = (
            await db.execute(
                text(
                    "SELECT id, run_no, COALESCE(params ->> 'prompt', ''), status, phase, "
                    "failure_reason, created_at, completed_at FROM execution_runs "
                    "WHERE project_id = :p AND kind = 'feature' ORDER BY run_no DESC LIMIT :n"
                ),
                {"p": project_id, "n": limit},
            )
        ).all()
        ids = [r[0] for r in runs]
        if not ids:
            return ChangeListOut(items=[])
        counts = {
            r[0]: (int(r[1]), int(r[2]), int(r[3]))
            for r in await db.execute(
                text(
                    "SELECT run_id, count(*), count(*) FILTER (WHERE status = 'completed'), "
                    "count(*) FILTER (WHERE status IN ('failed', 'blocked')) FROM execution_tasks "
                    "WHERE run_id = ANY(CAST(:ids AS uuid[])) GROUP BY run_id"
                ),
                {"ids": ids},
            )
        }
        outcomes: dict[UUID, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
        for run_id, summary, files in await db.execute(
            text(
                "SELECT run_id, result ->> 'summary', result -> 'changed_files' FROM "
                "execution_tasks WHERE run_id = ANY(CAST(:ids AS uuid[])) AND status = 'completed' "
                "ORDER BY completed_at NULLS LAST, task_key"
            ),
            {"ids": ids},
        ):
            summaries, changed = outcomes[run_id]
            if summary and len(summaries) < MAX_SUMMARIES:
                summaries.append(str(summary)[:600])
            for path in files if isinstance(files, list) else []:
                if isinstance(path, str) and path not in changed and len(changed) < MAX_FILES:
                    changed.append(path)
        approvals = {
            r[0]: (r[1], r[2])
            for r in await db.execute(
                text(
                    "SELECT run_id, id, payload_sha256 FROM approvals WHERE "
                    "run_id = ANY(CAST(:ids AS uuid[])) AND kind = 'plan' AND status = 'pending'"
                ),
                {"ids": ids},
            )
        }
        questions = {
            r[0]: int(r[1])
            for r in await db.execute(
                text(
                    "SELECT run_id, count(*) FROM human_questions WHERE "
                    "run_id = ANY(CAST(:ids AS uuid[])) AND status = 'open' GROUP BY run_id"
                ),
                {"ids": ids},
            )
        }
        spent = {
            r[0]: str(r[1])
            for r in await db.execute(
                text(
                    "SELECT run_id, COALESCE(sum(cost_usd + failed_cost_usd), 0)::text FROM "
                    "token_usage WHERE run_id = ANY(CAST(:ids AS uuid[])) GROUP BY run_id"
                ),
                {"ids": ids},
            )
        }

    def change(row: Any) -> ChangeOut:
        run_id = row[0]
        total, done, failed = counts.get(run_id, (0, 0, 0))
        summaries, changed = outcomes.get(run_id, ([], []))
        approval = approvals.get(run_id)
        return ChangeOut(
            run_id=run_id,
            run_no=row[1],
            request=row[2],
            status=row[3],
            phase=row[4],
            failure_reason=row[5],
            created_at=row[6],
            completed_at=row[7],
            tasks_total=total,
            tasks_done=done,
            tasks_failed=failed,
            spent_usd=spent.get(run_id, "0"),
            summaries=summaries,
            changed_files=changed,
            approval_id=approval[0] if approval else None,
            approval_payload_sha256=approval[1] if approval else None,
            questions_open=questions.get(run_id, 0),
        )

    return ChangeListOut(items=[change(r) for r in reversed(runs)])


__all__ = ["router"]
