"""A migration may redesign the UI (15 §4 ``preservation = rewrite_ui``; P6 UI slice 1).

The backend stays strict; the UI is rebuilt in a layout the person chose (the choice is in the
run's ``params.migration.ui``). 0023 allowed only what P6 built then (``strict``, ``contract``).

Revision ID: 0027_migration_rewrite_ui
Revises: 0026_brand_custom_theme
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0027_migration_rewrite_ui"
down_revision: str | None = "0026_brand_custom_theme"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE migration_jobs DROP CONSTRAINT migration_jobs_preservation_check")
    op.execute(
        "ALTER TABLE migration_jobs ADD CONSTRAINT migration_jobs_preservation_check "
        "CHECK (preservation IN ('strict','contract','rewrite_ui'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE migration_jobs DROP CONSTRAINT migration_jobs_preservation_check")
    op.execute(
        "ALTER TABLE migration_jobs ADD CONSTRAINT migration_jobs_preservation_check "
        "CHECK (preservation IN ('strict','contract')) NOT VALID"
    )
