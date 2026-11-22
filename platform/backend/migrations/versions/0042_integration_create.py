"""Items created in a project-management tool from the platform's stories (17 §6, E8).

``integration_sync_events.action`` gains ``create``: one history row per item the platform
created in the bound project or board for one of its requirements.

Revision ID: 0042_integration_create
Revises: 0041_integration_oauth
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0042_integration_create"
down_revision: str | None = "0041_integration_oauth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE integration_sync_events DROP CONSTRAINT integration_sync_events_action_check"
    )
    op.execute(
        "ALTER TABLE integration_sync_events ADD CONSTRAINT integration_sync_events_action_check "
        "CHECK (action IN ('pull', 'transition', 'comment', 'create'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM integration_sync_events WHERE action = 'create'")
    op.execute(
        "ALTER TABLE integration_sync_events DROP CONSTRAINT integration_sync_events_action_check"
    )
    op.execute(
        "ALTER TABLE integration_sync_events ADD CONSTRAINT integration_sync_events_action_check "
        "CHECK (action IN ('pull', 'transition', 'comment'))"
    )
