"""The migration plan (15 §5.4, stage 4): built from the AppModel and its compatibility matrix,
without a model call, so every element of the source application has a task that implements
it and a requirement that proves it.

- :func:`requirements`: one requirement per element the application is made of (each
  endpoint's use case, entity, policy, sign-in scheme, job, and anything the analysis could not
  read), in its module, with the element id and its source reference. The migration's
  ``requirements_coverage`` gate then says, per element, whether the target implements it with
  passing tests: nothing is left out silently.
- :func:`documents`: what the run commits under ``docs/migration/`` before any task starts: the
  AppModel, the matrix and one slice per module (its endpoints, request schemas, entities,
  policies and their mapping rules). Task specs point there instead of carrying the model.
- :func:`build`: the task graph. The target is FastAPI at the repository root and React in
  ``frontend/``; the source application has moved to ``source/``, read-only for every task.
  Order (15 §5.4): scaffold → data model → authentication → one migration task per module (in
  parallel), its contract tests, background jobs → backend integration → the React design
  system (the starter kit's frontend part, copied without a model), the API client and session,
  the UI shell, one screen task per module → frontend integration (with ``api_contract``) →
  deployment and documentation. The final checkpoint runs the target's start, tests, build, the API
  contract, ``equivalence`` (the golden cases, :mod:`aifp.migration.golden`) and
  ``requirements_coverage``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from aifp.migration import ui as ui_choice

SOURCE_DIR = "source"
DOCS = "docs/migration"
FINAL_GATES = (
    "compile",
    "unit_tests",
    "backend_start",
    "build",
    "frontend_start",
    "api_contract",
    "equivalence",
    "requirements_coverage",
)
STACK_NAMES = {"laravel": "Laravel", "aspnetcore": "ASP.NET Core", "express": "Express",
               "flask": "Flask", "spring": "Spring Boot"}  # fmt: skip
# How errors look in the source, kept under strict preservation (15 §7.1, §7.3).
ERROR_SHAPES = {
    "laravel": (
        'Laravel\'s JSON bodies: {"message": "..."} for 401, 403 and 404 (also for unknown '
        'routes), and 422 {"message": "...", "errors": {"field": ["..."]}} for invalid input'
    ),
    "aspnetcore": (
        'ASP.NET Core\'s answers: 400 ProblemDetails (application/problem+json with "errors") '
        "for invalid input, and 401 or 404 without a body"
    ),
    "express": (
        "the application's own bodies, as its handlers and middleware write them (for example "
        '{"error": "..."} for 401, 403 and 404, and the validation middleware\'s status and '
        '{"errors": [...]} for invalid input); Express itself answers an unknown route with 404 '
        "and an HTML page"
    ),
    "flask": (
        'the bodies its error handlers return (for example {"error": "..."} for 401, 403 and '
        '404, and {"errors": {"field": ["..."]}} with 422 for invalid input); without a '
        "handler Flask answers 404, 405 and 500 with HTML pages"
    ),
    "spring": (
        "the bodies its @RestControllerAdvice handlers return, kept as they are; otherwise Spring "
        'Boot\'s error JSON ({"timestamp", "status", "error", "path"}); Spring Security\'s 401 '
        "and 403 come without the application's body, and a path variable of another type "
        "answers 400"
    ),
}


@dataclass(frozen=True, slots=True)
class RequirementSpec:
    element_id: str
    title: str
    description: str
    priority: str
    module_key: str | None
    source_refs: list[dict[str, Any]] = field(default_factory=list)


def module_key(module: dict[str, Any]) -> str:
    return str(module["id"]).removeprefix("MOD-")


def _refs(provenance: dict[str, Any] | None, element_id: str) -> list[dict[str, Any]]:
    """Source references as requirement sources: where in ``source/`` the element is."""
    refs = list((provenance or {}).get("source_refs") or [])
    return [
        {"kind": "code", "element": element_id, "ref": f"{SOURCE_DIR}/{ref}",
         "quote": f"{SOURCE_DIR}/{ref} ({element_id})"}
        for ref in refs[:3] if not str(ref).startswith("(framework)")
    ]  # fmt: skip


def _rows_by_element(matrix: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(r["element_id"]): r for r in matrix.get("rows") or []}


def _endpoint_module(model: dict[str, Any]) -> dict[str, str]:
    return {e["id"]: str(e.get("module") or "").removeprefix("MOD-") for e in model["endpoints"]}


def requirements(model: dict[str, Any], matrix: dict[str, Any]) -> list[RequirementSpec]:
    """One requirement per element the target must reproduce."""
    rows = _rows_by_element(matrix)
    use_cases = {u["endpoint"]: u for m in model.get("modules") or [] for u in m["use_cases"]}
    policies = {p["id"]: p for p in model.get("policies") or []}
    entity_module = {
        eid: module_key(m)
        for m in model.get("modules") or []
        for eid in m["element_ids"]
        if str(eid).startswith("ENT-")
    }
    specs: list[RequirementSpec] = []
    for e in model.get("endpoints") or []:
        case = use_cases.get(e["id"]) or {}
        statement = case.get("statement") or f"{e['method']} {e['path']}"
        rules = [policies[p]["rule"] for p in e.get("authorization") or [] if p in policies]
        actor = case.get("actor") or ("signed-in user" if e["auth"]["required"] else "anyone")
        lines = [
            f"{e['method']} {e['path']} answers as the source does: same path, method, status "
            "codes and payload field names.",
            f"Who: {actor}.",
        ]
        if rules:
            lines.append("Authorization: " + "; ".join(rules))
        if e.get("request"):
            lines.append(f"Validation: {e['request']['schema_ref']}.")
        if e.get("side_effects"):
            lines.append(f"Side effects: {', '.join(e['side_effects'])}.")
        mapping = rows.get(e["id"])
        if mapping:
            lines.append(f"Mapping {mapping['rule_id']} ({mapping['mapping_status']}): "
                         f"{mapping['target_construct']}")  # fmt: skip
        specs.append(
            RequirementSpec(
                e["id"],
                f"{statement} ({e['method']} {e['path']})"[:300],
                "\n".join(lines),
                "must",
                _endpoint_module(model).get(e["id"]),
                _refs(e.get("provenance"), e["id"]),
            )
        )
    for entity in model.get("entities") or []:
        fields = ", ".join(f"{f['name']} ({f['type']})" for f in entity.get("fields") or [])
        specs.append(
            RequirementSpec(
                entity["id"],
                f"Data: {entity['name']} records in table {entity['table']}"[:300],
                f"The {entity['table']} table with its fields, keys, constraints and relations: "
                f"{fields}."[:20000],
                "must",
                entity_module.get(entity["id"]),
                _refs(entity.get("provenance"), entity["id"]),
            )
        )
    for screen in model.get("screens") or []:
        # 15 §11: a page becomes a UI- requirement whether it is kept or redesigned.
        fields = ", ".join(
            f"{f.get('label') or f['name']} ({f['name']}, {f['type']}"
            f"{', required' if f.get('required') else ''})"
            for f in screen.get("fields") or []
        )
        actions = ", ".join(a["label"] for a in screen.get("actions") or [])
        specs.append(
            RequirementSpec(
                screen["id"],
                f"Screen: {screen['name']}"[:300],
                f"The {screen['name']} screen (source/{screen['template']}): fields "
                f"{fields or 'none'}; actions {actions or 'none'}. Every field, label and action "
                "is there, as it is or in the chosen layout."[:20000],
                "must",
                _endpoint_module(model).get(screen["endpoint_id"]),
                _refs(screen.get("provenance"), screen["id"]),
            )
        )
    for policy in model.get("policies") or []:
        subject = str(policy.get("subject") or "").removeprefix("ENT-") or "the application"
        specs.append(
            RequirementSpec(
                policy["id"],
                f"Authorization: {policy['action']} on {subject}"[:300],
                f"Allowed only when: {policy['rule']} (an allow and a deny test).",
                "must",
                entity_module.get(str(policy.get("subject"))),
                _refs(policy.get("provenance"), policy["id"]),
            )
        )
    for scheme in model.get("auth_schemes") or []:
        algorithm = (scheme.get("password_hash") or {}).get("algorithm")
        provided = scheme.get("provided_endpoints") or []
        text = f"Users sign in as in the source ({scheme['kind']})"
        if algorithm:
            text += f"; existing {algorithm} password hashes keep working"
        if provided:
            text += f"; the framework's account endpoints are kept: {', '.join(provided)}"
        specs.append(RequirementSpec(scheme["id"], f"Sign-in: {scheme['kind']}"[:300],
                                     text + ".", "must", None,
                                     _refs(scheme.get("provenance"), scheme["id"])))  # fmt: skip
    for job in model.get("jobs") or []:
        when = f"on the schedule {job['cron']}" if job.get("cron") else f"by {job['trigger']}"
        specs.append(RequirementSpec(job["id"], f"Background job: {job['name']}"[:300],
                                     f"{job['name']} runs {when}, as in the source.", "should",
                                     None, _refs(job.get("provenance"), job["id"])))  # fmt: skip
    for n, gap in enumerate(model.get("known_gaps") or [], 1):
        specs.append(RequirementSpec(f"GAP-{n}", f"Review: {gap['element_ref']}"[:300],
                                     f"Static analysis could not read it: {gap['reason']}.",
                                     "should", None))  # fmt: skip
    return specs


def module_slice(
    model: dict[str, Any], matrix: dict[str, Any], module: dict[str, Any]
) -> dict[str, Any]:
    """What one module's tasks need: its use cases, endpoints, request schemas, entities,
    policies and the mapping rule of each."""
    ids = set(module["element_ids"])
    endpoints = [e for e in model["endpoints"] if e["id"] in ids]
    schema_ids = {(e.get("request") or {}).get("schema_ref") for e in endpoints}
    policy_ids = {p for e in endpoints for p in e.get("authorization") or []} | {
        i for i in ids if str(i).startswith("POL-")
    }
    entities = [e for e in model.get("entities") or [] if e["id"] in ids]
    entity_ids = {e["id"] for e in entities}
    wanted = {e["id"] for e in endpoints} | {s for s in schema_ids if s} | policy_ids | entity_ids
    return {
        "module": module["name"],
        "key": module_key(module),
        "use_cases": module["use_cases"],
        "endpoints": endpoints,
        "schemas": [s for s in model.get("schemas") or [] if s["id"] in schema_ids],
        "entities": entities,
        "policies": [p for p in model.get("policies") or [] if p["id"] in policy_ids],
        "mapping": [
            r for r in matrix.get("rows") or []
            if r["element_id"] in wanted or str(r["element_id"]).split(".")[0] in entity_ids
        ],
    }  # fmt: skip


def documents(model: dict[str, Any], matrix: dict[str, Any], source_stack: str) -> dict[str, str]:
    """Files the run commits under ``docs/migration/`` before any task starts."""
    files: dict[str, str] = {
        f"{DOCS}/app-model.json": json.dumps(model, indent=1),
        f"{DOCS}/compatibility.json": json.dumps(matrix, indent=1),
    }
    lines = [
        f"# Migration from {STACK_NAMES.get(source_stack, source_stack)} to FastAPI + React",
        "",
        f"- `{SOURCE_DIR}/`: the application as it was imported. Read it; never change it.",
        "- `app/`: the FastAPI backend. `frontend/`: the React app.",
        f"- `{DOCS}/app-model.json`: everything the source application does (AppModel, 15 §6).",
        f"- `{DOCS}/compatibility.json`: how each element maps to the target (15 §5.3).",
        f"- `{DOCS}/modules/<module>.json`: one module's use cases, endpoints, schemas, "
        "entities, policies and mapping rules.",
        f"- `{DOCS}/golden_cases.jsonl`: requests and the answers the source gives (15 §5.8). "
        "The final `equivalence` gate replays the platform's copy against the target; changing "
        "this file changes nothing there.",
        "",
        "Source references (`routes/api.php:14`) are relative to the source application: "
        f"read them under `{SOURCE_DIR}/`.",
        "",
        "## Modules",
    ]
    for module in model.get("modules") or []:
        key = module_key(module)
        files[f"{DOCS}/modules/{key}.json"] = json.dumps(
            module_slice(model, matrix, module), indent=1
        )
        lines.append(f"- {module['name']}: {len(module['use_cases'])} use cases "
                     f"(`{DOCS}/modules/{key}.json`)")  # fmt: skip
    files[f"{DOCS}/README.md"] = "\n".join(lines) + "\n"
    return files


def _task(
    key: str,
    role: str,
    task_type: str,
    title: str,
    spec: str,
    *,
    owned: list[str],
    depends_on: list[str],
    gates: list[str],
    requirements: list[str] | None = None,
    complexity: str = "m",
    priority: int = 50,
    read: list[str] | None = None,
    kit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    task = {
        "key": key,
        "role": role,
        "task_type": task_type,
        "title": title,
        "spec": spec[:8000],
        "requirements": sorted(set(requirements or [])),
        "owned_paths": owned,
        "read_paths": read or [f"{SOURCE_DIR}/**", f"{DOCS}/**"],
        "depends_on": depends_on,
        "gates": gates,
        "priority": priority,
        "estimate": {"complexity": complexity},
    }
    if kit is not None:
        task["kit"] = kit  # copied by the platform without a model (aifp.agents.executor)
    return task


# The starter kit part the migrated React app starts from (aifp.adapters.kits.PARTS).
KIT = "fastapi-react"
KIT_PART = "frontend"
# What the React app needs beside the design system: the source's API and sign-in, the entry
# point and a first set of routes (frontend-integrate adds every screen to them).
FRONTEND_APP = (
    "The kit's design system is in frontend/ (components, styles, sign-in layout, theme "
    "helpers). Add what is this application's own. (1) frontend/src/api/client.ts: a fetch "
    "wrapper with the base URL import.meta.env.VITE_API_URL ?? '' (same origin), JSON bodies, "
    "the session's credentials, and errors thrown with their status and the source's error "
    "body; then one module per area in frontend/src/api/ with a typed function for every "
    "endpoint in {docs}/app-model.json, with the same paths and payloads. (2) "
    "frontend/src/auth/session.tsx: the signed-in state the source's sign-in scheme gives "
    "({docs}/app-model.json auth_schemes: a bearer token kept in memory, never localStorage, "
    "or the session cookie sent with credentials: 'include'), a SessionProvider, useSession() "
    "and a RequireSession guard that sends anonymous users to the sign-in screen. (3) "
    "frontend/src/main.tsx: applyTheme(storedTheme()) and applyDensity(storedDensity()) from "
    "'@/app/theme', then App inside QueryClientProvider (@tanstack/react-query), BrowserRouter, "
    "ToastProvider (from '@/components') and SessionProvider; it imports, in this order, "
    "'./styles/fonts', './styles/tokens.css', './styles/theme.css', './styles/base.css', "
    "'./styles/components.css', './styles/forms.css', './styles/layout.css', "
    "'./styles/signature.css', './styles/auth.css' and last './styles/style.css' (the UI "
    "style's layer). (4) frontend/src/App.tsx: the routes known so far, a placeholder home at "
    "/. Use the design system's components only (frontend/src/components/README.md)."
)

# A live migration (18 T8) turned the OpenAPI document off "because the source has none". The
# final api_contract and equivalence gates read it, so the run failed with nothing else wrong.
KEEP_OPENAPI = (
    "Keep FastAPI's OpenAPI document published at /openapi.json even though the source has "
    "none: the final checks read the target's routes from it. The /docs and /redoc pages may "
    "be turned off.\n"
)
# What a cut-over checkpoint of an incremental migration runs (15 §10).
CUTOVER_GATES = ("compile", "unit_tests", "backend_start", "equivalence")
# Added to the scaffold of an incremental migration: a module must answer as soon as it is
# written, because its cut-over checkpoint replays its recorded answers before the others exist.
INCREMENTAL_SCAFFOLD = (
    "This is an incremental migration: app/main.py includes, when they exist, the router of "
    "app/auth and of every app/modules/<name>/router.py, discovered when the application "
    "starts (pkgutil), so a module answers as soon as it is written and no later task has to "
    "mount it.\n"
)
SHARED_RULES = (
    "Migration rules (15 §5.7): the source application is under source/ and is read-only; its "
    "behaviour is the specification. Keep every path, method, status code and payload field "
    "name. Business logic goes into app/modules/<module>/service.py, never into route "
    "handlers. Record each decision a mapping rule leaves open in your report's decisions."
)


def build(
    model: dict[str, Any],
    matrix: dict[str, Any],
    keys: dict[str, str],
    *,
    source_stack: str,
    preservation: str = "strict",
    ui: dict[str, Any] | None = None,
    shots: dict[str, dict[str, str]] | None = None,
    cutover: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The migration's task graph (raw, for :func:`aifp.orchestrator.plan.validate`). ``ui`` is
    the person's UI choice (:mod:`aifp.migration.ui`): the source's UI as it is by default.
    ``cutover`` (:func:`aifp.migration.incremental.cutover_order`) makes it an incremental
    migration (15 §10): the modules are migrated one at a time in that order, each followed by
    a cut-over checkpoint that replays its recorded answers, before the final checkpoint."""
    ui = ui_choice.choice(ui)
    gradual = bool(cutover)
    position = {str(e["key"]): n for n, e in enumerate(cutover or [])}
    final_gates = list(FINAL_GATES)
    if ui["mode"] == "same" and shots:
        # The migrated screens measured against the source's (P6 UI slice 4).
        final_gates.append("visual_parity")
    stack = STACK_NAMES.get(source_stack, source_stack)
    error_shape = ERROR_SHAPES.get(source_stack, "the source's error format")
    config = [c["key"] for c in model.get("config") or []]
    modules = list(model.get("modules") or [])

    def req(ids: list[str]) -> list[str]:
        """The requirement keys of the elements that have one."""
        return [keys[i] for i in ids if i in keys]

    entity_ids = [e["id"] for e in model.get("entities") or []]
    policy_ids = [p["id"] for p in model.get("policies") or []]
    auth_ids = [a["id"] for a in model.get("auth_schemes") or []]
    job_ids = [j["id"] for j in model.get("jobs") or []]

    tasks: list[dict[str, Any]] = [
        _task(
            "target-scaffold", "integrator", "scaffold", f"FastAPI scaffold for the {stack} app",
            f"Create the FastAPI application the {stack} application migrates into. "
            "app/main.py with GET /health; app/core/: settings with pydantic-settings using the "
            f"same environment variable names as the source ({', '.join(config[:40]) or 'none'}),"
            " the SQLAlchemy 2 engine and session from DATABASE_URL "
            "(postgresql+psycopg://...), and error handlers that answer every error as the "
            f"source does: {error_shape}"
            f"{' (strict preservation)' if preservation == 'strict' else ''}. requirements.txt "
            "lists every package the migration needs: fastapi, uvicorn, sqlalchemy, alembic, "
            "psycopg[binary], pydantic-settings, bcrypt, httpx, pytest, and what the modules in "
            f"{DOCS}/modules/ will use. alembic.ini and alembic/env.py read DATABASE_URL. "
            "tests/conftest.py gives a test client and a clean database per test. .env.example "
            "lists every setting without real secrets.\n"
            + KEEP_OPENAPI
            + (INCREMENTAL_SCAFFOLD if gradual else "")
            + SHARED_RULES,
            owned=["app/main.py", "app/__init__.py", "app/core/**", "requirements.txt",
                   "pyproject.toml", "alembic.ini", "alembic/env.py", "alembic/script.py.mako",
                   "tests/__init__.py", "tests/conftest.py", ".env.example"],
            depends_on=[], gates=["install", "compile", "backend_start"], priority=100,
        ),
        _task(
            "data-model", "database", "implement_db_migration", "Data model and first migration",
            f"Write the SQLAlchemy 2 models in app/models/ for every entity in {DOCS}/app-model."
            "json (entities): same tables, columns, types, nullability, defaults, keys, unique "
            "constraints, indexes and relations, following each field's mapping rule in "
            f"{DOCS}/compatibility.json (soft deletes, password hashes, decimals). Then the first "
            "Alembic revision in alembic/versions/ from the models. Framework tables the "
            "mapping replaces are not migrated.\n" + SHARED_RULES,
            owned=["app/models/**", "alembic/versions/**"], depends_on=["target-scaffold"],
            gates=["compile", "db_migration"], requirements=req(entity_ids), priority=95,
        ),
        _task(
            "auth", "backend_dev", "implement_backend", "Authentication and authorization",
            "Rebuild authentication in app/auth/ as the source does it "
            f"({DOCS}/app-model.json, auth_schemes and policies): password verification that "
            "accepts the existing hashes (see the password field's mapping rule), sign-in, "
            "sign-out and the session or token scheme, the framework's account endpoints when "
            "the source exposes them, the roles, and one named authorization dependency per "
            "policy with the source's rule. Tests in tests/auth/ cover a seeded source-format "
            "hash logging in and an allow and a deny case per policy; mark each test with "
            "@pytest.mark.req(\"<key>\") of the requirement it proves.\n" + SHARED_RULES,
            owned=["app/auth/**", "tests/auth/**"], depends_on=["data-model"],
            gates=["compile", "unit_tests"], requirements=req(auth_ids + policy_ids),
            complexity="l", priority=90,
        ),
    ]  # fmt: skip
    backend_done = ["auth"]
    cut_over: list[dict[str, Any]] = []
    previous: str | None = None  # the module moved before this one, in an incremental migration
    if gradual:
        modules.sort(key=lambda m: position.get(module_key(m), len(position)))
    for module in modules:
        key = module_key(module)
        ids = [i for i in module["element_ids"] if str(i).startswith("EP-")]
        if not ids:
            continue
        slice_ = f"{DOCS}/modules/{key}.json"
        after_previous = [f"tests-{previous}"] if gradual and previous else []
        tasks.append(
            _task(
                f"migrate-{key}", "migration", "migrate_module", f"Migrate {module['name']}",
                f"Migrate the {module['name']} module ({slice_}): its endpoints as an APIRouter "
                f"in app/modules/{key}/router.py, the request and response models from its "
                "schemas in schemas.py, and the logic in service.py, ported from the source "
                "files each endpoint's provenance names (under source/). Use the auth "
                "dependencies from app/auth/ for the policies; sign-in is checked before the "
                "record is loaded, as in the source. Each use case of the slice must work as in "
                f"the source; the final equivalence gate replays the cases of {DOCS}/"
                f"golden_cases.jsonl whose module is \"{key}\" against this code.\n"
                + SHARED_RULES,
                owned=[f"app/modules/{key}/**"],
                depends_on=["auth", "data-model", *after_previous],
                gates=["compile"], requirements=req(ids),
                complexity="l" if len(ids) > 4 else "m", priority=80,
            )
        )  # fmt: skip
        module_policies = [i for i in module["element_ids"] if str(i).startswith("POL-")]
        module_entities = [i for i in module["element_ids"] if str(i).startswith("ENT-")]
        tasks.append(
            _task(
                f"tests-{key}", "testing", "generate_tests", f"Contract tests for {module['name']}",
                f"Write tests/modules/test_{key}.py from {slice_}: for every endpoint a happy "
                "path, each required field missing, an anonymous call where sign-in is "
                "required, and an allow and a deny case per policy, with the status codes and "
                "body fields of the source. Port the source's own tests of these endpoints "
                f"(under source/) and the cases of {DOCS}/golden_cases.jsonl whose module is "
                f"\"{key}\". Mark each test with @pytest.mark.req(\"<key>\") of the "
                "requirements it proves (the endpoint's, the policy's, the entity's).",
                owned=[f"tests/modules/test_{key}.py"], depends_on=[f"migrate-{key}"],
                gates=["unit_tests"],
                requirements=req(ids + module_policies + module_entities), priority=60,
            )
        )  # fmt: skip
        backend_done.append(f"migrate-{key}")
        if gradual and key in position:
            cut_over.append(
                {"name": f"cutover-{key}", "after": [f"tests-{key}"], "gates": list(CUTOVER_GATES)}
            )
            previous = key
    if job_ids:
        tasks.append(
            _task(
                "jobs", "backend_dev", "implement_backend", "Background jobs",
                "Rebuild the source's background jobs in app/jobs/ "
                f"({DOCS}/app-model.json, jobs): queued work as worker tasks, schedules with the "
                "same timing; enqueue them where the source dispatches them. Tests in "
                "tests/jobs/ run each job once and are marked with its requirement key.\n"
                + SHARED_RULES,
                owned=["app/jobs/**", "tests/jobs/**"], depends_on=["data-model"],
                gates=["compile", "unit_tests"], requirements=req(job_ids), priority=55,
            )
        )  # fmt: skip
        backend_done.append("jobs")
    tasks.append(
        _task(
            "backend-integrate", "integrator", "integrate", "Wire the backend together",
            "Mount every module router, the auth routes and the job wiring in app/main.py; "
            "CORS for the React app; the whole API answers as in the source.\n" + SHARED_RULES,
            owned=["app/main.py"], depends_on=backend_done, gates=["compile", "backend_start"],
            priority=45,
        )
    )  # fmt: skip

    screen_modules = [m for m in modules
                      if any(str(i).startswith("EP-") for i in m["element_ids"])
                      and module_key(m) not in {"health"}]  # fmt: skip
    roles = [str(r.get("name")) for r in model.get("roles") or [] if r.get("name")]
    tasks += [
        # The React app starts from the platform's design system (the starter kit's frontend
        # part, in the project's look: theme, UI style, fonts and logo), copied without a model:
        # the same components, controls and sign-in layout as every application the platform
        # builds. Written by agents from scratch, migrated screens came out in the browser's
        # default controls.
        _task(
            "frontend-scaffold", "frontend_dev", "scaffold", "React design system (starter kit)",
            "The platform copies its starter kit's React design system into frontend/: the "
            "build setup, the components in frontend/src/components, the styles in "
            "frontend/src/styles in the project's look, the sign-in layout in frontend/src/auth "
            "and the theme helpers in frontend/src/app. No model runs.",
            owned=["frontend/**"], depends_on=["target-scaffold"], gates=["install", "compile"],
            priority=70, kit={"key": KIT, "part": KIT_PART, "values": {"roles": roles}},
        ),
        _task(
            "frontend-app", "frontend_dev", "scaffold", "React app: API client and session",
            FRONTEND_APP.format(docs=DOCS),
            owned=["frontend/src/api/**", "frontend/src/auth/session.tsx",
                   "frontend/src/main.tsx", "frontend/src/App.tsx"],
            depends_on=["frontend-scaffold"], gates=["compile", "build"], priority=68,
        ),
        _task(
            "ui-shell", "uiux", "design_ui", "Design system and layout",
            ui_choice.shell_brief(ui, model, [m["name"] for m in screen_modules], shots),
            owned=["frontend/src/components/**", "frontend/src/styles/**",
                   "frontend/src/layout/**"],
            depends_on=["frontend-app"], gates=["compile", "build"], priority=65,
        ),
    ]  # fmt: skip
    screens: list[str] = []
    for module in screen_modules:
        key = module_key(module)
        ids = [i for i in module["element_ids"] if str(i).startswith("EP-")]
        pages = [s for s in model.get("screens") or [] if s["endpoint_id"] in ids]
        statements = "; ".join(u["statement"] for u in module["use_cases"])
        tasks.append(
            _task(
                f"screens-{key}", "frontend_dev", "implement_frontend",
                f"{module['name']} screens",
                f"The React screens for the {module['name']} use cases ({statements}), from "
                f"{DOCS}/modules/{key}.json: the same fields, validation messages and actions "
                "as the source, actions shown only to who may perform them, through the API "
                "client. Screens in frontend/src/pages/" + key + "/. "
                + ui_choice.screen_brief(ui, pages, shots),
                owned=[f"frontend/src/pages/{key}/**"],
                depends_on=["ui-shell", f"migrate-{key}"], gates=["compile", "build"],
                requirements=req(ids + [s["id"] for s in pages]), priority=50,
            )
        )  # fmt: skip
        screens.append(f"screens-{key}")
    tasks.append(
        _task(
            "frontend-integrate", "integrator", "integrate", "Wire the React app together",
            "Routes in frontend/src/App.tsx for every screen, inside the layout shell "
            "(frontend/src/layout/AppShell.tsx), the signed-in ones behind RequireSession "
            "(frontend/src/auth/session.tsx); every navigation entry opens a real screen.",
            owned=["frontend/src/App.tsx"], depends_on=[*screens, "backend-integrate"],
            gates=["compile", "build", "frontend_start", "api_contract"], priority=40,
        )
    )  # fmt: skip
    for n in range(0, len(screens), 3):
        group = screens[n : n + 3]
        keys_ = [s.removeprefix("screens-") for s in group]
        tasks.append(
            _task(
                f"frontend-tests-{n // 3 + 1}", "testing", "generate_tests",
                f"Screen tests: {', '.join(keys_)}",
                "Vitest and Testing Library tests for the "
                + ", ".join(keys_) + " screens: each renders, validates and calls the API.",
                owned=[f"frontend/src/pages/{k}/*.test.tsx" for k in keys_],
                depends_on=group, gates=["unit_tests"], priority=35,
            )
        )  # fmt: skip
    tasks += [
        _task(
            "deployment", "devops", "generate_devops", "Docker files",
            "Dockerfile and docker-compose.yml running the FastAPI app, the React build and "
            "PostgreSQL, with the settings of .env.example.",
            owned=["Dockerfile", "docker-compose.yml"], depends_on=["frontend-integrate"],
            gates=[], priority=30,
        ),
        _task(
            "migration-docs", "documentation", "generate_docs", "Migration notes and README",
            f"README.md for the migrated application, and {DOCS}/notes.md: what was migrated, "
            "every adapted mapping and its known difference, and what a person must decide or "
            f"verify (the manual items of {DOCS}/compatibility.json).",
            owned=["README.md", f"{DOCS}/notes.md"], depends_on=["frontend-integrate"],
            gates=[], priority=25,
        ),
    ]  # fmt: skip
    depended = {d for t in tasks for d in t["depends_on"]}
    leaves = [t["key"] for t in tasks if t["key"] not in depended]
    return {
        "schema_version": 1,
        "tasks": tasks,
        "checkpoints": [*cut_over, {"name": "final", "after": leaves, "gates": final_gates}],
    }
