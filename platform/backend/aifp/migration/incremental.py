"""An incremental migration (15 §10, strangler fig): the application moves module by module
behind a routing layer while the source keeps running.

Everything here is computed from the AppModel; no model is called.

- :func:`cutover_order`: the modules in the order they are switched over, lowest risk first.
  A module that only reads goes before one that writes; fewer endpoints and fewer ties to other
  modules' data go first. Sign-in is last: every other module depends on it answering.
- :func:`routing_documents`: the routing layer the run commits under ``docs/migration/routing/``:
  ``routes.json`` (which upstream serves each route, one switch per module), an nginx
  configuration generated from it, and ``CUTOVER_RUNBOOK.md`` with the checklist of every
  module and how to switch it back.
- :func:`render_nginx`: the configuration for a given set of switched modules, so the same code
  serves the first deployment (everything to the source) and every later switch.
- :func:`checkpoint_name` and :func:`modules_through`: a plan's cut-over checkpoint for a module,
  and the modules whose golden cases that checkpoint replays (it, and every module cut over
  before it: an earlier module must still answer the same).

What the platform checks at a cut-over checkpoint is the target on its own database. Running
both applications on one shared database and switching production traffic are the customer's
steps; the runbook says so.
"""

from __future__ import annotations

import json
import re
from typing import Any

from aifp.migration.plan import DOCS, module_key

ROUTING_DIR = f"{DOCS}/routing"
ROUTES_FILE = f"{ROUTING_DIR}/routes.json"
NGINX_FILE = f"{ROUTING_DIR}/nginx.conf"
RUNBOOK_FILE = f"{ROUTING_DIR}/CUTOVER_RUNBOOK.md"
CHECKPOINT_PREFIX = "cutover-"
# A cut-over checkpoint runs ``CUTOVER_GATES``: the module's code builds, its tests pass, the
# backend starts and the module's recorded answers are the same.
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
AUTH_NAMES = frozenset({"auth", "authentication", "login", "session", "account", "accounts"})
_PARAM = re.compile(r"\{[^/{}]+\}")
_SAFE = re.compile(r"[^A-Za-z0-9_]")


def checkpoint_name(key: str) -> str:
    return f"{CHECKPOINT_PREFIX}{key}"


def module_of_checkpoint(name: str | None) -> str | None:
    """The module a checkpoint cuts over, or None for any other checkpoint."""
    if name and name.startswith(CHECKPOINT_PREFIX):
        return name[len(CHECKPOINT_PREFIX) :] or None
    return None


def _endpoints(model: dict[str, Any], module: dict[str, Any]) -> list[dict[str, Any]]:
    ids = set(module.get("element_ids") or [])
    return [e for e in model.get("endpoints") or [] if e.get("id") in ids]


def _ties(model: dict[str, Any], module: dict[str, Any]) -> int:
    """How many entities of other modules this module's entities point at or are pointed at by."""
    ids = set(module.get("element_ids") or [])
    own = {e["id"] for e in model.get("entities") or [] if e.get("id") in ids}
    others: set[str] = set()
    for entity in model.get("entities") or []:
        for relation in entity.get("relations") or []:
            target = str(relation.get("target") or relation.get("entity") or "")
            if not target:
                continue
            if entity.get("id") in own and target not in own:
                others.add(target)
            elif entity.get("id") not in own and target in own:
                others.add(str(entity.get("id")))
    return len(others)


def _is_auth(module: dict[str, Any], endpoints: list[dict[str, Any]]) -> bool:
    if module_key(module).lower() in AUTH_NAMES:
        return True
    paths = [str(e.get("path") or "").lower() for e in endpoints]
    return bool(paths) and all(
        any(word in p for word in ("login", "logout", "register", "password", "session"))
        for p in paths
    )


def cutover_order(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The modules that have endpoints, in cut-over order, each with its routes, whether it only
    reads, its ties to other modules' data and why it sits where it does."""
    entries: list[dict[str, Any]] = []
    for module in model.get("modules") or []:
        endpoints = _endpoints(model, module)
        if not endpoints:
            continue
        writes = sum(1 for e in endpoints if str(e.get("method") or "").upper() not in READ_METHODS)
        auth = _is_auth(module, endpoints)
        ties = _ties(model, module)
        if auth:
            reason = "sign-in: every other module depends on it, so it moves last"
        elif writes == 0:
            reason = "reads only: switching it back loses nothing"
        else:
            reason = (
                f"{writes} writing endpoint{'s' if writes != 1 else ''}, "
                f"{ties} tie{'s' if ties != 1 else ''} to other modules' data"
            )
        entries.append(
            {
                "key": module_key(module),
                "name": str(module.get("name") or module_key(module)),
                "read_only": writes == 0,
                "auth": auth,
                "writes": writes,
                "ties": ties,
                "reason": reason,
                "routes": [
                    {"id": e["id"], "method": str(e.get("method") or "GET").upper(),
                     "path": str(e.get("path") or "/")}
                    for e in endpoints
                ],
            }
        )  # fmt: skip
    entries.sort(
        key=lambda e: (e["auth"], not e["read_only"], e["ties"], e["writes"], len(e["routes"]),
                       e["key"])
    )  # fmt: skip
    for position, entry in enumerate(entries, start=1):
        entry["order"] = position
        entry["checkpoint"] = checkpoint_name(entry["key"])
    return entries


def modules_through(model: dict[str, Any], key: str) -> list[str]:
    """The module ``key`` and every module cut over before it."""
    order = [e["key"] for e in cutover_order(model)]
    return order[: order.index(key) + 1] if key in order else []


def location(path: str) -> str:
    """An nginx ``location`` pattern matching exactly this route (parameters match a segment)."""
    pattern = re.escape(path.rstrip("/") or "/").replace(r"\{", "{").replace(r"\}", "}")
    pattern = _PARAM.sub("[^/]+", pattern)
    return f"^{pattern}/?$"


def routes_table(model: dict[str, Any], source_name: str) -> dict[str, Any]:
    """``routes.json``: every module with its routes and the upstream that serves it. All start
    on the source; switching a module is setting its ``upstream`` to ``target``."""
    return {
        "version": 1,
        "source": source_name,
        "upstreams": {"source": "${SOURCE_UPSTREAM}", "target": "${TARGET_UPSTREAM}"},
        "default_upstream": "source",
        "modules": [
            {
                "key": e["key"], "name": e["name"], "order": e["order"], "upstream": "source",
                "read_only": e["read_only"], "routes": e["routes"],
            }
            for e in cutover_order(model)
        ],
    }  # fmt: skip


def render_nginx(table: dict[str, Any]) -> str:
    """The routing layer as an nginx configuration: each module's routes go to the upstream its
    entry names, by method and path; everything else goes to the source."""
    lines = [
        "# Generated by AI Factory from routes.json: do not edit by hand.",
        "# Set SOURCE_UPSTREAM and TARGET_UPSTREAM (host:port) with envsubst before nginx starts.",
        "upstream source_app { server ${SOURCE_UPSTREAM}; }",
        "upstream target_app { server ${TARGET_UPSTREAM}; }",
        "",
        "server {",
        "    listen 8080;",
        "    proxy_set_header Host $host;",
        "    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "    proxy_set_header X-Forwarded-Proto $scheme;",
        "",
    ]
    for module in table.get("modules") or []:
        upstream = "target_app" if module.get("upstream") == "target" else "source_app"
        by_path: dict[str, list[str]] = {}
        for route in module.get("routes") or []:
            by_path.setdefault(str(route["path"]), []).append(str(route["method"]).upper())
        lines.append(f"    # {module['name']} ({module['key']}): {module.get('upstream')}")
        for path, methods in by_path.items():
            name = _SAFE.sub("_", f"{module['key']}_{path}").strip("_")
            lines.append(f"    location ~ {location(path)} {{")
            if upstream == "target_app":
                # Only the migrated methods of this path go to the target.
                allowed = "|".join(sorted(set(methods)))
                lines += [
                    f"        set $upstream_{name} source_app;",
                    f"        if ($request_method ~ ^({allowed})$) {{ set $upstream_{name} "
                    "target_app; }",
                    f"        proxy_pass http://$upstream_{name};",
                ]
            else:
                lines.append("        proxy_pass http://source_app;")
            lines.append("    }")
        lines.append("")
    lines += ["    location / {", "        proxy_pass http://source_app;", "    }", "}", ""]
    return "\n".join(lines)


def switched(table: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    """``table`` with the modules of ``keys`` served by the target."""
    wanted = set(keys)
    return {
        **table,
        "modules": [
            {**m, "upstream": "target" if m["key"] in wanted else "source"}
            for m in table.get("modules") or []
        ],
    }


CHECKLIST = (
    "The platform's cut-over checkpoint `{checkpoint}` passed: the module compiles, its tests "
    "pass, the backend starts, and its recorded answers (and those of every module switched "
    "before it) are the same.",
    "Auth parity: the same users sign in, and each role is allowed and denied the same actions.",
    "Logging and monitoring show the module's requests on the target.",
    "The route was switched back once on purpose, and the source answered again.",
    "Known differences of this module are approved (the transformation dossier lists them).",
    "Shared database: a record the target wrote is read correctly by the source.",
)


def runbook(model: dict[str, Any], source_name: str) -> str:
    """``CUTOVER_RUNBOOK.md``: the phases of 15 §10 and the checklist of every module."""
    order = cutover_order(model)
    lines = [
        f"# Cut-over runbook: {source_name} to FastAPI + React, module by module",
        "",
        "The source application keeps running. A routing layer in front of both applications "
        "sends each route to the one that serves it; a module moves when its checks pass, and "
        "moves back by switching its routes again.",
        "",
        "## What the platform did, and what is yours",
        "",
        "- Generated here: the routing layer (`nginx.conf` from `routes.json`), the cut-over "
        "order, and a checkpoint per module that replays the source's recorded answers against "
        "the migrated module.",
        "- Yours: deploying the routing layer, pointing the target at the shared database, and "
        "switching production routes. The platform's checks run the target on its own database; "
        "they do not prove the two applications share one.",
        "",
        "## Phases",
        "",
        "0. **Prepare.** Deploy the routing layer in front of the source with every module on "
        "`source`. Nothing changes for users.",
        "1. **Shared database.** The target reads and writes the existing schema. It must not "
        "change that schema, and nothing is written twice.",
        "2. **Cut over, one module at a time**, in the order below. Rollback is switching the "
        "module's routes back.",
        "3. **Schema ownership.** When every module has moved, the target takes over the "
        "migrations. Any schema change after that needs its own approval.",
        "4. **Decommission.** Remove the source from the routing layer.",
        "",
        "## Switching a module",
        "",
        "1. In `routes.json`, set the module's `upstream` to `target` (or back to `source`).",
        "2. Regenerate `nginx.conf` from it and reload nginx (`nginx -s reload`): no request is "
        "dropped.",
        "3. Watch the module's error rate; switch back if it rises.",
        "",
        "## Order and checklists",
        "",
    ]
    for entry in order:
        lines += [
            f"### {entry['order']}. {entry['name']} (`{entry['key']}`)",
            "",
            f"Why here: {entry['reason']}.",
            "",
            "Routes:",
            *(f"- `{r['method']} {r['path']}`" for r in entry["routes"]),
            "",
            "Before switching:",
            *(f"- [ ] {item.format(checkpoint=entry['checkpoint'])}" for item in CHECKLIST),
            "",
        ]
    if not order:
        lines.append("The application has no module with endpoints to move.")
    return "\n".join(lines).rstrip() + "\n"


def routing_documents(model: dict[str, Any], source_name: str) -> dict[str, str]:
    """The files an incremental migration commits before any task starts."""
    table = routes_table(model, source_name)
    return {
        ROUTES_FILE: json.dumps(table, indent=1) + "\n",
        NGINX_FILE: render_nginx(table),
        RUNBOOK_FILE: runbook(model, source_name),
    }


def summary(model: dict[str, Any]) -> dict[str, Any]:
    """The cut-over order for the migration job's record and the page."""
    return {
        "order": [
            {k: e[k] for k in ("key", "name", "order", "checkpoint", "read_only", "reason")}
            | {"routes": len(e["routes"])}
            for e in cutover_order(model)
        ],
        "routing": [ROUTES_FILE, NGINX_FILE, RUNBOOK_FILE],
    }
