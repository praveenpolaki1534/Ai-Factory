"""A preview of a build that is still running: what is done, what is being built (08 §D2).

A preview normally shows the project's checkpoint, which a first build only writes when it ends.
A preview of the **run head** shows the code the run has merged so far, so a person can open the
app at 50% instead of waiting for 100%. The app is then incomplete by design: screens whose
backend is not built yet answer 404. So the preview carries a small overlay that says so:

- a panel with the run's progress (``24 of 45 tasks done``) and the work still in progress or
  waiting, each with a spinner;
- a notice when a request to ``/api`` fails with 404/501 while the build runs: "This part is
  still being developed", instead of the app's own error.

The overlay is written into the preview's detached worktree only (``public/__aifp/``, plus one
script tag in ``index.html``). A preview worktree is never committed, so nothing reaches the
project's history. It is a snapshot taken when the preview starts; restarting the preview
refreshes both the code and the overlay.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ACTIVE_RUN = ("running", "paused", "waiting_approval", "budget_exhausted", "queued")
OVERLAY_DIR = "__aifp"
OVERLAY_FILE = "progress-overlay.js"
TAG = f'<script src="/{OVERLAY_DIR}/{OVERLAY_FILE}" defer></script>'
# The overlay: plain DOM, no dependencies, styles scoped by id so it neither depends on nor
# disturbs the app's CSS; text is set with textContent, never innerHTML.
SCRIPT = (Path(__file__).parent / "overlay.js").read_text(encoding="utf-8")
MAX_ITEMS = 40

ROLE_NAMES = {
    "backend_dev": "Backend",
    "frontend_dev": "Frontend",
    "uiux": "Design",
    "database": "Database",
    "integrator": "Integration",
    "testing": "Tests",
    "code_review": "Review",
    "security": "Security review",
    "documentation": "Docs",
    "devops": "DevOps",
    "debugging": "Debugging",
    "migration": "Migration",
}


async def active_run_head(session: AsyncSession, project_id: UUID) -> tuple[UUID, str] | None:
    """The project's newest unfinished run and the last commit merged into its branch."""
    row = (
        await session.execute(
            text(
                "SELECT r.id, (SELECT t.merged_commit FROM execution_tasks t "
                "  WHERE t.run_id = r.id AND t.merged_commit IS NOT NULL "
                "  ORDER BY t.completed_at DESC NULLS LAST, t.updated_at DESC LIMIT 1) AS head "
                "FROM execution_runs r WHERE r.project_id = :p AND r.status = ANY(:active) "
                "ORDER BY r.run_no DESC LIMIT 1"
            ),
            {"p": project_id, "active": list(ACTIVE_RUN)},
        )
    ).first()
    if row is None or row.head is None:
        return None
    return row.id, str(row.head).strip()


async def snapshot(session: AsyncSession, project_id: UUID) -> dict[str, Any] | None:
    """The newest unfinished run's progress for the overlay; None when no run is active."""
    run = (
        await session.execute(
            text(
                "SELECT id, run_no FROM execution_runs WHERE project_id = :p "
                "AND status = ANY(:active) ORDER BY run_no DESC LIMIT 1"
            ),
            {"p": project_id, "active": list(ACTIVE_RUN)},
        )
    ).first()
    if run is None:
        return None
    rows = (
        await session.execute(
            text(
                "SELECT title, role, status FROM execution_tasks WHERE run_id = :r "
                "ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'retrying' THEN 1 "
                "WHEN 'ready' THEN 2 WHEN 'waiting' THEN 3 ELSE 4 END, created_at"
            ),
            {"r": run.id},
        )
    ).all()
    finished = {"completed", "skipped"}
    open_rows = [r for r in rows if r.status not in finished and r.status != "cancelled"]
    return {
        "run_no": run.run_no,
        "done": sum(1 for r in rows if r.status in finished),
        "total": sum(1 for r in rows if r.status != "cancelled"),
        "items": [
            {
                "title": r.title,
                "area": ROLE_NAMES.get(r.role, r.role.replace("_", " ").title()),
                "active": r.status in {"running", "retrying"},
            }
            for r in open_rows[:MAX_ITEMS]
        ],
        "more": max(0, len(open_rows) - MAX_ITEMS),
    }


def inject(front_dir: Path, progress: dict[str, Any]) -> bool:
    """Write the overlay into a Vite-style frontend (``index.html`` + ``public/``); False when
    the frontend has no ``index.html`` to load it from."""
    index = front_dir / "index.html"
    if not index.is_file():
        return False
    html = index.read_text(encoding="utf-8", errors="replace")
    if TAG not in html:
        html = (
            html.replace("</body>", f"  {TAG}\n  </body>", 1) if "</body>" in html else html + TAG
        )
        index.write_text(html, encoding="utf-8")
    target = front_dir / "public" / OVERLAY_DIR
    target.mkdir(parents=True, exist_ok=True)
    data = json.dumps(progress).replace("</", "<\\/")
    (target / OVERLAY_FILE).write_text(SCRIPT.replace("__DATA__", data), encoding="utf-8")
    return True
