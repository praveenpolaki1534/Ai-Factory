"""Where a migration is (15 §4 stages), kept on its ``migration_jobs`` row by the orchestrator's
tick: the stage from the run's tasks and final checkpoint, the modules migrated, and the time
the run completed.

- Before any task starts, the job stays at ``planning`` (the plan waits for approval).
- Then the most advanced kind of work running or done: ``scaffold`` (the target scaffold),
  ``db_conversion`` (the data model), ``module_migration`` (authentication, the modules, jobs,
  the React app), ``test_generation`` (contract and screen tests), ``reports`` (migration notes).
- The final checkpoint running is ``equivalence``; its debugging cycles are ``fix_loop``.
- A completed run is ``done``. A failed or cancelled run keeps the stage it reached.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.jobs import queue
from aifp.migration.report import REPORT_JOB

STAGE_OF_TYPE = {
    "scaffold": "scaffold",
    "implement_db_migration": "db_conversion",
    "implement_backend": "module_migration",
    "migrate_module": "module_migration",
    "design_ui": "module_migration",
    "implement_frontend": "module_migration",
    "integrate": "module_migration",
    "generate_tests": "test_generation",
    "generate_devops": "test_generation",
    "generate_docs": "reports",
}
ORDER = ("planning", "scaffold", "db_conversion", "module_migration", "test_generation",
         "reports", "equivalence", "fix_loop", "done")  # fmt: skip
STARTED = frozenset({"running", "completed", "waiting"})


def stage(
    tasks: Iterable[tuple[str, str]], *, completed: bool, final_checkpoint: str | None
) -> str:
    """The stage for ``(task_type, status)`` pairs, the run's completion and the final
    checkpoint's state."""
    if completed:
        return "done"
    if final_checkpoint == "debugging":
        return "fix_loop"
    if final_checkpoint == "running":
        return "equivalence"
    reached = [STAGE_OF_TYPE[t] for t, s in tasks if s in STARTED and t in STAGE_OF_TYPE]
    return max(reached, key=ORDER.index) if reached else "planning"


async def sync(
    session: AsyncSession,
    *,
    run_id: UUID,
    tasks: list[tuple[str, str]],
    completed: bool,
    summary: dict[str, Any] | None,
) -> None:
    """Write the job's stage, its migrated modules and, once done, when it completed; a job
    that just reached ``done`` gets its final report (15 §12) written by a worker job."""
    final = ((summary or {}).get("checkpoints") or {}).get("final") or {}
    current = stage(tasks, completed=completed, final_checkpoint=final.get("status"))
    done = sum(1 for t, s in tasks if t == "migrate_module" and s == "completed")
    changed = (
        await session.execute(
            text(
                "UPDATE migration_jobs SET stage = :stage, modules_done = :done, completed_at = "
                "CASE WHEN :stage = 'done' THEN COALESCE(completed_at, now()) "
                "ELSE completed_at END WHERE run_id = :r AND (stage <> :stage "
                "OR modules_done <> :done OR (:stage = 'done' AND completed_at IS NULL)) "
                "RETURNING id, organization_id"
            ),
            {"r": run_id, "stage": current, "done": done},
        )
    ).one_or_none()
    if changed is not None and current == "done":
        await queue.enqueue(
            session,
            job_type=REPORT_JOB,
            payload={"migration_job_id": str(changed.id)},
            organization_id=changed.organization_id,
            dedupe_key=f"migration-report:{changed.id}",
        )
