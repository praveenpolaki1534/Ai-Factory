"""SQL snippets shared by migration revisions (05 §2, 09 SC-09).

Keep these stable: changing a helper changes what an old revision would emit. If a pattern must
change, add a new helper and use it from new revisions only.
"""

from __future__ import annotations

# Fail closed: an unset GUC is NULL and matches nothing. A GUC that was set earlier on a pooled
# connection reads back as '' after its transaction ends, so NULLIF keeps the cast from erroring.
ORG_ID = "NULLIF(current_setting('app.org_id', true), '')::uuid"
USER_ID = "NULLIF(current_setting('app.user_id', true), '')::uuid"
# Set by the api only after it has checked users.is_platform_admin (aifp.core.db.set_platform_admin).
PLATFORM_ADMIN = "coalesce(current_setting('app.platform_admin', true), '') = 'on'"


def tenant_rls(table: str) -> list[str]:
    """Enable + force RLS with the standard ``tenant_isolation`` policy."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING (organization_id = {ORG_ID}) WITH CHECK (organization_id = {ORG_ID})",
    ]


def rls_without_policy(table: str) -> list[str]:
    """Enable + force RLS with no policy: only BYPASSRLS roles (aifp_system) can read or write."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
    ]


SEALED_UNREADABLE = ("ciphertext", "nonce", "wrapped_dek")
READ_ROLES_WITHOUT_SEALED = "aifp_app, aifp_readonly"


def sealed_column_grants(table: str, prefix: str = "") -> str:
    """05 §1.1 SEALED(): ``aifp_app``/``aifp_readonly`` lose SELECT on the sealed payload columns.

    Table-level SELECT is replaced by a column list read from the catalog, so it must run after the
    table has all its columns. A later revision that adds a column to this table must call it
    again; otherwise the new column stays unreadable for those roles. ``kek_id`` and ``fingerprint``
    stay readable (display, rotation). ``aifp_system`` (the worker's unseal path) keeps full access;
    INSERT/UPDATE stay granted so the api can seal and replace values it cannot read back.
    """
    hidden = ", ".join(f"'{prefix}{column}'" for column in SEALED_UNREADABLE)
    # Identifiers come from migration code, never from input.
    return f"""
        DO $$
        DECLARE cols text;
        BEGIN
          SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO cols
          FROM pg_attribute
          WHERE attrelid = '{table}'::regclass AND attnum > 0 AND NOT attisdropped
            AND attname NOT IN ({hidden});
          EXECUTE 'REVOKE SELECT ON {table} FROM {READ_ROLES_WITHOUT_SEALED}';
          EXECUTE format('GRANT SELECT (%s) ON {table} TO {READ_ROLES_WITHOUT_SEALED}', cols);
        END $$;
        """  # noqa: S608


def sealed_columns_grants(table: str, prefixes: tuple[str, ...]) -> str:
    """:func:`sealed_column_grants` for a table with several sealed values (one prefix each):
    the payload columns of every prefix stay unreadable for ``aifp_app``/``aifp_readonly``.
    Calling the one-prefix helper once per prefix would let each call grant back the others'."""
    hidden = ", ".join(f"'{p}{c}'" for p in prefixes for c in SEALED_UNREADABLE)
    # Identifiers come from migration code, never from input.
    return f"""
        DO $$
        DECLARE cols text;
        BEGIN
          SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO cols
          FROM pg_attribute
          WHERE attrelid = '{table}'::regclass AND attnum > 0 AND NOT attisdropped
            AND attname NOT IN ({hidden});
          EXECUTE 'REVOKE SELECT ON {table} FROM {READ_ROLES_WITHOUT_SEALED}';
          EXECUTE format('GRANT SELECT (%s) ON {table} TO {READ_ROLES_WITHOUT_SEALED}', cols);
        END $$;
        """  # noqa: S608


def updated_at_trigger(table: str) -> str:
    return (
        f"CREATE TRIGGER trg_{table}_updated BEFORE UPDATE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def tenant_project_columns() -> str:
    """The TENANT(project) shorthand from 05 §1.1 (composite FK prevents cross-org pointers)."""
    return (
        "organization_id uuid NOT NULL, "
        "project_id uuid NOT NULL, "
        "FOREIGN KEY (organization_id, project_id) "
        "REFERENCES projects (organization_id, id) ON DELETE CASCADE"
    )


TIMESTAMPS = (
    "created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()"
)
