"""The Flask adapter (P5 slice 11): a Flask application run as a migration's source."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from aifp.adapters import detect
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.flask import FlaskAdapter, requirements
from aifp.analysis import introspection

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def test_detects_flask_and_leaves_fastapi_to_its_adapter(tmp_path: Path) -> None:
    assert isinstance(detect(FIXTURES / "flask-mini"), FlaskAdapter)
    assert "flask" in requirements(FIXTURES / "flask-mini")
    both = tmp_path / "both"
    both.mkdir()
    (both / "requirements.txt").write_text("fastapi==0.115\nflask-cors\n", encoding="utf-8")
    assert isinstance(detect(both), FastAPIAdapter)  # flask-cors is not flask
    pyproject = tmp_path / "pyproject"
    pyproject.mkdir()
    (pyproject / "pyproject.toml").write_text(
        '[project]\ndependencies = ["Flask>=2.3", "gunicorn"]\n', encoding="utf-8"
    )
    assert isinstance(detect(pyproject), FlaskAdapter)


def test_commands_migrations_and_database() -> None:
    adapter = FlaskAdapter()
    root = FIXTURES / "flask-mini"
    assert adapter.install_cmd(root) == [
        "python",
        "-m",
        "pip",
        "install",
        "--no-input",
        "-r",
        "requirements.txt",
    ]
    assert adapter.prod_cmd(8123) == [
        "python",
        "-m",
        "flask",
        "run",
        "--host",
        "127.0.0.1",
        "--port",
        "8123",
        "--no-reload",
        "--no-debugger",
    ]
    assert adapter.service_env(8123, "prod") == {"FLASK_DEBUG": "0"}
    plan = adapter.migration(root)
    assert plan is not None
    assert (plan.up, plan.tool, plan.sqlite) == (
        ["python", "-m", "flask", "db", "upgrade"],
        "flask-migrate",
        False,
    )
    assert adapter.database_env("postgresql://u:p@db:5432/x") == {
        "DATABASE_URL": "postgresql+psycopg://u:p@db:5432/x",
        "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://u:p@db:5432/x",
    }
    argv = adapter.introspect_cmd(".aifp-routes-x.json")
    assert argv[:2] == ["python", "-c"]
    assert len(argv[2]) < 8192  # the sandbox-runner's argument limit


APP = """from flask import Blueprint, Flask, jsonify

app = Flask(__name__)
api = Blueprint("api", __name__, url_prefix="/api")


@api.route("/items/<int:item_id>", methods=["GET", "DELETE"])
def item(item_id):
    return jsonify(id=item_id)


@app.route("/health")
def health():
    return "ok"


app.register_blueprint(api)
"""


def test_the_route_lister_reads_the_url_map_of_the_application_flask_finds(
    tmp_path: Path,
) -> None:
    pytest.importorskip("flask")
    (tmp_path / "wsgi.py").write_text(APP, encoding="utf-8")
    argv = FlaskAdapter().introspect_cmd("routes.json")
    done = subprocess.run(
        [sys.executable, *argv[1:]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": "", "SYSTEMROOT": "C:\\Windows"},
    )
    assert done.returncode == 0, done.stderr
    raw = (tmp_path / "routes.json").read_text("utf-8")
    assert sorted((r["method"], r["uri"], r["name"]) for r in json.loads(raw)) == [
        ("DELETE|GET", "/api/items/{item_id}", "api.item"),
        ("GET", "/health", "health"),
    ]  # static is left out, HEAD and OPTIONS too
    routes = introspection.listed_routes(raw)
    assert {
        "methods": ["DELETE", "GET"],
        "path": "/api/items/{item_id}",
        "name": "api.item",
        "action": "api.item",
    } in routes
