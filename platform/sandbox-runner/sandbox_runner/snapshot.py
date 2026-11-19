"""The rows of a sandbox database, read back for the worker (08 §C5; 15 §5.6, §5.8).

A migration records its golden cases on the source application's own seed data and carries that
data into the target, so the worker needs the seeded rows. The database sidecar is reachable only
from inside the sandbox's network, and the sandbox images have no PostgreSQL client, so the
runner reads them with the sidecar's own ``psql``:

1. :data:`CATALOG` lists the ``public`` schema's tables with their columns (in order) and
   primary key.
2. :func:`rows_sql` reads each table, one JSON line per table: its row count and at most
   ``max_rows`` rows, ordered by the primary key (or by the whole row without one) so two reads
   of the same data are the same. Every name is quoted as an identifier or a literal: the
   application's migrations chose them.

Both statements run with ``default_transaction_read_only`` and a statement timeout set through
``PGOPTIONS``: reading the data can never change it.
"""

from __future__ import annotations

CATALOG = (
    "SELECT coalesce(jsonb_agg(jsonb_build_object("
    "'table', c.relname, "
    "'columns', (SELECT jsonb_agg(a.attname ORDER BY a.attnum) FROM pg_attribute a "
    "WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), "
    "'key', (SELECT coalesce(jsonb_agg(a.attname "
    "ORDER BY array_position(i.indkey::int2[], a.attnum)), '[]'::jsonb) "
    "FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
    "AND a.attnum = ANY(i.indkey::int2[]) WHERE i.indrelid = c.oid AND i.indisprimary)"
    ") ORDER BY c.relname), '[]'::jsonb) "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
)
MAX_TABLES = 200
STATEMENT_TIMEOUT_MS = 30_000
PGOPTIONS = f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}"


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def rows_sql(tables: list[dict[str, object]], max_rows: int) -> str:
    """One statement whose result is one JSON line per table:
    ``{"table", "total", "rows"}``, the rows as objects keyed by column."""
    parts = []
    for entry in tables:
        name = str(entry["table"])
        key = [str(k) for k in entry.get("key") or []]  # type: ignore[attr-defined]
        order = ", ".join(f"r.{ident(k)}" for k in key) if key else "r::text"
        inner = ", ".join(ident(k) for k in key) if key else f"{ident(name)}::text"
        parts.append(  # every name is quoted by ident() or literal()
            "SELECT jsonb_build_object("  # noqa: S608
            f"'table', {literal(name)}, "
            f"'total', (SELECT count(*) FROM {ident(name)}), "
            f"'rows', (SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY {order}), '[]'::jsonb) "
            f"FROM (SELECT * FROM {ident(name)} ORDER BY {inner} LIMIT {int(max_rows)}) r)"
            ")::text"
        )
    return " UNION ALL ".join(parts)


def psql(database: str, user: str, sql: str) -> list[str]:
    """``psql`` in the sidecar printing the bare result, one row per line."""
    return [
        "psql", "-h", "127.0.0.1", "-U", user, "-d", database, "-X", "-q", "-A", "-t",
        "-v", "ON_ERROR_STOP=1", "-c", sql,
    ]  # fmt: skip
