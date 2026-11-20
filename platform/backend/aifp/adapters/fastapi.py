"""FastAPI adapter v0 (08 §E3, 10 E3.10): Python backends with FastAPI, pytest and uvicorn.

- detect: ``app/main.py`` exists, or ``pyproject.toml`` / ``requirements.txt`` mention fastapi;
- install: ``pip install -r requirements.txt`` (only in an isolated sandbox with the egress proxy);
- compile: ``python -m compileall -q app``;
- tests: ``pytest`` with a JUnit report (no cache directory, so the worktree stays clean).
  ``tests/api`` is the API suite and ``tests/integration`` the integration suite; the unit
  suite is everything else under ``tests``;
- dev server: ``uvicorn app.main:app`` on 127.0.0.1; the start probe is ``GET /health``;
- background worker: ``python -m app.worker`` when ``app/worker.py`` exists (the starter kit's
  job runner), started beside the server for the browser gates (``base.worker_cmd``);
- migrations: Alembic, when ``alembic.ini`` exists; its ``env.py`` reads ``DATABASE_URL``;
- database: ``DATABASE_URL`` as ``postgresql+psycopg://`` (SQLAlchemy with psycopg 3, which
  the sandbox image carries).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand

SUITE_DIRS: dict[str, str] = {"api": "tests/api", "integration": "tests/integration"}


class FastAPIAdapter:
    key = "fastapi"
    kind = "backend"
    image = "python312"
    health_path = "/health"
    # The interactive API docs: what a preview with no frontend opens on (an optional attribute;
    # adapters without docs leave it out).
    docs_path = "/docs"
    # Executables agents may run through exec.* on an isolated sandbox (09 SC-39).
    exec_commands = frozenset({"python", "python3", "pytest", "alembic", "ruff", "mypy"})
    build_dir = "dist"
    egress_profile = "pypi"

    def detect(self, root: Path) -> bool:
        if (root / "app" / "main.py").is_file():
            return True
        for name in ("pyproject.toml", "requirements.txt"):
            path = root / name
            if (
                path.is_file()
                and "fastapi" in path.read_text(encoding="utf-8", errors="ignore").lower()
            ):
                return True
        return False

    def install_cmd(self, root: Path) -> list[str] | None:
        if not (root / "requirements.txt").is_file():
            return None
        return ["python", "-m", "pip", "install", "--no-input", "-r", "requirements.txt"]

    def compile_cmd(self) -> list[str]:
        return ["python", "-m", "compileall", "-q", "app"]

    def build_cmd(self) -> list[str] | None:
        return None  # a Python service has no build step; `runtime` starts it

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        base = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        if scope in SUITE_DIRS:
            target = [SUITE_DIRS[scope]]
        else:  # the unit suite leaves the suites that need a server or a composition alone
            target = ["tests", *(f"--ignore={d}" for d in SUITE_DIRS.values())]
        argv = [*base, f"--junitxml={report_path}", *target]
        return TestCommand(argv=argv, framework="pytest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        directory = SUITE_DIRS.get(scope)
        return directory is None or (root / directory).is_dir()

    def dev_cmd(self, port: int) -> list[str]:
        return [
            "python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
            "--port", str(port), "--no-access-log",
        ]  # fmt: skip

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {}  # the port and host are command-line arguments

    def worker_cmd(self, root: Path) -> list[str] | None:
        if not (root / "app" / "worker.py").is_file():
            return None
        return ["python", "-m", "app.worker"]

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        if not (root / "requirements.txt").is_file():
            return None
        return (
            "pip-audit",
            ["python", "-m", "pip_audit", "-r", "requirements.txt", "-f", "json",
             "--progress-spinner", "off"],
        )  # fmt: skip

    def prod_cmd(self, port: int) -> list[str]:
        return [
            "python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
            "--port", str(port), "--workers", "2", "--no-access-log",
        ]  # fmt: skip

    def migration(self, root: Path) -> Migration | None:
        if not (root / "alembic.ini").is_file():
            return None
        return Migration(
            up=["python", "-m", "alembic", "upgrade", "head"],
            down_one=["python", "-m", "alembic", "downgrade", "-1"],
        )

    def database_env(self, url: str) -> dict[str, str]:
        return {"DATABASE_URL": "postgresql+psycopg://" + url.split("://", 1)[1]}
