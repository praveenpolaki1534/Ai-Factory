"""React + Vite + TypeScript adapter (08 §E3, 10 E4.4): the frontend of a generated app.

- detect: a ``package.json`` whose dependencies include both ``react`` and ``vite``;
- install: ``npm ci`` with a lockfile, else ``npm install`` (only in an isolated sandbox
  with the egress proxy, profile ``npm``), through the dependency cache (``node.npm_install``),
  with lifecycle scripts disabled and esbuild's run afterwards (``ignore_install_scripts``);
- compile: ``tsc --noEmit``; build: ``npm run build``;
- tests: ``vitest run`` with a JUnit report;
- dev server: ``npm run dev`` on 127.0.0.1 with a strict port; the start probe is ``GET /``.

``npx --no-install`` keeps a missing tool a clear failure instead of a download: a sandbox has
no network outside the install gate. The frontend has no database and no migrations.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand
from aifp.adapters.node import npm_install

MAX_MANIFEST_BYTES = 1024 * 1024


class ReactViteAdapter:
    key = "react-vite-ts"
    kind = "frontend"
    image = "node22"
    health_path = "/"
    exec_commands = frozenset({"node", "npm", "npx"})
    egress_profile = "npm"
    build_dir = "dist"
    # On: the packages of a React/Vite frontend (the starter kit's, and what its tools pull in)
    # need no install script but esbuild's, which :data:`aifp.adapters.node.SCRIPT_PACKAGES`
    # runs. The project's own ``prepare``/``postinstall`` do not run either.
    ignore_install_scripts = True

    def detect(self, root: Path) -> bool:
        manifest = root / "package.json"
        try:
            if not manifest.is_file() or manifest.stat().st_size > MAX_MANIFEST_BYTES:
                return False
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict):
            return False
        names: set[str] = set()
        for section in ("dependencies", "devDependencies"):
            packages = data.get(section)
            if isinstance(packages, dict):
                names.update(str(name) for name in packages)
        return {"react", "vite"} <= names

    def install_cmd(self, root: Path) -> list[str] | None:
        # Through the organisation's dependency cache.
        return npm_install(root, ignore_scripts=self.ignore_install_scripts)

    def compile_cmd(self) -> list[str]:
        return ["npx", "--no-install", "tsc", "--noEmit", "-p", "."]

    def build_cmd(self) -> list[str] | None:
        return ["npm", "run", "build"]

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        argv = [
            "npx", "--no-install", "vitest", "run",
            "--reporter=junit", f"--outputFile={report_path.as_posix()}",
        ]  # fmt: skip
        return TestCommand(argv=argv, framework="vitest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        return scope in {"unit", "frontend"}

    def dev_cmd(self, port: int) -> list[str]:
        return [
            "npm", "run", "dev", "--",
            "--host", "127.0.0.1", "--port", str(port), "--strictPort",
        ]  # fmt: skip

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {}  # the port and host are command-line arguments

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        if not (root / "package-lock.json").is_file():
            return None  # npm audit needs the lockfile
        return ("npm audit", ["npm", "audit", "--json"])

    def prod_cmd(self, port: int) -> list[str]:
        # Serves the built assets (`npm run build` first).
        return [
            "npm", "run", "preview", "--",
            "--host", "127.0.0.1", "--port", str(port), "--strictPort",
        ]  # fmt: skip

    def migration(self, root: Path) -> Migration | None:
        return None

    def database_env(self, url: str) -> dict[str, str]:
        return {}
