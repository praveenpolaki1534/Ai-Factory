"""Next.js adapter (08 §E3, 10 E4.4): a React frontend served by Next.

- detect: a ``package.json`` that depends on ``next``;
- compile: ``tsc --noEmit``; build: ``npm run build`` (output in ``.next/``);
- tests: ``vitest run`` with a JUnit report;
- start: ``npm run dev`` and, for a built project, ``npm run start``, both on 127.0.0.1 with
  the port as an argument; the start probe is ``GET /``.

The frontend has no database and no migrations here; a Next project's own API routes are
exercised through the frontend gates only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from aifp.adapters.base import SuiteKind, TestCommand
from aifp.adapters.node import NodeAdapter, dependencies, vitest


class NextAdapter(NodeAdapter):
    key = "nextjs"
    kind = "frontend"
    health_path = "/"
    build_dir = ".next"

    def detect(self, root: Path) -> bool:
        return "next" in dependencies(root)

    def build_cmd(self) -> list[str] | None:
        return ["npm", "run", "build"]

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        return TestCommand(argv=vitest(report_path), framework="vitest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        return scope in {"unit", "frontend"}

    def dev_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(port)]

    def prod_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start", "--", "--hostname", "127.0.0.1", "--port", str(port)]

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {}  # the port and host are command-line arguments

    def database_env(self, url: str) -> dict[str, str]:
        return {}
