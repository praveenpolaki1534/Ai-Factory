"""Flask adapter (08 §E3, P5 slice 11): a Flask application imported as a migration's source.

- detect: ``flask`` among the requirements (``requirements*.txt`` or ``pyproject.toml``), and
  not FastAPI, which has its own adapter;
- install: ``pip install -r requirements.txt`` (in an isolated sandbox with the egress proxy);
- compile: ``python -m compileall`` over the project, environments left out;
- tests: ``pytest`` with a JUnit report, as for FastAPI;
- start: ``flask run`` on 127.0.0.1 without the reloader. The application is found as the
  ``flask`` command finds it (``FLASK_APP`` from the project's example settings, else
  ``wsgi.py`` or ``app.py``): a source declares no WSGI server the platform could rely on, and
  recording its answers needs no more than this;
- migrations: Flask-Migrate (``migrations/alembic.ini``) with ``flask db upgrade``, on the
  sandbox's PostgreSQL;
- database: ``DATABASE_URL`` (and ``SQLALCHEMY_DATABASE_URI``) as ``postgresql+psycopg://``;
- route listing (15 §5.2): ``app.url_map`` as the loaded application has it, in the listing
  format the coverage check reads, by a script passed to ``python -c`` (nothing is written
  into the project).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand

SUITE_DIRS: dict[str, str] = {"api": "tests/api", "integration": "tests/integration"}
_REQUIREMENT = re.compile(r"^\s*([A-Za-z][\w.\-]*)")
# The routes of the application the `flask` command loads, as [{method, uri, name, action}].
ROUTE_LISTER = """
import json, re, sys
from flask.cli import ScriptInfo
app = ScriptInfo().load_app()
routes = []
for rule in app.url_map.iter_rules():
    if rule.endpoint == "static":
        continue
    methods = sorted(m for m in rule.methods or () if m not in {"HEAD", "OPTIONS"})
    uri = re.sub(r"<(?:[^:<>]+:)?([^<>]+)>", r"{\\1}", rule.rule)
    routes.append({"method": "|".join(methods), "uri": uri, "name": rule.endpoint,
                   "action": rule.endpoint})
with open(sys.argv[-1], "w", encoding="utf-8") as out:
    json.dump(routes, out)
""".strip()


def requirements(root: Path) -> set[str]:
    """The package names a project's requirements files or ``pyproject.toml`` declare."""
    names: set[str] = set()
    for path in sorted(root.glob("requirements*.txt")):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            m = _REQUIREMENT.match(line.split("#", 1)[0])
            if m:
                names.add(m.group(1).lower().replace("_", "-"))
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        for line in (data.get("project") or {}).get("dependencies") or []:
            m = _REQUIREMENT.match(str(line))
            if m:
                names.add(m.group(1).lower().replace("_", "-"))
    return names


class FlaskAdapter:
    key = "flask"
    kind = "backend"
    image = "python312"
    health_path = "/health"
    exec_commands = frozenset({"python", "python3", "pytest", "flask", "alembic"})
    build_dir = "dist"
    egress_profile = "pypi"
    introspection_tool = "flask url_map"

    def detect(self, root: Path) -> bool:
        names = requirements(root)
        return "flask" in names and "fastapi" not in names

    def install_cmd(self, root: Path) -> list[str] | None:
        if not (root / "requirements.txt").is_file():
            return None
        return ["python", "-m", "pip", "install", "--no-input", "-r", "requirements.txt"]

    def compile_cmd(self) -> list[str]:
        return ["python", "-m", "compileall", "-q", "-x", r"(^|/)(\.?venv|node_modules)/", "."]

    def build_cmd(self) -> list[str] | None:
        return None

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        base = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        if scope in SUITE_DIRS:
            target = [SUITE_DIRS[scope]]
        else:
            target = ["tests", *(f"--ignore={d}" for d in SUITE_DIRS.values())]
        argv = [*base, f"--junitxml={report_path}", *target]
        return TestCommand(argv=argv, framework="pytest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        directory = SUITE_DIRS.get(scope, "tests")
        return (root / directory).is_dir()

    def dev_cmd(self, port: int) -> list[str]:
        return ["python", "-m", "flask", "run", "--host", "127.0.0.1", "--port", str(port),
                "--no-reload"]  # fmt: skip

    def prod_cmd(self, port: int) -> list[str]:
        return ["python", "-m", "flask", "run", "--host", "127.0.0.1", "--port", str(port),
                "--no-reload", "--no-debugger"]  # fmt: skip

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {"FLASK_DEBUG": "1" if mode == "dev" else "0"}

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        if not (root / "requirements.txt").is_file():
            return None
        return (
            "pip-audit",
            ["python", "-m", "pip_audit", "-r", "requirements.txt", "-f", "json",
             "--progress-spinner", "off"],
        )  # fmt: skip

    def migration(self, root: Path) -> Migration | None:
        if not (root / "migrations" / "alembic.ini").is_file():
            return None
        # Flask-SQLAlchemy puts a relative SQLite file in the instance folder, where the
        # runner's clean-up does not look: the migrations run on PostgreSQL only.
        return Migration(
            up=["python", "-m", "flask", "db", "upgrade"],
            down_one=["python", "-m", "flask", "db", "downgrade"],
            tool="flask-migrate",
            sqlite=False,
        )

    def database_env(self, url: str) -> dict[str, str]:
        dsn = "postgresql+psycopg://" + url.split("://", 1)[1]
        return {"DATABASE_URL": dsn, "SQLALCHEMY_DATABASE_URI": dsn}

    def introspect_cmd(self, output: str) -> list[str]:
        return ["python", "-c", ROUTE_LISTER, output]
