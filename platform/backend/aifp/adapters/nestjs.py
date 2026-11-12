"""NestJS adapter (08 §E3, 10 E4.4): a Node backend built with the Nest CLI's conventions.

- detect: a root ``package.json`` that depends on ``@nestjs/core``;
- tests: Jest, as a Nest project is scaffolded, with ``jest-junit`` writing the report. The unit
  suite is the project's default Jest configuration (``*.spec.ts`` next to the code). The
  integration suite is the scaffold's end-to-end configuration (``test/jest-e2e.json``): those
  tests boot the application themselves, so they need no started server. There is no separate
  API suite;
- start: ``npm run start:dev`` for development and ``npm run start:prod`` for the ``runtime``
  gate, which runs the compiled ``dist/main``: the project must be built first.
"""

from __future__ import annotations

from pathlib import Path

from aifp.adapters.base import SuiteKind, TestCommand
from aifp.adapters.node import NodeBackend, dependencies

E2E_CONFIG = "test/jest-e2e.json"


class NestAdapter(NodeBackend):
    key = "nestjs"

    def detect(self, root: Path) -> bool:
        return "@nestjs/core" in dependencies(root)

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        argv = [
            "npx",
            "--no-install",
            "jest",
            "--ci",
            "--reporters=default",
            "--reporters=jest-junit",
        ]
        if scope == "integration":
            argv += ["--config", E2E_CONFIG]
        return TestCommand(
            argv=argv,
            framework="jest",
            suite_kind=scope,
            env={"JEST_JUNIT_OUTPUT_FILE": report_path.as_posix()},
        )

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        if scope == "integration":
            return (root / E2E_CONFIG).is_file()
        return scope == "unit"

    def dev_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start:dev"]

    def prod_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start:prod"]
