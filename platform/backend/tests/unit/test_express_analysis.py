"""Static analysis of Express sources (P5 slice 7, 15 §5.2): express-mini against its expected
truth (``platform/fixtures/express-mini/fixture.yaml``, 11 §5), its mapping to FastAPI (15 §7.5),
its golden cases and plan, and the constructs the fixture does not use."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aifp.agents.planner import role_scopes
from aifp.analysis import express
from aifp.analysis.appmodel import use_case
from aifp.analysis.extract import analyse
from aifp.analysis.source import blank_comments, literal, split_top
from aifp.migration import compat, golden, plan
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
TRUTH: dict[str, Any] = yaml.safe_load((FIXTURES / "express-mini" / "fixture.yaml").read_text())


@pytest.fixture(scope="module")
def model() -> dict[str, Any]:
    result = analyse(FIXTURES / "express-mini")
    assert result["stack"] == "express"
    assert {k: result["detected"][0][k] for k in ("language", "version", "package_manager")} == {
        "language": "javascript", "version": "4", "package_manager": "npm"}  # fmt: skip
    found: dict[str, Any] = result["app_model"]
    return found


def label(e: dict[str, Any]) -> str:
    return f"{e['method']} {e['path']}"


def by_label(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {label(e): e for e in model["endpoints"]}


# --- express-mini ------------------------------------------------------------------------------


def test_routes_through_mounted_routers_and_their_middleware(model: dict[str, Any]) -> None:
    assert [label(e) for e in model["endpoints"]] == TRUTH["endpoints"]
    assert len(model["endpoints"]) == TRUTH["endpoints_count"]
    signed_in = [label(e) for e in model["endpoints"] if e["auth"]["required"]]
    assert signed_in == TRUTH["authenticated"]
    assert [label(e) for e in model["endpoints"] if e["roles"]] == TRUTH["admin_only"]
    eps = by_label(model)
    show = eps["GET /api/projects/{id}"]
    assert show["handler"] == "projects.show"
    assert show["auth"]["scheme"] == "AUTH-jwt"
    # Where the route is declared, and the controller function it runs.
    assert show["provenance"]["source_refs"] == ["routes/projects.js:18-19",
                                                 "controllers/projects.js:15-24"]  # fmt: skip
    users = eps["GET /api/admin/users"]
    assert users["handler"] == "closure"
    assert users["authorization"] == ["POL-auth-require-role-admin"]
    assert model["coverage"]["gaps"] == 0
    assert model["coverage"]["unmapped"] == []


def test_responses_are_what_the_handlers_and_middleware_answer(model: dict[str, Any]) -> None:
    eps = by_label(model)
    assert eps["GET /health"]["responses"] == [{"status": 200, "literal": {"status": "ok"}}]
    assert eps["GET /api/projects"]["responses"] == [
        {"status": 200, "shape": "list"},
        {"status": 401, "when": "anonymous", "literal": {"error": "Unauthorized"}},
    ]
    remove = eps["DELETE /api/admin/users/{id}"]["responses"]
    assert {"status": 404, "literal": {"error": "User not found"}, "when": "not_found"} in remove
    assert {"status": 204, "shape": "empty"} in remove
    assert {"status": 403, "when": "denied", "literal": {"error": "Forbidden"}} in remove
    register = eps["POST /api/auth/register"]["responses"]
    assert {"status": 409, "literal": {"error": "Email already registered"}} in register
    assert {"status": 201} in register
    assert {"status": 422, "when": "invalid"} in register  # the validate middleware's status
    assert eps["GET /login"]["responses"] == [
        {"status": 200, "shape": "html", "view": "login", "title": "Log in"}
    ]


def test_express_validator_chains_become_schemas(model: dict[str, Any]) -> None:
    schemas = {s["name"]: s["json_schema"] for s in model["schemas"]}
    assert list(schemas) == TRUTH["schemas"]
    assert schemas["registerRules"]["properties"]["email"] == {
        "type": "string", "format": "email", "x-sanitizers": ["normalizeEmail"]}  # fmt: skip
    assert schemas["registerRules"]["properties"]["name"] == {
        "x-sanitizers": ["trim"], "minLength": 1, "maxLength": 80}  # fmt: skip
    assert schemas["projectRules"] == {
        "type": "object",
        "properties": {
            "name": {"type": "string", "x-sanitizers": ["trim"], "minLength": 1, "maxLength": 120},
            "budget": {"type": ["number", "null"]},
        },
        "required": ["name"],
    }
    # isIn(STATUSES) reads the array the file declares.
    create = schemas["tasks.create.body"]
    assert create["properties"]["status"] == {"enum": ["todo", "doing", "done"]}
    assert create["properties"]["priority"] == {"type": "integer", "minimum": 0, "maximum": 5}
    assert create["required"] == ["title"]
    # One schema per rules variable, shared by the routes that use it.
    eps = by_label(model)
    assert eps["POST /api/projects"]["request"]["schema_ref"] == eps["PUT /api/projects/{id}"][
        "request"]["schema_ref"] == "SCH-project-rules"  # fmt: skip


def test_knex_migrations_are_the_entities(model: dict[str, Any]) -> None:
    assert [e["name"] for e in model["entities"]] == TRUTH["entities"]
    assert [t["table"] for t in model["framework_tables"]] == TRUTH["framework_tables"]
    user, project, task = model["entities"]
    fields = {f["name"]: f for f in user["fields"]}
    assert fields["email"] == {"name": "email", "nullable": False, "type": "string",
                               "max_length": 191, "unique": True}  # fmt: skip
    assert fields["password_hash"]["semantic"] == "password_hash"
    assert fields["role"]["enum"] == ["member", "admin"]
    assert fields["role"]["default"] == "member"
    assert fields["created_at"] == {"name": "created_at", "type": "datetime", "nullable": False,
                                    "default": "now"}  # fmt: skip
    pfields = {f["name"]: f for f in project["fields"]}
    assert pfields["budget"] == {
        "name": "budget",
        "nullable": True,
        "type": "decimal",
        "precision": 10,
        "scale": 2,
    }  # Knex: nullable by default
    assert pfields["owner_id"]["references"] == {
        "table": "users",
        "column": "id",
        "on_delete": "cascade",
        "entity": "ENT-user",
    }
    assert project["constraints"] == [{"kind": "unique", "fields": ["owner_id", "name"]}]
    assert {"name": "owner", "kind": "many_to_one", "target": "ENT-user", "fk": "owner_id",
            "on_delete": "cascade"} in project["relations"]  # fmt: skip
    assert {"name": "projects", "kind": "one_to_many", "target": "ENT-project",
            "fk": "owner_id"} in user["relations"]  # fmt: skip
    # The later migration adds priority and drops meta; references('projects.id') is read too.
    tfields = {f["name"]: f for f in task["fields"]}
    assert "meta" not in tfields
    assert tfields["priority"] == {"name": "priority", "nullable": False, "type": "integer",
                                   "default": 0}  # fmt: skip
    assert tfields["project_id"]["references"]["table"] == "projects"
    assert task["indexes"] == [{"fields": ["project_id", "status"]}]


def test_auth_policies_jobs_config_and_screens(model: dict[str, Any]) -> None:
    [jwt] = model["auth_schemes"]
    assert jwt["kind"] == "bearer_jwt"
    assert jwt["token"] == {"algorithm": "HS256", "claims": ["sub", "role"],
                            "secret_env": "JWT_SECRET", "expires_in": "1h"}  # fmt: skip
    assert jwt["password_hash"] == {"algorithm": TRUTH["password_hash"], "prefix": "$2a$",
                                    "cost": 10, "library": "bcryptjs"}  # fmt: skip
    [policy] = model["policies"]
    assert policy["action"] == "requireRole"
    assert policy["roles"] == ["admin"]
    assert policy["rule"] == "!req.user || req.user.role !== role"
    assert [r["name"] for r in model["roles"]] == ["admin"]
    assert [(j["name"], j["trigger"], j["cron"]) for j in model["jobs"]] == [
        ("purgeDoneTasks", "schedule", "0 3 * * *")]  # fmt: skip
    config = {c["key"]: c for c in model["config"]}
    assert config["JWT_SECRET"] == {"key": "JWT_SECRET", "secret": True,
                                    "source_ref": ".env.example:4"}  # fmt: skip
    assert config["PORT"]["default"] == "3000"
    assert [s["view"] for s in model["screens"]] == TRUTH["screens"]
    login = next(s for s in model["screens"] if s["view"] == "login")
    assert login["name"] == "Log in"  # the title the route renders the page with
    assert [(f["name"], f["label"]) for f in login["fields"]] == [
        ("email", "Email address"), ("password", "Password")]  # fmt: skip
    assert login["actions"] == [{"label": "Log in", "method": "POST",
                                 "target": "/api/auth/login"}]  # fmt: skip
    [layout] = model["layouts"]
    assert layout["template"] == "views/partials/header.ejs"
    assert [n["label"] for n in layout["navigation"]] == ["Task board", "Projects", "Log in"]


def test_use_cases_name_modules_and_actors(model: dict[str, Any]) -> None:
    modules = {m["name"]: {u["statement"]: u["actor"] for u in m["use_cases"]}
               for m in model["modules"]}  # fmt: skip
    assert modules["Tasks"]["Create a task on a project"] == "signed-in user"
    assert modules["Admin"] == {"List users": "admin", "Delete a user": "admin"}
    assert modules["Accounts"]["Register"] == "anyone"


def test_the_catalogue_classifies_everything(model: dict[str, Any]) -> None:
    matrix = compat.classify(model, "express")
    assert matrix is not None
    assert matrix["pair"] == "express->fastapi"
    assert matrix["summary"]["complete"] is True
    rows = {r["name"]: r for r in matrix["rows"]}
    assert rows["GET /health"]["rule_id"] == "EX-EP-CLOSURE"
    assert rows["GET /api/projects"]["rule_id"] == "EX-EP-ROUTE"
    assert rows["GET /api/projects/{id}"]["rule_id"] == "EX-EP-PARAM"
    assert (rows["User.password_hash"]["rule_id"], rows["User.password_hash"]["risk"]) == (
        "EX-FLD-PASSWORD", "high")  # fmt: skip
    assert rows["Project.budget"]["rule_id"] == "EX-FLD-DECIMAL"
    assert rows["AUTH-jwt"]["rule_id"] == "EX-AUTH-JWT"
    assert rows["purgeDoneTasks"]["rule_id"] == "EX-JOB-CRON"
    assert rows["knex_migrations"]["rule_id"] == "EX-FW-KNEX"
    assert rows["User"]["rule_id"] == "EX-ENT-KNEX"
    assert {r["mapping_status"] for r in matrix["rows"]} <= {"direct", "adapted"}


def test_golden_cases_expect_the_applications_own_bodies(model: dict[str, Any]) -> None:
    cases = {c["case_id"]: c for c in golden.cases(model)}
    anonymous = cases["GC-projects-create-anonymous"]
    assert anonymous["expected"] == {"status": 401, "body": {"error": "Unauthorized"}}
    assert anonymous["request"]["json"] == {"name": "Golden case"}  # names as written
    assert cases["GC-get-health-literal"]["expected"] == {"status": 200, "body": {"status": "ok"}}
    # Express matches paths without regard to case, as ASP.NET Core does.
    assert cases["GC-projects-list-route"]["expected"] == {"route": True, "ignore_case": True}
    assert not any(c["request"]["path"] in {"/", "/login"} for c in cases.values())  # pages


def test_the_plan_validates_with_express_error_shapes(model: dict[str, Any]) -> None:
    matrix = compat.classify(model, "express")
    assert matrix is not None
    specs = plan.requirements(model, matrix)
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(specs, 1)}
    raw = plan.build(model, matrix, keys, source_stack="express")
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    claimed = {k for t in validated.tasks for k in t.requirements}
    assert set(keys.values()) <= claimed
    tasks = {t.key: t for t in validated.tasks}
    assert {"migrate-tasks", "migrate-projects", "migrate-accounts"} <= set(tasks)
    # The migration keeps the application's own error bodies, not Laravel's or ASP.NET's.
    assert any("the application's own bodies" in t.spec for t in validated.tasks)


# --- constructs the fixture does not use -------------------------------------------------------


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_esm_typescript_use_order_wrappers_and_gaps(tmp_path: Path) -> None:
    root = write(tmp_path, {
        "package.json": '{"dependencies": {"express": "^5.0.0", "sequelize": "^6"},'
                        ' "devDependencies": {"typescript": "^5"}}',
        "src/app.ts": (
            "import express from 'express';\n"
            "import { orders } from './orders';\n"
            "import { requireUser } from './guard';\n"
            "const app = express();\n"
            "app.set('view engine', 'pug');\n"
            "app.get('/open', (req, res) => res.json({ ok: true }));\n"
            "app.use(requireUser);\n"
            "app.get('/closed/:id(\\\\d+)', (req, res) => { res.render('closed') });\n"
            "app.use(`/api/v1/orders`, orders);\n"
            "app.get('/maybe/:id?', (req, res) => res.sendStatus(200));\n"
            "app.all('/any', (req, res) => res.send('x'));\n"
            "setInterval(() => {}, 1000);\n"
            "export default app;\n"
        ),
        "src/guard.ts": (
            "import { Request, Response, NextFunction } from 'express';\n"
            "export function requireUser(req: Request, res: Response, next: NextFunction) {\n"
            "  if (!req.headers.authorization) { return res.sendStatus(401); }\n"
            "  next();\n"
            "}\n"
        ),
        "src/orders.ts": (
            "import { Router } from 'express';\n"
            "const wrap = (fn: any) => fn;\n"
            "export const orders = Router();\n"
            "orders.get('/', wrap(async (req: any, res: any) => { res.status(200).json([]) }));\n"
            "orders.post('/', (req, res) => res.status(201).end());\n"
        ),
        "src/unused.ts": (
            "import express from 'express';\n"
            "const lost = express.Router();\n"
            "lost.get('/nowhere', (req, res) => res.json({}));\n"
        ),
    })  # fmt: skip
    detected = express.detect(root)
    assert detected is not None
    assert (detected["language"], detected["version"]) == ("typescript", "5")
    model = express.extract(root)
    eps = by_label(model)
    assert list(eps) == ["GET /open", "GET /closed/{id:int}", "GET /api/v1/orders",
                         "POST /api/v1/orders", "GET /maybe/{id}"]  # fmt: skip
    # use(requireUser) guards what is registered after it, not before.
    assert eps["GET /open"]["auth"]["required"] is False
    assert eps["GET /closed/{id:int}"]["auth"]["required"] is True
    assert eps["GET /api/v1/orders"]["auth"]["required"] is True
    # A wrapped handler is read through its wrapper.
    assert eps["GET /api/v1/orders"]["responses"][0] == {"status": 200, "literal": []}
    assert {"status": 201, "shape": "empty"} in eps["POST /api/v1/orders"]["responses"]
    reasons = [g["reason"] for g in model["known_gaps"]]
    assert any("sequelize" in r for r in reasons)
    assert any("parameter id is optional" in r for r in reasons)
    assert any("every method (all)" in r for r in reasons)
    assert any("setInterval" in r for r in reasons)
    assert any("pug templates are not read" in r for r in reasons)
    assert any("router lost (never mounted)" in u for u in model["coverage"]["unmapped"])


def test_unrouted_controller_functions_are_unmapped(tmp_path: Path) -> None:
    root = write(tmp_path, {
        "package.json": '{"dependencies": {"express": "4.19.2"}}',
        "app.js": (
            "const express = require('express');\n"
            "const { body, validationResult } = require('express-validator');\n"
            "const users = require('./users');\n"
            "const app = express();\n"
            "app.post('/users', body('email').isEmail().custom(v => v), users.create);\n"
            "module.exports = app;\n"
        ),
        "users.js": (
            "exports.create = function (req, res) { res.status(201).json({ id: 1 }); };\n"
            "exports.archive = function (req, res) { res.sendStatus(204); };\n"
        ),
    })  # fmt: skip
    model = express.extract(root)
    [endpoint] = model["endpoints"]
    assert endpoint["handler"] == "users.create"
    [schema] = model["schemas"]
    assert schema["json_schema"]["properties"]["email"]["x-rules"] == ["custom(v => v)"]
    assert model["coverage"]["unmapped"] == ["users.js:2 users.archive (no route)"]
    # The chain is never checked: no step reads validationResult.
    assert any("validationResult" in g["reason"] for g in model["known_gaps"])


def test_nest_and_non_express_projects_are_not_express(tmp_path: Path) -> None:
    write(tmp_path / "nest", {"package.json": '{"dependencies": {"express": "4", '
                                              '"@nestjs/core": "10"}}'})  # fmt: skip
    write(tmp_path / "react", {"package.json": '{"dependencies": {"react": "18"}}'})
    assert express.detect(tmp_path / "nest") is None
    assert express.detect(tmp_path / "react") is None


def test_javascript_strings_and_values() -> None:
    text = "const u = `http://x/${id}`; // a comment\nconst v = `plain`;"
    assert "a comment" not in blank_comments(text, hash_comments=False)
    assert "http://x/" in blank_comments(text, hash_comments=False)  # not a comment
    assert literal("`plain`") == "plain"
    assert literal("`a ${b}`") is None
    assert split_top("a, `b, c`, d") == ["a", "`b, c`", "d"]
    assert express.js_value("{ error: 'Nope', count: 2, ok: true, tags: ['a'] }") == {
        "error": "Nope", "count": 2, "ok": True, "tags": ["a"]}  # fmt: skip
    assert express.js_value("{ id: user.id }") is express._NOT


def test_a_plain_prefix_is_not_a_parent_record() -> None:
    assert use_case({"method": "GET", "path": "/api/admin/users", "handler": "closure"}) == (
        "List users"
    )
    assert use_case({"method": "DELETE", "path": "/api/admin/users/{id}", "handler": None}) == (
        "Delete a user"
    )
