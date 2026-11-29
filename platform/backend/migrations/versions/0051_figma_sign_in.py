"""Signing in with Figma: a provider of its own, ``figma``, for design references.

An organization signs in with Figma (OAuth) so the agents that build screens can open the Figma
designs a project names as its references (``design.view``). The connection is never bound to a
project's work items.

Revision ID: 0051_figma_sign_in
Revises: 0050_transformation
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0051_figma_sign_in"
down_revision: str | None = "0050_transformation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = "'jira','jira_dc','azure_devops','linear','trello','github_projects'"
AFTER = "'jira','jira_dc','azure_devops','linear','trello','github_projects','figma'"
TABLES = ("integration_connections", "integration_oauth_states")


def _check(providers: str) -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_provider_check")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {table}_provider_check "
            f"CHECK (provider IN ({providers}))"
        )


def upgrade() -> None:
    _check(AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM integration_oauth_states WHERE provider = 'figma'")
    op.execute("DELETE FROM integration_connections WHERE provider = 'figma'")
    _check(BEFORE)
