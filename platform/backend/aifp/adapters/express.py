"""Express (TypeScript) adapter (08 §E3, 10 E4.4): a Node backend of a generated app.

- detect: a ``package.json`` at the worktree root whose dependencies include ``express`` (and
  neither ``@nestjs/core`` nor the React + Vite pair, which other adapters own);
- install: ``npm ci`` with a lockfile, else ``npm install`` (egress profile ``npm``);
- compile: ``tsc --noEmit``; build: ``npm run build`` when the project defines it;
- tests: ``vitest run`` with a JUnit report; ``tests/api`` and ``tests/integration`` are their own
  suites, as for FastAPI (the API suite gets a started server in ``APP_BASE_URL``);
- start: ``npm run dev`` for development and ``npm run start`` for the ``runtime`` gate. The
  server listens where ``PORT`` and ``HOST`` say; the start probe is ``GET /health``.

``npx --no-install`` keeps a missing tool a clear failure instead of a download. Database
migrations (Prisma, Knex) are not driven yet: ``db_migration`` reports ``not_run`` for this stack.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand

MAX_MANIFEST_BYTES = 1024 * 1024
SUITE_DIRS: dict[str, str] = {"api": "tests/api", "integration": "tests/integration"}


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


class ExpressAdapter:
    key = "express-ts"
    kind = "backend"
    image = "node22"
    health_path = "/health"
    exec_commands = frozenset({"node", "npm", "npx"})
    egress_profile = "npm"

    def detect(self, root: Path) -> bool:
        names = dependencies(root)
        return "express" in names and "@nestjs/core" not in names and not {"react", "vite"} <= names

    def install_cmd(self, root: Path) -> list[str] | None:
        command = "ci" if (root / "package-lock.json").is_file() else "install"
        return ["npm", command, "--no-audit", "--no-fund"]

    def compile_cmd(self) -> list[str]:
        return ["npx", "--no-install", "tsc", "--noEmit", "-p", "."]

    def build_cmd(self) -> list[str] | None:
        return ["npm", "run", "--if-present", "build"]

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        base = [
            "npx", "--no-install", "vitest", "run",
            "--reporter=junit", f"--outputFile={report_path.as_posix()}",
        ]  # fmt: skip
        if scope in SUITE_DIRS:
            argv = [*base, "--dir", SUITE_DIRS[scope]]
        else:  # the unit suite leaves the suites that need a server or a composition alone
            argv = [*base, *(f"--exclude={d}/**" for d in SUITE_DIRS.values())]
        return TestCommand(argv=argv, framework="vitest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        directory = SUITE_DIRS.get(scope)
        return directory is None or (root / directory).is_dir()

    def dev_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "dev"]

    def prod_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start"]

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        env = {"PORT": str(port), "HOST": "127.0.0.1"}
        if mode == "prod":
            env["NODE_ENV"] = "production"
        return env

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        if not (root / "package-lock.json").is_file():
            return None  # npm audit needs the lockfile
        return ("npm audit", ["npm", "audit", "--json"])

    def migration(self, root: Path) -> Migration | None:
        return None

    def database_env(self, url: str) -> dict[str, str]:
        return {"DATABASE_URL": url}
