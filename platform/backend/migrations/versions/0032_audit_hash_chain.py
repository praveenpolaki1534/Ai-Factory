"""Audit log hash chain (09 SC-43 [P8], T-D3; P8 slice 12).

Every audit entry is linked to the one before it in its chain, so an entry deleted, inserted,
reordered or edited afterwards shows:

- ``chain_key``: the chain the entry belongs to, its organization's id, or the nil UUID for
  entries without one (sign-ins before an organization is known). One chain per organization,
  so organizations never wait on each other's audit writes. It stays when the organization
  purge anonymises an entry (``organization_id`` becomes NULL).
- ``chain_seq``: 1, 2, 3, ... within the chain; ``prev_hash``: the previous entry's ``hash``
  (NULL for the first); ``hash``: ``sha256(prev_hash || audit_entry_content(entry))``.
- ``audit_chain_heads``: the latest ``(seq, hash)`` per chain. The insert trigger
  (``SECURITY DEFINER``; ``aifp_app`` has no access to the heads) locks the chain's head row,
  links the new entry and moves the head, so concurrent writers of one chain link in commit
  order; the lock is held until the writing transaction ends. The head also shows a deleted
  tail.
- The content hashed is a canonical JSON array of the entry's columns (``jsonb`` text is key
  ordered; the time as epoch microseconds, so no time zone enters it).

The anonymising update (0031) may not change the chain columns either. Existing entries are
chained here, in id order per chain (an entry anonymised before now joins the nil chain).

Revision ID: 0032_audit_hash_chain
Revises: 0031_organization_purge
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0032_audit_hash_chain"
down_revision: str | None = "0031_organization_purge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONTENT = """
CREATE FUNCTION audit_entry_content(e audit_logs) RETURNS bytea
LANGUAGE sql IMMUTABLE AS $$
  SELECT convert_to(jsonb_build_array(
    e.id, e.chain_key, e.chain_seq, e.organization_id, e.project_id, e.actor_type, e.actor_id,
    e.action, e.target_type, e.target_id, e.outcome, e.ip::text, e.user_agent, e.request_id,
    e.details, (extract(epoch FROM e.created_at) * 1000000)::bigint
  )::text, 'UTF8')
$$
"""

_IMMUTABLE_0031 = """
CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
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
     AND NEW.created_at = OLD.created_at{extra}
  THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'audit_logs is append-only';
END $$;
"""
_CHAIN_UNCHANGED = """
     AND NEW.chain_key = OLD.chain_key
     AND NEW.chain_seq = OLD.chain_seq
     AND NEW.prev_hash IS NOT DISTINCT FROM OLD.prev_hash
     AND NEW.hash = OLD.hash"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE audit_logs ADD COLUMN chain_key uuid, ADD COLUMN chain_seq bigint, "
        "ADD COLUMN prev_hash bytea, ADD COLUMN hash bytea"
    )
    op.execute(
        """
        CREATE TABLE audit_chain_heads (
          chain_key  uuid PRIMARY KEY,
          seq        bigint NOT NULL CHECK (seq >= 0),
          hash       bytea NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("REVOKE ALL ON audit_chain_heads FROM PUBLIC")
    op.execute("REVOKE ALL ON audit_chain_heads FROM aifp_app")
    op.execute("GRANT SELECT ON audit_chain_heads TO aifp_system")
    op.execute(_CONTENT)

    # The entries already written, chained in id order per chain.
    op.execute("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_immutable")
    op.execute(
        """
        DO $$
        DECLARE
          entry audit_logs;
          v_key uuid := NULL;
          v_seq bigint := 0;
          v_prev bytea := NULL;
        BEGIN
          FOR entry IN
            SELECT * FROM audit_logs
            ORDER BY COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid), id
          LOOP
            IF v_key IS DISTINCT FROM COALESCE(entry.organization_id, '00000000-0000-0000-0000-000000000000'::uuid) THEN
              IF v_key IS NOT NULL THEN
                INSERT INTO audit_chain_heads (chain_key, seq, hash) VALUES (v_key, v_seq, v_prev);
              END IF;
              v_key := COALESCE(entry.organization_id, '00000000-0000-0000-0000-000000000000'::uuid);
              v_seq := 0;
              v_prev := NULL;
            END IF;
            v_seq := v_seq + 1;
            entry.chain_key := v_key;
            entry.chain_seq := v_seq;
            entry.prev_hash := v_prev;
            entry.hash := sha256(COALESCE(v_prev, ''::bytea) || audit_entry_content(entry));
            UPDATE audit_logs SET chain_key = entry.chain_key, chain_seq = entry.chain_seq,
                   prev_hash = entry.prev_hash, hash = entry.hash
             WHERE id = entry.id;
            v_prev := entry.hash;
          END LOOP;
          IF v_key IS NOT NULL THEN
            INSERT INTO audit_chain_heads (chain_key, seq, hash) VALUES (v_key, v_seq, v_prev);
          END IF;
        END $$;
        """
    )
    op.execute("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_immutable")
    op.execute(
        "ALTER TABLE audit_logs ALTER COLUMN chain_key SET NOT NULL, "
        "ALTER COLUMN chain_seq SET NOT NULL, ALTER COLUMN hash SET NOT NULL"
    )
    op.execute("CREATE UNIQUE INDEX ux_audit_logs__chain ON audit_logs (chain_key, chain_seq)")
    op.execute(
        """
        CREATE FUNCTION audit_logs_chain() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
          head_seq bigint;
          head_hash bytea;
        BEGIN
          NEW.chain_key := COALESCE(NEW.organization_id, '00000000-0000-0000-0000-000000000000'::uuid);
          INSERT INTO audit_chain_heads (chain_key, seq, hash) VALUES (NEW.chain_key, 0, NULL)
            ON CONFLICT (chain_key) DO NOTHING;
          -- One writer per chain at a time, until its transaction ends.
          SELECT seq, hash INTO head_seq, head_hash FROM audit_chain_heads
           WHERE chain_key = NEW.chain_key FOR UPDATE;
          NEW.chain_seq := head_seq + 1;
          NEW.prev_hash := head_hash;
          NEW.hash := sha256(COALESCE(head_hash, ''::bytea) || audit_entry_content(NEW));
          UPDATE audit_chain_heads SET seq = NEW.chain_seq, hash = NEW.hash, updated_at = now()
           WHERE chain_key = NEW.chain_key;
          RETURN NEW;
        END $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION audit_logs_chain() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_audit_logs_chain BEFORE INSERT ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION audit_logs_chain()"
    )
    op.execute(_IMMUTABLE_0031.format(extra=_CHAIN_UNCHANGED))


def downgrade() -> None:
    op.execute(_IMMUTABLE_0031.format(extra=""))
    op.execute("DROP TRIGGER trg_audit_logs_chain ON audit_logs")
    op.execute("DROP FUNCTION audit_logs_chain()")
    op.execute("DROP INDEX ux_audit_logs__chain")
    op.execute("DROP FUNCTION audit_entry_content(audit_logs)")
    op.execute("DROP TABLE audit_chain_heads")
    op.execute(
        "ALTER TABLE audit_logs DROP COLUMN chain_key, DROP COLUMN chain_seq, "
        "DROP COLUMN prev_hash, DROP COLUMN hash"
    )
