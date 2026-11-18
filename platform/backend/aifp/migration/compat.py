"""Compatibility mapping (15 §5.3, stage 3): every AppModel element classified by the pair's
mapping catalogue (15 §7, ``catalogues/<source>-fastapi.yaml``).

Each element gets one row: ``{element_id, kind, name, mapping_status, rule_id, target_construct,
notes, test_hint, risk}``. ``mapping_status`` is ``direct`` (an idiomatic equivalent),
``adapted`` (equivalent with a known semantic difference, tested and reported), ``manual`` (a
design decision is needed) or ``unsupported``. Fields with a known semantic difference (soft
deletes, password hashes, decimals, JSON, enums, offsets) get rows of their own, so the plan
and the report can name them.

The stage passes with 0 unclassified elements (15 §4). Every kind ends with a catch-all rule in
the catalogues, so ``unclassified`` lists only kinds a catalogue does not cover at all. A
catalogue whose ``when`` uses an unknown condition is refused at load time: a typo must not
silently match everything or nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CATALOGUES = Path(__file__).with_name("catalogues")
STATUSES = ("direct", "adapted", "manual", "unsupported")
RISKS = ("low", "medium", "high")
KINDS = frozenset(
    {"endpoint", "entity", "field", "schema", "auth_scheme", "policy", "role", "job", "config",
     "framework_table", "screen", "gap"}
)  # fmt: skip
# Conditions a rule may use, and how each is tested against an element's facts.
CONDITIONS = frozenset(
    {"handler_kind", "route_file", "path_has_param", "path_has_constraint", "auth_required",
     "has_model", "relation_kind_prefix", "table", "table_prefix", "semantic", "type",
     "has_enum", "timezone", "has_unexpressed_rules", "auth_kind", "password_algorithm",
     "provided_endpoints", "job_trigger", "secret"}
)  # fmt: skip
SPECIAL_HANDLERS = frozenset({"closure", "view", "redirect", "lambda"})


class CatalogueError(ValueError):
    """A catalogue file is malformed."""


@dataclass(frozen=True, slots=True)
class Rule:
    rule_id: str
    kind: str
    when: dict[str, Any]
    status: str
    risk: str
    target: str
    notes: str
    test_hint: str


@dataclass(frozen=True, slots=True)
class Catalogue:
    pair: str
    source: str
    target: str
    rules: tuple[Rule, ...]


@lru_cache(maxsize=8)
def catalogue(source_stack: str) -> Catalogue | None:
    """The catalogue for ``<source>`` -> FastAPI + React, or None when there is none."""
    path = CATALOGUES / f"{source_stack}-fastapi.yaml"
    if not path.is_file():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    rules: list[Rule] = []
    seen: set[str] = set()
    for raw in data.get("rules") or []:
        rule = Rule(
            rule_id=str(raw["rule_id"]),
            kind=str(raw["kind"]),
            when=dict(raw.get("when") or {}),
            status=str(raw["status"]),
            risk=str(raw.get("risk", "low")),
            target=" ".join(str(raw["target"]).split()),
            notes=" ".join(str(raw.get("notes") or "").split()),
            test_hint=" ".join(str(raw.get("test_hint") or "").split()),
        )
        problems = []
        if rule.rule_id in seen:
            problems.append("duplicate rule_id")
        if rule.kind not in KINDS:
            problems.append(f"unknown kind {rule.kind}")
        if rule.status not in STATUSES:
            problems.append(f"unknown status {rule.status}")
        if rule.risk not in RISKS:
            problems.append(f"unknown risk {rule.risk}")
        unknown = set(rule.when) - CONDITIONS
        if unknown:
            problems.append(f"unknown conditions {sorted(unknown)}")
        if problems:
            msg = f"{path.name} {rule.rule_id}: {'; '.join(problems)}"
            raise CatalogueError(msg)
        seen.add(rule.rule_id)
        rules.append(rule)
    return Catalogue(str(data["pair"]), str(data["source"]), str(data["target"]), tuple(rules))


def _matches(when: dict[str, Any], facts: dict[str, Any]) -> bool:
    for key, wanted in when.items():
        if key == "relation_kind_prefix":  # tests the element's relation kinds
            if not any(str(k).startswith(str(wanted)) for k in facts.get("relation_kinds") or ()):
                return False
            continue
        if key == "table_prefix":  # tests the element's table name
            if not str(facts.get("table") or "").startswith(str(wanted)):
                return False
            continue
        value = facts.get(key)
        if isinstance(wanted, list):
            if value not in wanted:
                return False
        elif value != wanted:
            return False
    return True


def _route_file(provenance: dict[str, Any]) -> str | None:
    refs = provenance.get("source_refs") or []
    return str(refs[0]).split(":", 1)[0] if refs else None


def elements(model: dict[str, Any]) -> Iterator[tuple[str, str, str, dict[str, Any]]]:
    """``(kind, element_id, name, facts)`` for every element the catalogues classify."""
    for e in model.get("endpoints") or []:
        handler = str(e.get("handler") or "")
        path = str(e["path"])
        yield (
            "endpoint",
            e["id"],
            f"{e['method']} {path}",
            {
                "handler_kind": handler if handler in SPECIAL_HANDLERS else "controller",
                "route_file": _route_file(e.get("provenance") or {}),
                "path_has_param": "{" in path,
                "path_has_constraint": any(":" in seg for seg in path.split("{")[1:]),
                "auth_required": bool((e.get("auth") or {}).get("required")),
            },
        )
    for entity in model.get("entities") or []:
        extractor = str((entity.get("provenance") or {}).get("extractor") or "")
        yield (
            "entity",
            entity["id"],
            entity["name"],
            {
                "has_model": not extractor.endswith("_migration"),
                "table": entity.get("table"),
                "relation_kinds": [r.get("kind") for r in entity.get("relations") or []],
            },
        )
        for f in entity.get("fields") or []:
            special = (
                f.get("semantic") in {"soft_delete", "password_hash"}
                or f.get("type") in {"decimal", "json"}
                or bool(f.get("enum"))
                or f.get("timezone") == "offset"
            )
            if special:
                yield (
                    "field",
                    f"{entity['id']}.{f['name']}",
                    f"{entity['name']}.{f['name']}",
                    {
                        "semantic": f.get("semantic"),
                        "type": f.get("type"),
                        "has_enum": bool(f.get("enum")),
                        "timezone": f.get("timezone"),
                    },
                )
    for s in model.get("schemas") or []:
        schema = s.get("json_schema") or {}
        props = (schema.get("properties") or {}).values()
        yield (
            "schema",
            s["id"],
            s.get("name") or s["id"],
            {
                "has_unexpressed_rules": bool(schema.get("x-rules"))
                or any("x-rules" in p for p in props),
            },
        )
    for a in model.get("auth_schemes") or []:
        yield (
            "auth_scheme",
            a["id"],
            a["id"],
            {
                "auth_kind": a.get("kind"),
                "password_algorithm": (a.get("password_hash") or {}).get("algorithm"),
                "provided_endpoints": bool(a.get("provided_endpoints")),
            },
        )
    for p in model.get("policies") or []:
        yield "policy", p["id"], p.get("action") or p["id"], {}
    for r in model.get("roles") or []:
        yield "role", r["id"], r.get("name") or r["id"], {}
    for j in model.get("jobs") or []:
        yield "job", j["id"], j.get("name") or j["id"], {"job_trigger": j.get("trigger")}
    for c in model.get("config") or []:
        yield "config", f"CFG-{c['key']}", c["key"], {"secret": bool(c.get("secret"))}
    for t in model.get("framework_tables") or []:
        yield "framework_table", t["id"], t["table"], {"table": t["table"]}
    for screen in model.get("screens") or []:
        yield "screen", screen["id"], str(screen.get("name") or screen["id"]), {}
    for n, g in enumerate(model.get("known_gaps") or [], 1):
        yield "gap", f"GAP-{n}", str(g.get("element_ref")), {}


def classify(model: dict[str, Any], source_stack: str) -> dict[str, Any] | None:
    """The compatibility matrix of an AppModel for ``<source>`` -> FastAPI + React, or None when
    no catalogue covers the source stack."""
    found = catalogue(source_stack)
    if found is None:
        return None
    by_kind: dict[str, list[Rule]] = {}
    for rule in found.rules:
        by_kind.setdefault(rule.kind, []).append(rule)
    rows: list[dict[str, Any]] = []
    unclassified: list[str] = []
    for kind, element_id, name, facts in elements(model):
        matched = next((r for r in by_kind.get(kind, []) if _matches(r.when, facts)), None)
        if matched is None:
            unclassified.append(element_id)
            continue
        rows.append(
            {
                "element_id": element_id,
                "kind": kind,
                "name": name,
                "mapping_status": matched.status,
                "rule_id": matched.rule_id,
                "target_construct": matched.target,
                "notes": matched.notes,
                "test_hint": matched.test_hint,
                "risk": matched.risk,
            }
        )
    counts = {status: sum(1 for r in rows if r["mapping_status"] == status) for status in STATUSES}
    return {
        "pair": found.pair,
        "target": found.target,
        "rows": rows,
        "summary": {
            **counts,
            "elements": len(rows) + len(unclassified),
            "high_risk": sum(1 for r in rows if r["risk"] == "high"),
            "unclassified": unclassified,
            # Stage 3 passes with nothing unclassified (15 §4).
            "complete": not unclassified,
        },
    }
