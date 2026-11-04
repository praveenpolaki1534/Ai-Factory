"""SQL snippets shared by migration revisions (05 §2, 09 SC-09).

Keep these stable: changing a helper changes what an old revision would emit. If a pattern must
change, add a new helper and use it from new revisions only.
"""

from __future__ import annotations

# Fail closed: an unset GUC is NULL and matches nothing. A GUC that was set earlier on a pooled
# connection reads back as '' after its transaction ends, so NULLIF keeps the cast from erroring.
ORG_ID = "NULLIF(current_setting('app.org_id', true), '')::uuid"
USER_ID = "NULLIF(current_setting('app.user_id', true), '')::uuid"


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
