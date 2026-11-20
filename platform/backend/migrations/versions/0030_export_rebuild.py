"""The export-rebuild check of a source ZIP (FR-DEL-02, E9.1, P9 slice 6).

- ``export_jobs.rebuild``: whether a clean sandbox built and started the project from the ZIP:
  ``{status, gates: [{gate_type, status, reason}], checked_at, reason}``; NULL until the check is
  queued (only ``source_zip`` exports are checked). ``status`` is ``queued``, ``running``,
  ``passed``, ``failed`` or ``not_run``.

Revision ID: 0030_export_rebuild
Revises: 0029_scope_sprints
Create Date: 2026-11-20
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0030_export_rebuild"
down_revision: str | None = "0029_scope_sprints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE export_jobs ADD COLUMN rebuild jsonb NULL "
        "CONSTRAINT ck_export_jobs__rebuild CHECK (rebuild IS NULL OR ("
        "jsonb_typeof(rebuild) = 'object' AND rebuild->>'status' IN "
        "('queued', 'running', 'passed', 'failed', 'not_run')))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE export_jobs DROP COLUMN rebuild")
