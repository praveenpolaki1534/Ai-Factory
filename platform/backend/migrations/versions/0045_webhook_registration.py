"""Webhooks registered in the tool by the platform (17 §6, E12).

The worker makes the binding's webhook secret itself and registers the URL through the tool's
API, so nobody copies it: ``webhook_remote_id`` is what the tool calls it (to remove it again),
``webhook_registered_at`` when it was registered (Jira Cloud's dynamic webhooks are renewed
before 30 days), and ``webhook_error`` why the last registration failed.

Revision ID: 0045_webhook_registration
Revises: 0044_integration_self_hosted
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0045_webhook_registration"
down_revision: str | None = "0044_integration_self_hosted"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE integration_bindings
          ADD COLUMN webhook_remote_id text NULL
            CHECK (webhook_remote_id IS NULL OR length(webhook_remote_id) <= 500),
          ADD COLUMN webhook_registered_at timestamptz NULL,
          ADD COLUMN webhook_error text NULL
            CHECK (webhook_error IS NULL OR length(webhook_error) <= 500)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE integration_bindings
          DROP COLUMN webhook_error,
          DROP COLUMN webhook_registered_at,
          DROP COLUMN webhook_remote_id
        """
    )
