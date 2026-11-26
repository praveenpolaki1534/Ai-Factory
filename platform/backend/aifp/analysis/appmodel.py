"""Building an AppModel (15 §6.1) from deterministic facts.

Element IDs follow 15 §6.1 (``ENT-``, ``EP-``, ``SCH-``, ``AUTH-``, ``POL-``, ``JOB-``,
``MOD-``) and are unique within the model. Every element carries ``provenance``:
``source_refs`` (``path:line`` or ``path:first-last``), the ``extractor`` and a ``confidence``.

Additive to schema 1.0.0 (a minor bump, 15 §6.1): ``framework_tables`` (tables the framework owns,
such as sessions), ``modules[].use_cases`` (one per endpoint, named by REST convention until the
``migration`` role enriches them) and ``coverage`` (what was mapped, and what was not).

1.2.0 fills ``endpoints[].responses``: ``{status}`` with optional ``shape`` (``paginator`` with
``per_page``, ``list``, ``html``, ``redirect``, ``empty``), ``literal`` (a constant JSON body) and
``when`` (``anonymous``, ``denied``, ``not_found``, ``invalid``, ``constraint``: the condition
under which the framework itself answers with that status).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from aifp.analysis.source import singular, slug

# 1.3.0 adds ``screens`` (``UI-``: a page an endpoint renders, read from its template: title,
# heading, fields with labels, actions, links, its layout), ``layouts`` (``LAYOUT-``: a template
# pages extend, with its navigation) and ``responses[].view`` (the view an HTML answer renders).
# 1.4.0 adds, on a session ``auth_schemes`` entry, ``sign_in`` (the endpoint and page a user signs
# in through, with its identity and password fields) and ``seed_users`` (the users the seeders
# create with literal credentials, ``{identity, password, source_ref}``) (P6 slice 10).
# 1.5.0 fills ``integrations`` (outside services from configuration keys and manifest packages)
# and ``events`` (domain events by framework convention), read by :mod:`aifp.analysis.signals`
# (18 T0). ``business_rules`` stays empty here: the transformation's reverse engineering adds
# them with their evidence and confidence (18 §4.2).
SCHEMA_VERSION = "1.5.0"


def provenance(refs: list[str], extractor: str, confidence: float) -> dict[str, Any]:
    return {
        "source_refs": list(dict.fromkeys(refs)),
        "extractor": extractor,
        "confidence": confidence,
    }


@dataclass
class AppModel:
    stack: str
    entities: list[dict[str, Any]] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    schemas: list[dict[str, Any]] = field(default_factory=list)
    auth_schemes: list[dict[str, Any]] = field(default_factory=list)
    policies: list[dict[str, Any]] = field(default_factory=list)
    roles: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    config: list[dict[str, Any]] = field(default_factory=list)
    framework_tables: list[dict[str, Any]] = field(default_factory=list)
    known_gaps: list[dict[str, Any]] = field(default_factory=list)
    screens: list[dict[str, Any]] = field(default_factory=list)
    layouts: list[dict[str, Any]] = field(default_factory=list)
    _ids: set[str] = field(default_factory=set)

    def new_id(self, prefix: str, name: str) -> str:
        base = f"{prefix}-{slug(name)}"
        candidate, n = base, 2
        while candidate in self._ids:
            candidate, n = f"{base}-{n}", n + 1
        self._ids.add(candidate)
        return candidate

    def gap(self, ref: str, reason: str, confidence: float = 0.5) -> None:
        self.known_gaps.append({"element_ref": ref, "reason": reason, "confidence": confidence})

    def to_dict(self, *, unmapped: list[str] | None = None) -> dict[str, Any]:
        """The model as the JSON artifact, with its modules, use cases and coverage."""
        modules = _modules(self)
        return {
            "schema_version": SCHEMA_VERSION,
            "revision": 1,
            "parent_revision": None,
            "source": {"stack": self.stack, "commit": None},
            "modules": modules,
            "entities": self.entities,
            "endpoints": self.endpoints,
            "schemas": self.schemas,
            "auth_schemes": self.auth_schemes,
            "roles": self.roles,
            "policies": self.policies,
            "business_rules": [],
            "jobs": self.jobs,
            "events": [],
            "integrations": [],
            "config": self.config,
            "framework_tables": self.framework_tables,
            "screens": self.screens,
            "layouts": self.layouts,
            "known_gaps": self.known_gaps,
            "coverage": {
                "endpoints": len(self.endpoints),
                "entities": len(self.entities),
                "schemas": len(self.schemas),
                "policies": len(self.policies),
                "jobs": len(self.jobs),
                "screens": len(self.screens),
                "use_cases": sum(len(m["use_cases"]) for m in modules),
                "gaps": len(self.known_gaps),
                # Source elements no AppModel element accounts for (15 §5.2 coverage check).
                "unmapped": sorted(unmapped or []),
            },
        }


# --- request schemas --------------------------------------------------------------------------

_TYPES = {
    "string": {"type": "string"},
    "integer": {"type": "integer"},
    "int": {"type": "integer"},
    "numeric": {"type": "number"},
    "decimal": {"type": "number"},
    "boolean": {"type": "boolean"},
    "bool": {"type": "boolean"},
    "array": {"type": "array"},
    "email": {"type": "string", "format": "email"},
    "date": {"type": "string", "format": "date-time"},
    "uuid": {"type": "string", "format": "uuid"},
    "url": {"type": "string", "format": "uri"},
    "json": {"type": "string"},
    "file": {"type": "string", "format": "binary"},
    "image": {"type": "string", "format": "binary"},
}


def laravel_rules_schema(rules: dict[str, list[str]]) -> tuple[dict[str, Any], list[str]]:
    """A JSON schema for Laravel validation rules, and the rules it could not express (kept on
    the schema as ``x-rules`` so nothing is lost)."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    unexpressed: list[str] = []
    for name, field_rules in rules.items():
        if "." in name:  # nested ('items.*.qty'): kept verbatim for the migration role
            unexpressed.append(f"{name}: {'|'.join(field_rules)}")
            continue
        prop: dict[str, Any] = {}
        nullable = False
        for rule in field_rules:
            key, _, arg = rule.partition(":")
            key = key.strip()
            if key == "required":
                required.append(name)
            elif key == "nullable":
                nullable = True
            elif key in _TYPES:
                prop.update(_TYPES[key])
            elif key in {"max", "min"} and arg.strip().lstrip("-").isdigit():
                limit = int(arg)
                kind = prop.get("type")
                if kind == "string" or kind is None:
                    prop["maxLength" if key == "max" else "minLength"] = limit
                elif kind == "array":
                    prop["maxItems" if key == "max" else "minItems"] = limit
                else:
                    prop["maximum" if key == "max" else "minimum"] = limit
            elif key == "in" and arg:
                prop["enum"] = [v.strip() for v in arg.split(",")]
            elif key in {"sometimes", "bail", "present", "filled"}:
                continue
            else:
                prop.setdefault("x-rules", []).append(rule)
        if nullable and "type" in prop:
            prop["type"] = [prop["type"], "null"]
        properties[name] = prop
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    if unexpressed:
        schema["x-rules"] = unexpressed
    return schema, unexpressed


# --- modules and use cases ---------------------------------------------------------------------

_PARAM = re.compile(r"^\{[^}]*\}$")


def _resource(path: str) -> tuple[str, bool]:
    """The resource a REST path acts on (its last literal segment) and whether the path ends in
    a parameter (one item rather than the collection)."""
    parts = [p for p in path.strip("/").split("/") if p]
    item = bool(parts) and bool(_PARAM.match(parts[-1]))
    literals = [p for p in parts if not _PARAM.match(p) and p.lower() != "api"]
    return (literals[-1] if literals else ""), item


def _humanize(name: str) -> str:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").strip()
    return words[:1].upper() + words[1:].lower() if words else name


def use_case(endpoint: dict[str, Any]) -> str:
    """A use case statement for an endpoint, by REST convention ("Create a post"), or from its
    handler's name when the path is not a resource ("Show login")."""
    method = str(endpoint["method"]).upper()
    resource, item = _resource(str(endpoint["path"]))
    handler = str(endpoint.get("handler") or "")
    action = handler.rsplit("@", 1)[-1].rsplit(".", 1)[-1] if handler else ""
    named = action and action not in {"closure", "lambda"}
    # A path named after its action (an [action] route, /reports/daily, /loans/{id}/return
    # served by return_loan) is not a resource.
    if named and (resource.lower() == action.lower()
                  or resource.lower() in action.lower().split("_")[:1]):  # fmt: skip
        return _humanize(action)
    if not resource or resource.lower() in {"login", "logout", "health", "register"}:
        return _humanize(action) if named else _humanize(resource or "home")
    noun = resource.replace("-", " ").lower()
    one = singular(noun)
    # Nested under one record (/posts/{post}/comments): "on a post". A plain prefix
    # (/admin/users) is not a record.
    parent, of_one = _resource(str(endpoint["path"]).rsplit("/" + resource, 1)[0])
    on = f" on {_a(singular(parent.lower()))}" if parent and of_one and parent != resource else ""
    verbs = {"POST": "Create", "PUT": "Update", "PATCH": "Update", "DELETE": "Delete"}
    if method == "GET":
        return f"Show {_a(one)}{on}" if item else f"List {noun}{on}"
    return f"{verbs.get(method, method.title())} {_a(one)}{on}"


def _actor(endpoint: dict[str, Any], policy_roles: dict[str, list[str]]) -> str:
    """Who may perform the use case: the roles its policies or attributes require, else any
    signed-in user, else anyone."""
    roles = [
        *endpoint.get("roles", []),
        *(r for p in endpoint.get("authorization") or [] for r in policy_roles.get(p, [])),
    ]
    if roles:
        return " or ".join(dict.fromkeys(roles))
    return "signed-in user" if (endpoint.get("auth") or {}).get("required") else "anyone"


def _a(noun: str) -> str:
    # "a user", "a unit": a "u" said as "you" takes "a".
    vowel = noun[:1] in "aeiou" and not re.match(r"u[^aeiou][aeiou]|eu|one\b", noun)
    return f"{'an' if vowel else 'a'} {noun}"


def _module_name(endpoint: dict[str, Any]) -> str:
    """The module an endpoint belongs to: its controller's resource, else its path's."""
    handler = str(endpoint.get("handler") or "")
    controller = handler.rsplit("\\", 1)[-1].split("@", 1)[0].split(".", 1)[0]
    if controller.endswith("Controller") and controller != "Controller":
        return controller[: -len("Controller")]
    if re.fullmatch(r"[a-z]\w*\.\w+", handler):  # an Express controller module: tasks.list
        return controller
    resource, _ = _resource(str(endpoint["path"]))
    first = [p for p in str(endpoint["path"]).strip("/").split("/") if p and p != "api"]
    return (first[0] if first else resource or "app").title()


def _modules(model: AppModel) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for endpoint in model.endpoints:
        grouped.setdefault(_module_name(endpoint), []).append(endpoint)
    entity_by_name = {str(e["name"]).lower(): e["id"] for e in model.entities}
    policy_roles = {p["id"]: list(p.get("roles") or []) for p in model.policies}
    modules: list[dict[str, Any]] = []
    for name, endpoints in grouped.items():
        mod_id = f"MOD-{slug(name)}"
        for endpoint in endpoints:
            endpoint["module"] = mod_id
        entity = entity_by_name.get(singular(name.lower()))
        policies = [p["id"] for p in model.policies if entity and p.get("subject") == entity]
        modules.append(
            {
                "id": mod_id,
                "name": _humanize(name),
                "element_ids": [*(e["id"] for e in endpoints), *([entity] if entity else []),
                                *policies],
                "use_cases": [
                    {
                        "id": f"UC-{endpoint['id'].removeprefix('EP-')}",
                        "statement": use_case(endpoint),
                        "endpoint": endpoint["id"],
                        "actor": _actor(endpoint, policy_roles),
                        "authorization": list(endpoint.get("authorization") or []),
                        "validation": (endpoint.get("request") or {}).get("schema_ref"),
                        "describer": "rest_convention",
                        "confidence": 0.7,
                    }
                    for endpoint in endpoints
                ],
            }
        )  # fmt: skip
    return modules
