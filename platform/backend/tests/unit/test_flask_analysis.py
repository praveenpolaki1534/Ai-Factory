"""Static analysis of Flask sources (P5 slice 8, 15 §5.2): flask-mini against its expected truth
(``platform/fixtures/flask-mini/fixture.yaml``, 11 §5), its mapping to FastAPI (15 §7.5), its
golden cases and plan, and the constructs the fixture does not use."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aifp.agents.planner import role_scopes
from aifp.analysis import flaskapp, views
from aifp.analysis.extract import analyse
from aifp.migration import compat, golden, plan
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
TRUTH: dict[str, Any] = yaml.safe_load((FIXTURES / "flask-mini" / "fixture.yaml").read_text())


@pytest.fixture(scope="module")
def model() -> dict[str, Any]:
    result = analyse(FIXTURES / "flask-mini")
    assert result["stack"] == "flask"
    detected = result["detected"][0]
    assert (detected["language"], detected["version"], detected["package_manager"]) == (
        "python",
        "3",
        "pip",
    )
    found: dict[str, Any] = result["app_model"]
    return found


def label(e: dict[str, Any]) -> str:
    return f"{e['method']} {e['path']}"


def by_label(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {label(e): e for e in model["endpoints"]}


# --- flask-mini --------------------------------------------------------------------------------


def test_routes_through_the_factory_and_blueprints(model: dict[str, Any]) -> None:
    assert [label(e) for e in model["endpoints"]] == TRUTH["endpoints"]
    assert len(model["endpoints"]) == TRUTH["endpoints_count"]
    assert [label(e) for e in model["endpoints"] if e["auth"]["required"]] == TRUTH["authenticated"]
    assert [label(e) for e in model["endpoints"] if e["roles"]] == TRUTH["admin_only"]
    eps = by_label(model)
    create = eps["POST /api/books"]
    assert (create["name"], create["handler"]) == ("api.create_book", "books.create_book")
    assert create["auth"]["scheme"] == "AUTH-session"
    assert create["authorization"] == ["POL-admin-required"]
    # Where the route is declared, and the view it runs.
    assert create["provenance"]["source_refs"] == [
        "library/api/books.py:23",
        "library/api/books.py:26-31",
    ]
    # register_blueprint(auth_bp, url_prefix='/auth') gives the blueprint its prefix.
    assert eps["GET /auth/logout"]["name"] == "auth.logout"
    assert model["coverage"]["gaps"] == 0
    assert model["coverage"]["unmapped"] == []


def test_responses_and_the_error_handlers_bodies(model: dict[str, Any]) -> None:
    eps = by_label(model)
    assert eps["GET /health"]["responses"] == [{"status": 200, "literal": {"status": "ok"}}]
    get = eps["GET /api/books/{book_id:int}"]["responses"]
    # get_or_404 answers with the body of @app.errorhandler(404); <int:...> refuses other types.
    assert {"status": 404, "when": "not_found", "literal": {"error": "Not found"}} in get
    assert {"status": 404, "when": "constraint"} in get
    create = eps["POST /api/books"]["responses"]
    assert {"status": 201} in create
    assert {"status": 422, "when": "invalid"} in create  # @app.errorhandler(ValidationError)
    assert {"status": 401, "literal": {"error": "Login required"}, "when": "anonymous"} in create
    assert {"status": 403, "when": "denied", "literal": {"error": "Forbidden"}} in create
    assert {"status": 204, "shape": "empty"} in eps["DELETE /api/books/{book_id:int}"]["responses"]
    assert eps["GET /api/loans"]["responses"][0] == {"status": 200, "shape": "list"}
    borrow = eps["POST /api/books/{book_id:int}/loans"]["responses"]
    assert {"status": 409, "literal": {"error": "No copies left"}} in borrow
    # One view for GET and POST: each method gets what its branch of request.method answers.
    assert eps["GET /auth/login"]["responses"] == [
        {"status": 200, "shape": "html", "view": "auth/login.html", "title": "Log in"}
    ]
    login = eps["POST /auth/login"]["responses"]
    assert {"status": 302, "shape": "redirect"} in login
    assert all(r["status"] != 200 for r in login)


def test_marshmallow_schemas(model: dict[str, Any]) -> None:
    schemas = {s["name"]: s["json_schema"] for s in model["schemas"]}
    assert list(schemas) == TRUTH["schemas"]
    book = schemas["BookSchema"]
    assert "id" not in book["properties"]  # dump_only
    assert book["properties"]["isbn"] == {"type": "string", "minLength": 13, "maxLength": 13}
    assert book["properties"]["copies"] == {"type": "integer", "minimum": 0, "maximum": 100}
    assert book["properties"]["price"] == {"type": ["number", "null"]}
    assert book["properties"]["genre"]["enum"] == ["fiction", "non_fiction", "children"]
    assert book["required"] == ["title", "author"]
    assert "required" not in schemas["BookSchema.partial"]  # load(..., partial=True)
    assert schemas["UserSchema"]["properties"]["password"] == {"type": "string", "minLength": 8}
    eps = by_label(model)
    assert eps["PUT /api/books/{book_id:int}"]["request"]["schema_ref"] == "SCH-book-schema-partial"


def test_models_are_the_entities(model: dict[str, Any]) -> None:
    assert [e["name"] for e in model["entities"]] == TRUTH["entities"]
    assert [e["table"] for e in model["entities"]] == TRUTH["tables"]  # Loan: Flask-SQLAlchemy's
    assert [t["table"] for t in model["framework_tables"]] == TRUTH["framework_tables"]
    user, book, loan = model["entities"]
    fields = {f["name"]: f for f in user["fields"]}
    assert fields["email"] == {
        "name": "email",
        "type": "string",
        "max_length": 120,
        "nullable": False,
        "unique": True,
        "indexed": True,
    }
    assert fields["password_hash"]["semantic"] == "password_hash"
    assert fields["created_at"]["default"] == "now"
    assert fields["is_admin"]["default"] is False
    bfields = {f["name"]: f for f in book["fields"]}
    assert (bfields["price"]["precision"], bfields["price"]["scale"]) == (8, 2)
    assert bfields["price"]["nullable"] is True  # SQLAlchemy columns are nullable by default
    assert bfields["genre"]["enum"] == ["fiction", "non_fiction", "children"]
    lfields = {f["name"]: f for f in loan["fields"]}
    assert lfields["book_id"]["references"] == {
        "table": "books",
        "column": "id",
        "on_delete": "cascade",
        "entity": "ENT-book",
    }
    assert lfields["due_on"]["type"] == "date"
    # relationship('Loan', backref='user') on both sides.
    assert {"name": "loans", "kind": "one_to_many", "target": "ENT-loan", "fk": "user_id"} in user[
        "relations"
    ]
    assert {"name": "user", "kind": "many_to_one", "target": "ENT-user", "fk": "user_id"} in loan[
        "relations"
    ]
    # The Alembic revision that creates each table is part of its provenance.
    assert any(r.startswith("migrations/versions/") for r in book["provenance"]["source_refs"])


def test_auth_policy_jobs_config_and_screens(model: dict[str, Any]) -> None:
    [session] = model["auth_schemes"]
    assert session["kind"] == "session"
    assert session["password_hash"] == {
        "algorithm": "scrypt",
        "format": "werkzeug",
        "method": TRUTH["password_hash"],
    }
    [policy] = model["policies"]
    assert policy["action"] == "admin_required"
    assert policy["roles"] == ["admin"]  # from current_user.is_admin
    assert [j["name"] for j in model["jobs"]] == TRUTH["jobs"]
    assert model["jobs"][0]["trigger"] == "command"
    config = {c["key"]: c for c in model["config"]}
    assert config["SECRET_KEY"] == {
        "key": "SECRET_KEY",
        "secret": True,
        "source_ref": ".env.example:2",
    }
    assert config["LOAN_DAYS"]["default"] == "14"
    assert sorted(s["view"] for s in model["screens"]) == TRUTH["screens"]
    login = next(s for s in model["screens"] if s["view"] == "auth/login.html")
    assert [f["label"] for f in login["fields"]] == ["Email", "Password", "Remember me"]
    assert login["actions"] == [{"label": "Log in", "method": "POST", "target": "route:auth.login"}]
    [layout] = model["layouts"]
    assert layout["title"] == "Library"
    assert layout["signed_in_parts"] is True
    assert [n["target"] for n in layout["navigation"]] == [
        "route:main.index",
        "route:main.index",
        "route:auth.logout",
        "route:auth.login",
    ]


def test_use_cases(model: dict[str, Any]) -> None:
    modules = {
        m["name"]: {u["statement"]: u["actor"] for u in m["use_cases"]} for m in model["modules"]
    }
    assert modules["Books"]["Delete a book"] == "admin"
    assert modules["Loans"] == {
        "Create a loan on a book": "signed-in user",
        "List loans": "signed-in user",
        "Return loan": "signed-in user",
    }


def test_the_catalogue_classifies_everything(model: dict[str, Any]) -> None:
    matrix = compat.classify(model, "flask")
    assert matrix is not None
    assert matrix["pair"] == "flask->fastapi"
    assert matrix["summary"]["complete"] is True
    rows = {r["name"]: r for r in matrix["rows"]}
    assert rows["GET /api/books/{book_id:int}"]["rule_id"] == "FL-EP-CONVERTER"
    assert rows["GET /api/books"]["rule_id"] == "FL-EP-VIEW"
    assert rows["User.password_hash"]["rule_id"] == "FL-FLD-PASSWORD"
    assert rows["User"]["rule_id"] == "FL-ENT-MODEL"
    assert rows["AUTH-session"]["rule_id"] == "FL-AUTH-SESSION"
    assert rows["send-reminders"]["rule_id"] == "FL-JOB-COMMAND"
    assert rows["alembic_version"]["rule_id"] == "FL-FW-ALEMBIC"
    assert {r["mapping_status"] for r in matrix["rows"]} <= {"direct", "adapted"}


def test_golden_cases_and_plan(model: dict[str, Any]) -> None:
    cases = {c["case_id"]: c for c in golden.cases(model)}
    assert cases["GC-api-get-book-missing"]["expected"] == {
        "status": 404,
        "body": {"error": "Not found"},
    }
    assert cases["GC-api-create-book-anonymous"]["expected"] == {
        "status": 401,
        "body": {"error": "Login required"},
    }
    assert cases["GC-api-get-book-constraint"]["request"]["path"] == "/api/books/not-a-number"
    # Flask's routing is case-sensitive.
    assert cases["GC-api-list-books-route"]["expected"] == {"route": True}
    matrix = compat.classify(model, "flask")
    assert matrix is not None
    specs = plan.requirements(model, matrix)
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(specs, 1)}
    raw = plan.build(model, matrix, keys, source_stack="flask")
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    assert set(keys.values()) <= {k for t in validated.tasks for k in t.requirements}
    assert any("the bodies its error handlers return" in t.spec for t in validated.tasks)


# --- constructs the fixture does not use -------------------------------------------------------


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_module_level_app_decorator_order_hooks_and_gaps(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "pyproject.toml": '[project]\ndependencies = ["flask>=2.3", "flask-login", "peewee"]\n',
            "app.py": (
                "from flask import Flask, Blueprint, abort, request\n"
                "from flask_login import login_required\n"
                "from sqlalchemy.orm import Mapped, mapped_column, DeclarativeBase\n"
                "app = Flask(__name__)\n"
                "admin = Blueprint('admin', __name__, url_prefix='/admin')\n"
                "orphan = Blueprint('orphan', __name__)\n"
                "@admin.before_request\n"
                "def guard():\n"
                "    if not request.headers.get('X-User'):\n"
                "        abort(401)\n"
                "@admin.get('/stats')\n"
                "def stats():\n"
                "    return {'users': 0}\n"
                "@login_required\n"
                "@app.route('/open')\n"
                "def opened():\n"
                "    return {'ok': True}\n"
                "@app.route('/files/<path:name>')\n"
                "def files(name):\n"
                "    return '', 204\n"
                "@app.post('/items/<uuid:item_id>')\n"
                "def make(item_id):\n"
                "    return {'id': str(item_id)}, 201\n"
                "@orphan.route('/lost')\n"
                "def lost():\n"
                "    return {}\n"
                "app.register_blueprint(admin)\n"
                "class Base(DeclarativeBase):\n"
                "    pass\n"
                "class Note(Base):\n"
                "    __tablename__ = 'notes'\n"
                "    id: Mapped[int] = mapped_column(primary_key=True)\n"
                "    body: Mapped[str | None]\n"
            ),
        },
    )
    detected = flaskapp.detect(root)
    assert detected is not None
    assert detected["version"] == "2"
    model = flaskapp.extract(root)
    eps = by_label(model)
    assert list(eps) == [
        "GET /admin/stats",
        "GET /open",
        "GET /files/{name}",
        "POST /items/{item_id:uuid}",
    ]
    # A before_request hook that aborts with 401 guards the blueprint's routes.
    assert eps["GET /admin/stats"]["auth"]["required"] is True
    # login_required above the route decorator guards nothing.
    assert eps["GET /open"]["auth"]["required"] is False
    reasons = [g["reason"] for g in model["known_gaps"]]
    assert any("is above the route decorator of opened" in r for r in reasons)
    assert any("parameter name takes a whole path" in r for r in reasons)
    assert any("peewee" in r for r in reasons)
    assert any("blueprint orphan (never registered)" in u for u in model["coverage"]["unmapped"])
    [note] = model["entities"]
    fields = {f["name"]: f for f in note["fields"]}
    assert fields["id"]["pk"] is True
    assert (fields["body"]["type"], fields["body"]["nullable"]) == ("string", True)


def test_not_flask_and_jinja_templates(tmp_path: Path) -> None:
    write(tmp_path / "django", {"requirements.txt": "Django==5.0\n"})
    assert flaskapp.detect(tmp_path / "django") is None
    read = views.read(
        '{% extends "layout.html" %}{% block title %}Sign up{% endblock %}'
        '{# a comment <a href="/x">x</a> #}<a href="{{ url_for(\'auth.login\') }}">Log in</a>'
        "<link href=\"{{ url_for('static', filename='a.css') }}\">",
        dialect="jinja",
    )
    assert (read["title"], read["extends"]) == ("Sign up", "layout.html")
    assert read["links"] == [{"label": "Log in", "target": "route:auth.login"}]
