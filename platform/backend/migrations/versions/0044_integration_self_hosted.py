"""Self-hosted project-management tools (17 §6, E11).

Jira Data Center (and Server) is a provider of its own, ``jira_dc``: REST v2 with a personal
access token. Azure DevOps Server needs nothing new (a collection URL as the organization URL).

Revision ID: 0044_integration_self_hosted
Revises: 0043_integration_webhooks
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0044_integration_self_hosted"
down_revision: str | None = "0043_integration_webhooks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = "'jira','azure_devops','linear','trello','github_projects'"
AFTER = "'jira','jira_dc','azure_devops','linear','trello','github_projects'"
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
    op.execute("DELETE FROM integration_oauth_states WHERE provider = 'jira_dc'")
    op.execute("DELETE FROM integration_connections WHERE provider = 'jira_dc'")
    _check(BEFORE)
