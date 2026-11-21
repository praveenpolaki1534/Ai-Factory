"""Project-management integrations (17 §6, FR-EXT-12..14; E5).

- ``integration_connections``: an organization's account at Jira Cloud, Azure DevOps, Linear,
  Trello or GitHub Projects. The token is sealed like a provider key (05 §1.1 ``SEALED()``,
  columns ``token_*``): the api seals it and cannot read it back; only the worker unseals it to
  call the provider. ``resources`` is what the account can reach (projects, boards, teams), as the
  worker last read it.
- ``integration_bindings``: a project bound to one of those resources, with the provider's states
  and the mapping of the platform's four (planned, in progress, in review, done) onto them.
- ``external_items``: a provider item pulled into the project, one to one with a requirement.
  ``UNIQUE (project_id, connection_id, external_id)``: pulling again never duplicates.
- ``integration_sync_events``: append-only history of every pull and every status update or
  comment sent back; ``aifp_app`` may only insert and read it.

Revision ID: 0040_integrations
Revises: 0039_extend_rules_gate
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import (
    TIMESTAMPS,
    sealed_column_grants,
    tenant_project_columns,
    tenant_rls,
    updated_at_trigger,
)

revision: str = "0040_integrations"
down_revision: str | None = "0039_extend_rules_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROVIDERS = "'jira','azure_devops','linear','trello','github_projects'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE integration_connections (
          id                 uuid PRIMARY KEY,
          organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          provider           text NOT NULL CHECK (provider IN ({PROVIDERS})),
          name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
          base_url           text NULL CHECK (base_url IS NULL OR length(base_url) <= 300),
          username           text NULL CHECK (username IS NULL OR length(username) <= 200),
          status             text NOT NULL CHECK (status IN ('checking','connected','failed')),
          error              text NULL CHECK (error IS NULL OR length(error) <= 500),
          account            jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(account) = 'object'),
          resources          jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(resources) = 'array'),
          token_ciphertext   bytea NOT NULL,
          token_nonce        bytea NOT NULL CHECK (length(token_nonce) = 12),
          token_wrapped_dek  bytea NOT NULL,
          token_kek_id       integer NOT NULL CHECK (token_kek_id >= 1),
          token_fingerprint  text NOT NULL,
          created_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          checked_at         timestamptz NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute(updated_at_trigger("integration_connections"))
    op.execute(
        "CREATE INDEX ix_integration_connections__org ON integration_connections "
        "(organization_id, created_at)"
    )
    for statement in tenant_rls("integration_connections"):
        op.execute(statement)
    op.execute(sealed_column_grants("integration_connections", prefix="token_"))

    op.execute(
        f"""
        CREATE TABLE integration_bindings (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          connection_id      uuid NOT NULL REFERENCES integration_connections(id)
                               ON DELETE CASCADE,
          resource_id        text NOT NULL CHECK (length(resource_id) BETWEEN 1 AND 200),
          resource_name      text NOT NULL CHECK (length(resource_name) BETWEEN 1 AND 300),
          states             jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(states) = 'array'),
          status_map         jsonb NOT NULL DEFAULT '{{}}'
                               CHECK (jsonb_typeof(status_map) = 'object'),
          created_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          last_pulled_at     timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (project_id)
        )
        """
    )
    op.execute(updated_at_trigger("integration_bindings"))
    for statement in tenant_rls("integration_bindings"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE external_items (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          connection_id      uuid NOT NULL REFERENCES integration_connections(id)
                               ON DELETE CASCADE,
          external_id        text NOT NULL CHECK (length(external_id) BETWEEN 1 AND 200),
          item_key           text NOT NULL CHECK (length(item_key) BETWEEN 1 AND 200),
          url                text NULL CHECK (url IS NULL OR length(url) <= 1000),
          item_type          text NOT NULL CHECK (item_type IN ('epic','story','task','bug',
                               'issue','card','item')),
          title              text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
          status             text NULL CHECK (status IS NULL OR length(status) <= 200),
          parent_external_id text NULL,
          revision           text NULL,
          extra              jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(extra) = 'object'),
          quarantined        boolean NOT NULL DEFAULT false,
          scan               jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(scan) = 'object'),
          requirement_id     uuid NULL REFERENCES project_requirements(id) ON DELETE SET NULL,
          last_run_id        uuid NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, connection_id, external_id)
        )
        """
    )
    op.execute(updated_at_trigger("external_items"))
    op.execute("CREATE INDEX ix_external_items__requirement ON external_items (requirement_id)")
    for statement in tenant_rls("external_items"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE integration_sync_events (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          connection_id      uuid NULL REFERENCES integration_connections(id) ON DELETE SET NULL,
          action             text NOT NULL CHECK (action IN ('pull','transition','comment')),
          outcome            text NOT NULL CHECK (outcome IN ('ok','failed','skipped')),
          external_item_id   uuid NULL REFERENCES external_items(id) ON DELETE SET NULL,
          run_id             uuid NULL,
          state              text NULL,
          detail             jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(detail) = 'object'),
          error              text NULL CHECK (error IS NULL OR length(error) <= 500),
          created_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at         timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_integration_sync_events__project ON integration_sync_events "
        "(project_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_integration_sync_events__run ON integration_sync_events "
        "(run_id, external_item_id, action, state) WHERE run_id IS NOT NULL"
    )
    for statement in tenant_rls("integration_sync_events"):
        op.execute(statement)
    op.execute("REVOKE UPDATE, DELETE ON integration_sync_events FROM aifp_app")


def downgrade() -> None:
    op.execute("DROP TABLE integration_sync_events")
    op.execute("DROP TABLE external_items")
    op.execute("DROP TABLE integration_bindings")
    op.execute("DROP TABLE integration_connections")
