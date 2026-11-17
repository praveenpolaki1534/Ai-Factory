"""What the Node adapters share (08 §E3): reading ``package.json``, the npm commands and the
database migrations (Prisma, Knex).

``npx --no-install`` keeps a missing tool a clear failure instead of a download: a sandbox has no
network outside the install gate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand

MAX_MANIFEST_BYTES = 1024 * 1024
SUITE_DIRS: dict[str, str] = {"api": "tests/api", "integration": "tests/integration"}
KNEXFILES = ("knexfile.js", "knexfile.cjs", "knexfile.mjs", "knexfile.ts")


def node_migration(root: Path) -> Migration | None:
    """Prisma or Knex migrations, read from the project's files and ``package.json``.

    Both tools take the database from ``DATABASE_URL``. Neither runs on the SQLite stand-in: the
    Prisma schema and the knexfile name their database client. Prisma has no downgrade."""
    names = dependencies(root)
    if "prisma" in names and (root / "prisma" / "migrations").is_dir():
        return Migration(
            up=["npx", "--no-install", "prisma", "migrate", "deploy"],
            down_one=None,
            tool="prisma",
            sqlite=False,
        )
    if "knex" in names and any((root / name).is_file() for name in KNEXFILES):
        return Migration(
            up=["npx", "--no-install", "knex", "migrate:latest"],
            down_one=["npx", "--no-install", "knex", "migrate:down"],
            tool="knex",
            sqlite=False,
        )
    return None


def dependencies(root: Path) -> set[str]:
    """The package names a ``package.json`` depends on; empty when there is none."""
    manifest = root / "package.json"
    try:
        if not manifest.is_file() or manifest.stat().st_size > MAX_MANIFEST_BYTES:
            return set()
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    names: set[str] = set()
    if isinstance(data, dict):
        for section in ("dependencies", "devDependencies"):
            packages = data.get(section)
            if isinstance(packages, dict):
                names.update(str(name) for name in packages)
    return names


def vitest(report_path: Path, *extra: str) -> list[str]:
    return [
        "npx", "--no-install", "vitest", "run",
        "--reporter=junit", f"--outputFile={report_path.as_posix()}", *extra,
    ]  # fmt: skip


class NodeAdapter:
    """npm install, ``tsc``, ``npm audit`` and Prisma or Knex migrations: the common ground."""

    image = "node22"
    exec_commands = frozenset({"node", "npm", "npx"})
    egress_profile = "npm"
    build_dir = "dist"

    def install_cmd(self, root: Path) -> list[str] | None:
        # A lockfile makes the install reproducible; without one npm resolves the ranges.
        if (root / "package-lock.json").is_file():
            return ["npm", "ci", "--no-audit", "--no-fund"]
        # The install must not leave a lockfile behind: the next install would be `npm ci`
        # against a file no task wrote, and npm 10 refuses its own lockfile when two packages
        # disagree on an optional peer (jsdom and pdfjs-dist on canvas).
        return ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]

    def compile_cmd(self) -> list[str]:
        return ["npx", "--no-install", "tsc", "--noEmit", "-p", "."]

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        if not (root / "package-lock.json").is_file():
            return None  # npm audit needs the lockfile
        return ("npm audit", ["npm", "audit", "--json"])

    def migration(self, root: Path) -> Migration | None:
        return node_migration(root)


class NodeBackend(NodeAdapter):
    """A Node server that listens where ``PORT`` and ``HOST`` say; probed at ``GET /health``.
    Tests run with vitest; ``tests/api`` and ``tests/integration`` are their own suites."""

    kind = "backend"
    health_path = "/health"

    def build_cmd(self) -> list[str] | None:
        return ["npm", "run", "--if-present", "build"]

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        if scope in SUITE_DIRS:
            argv = vitest(report_path, "--dir", SUITE_DIRS[scope])
        else:  # the unit suite leaves the suites that need a server or a composition alone
            argv = vitest(report_path, *(f"--exclude={d}/**" for d in SUITE_DIRS.values()))
        return TestCommand(argv=argv, framework="vitest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        directory = SUITE_DIRS.get(scope)
        return directory is None or (root / directory).is_dir()

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        env = {"PORT": str(port), "HOST": "127.0.0.1"}
        if mode == "prod":
            env["NODE_ENV"] = "production"
        return env

    def database_env(self, url: str) -> dict[str, str]:
        return {"DATABASE_URL": url}
