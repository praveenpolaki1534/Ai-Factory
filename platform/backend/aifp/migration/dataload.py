"""The source's seed data carried into the migrated target, and the copy verified (15 §5.6 steps
3a and 4; P6 slice 9).

Before the ``equivalence`` gate starts the target, its database is migrated as a deployment would
have it; then :data:`LOAD_SCRIPT` runs in the target's sandbox with the target's own SQLAlchemy
(the FastAPI stack every migration produces), on the URL the migration tool reads:

1. It reflects the target's schema and inserts the snapshot's rows (:mod:`aifp.migration.snapshot`)
   into the tables of the AppModel's entities, parents first (``MetaData.sorted_tables``), in one
   transaction. Each value is converted to the target column's Python type (ISO timestamps and
   dates, decimals, booleans, UUIDs); columns the target lacks are left out and reported.
   Framework tables (Laravel's ``migrations``, ``sessions`` ...) are not the application's data
   and are not carried.
2. On PostgreSQL, every single-column integer primary key's sequence is set to the largest key,
   so the next insert does not collide with a carried row.
3. It verifies the copy as 15 §5.6 step 4 asks: rows per table (carried = found), a checksum per
   table over the shared columns of every row, normalised the same way on both sides (timestamps
   in UTC without a zone, decimals without trailing zeros, bytes as hex) and ordered by the target's
   primary key, the first differing row when the checksums differ, and orphan rows per foreign key.

A table read only in part (``truncated`` in the snapshot) is carried and verified as far as it was
read, and said so. Every difference is a blocker of the ``equivalence`` gate: the target either
holds the source's data faithfully or the migration is not done.
"""

from __future__ import annotations

import json
from typing import Any

ARGS_FILE = ".aifp-seed-{token}.json"
OUT_FILE = ".aifp-seed-out-{token}.json"

LOAD_SCRIPT = r"""
import datetime, decimal, hashlib, json, os, sys, uuid
from sqlalchemy import MetaData, and_, create_engine, func, select, text

url_key, args_path, out_path = sys.argv[1:4]
with open(args_path, encoding="utf-8") as f:
    args = json.load(f)
snapshot = {t["table"]: t for t in args["snapshot"]}
wanted = [n for n in args["tables"] if n in snapshot]
result = {"tables": {}, "missing_tables": [], "sequences": {}, "error": None}


def kind_of(column):
    try:
        return column.type.python_type
    except NotImplementedError:
        return None


def to_value(column, value):
    if value is None:
        return None
    kind = kind_of(column)
    if kind is datetime.datetime and isinstance(value, str):
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if kind is datetime.date and isinstance(value, str):
        return datetime.date.fromisoformat(value[:10])
    if kind is datetime.time and isinstance(value, str):
        return datetime.time.fromisoformat(value)
    if kind is decimal.Decimal and not isinstance(value, bool):
        return decimal.Decimal(str(value))
    if kind is bool and isinstance(value, int):
        return bool(value)
    if kind is uuid.UUID and isinstance(value, str):
        return uuid.UUID(value)
    if kind is str and isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    if kind is str and not isinstance(value, str):
        return str(value)
    return value


def canon(value):
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return value.isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, int):
        return value
    if isinstance(value, (float, decimal.Decimal)):
        number = decimal.Decimal(str(value)).normalize()
        return format(number, "f")
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def ordered(rows, keys, columns):
    lines = [[canon(r.get(c)) for c in columns] for r in rows]
    index = [columns.index(k) for k in keys if k in columns] or list(range(len(columns)))
    return sorted(lines, key=lambda line: json.dumps([line[i] for i in index], default=str))


def digest(lines):
    return hashlib.sha256(json.dumps(lines, default=str).encode("utf-8")).hexdigest()


engine = create_engine(os.environ[url_key])
meta = MetaData()
meta.reflect(engine)
targets = {t.name: t for t in meta.sorted_tables}
result["dialect"] = engine.dialect.name
for name in wanted:
    if name not in targets:
        result["missing_tables"].append(name)
try:
    with engine.begin() as connection:
        for table in meta.sorted_tables:
            if table.name not in wanted:
                continue
            entry = snapshot[table.name]
            columns = [c for c in entry["columns"] if c in table.c]
            rows = [{c: to_value(table.c[c], r.get(c)) for c in columns} for r in entry["rows"]]
            if rows:
                connection.execute(table.insert(), rows)
            result["tables"][table.name] = {
                "source_rows": entry["total"],
                "carried": len(rows),
                "truncated": bool(entry.get("truncated")),
                "missing_columns": [c for c in entry["columns"] if c not in table.c],
            }
        if engine.dialect.name == "postgresql":
            for name in result["tables"]:
                table = targets[name]
                keys = list(table.primary_key.columns)
                if len(keys) != 1 or kind_of(keys[0]) is not int:
                    continue
                quoted = '"' + name.replace('"', '""') + '"'
                sequence = connection.execute(
                    text("SELECT pg_get_serial_sequence(:t, :c)"), {"t": quoted, "c": keys[0].name}
                ).scalar()
                top = connection.execute(select(func.max(keys[0]))).scalar()
                if sequence and top is not None:
                    connection.execute(text("SELECT setval(:s, :v)"), {"s": sequence, "v": top})
                    result["sequences"][name] = top
except Exception as exc:  # the load failed: say why, verify nothing
    result["error"] = (type(exc).__name__ + ": " + str(exc))[:600]
if result["error"] is None:
    with engine.connect() as connection:
        for name, found in result["tables"].items():
            table, entry = targets[name], snapshot[name]
            columns = [c for c in entry["columns"] if c in table.c]
            keys = [k.name for k in table.primary_key.columns]
            query = select(*[table.c[c] for c in columns])
            stored = [dict(r._mapping) for r in connection.execute(query)]
            source = [{c: to_value(table.c[c], r.get(c)) for c in columns} for r in entry["rows"]]
            mine, theirs = ordered(source, keys, columns), ordered(stored, keys, columns)
            found["target_rows"] = len(stored)
            found["checksum"] = digest(theirs)
            found["checksum_equal"] = digest(mine) == digest(theirs)
            if not found["checksum_equal"]:
                for a, b in zip(mine, theirs):
                    if a != b:
                        found["difference"] = {
                            "source": dict(zip(columns, a)),
                            "target": dict(zip(columns, b)),
                        }
                        break
            orphans = 0
            for fk in table.foreign_key_constraints:
                parent = fk.referred_table
                matched = and_(*[e.parent == e.column for e in fk.elements])
                present = and_(*[e.parent.isnot(None) for e in fk.elements])
                lost = select(func.count()).select_from(table).where(
                    present, ~select(parent).where(matched).exists()
                )
                orphans += connection.execute(lost).scalar() or 0
            found["orphans"] = orphans
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(result, f, default=str)
"""


def args_document(snapshot_tables: list[dict[str, Any]], tables: list[str]) -> str:
    """What :data:`LOAD_SCRIPT` reads: the snapshot and the tables to carry."""
    return json.dumps({"snapshot": snapshot_tables, "tables": tables}, default=str)


def entity_tables(model: dict[str, Any]) -> list[str]:
    """The tables of the AppModel's entities: the application's own data."""
    return sorted({str(e["table"]) for e in model.get("entities") or [] if e.get("table")})


def metrics(result: dict[str, Any], snapshot_id: str | None) -> dict[str, Any]:
    tables = result.get("tables") or {}
    return {
        "snapshot_id": snapshot_id,
        "dialect": result.get("dialect"),
        "tables": len(tables),
        "rows": sum(int(t.get("carried") or 0) for t in tables.values()),
        "verified": result.get("error") is None
        and not result.get("missing_tables")
        and not blockers(result),
        "per_table": {
            name: {
                k: t.get(k)
                for k in (
                    "source_rows",
                    "carried",
                    "target_rows",
                    "checksum_equal",
                    "orphans",
                    "truncated",
                    "missing_columns",
                )
            }
            for name, t in sorted(tables.items())
        },
        "sequences": result.get("sequences") or {},
        "missing_tables": result.get("missing_tables") or [],
        "error": result.get("error"),
    }


def _blocker(key: str, summary: str, excerpt: str = "") -> dict[str, Any]:
    return {"id": f"data-{key}", "severity": "error", "summary": summary[:300], "excerpt": excerpt}


def blockers(result: dict[str, Any]) -> list[dict[str, Any]]:
    """One blocker per difference between the source's data and the target's copy."""
    if result.get("error"):
        return [_blocker("load", f"the seed data could not be loaded: {result['error']}")]
    found = [
        _blocker(f"{name}-table", f"the target has no table `{name}` for the source's data")
        for name in result.get("missing_tables") or []
    ]
    for name, table in sorted((result.get("tables") or {}).items()):
        if table.get("missing_columns"):
            columns = ", ".join(f"`{c}`" for c in table["missing_columns"])
            found.append(_blocker(f"{name}-columns", f"`{name}` lacks the source's {columns}"))
        if table.get("target_rows") != table.get("carried"):
            found.append(
                _blocker(
                    f"{name}-rows",
                    f"`{name}` holds {table.get('target_rows')} rows after "
                    f"{table.get('carried')} were carried",
                )
            )
        elif table.get("checksum_equal") is False:
            difference = table.get("difference") or {}
            found.append(
                _blocker(
                    f"{name}-checksum",
                    f"`{name}`'s rows differ from the source's after the copy",
                    json.dumps(difference, default=str)[:1500],
                )
            )
        if table.get("orphans"):
            found.append(
                _blocker(
                    f"{name}-orphans",
                    f"`{name}` has {table['orphans']} rows whose parent row is missing",
                )
            )
    return found
