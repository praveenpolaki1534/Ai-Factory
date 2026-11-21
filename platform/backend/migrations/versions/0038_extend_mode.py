"""The fourth project mode, ``extend`` (17 §3, FR-EXT-01): add features to an existing
application without disturbing what it does.

``projects.mode`` gains ``extend``. An extend project starts from an imported repository or ZIP,
like a modernize project; its runs are ``feature`` runs that record the untouched code's baseline
before planning (``regression.require_baseline_pass``). No run kind changes.

Revision ID: 0038_extend_mode
Revises: 0036_org_playbooks
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0038_extend_mode"
down_revision: str | None = "0036_org_playbooks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MODES = "'build','modernize','migrate'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE projects DROP CONSTRAINT projects_mode_check, "
        f"ADD CONSTRAINT projects_mode_check CHECK (mode IN ({_MODES},'extend'))"
    )


def downgrade() -> None:
    # An extend project has no older mode to fall back to; the downgrade refuses rather than
    # relabel one as something it is not.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM projects WHERE mode = 'extend') THEN "
        "RAISE EXCEPTION 'extend projects exist; delete them before this downgrade'; "
        "END IF; END $$"
    )
    op.execute(
        "ALTER TABLE projects DROP CONSTRAINT projects_mode_check, "
        f"ADD CONSTRAINT projects_mode_check CHECK (mode IN ({_MODES}))"
    )
