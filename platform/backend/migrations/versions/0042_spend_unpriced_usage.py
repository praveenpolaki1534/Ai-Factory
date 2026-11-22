"""Usage of a model the registry does not know: a ledger row with unknown cost (G-06).

A Claude session can be served by a model that is not in ``model_configurations`` (a new model
behind an alias). Its tokens were only logged: ``model_usage`` needs a registry row and a cost.
Both become optional:

- ``model_usage.model_config_id`` may be NULL: the served model is not registered. The
  visibility trigger lets such a row through (there is nothing to check).
- ``model_usage.cost_usd`` may be NULL: the cost is unknown. Unknown is never written as zero,
  which would read as free. Sums skip it. A registered model is still priced, so a NULL cost
  has no registry row or no price behind it.

Session rows carry ``metadata.cost_basis``: ``imputed`` (list price of a call the subscription
paid for) or ``unknown``. No column changes for that.

Revision ID: 0042_spend_unpriced_usage
Revises: 0038_audit_anchors
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0042_spend_unpriced_usage"
down_revision: str | None = "0041_review_security_review_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VISIBLE = """
CREATE OR REPLACE FUNCTION model_config_visible() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  {unregistered}IF NOT EXISTS (SELECT 1 FROM model_configurations m WHERE m.id = NEW.model_config_id
                 AND (m.organization_id IS NULL
                      OR m.organization_id = NEW.organization_id)) THEN
    RAISE EXCEPTION 'model configuration % is not visible to this organization',
      NEW.model_config_id USING ERRCODE = 'foreign_key_violation';
  END IF;
  RETURN NEW;
END
$$;
"""
_UNREGISTERED = "IF NEW.model_config_id IS NULL THEN RETURN NEW; END IF;\n  "


def upgrade() -> None:
    op.execute("ALTER TABLE model_usage ALTER COLUMN model_config_id DROP NOT NULL")
    op.execute("ALTER TABLE model_usage ALTER COLUMN cost_usd DROP NOT NULL")
    op.execute(_VISIBLE.format(unregistered=_UNREGISTERED))


def downgrade() -> None:
    # Rows of unregistered models cannot be kept under NOT NULL: they go back to being unrecorded.
    op.execute("DELETE FROM model_usage WHERE model_config_id IS NULL")
    op.execute("UPDATE model_usage SET cost_usd = 0 WHERE cost_usd IS NULL")
    op.execute("ALTER TABLE model_usage ALTER COLUMN cost_usd SET NOT NULL")
    op.execute("ALTER TABLE model_usage ALTER COLUMN model_config_id SET NOT NULL")
    op.execute(_VISIBLE.format(unregistered=""))
