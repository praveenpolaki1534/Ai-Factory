"""Extensions and shared helpers used by every later migration (05 §7, rev 0001).

Extensions: citext (case-insensitive emails), pg_trgm (name search), vector (embeddings, 05 §4.5).
``set_updated_at()`` implements the TIMESTAMPS shorthand (05 §1.1). Database roles are created by
``deploy/postgres/init/01-roles.sql`` before migrations run (12 §10.1), not here.

Revision ID: 0001_extensions_helpers
Revises:
Create Date: 2026-11-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_extensions_helpers"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXTENSIONS = ("citext", "pg_trgm", "vector")


def upgrade() -> None:
    for extension in EXTENSIONS:
        op.execute(f'CREATE EXTENSION IF NOT EXISTS "{extension}"')
    op.execute(
        """
        CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := now();
            RETURN NEW;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS set_updated_at()")
    for extension in reversed(EXTENSIONS):
        op.execute(f'DROP EXTENSION IF EXISTS "{extension}"')
