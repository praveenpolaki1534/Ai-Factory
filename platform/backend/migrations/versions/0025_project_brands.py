"""Project brands: the generated application's name, tagline, theme and logo.

- ``project_brands``: one row per project, created the first time someone sets any of it. The
  application's name and one-line tagline (the project's name and the scope's summary when
  unset), the theme it is built with (a key of the platform's theme catalog,
  ``aifp/brand/themes.py``; the best suggestion for the product when unset) and its logo.
- The logo is an uploaded or AI-generated image kept in the row (at most 512 KiB): SVGs are
  stored only after the platform rebuilt them from their drawing (no script, no external
  reference). ``logo_kind`` says where it came from; without one the application gets a
  monogram of its initials.
- ``ideas``: the logo designer's proposals (``ideas_status`` while it works), each an SVG the
  person can choose; ``ideas_cost_usd`` what the proposal cost.

Revision ID: 0025_project_brands
Revises: 0024_migration_reports
Create Date: 2026-11-18
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0025_project_brands"
down_revision: str | None = "0024_migration_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE project_brands (
          {tenant_project_columns()},
          app_name        text NULL
                            CHECK (app_name IS NULL OR length(app_name) BETWEEN 1 AND 60),
          tagline         text NULL CHECK (tagline IS NULL OR length(tagline) <= 160),
          theme_key       text NULL
                            CHECK (theme_key IS NULL OR theme_key ~ '^[a-z][a-z0-9-]{{1,39}}$'),
          logo_kind       text NOT NULL DEFAULT 'none' CHECK (logo_kind IN ('none','upload','ai')),
          logo_media_type text NULL CHECK (logo_media_type IS NULL OR logo_media_type IN
                            ('image/svg+xml','image/png','image/jpeg','image/webp')),
          logo            bytea NULL CHECK (logo IS NULL OR octet_length(logo) <= 524288),
          logo_sha256     text NULL,
          ideas_status    text NOT NULL DEFAULT 'none'
                            CHECK (ideas_status IN ('none','generating','ready','failed')),
          ideas           jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(ideas) = 'array'),
          ideas_error     text NULL,
          ideas_cost_usd  numeric(12,6) NULL,
          updated_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          {TIMESTAMPS},
          PRIMARY KEY (project_id),
          CHECK ((logo_kind = 'none') = (logo IS NULL)),
          CHECK ((logo IS NULL) = (logo_media_type IS NULL))
        )
        """
    )
    op.execute(updated_at_trigger("project_brands"))
    for statement in tenant_rls("project_brands"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS project_brands")
