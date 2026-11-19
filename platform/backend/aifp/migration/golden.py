"""Golden cases (15 §5.8): requests, and the answers the source application gives to them, that
the migrated target must reproduce. The ``equivalence`` gate replays them (15 §5.9).

The cases are first built from the AppModel alone (``origin = static``): what static analysis
states with confidence about the source's answers. Planning then sends their requests to the
running source application where it can (:mod:`aifp.migration.recording`, P7) and keeps what it
answered (``origin = recorded``).

- ``route``: the target serves the endpoint at the source's method and path (a path parameter
  may have another name). Read from the target's OpenAPI document. Server-rendered pages that
  become React screens are not backend routes; ASP.NET routes ignore case, Laravel's do not.
- ``literal``: a public endpoint with a constant answer (a health check's body).
- ``listing``: a public list endpoint answers 200 with the source's shape: Laravel's paginator
  with its page size, or a JSON array.
- ``missing``: a public endpoint that loads a record by its path parameter answers 404 for an id
  that does not exist (Laravel's route model binding, ``Results.NotFound()``).
- ``constraint``: an ASP.NET route constraint (``{id:int}``) rejects another value with 404,
  before any authorization.
- ``anonymous``: an endpoint that requires sign-in answers 401 to a request without credentials.
  The request is otherwise valid, so a target that forgot the check would act on it. Laravel web
  routes are left out: their CSRF check answers first in the source (419).

Laravel answers errors as ``{"message": ...}``, so its cases expect that body (15 §7.1); message
texts are not compared (15 §5.9, error payloads). ASP.NET's 401 and 404 bodies are not compared.

A static case can fail the ``equivalence`` gate, but never make it pass: with only static cases
the gate's best result is ``warn``, "runtime equivalence not run" (15 §5.8).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

ORIGIN = "static"
# Replay order: what cannot change data first, then the requests a wrong target would act on.
KINDS = (
    "route", "literal", "listing", "missing", "constraint", "anonymous", "existing",
    "sign_in", "signed_in",
)  # fmt: skip
WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MISSING_ID = "999999"
VALID_ID = "1"
INVALID_VALUE = "not-a-number"
ACCEPT = {"Accept": "application/json"}
LARAVEL_ERROR = {"message": "<any:string>"}
# Laravel's LengthAwarePaginator as JSON (Illuminate\Pagination\LengthAwarePaginator::toArray).
PAGINATOR_KEYS = (
    "current_page", "data", "first_page_url", "from", "last_page", "last_page_url", "links",
    "next_page_url", "path", "per_page", "prev_page_url", "to", "total",
)  # fmt: skip
# Any path parameter: {post}, {id:int}, Laravel's optional {id?}, ASP.NET's catch-all {*slug}.
_PARAM = re.compile(r"\{[^{}/]+\}")
_CONSTRAINED = re.compile(r"\{\*?\w+:\w[^}]*\}")
# What an OpenAPI document lists, and so what a route case can check.
ROUTE_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_ANY = re.compile(r"^<any(?::(\w+))?>$")
_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list,
    "object": dict, "null": type(None),
}  # fmt: skip


def stack_of(model: dict[str, Any]) -> str:
    """``laravel`` from the model's ``laravel@11``."""
    return str((model.get("source") or {}).get("stack") or "").split("@", 1)[0]


def _modules(model: dict[str, Any]) -> dict[str, str]:
    """Element id -> the key of its module (``MOD-post`` -> ``post``)."""
    return {
        str(element): str(module["id"]).removeprefix("MOD-")
        for module in model.get("modules") or []
        for element in module.get("element_ids") or []
    }


def _fill(path: str, value: str, constrained: str | None = None) -> str:
    """The path with every parameter set to ``value``; a constrained one to ``constrained``."""

    def one(m: re.Match[str]) -> str:
        if constrained is not None and _CONSTRAINED.fullmatch(m.group(0)):
            return constrained
        return value

    return _PARAM.sub(one, path)


def _sample(schema: dict[str, Any] | None, *, camel: bool = False) -> dict[str, Any]:
    """A body with every required field set to a plausible value, so the request is valid apart
    from what the case is about. ``camel``: the names as ASP.NET clients send them (C#
    ``Name`` is JSON ``name``)."""
    if not schema:
        return {}
    props = schema.get("properties") or {}
    body: dict[str, Any] = {}
    for field_name in schema.get("required") or []:
        prop = props.get(field_name) or {}
        name = field_name[:1].lower() + field_name[1:] if camel else field_name
        kind = prop.get("type")
        kind = next((k for k in kind if k != "null"), "string") if isinstance(kind, list) else kind
        if prop.get("enum"):
            body[name] = prop["enum"][0]
        elif prop.get("format") == "email":
            body[name] = "golden.case@example.test"
        elif prop.get("format") == "date-time":
            body[name] = "2026-01-15T10:00:00Z"
        elif kind in {"integer", "number"}:
            body[name] = max(1, int(prop.get("minimum") or 1))
        elif kind == "boolean":
            body[name] = True
        elif kind == "array":
            body[name] = []
        elif kind == "object":
            body[name] = {}
        else:
            text = "Golden case"
            body[name] = text[: int(prop["maxLength"])] if prop.get("maxLength") else text
    return body


def _web(endpoint: dict[str, Any]) -> bool:
    refs = (endpoint.get("provenance") or {}).get("source_refs") or []
    return bool(refs) and str(refs[0]).startswith("routes/web.php")


def _page(endpoint: dict[str, Any]) -> bool:
    """A server-rendered page: it becomes a React screen, not a backend route."""
    return endpoint["method"] == "GET" and any(
        r.get("shape") == "html" for r in endpoint.get("responses") or []
    )


def _response(endpoint: dict[str, Any], **wanted: Any) -> dict[str, Any] | None:
    return next(
        (
            r
            for r in endpoint.get("responses") or []
            if all(r.get(k) == v for k, v in wanted.items())
        ),
        None,
    )


def _case(
    endpoint_id: str,
    kind: str,
    statement: str,
    *,
    module: str | None,
    class_: str,
    request: dict[str, Any],
    expected: dict[str, Any],
    refs: list[str],
    requirement: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    case: dict[str, Any] = {
        "case_id": f"GC-{name or endpoint_id.split('-', 1)[-1]}-{kind}",
        "endpoint_id": endpoint_id,
        "kind": kind,
        "class": class_,
        "origin": ORIGIN,
        "module": module,
        "statement": statement,
        "request": request,
        "expected": expected,
        "source_refs": refs[:3],
    }
    if requirement:
        case["requirement_element"] = requirement
    return case


def cases(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The static golden cases of an application, in replay order (:data:`KINDS`)."""
    stack = stack_of(model)
    laravel = stack == "laravel"
    error = LARAVEL_ERROR if laravel else None
    modules = _modules(model)
    schemas = {s["id"]: s.get("json_schema") or s.get("schema") or s for s in
               model.get("schemas") or []}  # fmt: skip
    out: list[dict[str, Any]] = []
    for ep in model.get("endpoints") or []:
        if _page(ep) or str(ep["method"]).upper() not in ROUTE_METHODS:
            continue
        eid, method, path = str(ep["id"]), str(ep["method"]).upper(), str(ep["path"])
        label = f"{method} {path}"
        refs = [str(r) for r in (ep.get("provenance") or {}).get("source_refs") or []]
        module = modules.get(eid)
        signed_in = bool((ep.get("auth") or {}).get("required"))
        has_param = bool(_PARAM.search(path))

        def add(kind: str, statement: str, class_: str, request: dict[str, Any],
                expected: dict[str, Any], *, eid: str = eid, refs: list[str] = refs,
                module: str | None = module) -> None:  # fmt: skip
            out.append(_case(eid, kind, statement, module=module, class_=class_,
                             request=request, expected=expected, refs=refs,
                             requirement=eid))  # fmt: skip

        route: dict[str, Any] = {"route": True}
        if stack in {"aspnetcore", "express"}:
            route["ignore_case"] = True  # their routing ignores case; Laravel's and Flask's do not
        add("route", f"{label} exists on the target", "critical",
            {"method": method, "path": path}, route)  # fmt: skip
        if signed_in or method != "GET":
            pass
        elif (literal := _response(ep, status=200)) is not None and "literal" in literal:
            add("literal", f"{label} answers 200 with {json.dumps(literal['literal'])}",
                "standard", {"method": method, "path": path, "headers": ACCEPT},
                {"status": 200, "body": literal["literal"]})  # fmt: skip
        elif not has_param and (page := _response(ep, shape="paginator")) is not None:
            per_page = int(page.get("per_page") or 15)
            body: dict[str, Any] = dict.fromkeys(PAGINATOR_KEYS, "<any>")
            body.update(current_page=1, data="<any:array>", per_page=per_page,
                        total="<any:integer>", last_page="<any:integer>")  # fmt: skip
            add("listing", f"{label} answers 200 with Laravel's paginator ({per_page} per page)",
                "standard", {"method": method, "path": path, "headers": ACCEPT},
                {"status": 200, "body": body})  # fmt: skip
        elif not has_param and (page := _response(ep, shape="page")) is not None:
            size = int(page.get("per_page") or 20)
            body = {"content": "<any:array>", "size": size, "number": 0,
                    "totalElements": "<any:integer>", "totalPages": "<any:integer>"}  # fmt: skip
            add("listing", f"{label} answers 200 with a Spring Data page ({size} per page)",
                "standard", {"method": method, "path": path, "headers": ACCEPT},
                {"status": 200, "body": body})  # fmt: skip
        elif not has_param and _response(ep, shape="list") is not None:
            add("listing", f"{label} answers 200 with a JSON array", "standard",
                {"method": method, "path": path, "headers": ACCEPT},
                {"status": 200, "body": "<any:array>"})  # fmt: skip
        if (
            not signed_in
            and method == "GET"
            and has_param
            and (missing := _response(ep, status=404, when="not_found")) is not None
        ):
            expected: dict[str, Any] = {"status": 404}
            if error:
                expected["body"] = error
            elif "literal" in missing:  # the body the application writes (Express)
                expected["body"] = missing["literal"]
            add("missing", f"{method} {_fill(path, MISSING_ID)} answers 404: no such record",
                "standard", {"method": method, "path": _fill(path, MISSING_ID),
                             "headers": ACCEPT}, expected)  # fmt: skip
        if _CONSTRAINED.search(path) and _response(ep, status=404, when="constraint"):
            bad = _fill(path, VALID_ID, INVALID_VALUE)
            add("constraint", f"{method} {bad} answers 404: the route takes another type",
                "standard", {"method": method, "path": bad, "headers": ACCEPT},
                {"status": 404})  # fmt: skip
        if signed_in and not (laravel and _web(ep)):
            request: dict[str, Any] = {"method": method, "path": _fill(path, VALID_ID),
                                       "headers": ACCEPT}  # fmt: skip
            schema_ref = (ep.get("request") or {}).get("schema_ref")
            if method in {"POST", "PUT", "PATCH"}:
                request["json"] = _sample(schemas.get(schema_ref) if schema_ref else None,
                                          camel=stack == "aspnetcore")  # fmt: skip
            expected = {"status": 401}
            anonymous = _response(ep, status=401, when="anonymous") or {}
            if error:
                expected["body"] = error
            elif "literal" in anonymous:  # the sign-in middleware's own body (Express)
                expected["body"] = anonymous["literal"]
            add("anonymous", f"{label} without signing in answers 401", "critical",
                request, expected)  # fmt: skip
    for scheme in model.get("auth_schemes") or []:
        sid = str(scheme["id"])
        for provided in scheme.get("provided_endpoints") or []:
            method, _, path = str(provided).partition(" ")
            slug = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")
            out.append(_case(sid, "route",
                             f"{method} {path} (the framework's account endpoint) exists",
                             module=None, class_="standard",
                             request={"method": method, "path": path},
                             expected={"route": True, "ignore_case": True},
                             refs=[str(r) for r in (scheme.get("provenance") or {})
                                   .get("source_refs") or []],
                             requirement=sid,
                             name=f"{sid.split('-', 1)[-1]}-{method.lower()}-{slug}"))  # fmt: skip
    order = {k: i for i, k in enumerate(KINDS)}
    return sorted(out, key=lambda c: order[c["kind"]])


def _table_rows(tables: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(t["table"]): t for t in tables}


def seeded(model: dict[str, Any], tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cases only the seeded source can answer (P6 slice 10, 15 §5.8 step 2): built from the
    seed data the source holds once its seeder ran (:mod:`aifp.migration.snapshot`), recorded on
    it, and replayed on the target after it loaded the same data (:mod:`aifp.migration.dataload`).

    - ``existing``: a public read of one record, for every ``GET`` endpoint with one path
      parameter that names an entity whose table has rows (the first row by key);
    - ``sign_in``: the seeded user signs in with the seeder's credentials, and with a wrong
      password. Sign-in is compared by its outcome, not its HTTP shape (a Laravel form login
      redirects, its FastAPI rebuild answers JSON): after the attempt, a request that needs
      sign-in (the ``probe``) is or is not refused (401/419). With the hashes carried over, the
      first case proves a source-format hash verifies on the target (M3 exit criterion 4).
    """
    rows = _table_rows(tables)
    modules = _modules(model)
    entities = {str(e["name"]).lower(): e for e in model.get("entities") or []}
    out: list[dict[str, Any]] = []
    for ep in model.get("endpoints") or []:
        params = _PARAM.findall(str(ep["path"]))
        if ep["method"] != "GET" or len(params) != 1 or ep["auth"]["required"] or _page(ep):
            continue
        entity = _param_entity(str(ep["path"]), params[0], entities)
        table = rows.get(str((entity or {}).get("table")))
        if entity is None or table is None or not table["rows"]:
            continue
        key = (table.get("key") or ["id"])[0]
        value = table["rows"][0].get(key)
        if value is None:
            continue
        path = str(ep["path"]).replace(params[0], str(value))
        refs = [str(r) for r in ep["provenance"]["source_refs"]]
        out.append(_case(ep["id"], "existing", f"{ep['method']} {path} shows the seeded record",
                         module=modules.get(ep["id"]), class_="standard",
                         request={"method": "GET", "path": path, "headers": dict(ACCEPT)},
                         expected={"status": 200}, refs=refs))  # fmt: skip
    for scheme in model.get("auth_schemes") or []:
        sign_in, users = scheme.get("sign_in"), scheme.get("seed_users") or []
        probe = next(
            (e for e in model.get("endpoints") or []
             if e["auth"]["required"] and e["method"] in {"POST", "PUT", "PATCH", "DELETE"}
             and not _PARAM.search(str(e["path"])) and not _web(e)),
            None,
        )  # fmt: skip
        if not sign_in or not users or probe is None:
            continue
        user, fields = users[0], sign_in["fields"]
        refs = [str(user["source_ref"]), *[str(r) for r in
                (scheme.get("provenance") or {}).get("source_refs") or []]]  # fmt: skip
        for good in (True, False):
            secret = user["password"] if good else user["password"] + "-wrong"
            credentials = {fields["identity"]: user["identity"], fields["password"]: secret}
            request = {
                "method": "POST",
                "path": sign_in["path"],
                "headers": dict(ACCEPT),
                "json": credentials,
            }
            if sign_in.get("page"):
                request["page"] = sign_in["page"]
            if sign_in.get("token"):  # a bearer token in the answer (ASP.NET Identity's API)
                request["token"] = sign_in["token"]
            case = _case(
                str(sign_in["endpoint_id"]), "sign_in",
                f"the seeded user {user['identity']} "
                + ("signs in with the seeder's password" if good
                   else "is refused with a wrong password"),
                module=modules.get(str(sign_in["endpoint_id"])), class_="critical",
                request=request, expected={"signed_in": good}, refs=refs,
                requirement=str(scheme["id"]), name="seeded-user" if good else "wrong-password",
            )  # fmt: skip
            case["as_user"] = user["identity"]
            case["probe"] = {"method": probe["method"], "path": probe["path"], "json": {}}
            out.append(case)
        out += _signed_in(model, rows, entities, modules, scheme, sign_in, user, users[1:])
    return out


def _seeded_path(path: str, rows: dict[str, dict[str, Any]],
                 entities: dict[str, dict[str, Any]]) -> str | None:  # fmt: skip
    """``path`` with every parameter set to the first seeded record of the entity it names."""
    for param in _PARAM.findall(path):
        entity = _param_entity(path, param, entities)
        table = rows.get(str((entity or {}).get("table")))
        if entity is None or table is None or not table["rows"]:
            return None
        value = table["rows"][0].get((table.get("key") or ["id"])[0])
        if value is None:
            return None
        path = path.replace(param, str(value))
    return path


def _signed_in(
    model: dict[str, Any],
    rows: dict[str, dict[str, Any]],
    entities: dict[str, dict[str, Any]],
    modules: dict[str, str],
    scheme: dict[str, Any],
    sign_in: dict[str, Any],
    user: dict[str, Any],
    others: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Requests made as the seeded user (P6 slice 11), each in its own signed-in session: for
    every write that needs sign-in (pages excepted), one with an empty body where the endpoint
    validates a schema (the validation failure) and one with a valid body on the seeded records
    (the happy path). Valid writes run after every invalid one and deletes last, as they change
    the data the next case sees; the replay keeps the same order."""
    schemas = {s["id"]: s.get("json_schema") or s.get("schema") or s
               for s in model.get("schemas") or []}  # fmt: skip
    fields = sign_in["fields"]

    def session_of(who: dict[str, Any]) -> dict[str, Any]:
        return {
            "page": sign_in.get("page"),
            "path": sign_in["path"],
            "json": {fields["identity"]: who["identity"], fields["password"]: who["password"]},
            **({"token": sign_in["token"]} if sign_in.get("token") else {}),
        }

    session = session_of(user)
    accounts = {str(r.get(fields["identity"])): r for r in _user_rows(model, rows)}
    denied: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    valid: list[dict[str, Any]] = []
    for ep in model.get("endpoints") or []:
        if not ep["auth"]["required"] or ep["method"] not in WRITES or _web(ep):
            continue
        path = _seeded_path(str(ep["path"]), rows, entities)
        if path is None:
            continue
        schema_ref = (ep.get("request") or {}).get("schema_ref")
        schema = schemas.get(schema_ref) if schema_ref else None
        ok = next(
            (int(r["status"]) for r in ep.get("responses") or []
             if 200 <= int(r.get("status") or 0) < 300 and not r.get("when")),
            200,
        )  # fmt: skip
        refs = [str(r) for r in ep["provenance"]["source_refs"]]
        label = f"{ep['method']} {path}"
        module = modules.get(ep["id"])
        if schema and schema.get("required"):
            invalid.append(_case(
                ep["id"], "signed_in", f"{label} as {user['identity']} without its fields "
                "answers 422", class_="standard",
                request={"method": ep["method"], "path": path, "headers": dict(ACCEPT),
                         "json": {}},
                expected={"status": 422}, name=f"{ep['id'].split('-', 1)[-1]}-invalid",
                module=module, refs=refs,
            ))  # fmt: skip
        # P6 slice 13: a write the policy guards, by a seeded user who does not own the record.
        record = _record(str(ep["path"]), rows, entities)
        owner = (record or {}).get("user_id")
        stranger = next(
            (o for o in others or []
             if owner is not None and (accounts.get(str(o["identity"])) or {}).get("id")
             not in (None, owner)),
            None,
        )  # fmt: skip
        if ep.get("authorization") and stranger is not None:
            refused = next((int(r["status"]) for r in ep.get("responses") or []
                            if r.get("when") == "denied"), 403)  # fmt: skip
            case = _case(
                ep["id"], "signed_in",
                f"{label} as {stranger['identity']}, who does not own it, is refused",
                class_="critical",
                request={"method": ep["method"], "path": path, "headers": dict(ACCEPT),
                         "json": _sample(schema)},
                expected={"status": refused}, name=f"{ep['id'].split('-', 1)[-1]}-denied",
                module=module, refs=refs, requirement=str(ep["authorization"][0]),
            )  # fmt: skip
            case["as_user"] = stranger["identity"]
            case["session"] = session_of(stranger)
            denied.append(case)
        valid.append(_case(
            ep["id"], "signed_in", f"{label} as {user['identity']} with a valid body",
            class_="critical" if ep["method"] == "DELETE" else "standard",
            request={"method": ep["method"], "path": path, "headers": dict(ACCEPT),
                     "json": _changed(_sample(schema)) if ep["method"] in {"PUT", "PATCH"}
                     else _sample(schema)},
            expected={"status": ok}, name=f"{ep['id'].split('-', 1)[-1]}-valid",
            module=module, refs=refs,
        ))  # fmt: skip
    valid.sort(key=lambda c: c["request"]["method"] == "DELETE")
    # Refused writes change nothing, so they come before the valid ones (which do).
    out = [*invalid, *denied, *valid]
    for case in out:
        case.setdefault("as_user", user["identity"])
        case.setdefault("session", session)
        case["requirement_element"] = case.get("requirement_element") or str(scheme["id"])
    return out


def _changed(body: dict[str, Any]) -> dict[str, Any]:
    """An update's body: the sample with every text changed, so the record really changes and
    cannot collide with the one the store created (a unique name, dotnet-mini's Products)."""
    return {k: f"{v} (updated)" if isinstance(v, str) else v for k, v in body.items()}


def _record(
    path: str, rows: dict[str, dict[str, Any]], entities: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """The seeded record the path's last parameter names (the one a policy checks)."""
    params = _PARAM.findall(path)
    if not params:
        return None
    entity = _param_entity(path, params[-1], entities)
    table = rows.get(str((entity or {}).get("table")))
    return table["rows"][0] if table and table["rows"] else None


def _param_entity(
    path: str, param: str, entities: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """The entity a path parameter names: by its own name (Laravel's ``{post}``), else by the
    segment before it, singular (ASP.NET's ``/api/products/{id:int}`` names a Product)."""
    name = param.strip("{}").split(":")[0].lstrip("*").lower()
    if name in entities:
        return entities[name]
    segments = [s for s in path.split("/") if s]
    index = segments.index(param) if param in segments else -1
    if index <= 0:
        return None
    before = segments[index - 1].lower()
    return entities.get(before[:-1] if before.endswith("s") else before)


def _user_rows(model: dict[str, Any], rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The seeded rows of the users table (the ``User`` entity's, else ``users``)."""
    entity = next((e for e in model.get("entities") or [] if str(e.get("name")) == "User"), None)
    table = rows.get(str((entity or {}).get("table") or "users"))
    return list(table["rows"]) if table else []


def summary(golden: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts by kind and class, for the migration job and the UI."""
    by_kind: dict[str, int] = {}
    by_origin: dict[str, int] = {}
    for case in golden:
        by_kind[case["kind"]] = by_kind.get(case["kind"], 0) + 1
        origin = str(case.get("origin") or ORIGIN)
        by_origin[origin] = by_origin.get(origin, 0) + 1
    return {
        # "static" while no case was recorded on the running source; "recorded" once one was.
        "origin": ORIGIN if set(by_origin) <= {ORIGIN} else "recorded",
        "by_origin": by_origin,
        "cases": len(golden),
        "critical": sum(1 for c in golden if c["class"] == "critical"),
        "by_kind": by_kind,
        "endpoints": len({c["endpoint_id"] for c in golden}),
    }


def to_jsonl(golden: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(c, separators=(",", ":")) + "\n" for c in golden)


def from_jsonl(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# --- comparison (15 §5.9) -----------------------------------------------------------------------


def _describe(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return "an array"
    return json.dumps(value)[:60]


def matches(expected: Any, actual: Any, at: str = "$") -> list[str]:
    """The differences between an expected value and an answer: objects must have the expected
    keys (more keys are allowed), arrays the same length, ``<any:type>`` only checks the type and
    ``<any>`` nothing; other values must be equal (``true`` is not ``1``)."""
    if isinstance(expected, str) and (m := _ANY.match(expected)) is not None:
        kind = m.group(1)
        if kind is None:
            return []
        wanted = _TYPES.get(kind)
        ok = wanted is not None and isinstance(actual, wanted)
        if kind in {"integer", "number"} and isinstance(actual, bool):
            ok = False
        return [] if ok else [f"{at}: expected {kind}, got {_describe(actual)}"]
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{at}: expected an object, got {_describe(actual)}"]
        out: list[str] = []
        for key, value in expected.items():
            if key not in actual:
                out.append(f"{at}.{key}: missing")
            else:
                out += matches(value, actual[key], f"{at}.{key}")
        return out
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return [f"{at}: expected an array, got {_describe(actual)}"]
        if len(expected) != len(actual):
            return [f"{at}: expected {len(expected)} items, got {len(actual)}"]
        out = []
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            out += matches(e, a, f"{at}[{i}]")
        return out
    if isinstance(expected, bool) or isinstance(actual, bool):
        equal = expected is actual
    elif isinstance(expected, int | float) and isinstance(actual, int | float):
        equal = expected == actual
    else:
        equal = type(expected) is type(actual) and expected == actual
    return [] if equal else [f"{at}: expected {json.dumps(expected)}, got {_describe(actual)}"]


def _segments(path: str) -> list[str]:
    return [s for s in path.split("?", 1)[0].strip("/").split("/") if s]


def _param(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}")


def route_found(
    method: str, path: str, routes: list[tuple[str, str]], *, ignore_case: bool = False
) -> bool:
    """Whether the target serves ``method path``: same literal segments (ignoring case when the
    source does), a parameter where the source has one."""
    want = _segments(path)
    for route_method, route_path in routes:
        if route_method.upper() != method.upper():
            continue
        have = _segments(route_path)
        if len(have) != len(want):
            continue
        if all(
            (_param(a) and _param(b))
            or (not _param(a) and not _param(b) and (a.lower() == b.lower() if ignore_case
                                                      else a == b))
            for a, b in zip(want, have, strict=True)
        ):  # fmt: skip
            return True
    return False


@dataclass
class Verdict:
    case: dict[str, Any]
    equal: bool | None  # None: it could not be checked (the target publishes no OpenAPI)
    differences: list[str] = field(default_factory=list)
    actual: dict[str, Any] = field(default_factory=dict)


def evaluate(golden: list[dict[str, Any]], replay: dict[str, Any]) -> list[Verdict]:
    """Each case against what the replay recorded: ``{"openapi": bool, "routes": [[method,
    path]], "results": [{case_id, status, content_type, body, json, text, error}]}``."""
    routes = [(str(m), str(p)) for m, p in replay.get("routes") or []]
    results = {str(r.get("case_id")): r for r in replay.get("results") or []}
    verdicts: list[Verdict] = []
    for case in golden:
        expected, request = case["expected"], case["request"]
        if case["kind"] == "route":
            if not replay.get("openapi"):
                verdicts.append(Verdict(case, None, ["the target publishes no OpenAPI document"]))
                continue
            found = route_found(request["method"], request["path"], routes,
                                ignore_case=bool(expected.get("ignore_case")))  # fmt: skip
            verdicts.append(Verdict(case, found, [] if found else ["no such route"]))
            continue
        result = results.get(case["case_id"])
        if result is None:
            verdicts.append(Verdict(case, None, ["the case was not replayed"]))
            continue
        if result.get("error"):
            verdicts.append(Verdict(case, False, [f"no answer: {result['error']}"], result))
            continue
        if case["kind"] == "sign_in":  # by outcome, not HTTP shape (see seeded())
            signed = result.get("signed_in")
            wrong = [] if signed == expected.get("signed_in") else [
                f"signed in: {signed} (sign-in answered {result.get('login_status')}, the "
                f"probe {result.get('probe_status')}), expected {expected.get('signed_in')}"
            ]  # fmt: skip
            verdicts.append(Verdict(case, not wrong, wrong, result))
            continue
        differences: list[str] = []
        if result.get("status") != expected.get("status"):
            differences.append(f"status {result.get('status')}, expected {expected['status']}")
        if "body" in expected:
            if result.get("json"):
                differences += matches(expected["body"], result.get("body"))
            elif result.get("text"):
                differences.append(f"the body is not JSON: {str(result['text'])[:80]!r}")
            else:
                differences.append("the body is empty")
        if "db_effects" in expected:  # the rows the write changed (P6 slice 12)
            if "db_effects" not in result:
                differences.append("the target's tables could not be read for the write's effects")
            elif result["db_effects"] != expected["db_effects"]:
                # Both sides are normalised by the same function (effects.diff): compared as is.
                differences.append(
                    "data changed: "
                    + json.dumps(result["db_effects"], sort_keys=True)[:600]
                    + "; expected: "
                    + json.dumps(expected["db_effects"], sort_keys=True)[:600]
                )
        verdicts.append(Verdict(case, not differences, differences, result))
    return verdicts
