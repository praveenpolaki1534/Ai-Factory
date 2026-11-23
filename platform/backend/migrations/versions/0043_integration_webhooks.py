"""Instant updates from project-management tools (17 §6, E9).

A binding gets a webhook URL with a secret part, and stores only the secret's hash. A call to
the URL from the tool queues a pull of the project's items; its body is never read as data.
``last_webhook_at`` and ``webhook_calls`` say whether the tool is calling.

Revision ID: 0043_integration_webhooks
Revises: 0042_integration_create
Create Date: 2026-11-22
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0043_integration_webhooks"
down_revision: str | None = "0042_integration_create"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE integration_bindings
          ADD COLUMN webhook_token_hash bytea NULL
            CHECK (webhook_token_hash IS NULL OR length(webhook_token_hash) = 32),
          ADD COLUMN webhook_created_at timestamptz NULL,
          ADD COLUMN last_webhook_at timestamptz NULL,
          ADD COLUMN webhook_calls integer NOT NULL DEFAULT 0 CHECK (webhook_calls >= 0)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE integration_bindings
          DROP COLUMN webhook_calls,
          DROP COLUMN last_webhook_at,
          DROP COLUMN webhook_created_at,
          DROP COLUMN webhook_token_hash
        """
    )
