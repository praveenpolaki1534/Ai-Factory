"""Audit log retention (09 SC-43: kept a year, then exported and deleted; P8 slice 14).

- ``audit_chain_heads`` gains the chain's base: ``base_seq`` and ``base_hash``, the last entry
  removed by retention (0 and NULL until then). A chain then starts at ``base_seq + 1``, whose
  ``prev_hash`` is ``base_hash``, so a pruned chain still verifies.
- ``audit_logs`` stays append-only with one more narrow exception: the retention job may delete
  an entry in a transaction that set ``aifp.audit_retention = 'on'``, and only an entry older than
  ``FLOOR`` (30 days), so the setting cannot be used to erase recent evidence. ``aifp_app`` has no
  DELETE on the table at all.

Revision ID: 0034_audit_retention
Revises: 0033_integrity_checks
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0034_audit_retention"
down_revision: str | None = "0033_integrity_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IMMUTABLE = """
CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN{delete}
  IF TG_OP = 'UPDATE'
     AND coalesce(current_setting('aifp.audit_anonymise', true), '') = 'on'
     AND NEW.organization_id IS NULL AND NEW.ip IS NULL AND NEW.user_agent IS NULL
     AND NEW.id = OLD.id
     AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id
     AND NEW.actor_type = OLD.actor_type
     AND NEW.actor_id IS NOT DISTINCT FROM OLD.actor_id
     AND NEW.action = OLD.action
     AND NEW.target_type IS NOT DISTINCT FROM OLD.target_type
     AND NEW.target_id IS NOT DISTINCT FROM OLD.target_id
     AND NEW.outcome = OLD.outcome
     AND NEW.request_id IS NOT DISTINCT FROM OLD.request_id
     AND NEW.created_at = OLD.created_at
     AND NEW.chain_key = OLD.chain_key
     AND NEW.chain_seq = OLD.chain_seq
     AND NEW.prev_hash IS NOT DISTINCT FROM OLD.prev_hash
     AND NEW.hash = OLD.hash
  THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'audit_logs is append-only';
END $$;
"""
_RETENTION_DELETE = """
  IF TG_OP = 'DELETE'
     AND coalesce(current_setting('aifp.audit_retention', true), '') = 'on'
     AND OLD.created_at < now() - interval '30 days'
  THEN
    RETURN OLD;
  END IF;"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE audit_chain_heads ADD COLUMN base_seq bigint NOT NULL DEFAULT 0 "
        "CHECK (base_seq >= 0), ADD COLUMN base_hash bytea NULL"
    )
    op.execute("GRANT UPDATE (base_seq, base_hash) ON audit_chain_heads TO aifp_system")
    op.execute(_IMMUTABLE.format(delete=_RETENTION_DELETE))


def downgrade() -> None:
    op.execute(_IMMUTABLE.format(delete=""))
    op.execute("REVOKE UPDATE (base_seq, base_hash) ON audit_chain_heads FROM aifp_system")
    op.execute("ALTER TABLE audit_chain_heads DROP COLUMN base_seq, DROP COLUMN base_hash")
