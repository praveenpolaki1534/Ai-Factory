"""A brand's own colours and sign-in highlights.

- ``project_brands.custom``: what a person set beyond the catalog, as an object:
  - ``colors``: their brand colour, an optional accent, the sidebar style (light, dark, brand),
    corners and a font pairing, applied on top of the chosen theme (``aifp/brand/custom.py``
    keeps every text readable);
  - ``highlights``: up to three lines the sign-in page shows beside the form (the product's main
    modules when unset).

Revision ID: 0026_brand_custom_theme
Revises: 0025_project_brands
Create Date: 2026-11-18
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0026_brand_custom_theme"
down_revision: str | None = "0025_project_brands"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE project_brands ADD COLUMN custom jsonb NOT NULL DEFAULT '{}' "
        "CHECK (jsonb_typeof(custom) = 'object' AND octet_length(custom::text) <= 8192)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE project_brands DROP COLUMN IF EXISTS custom")
