"""The adapter protocol and machine-readable test reports (08 §E1, §B3 rule 8).

Commands are argv lists, never shell strings. Test counts come only from parsed reports: a JUnit
XML file the test command writes, never the agent's words or console text.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

MAX_REPORT_BYTES = 5 * 1024 * 1024
# Where a sandbox mounts the project (09 SC-28): absolute paths in reports start with it.
SANDBOX_ROOT = "/workspace/"
SuiteKind = Literal["unit", "api", "integration", "e2e", "regression", "frontend"]


@dataclass(frozen=True, slots=True)
class TestCommand:
    argv: list[str]
    framework: str
    suite_kind: SuiteKind
    # What the runner needs from the environment (Jest's reporter reads its output path there).
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TestCase:
    test_id: str
    name: str
    file_path: str | None
    status: Literal["passed", "failed", "skipped", "error"]
    duration_ms: int | None
    failure_message: str | None = None


@dataclass(frozen=True, slots=True)
class TestReport:
    total: int
    passed: int
    failed: int
    skipped: int
    errored: int
    duration_ms: int | None
    cases: tuple[TestCase, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class Migration:
    """How a stack applies its database migrations (08 §B2 ``db_migration``). ``env_key`` is
    the variable the project's migration tool reads its database URL from. ``down_one`` is None
    for a tool with no downgrade (Prisma). ``sqlite`` says whether the migrations can run on a
    throwaway SQLite file when the sandbox has no database service."""

    up: list[str]
    down_one: list[str] | None
    env_key: str = "DATABASE_URL"
    tool: str = "alembic"
    sqlite: bool = True


class TechnologyAdapter(Protocol):
    key: str
    kind: str  # "backend" or "frontend"
    image: str  # the sandbox image key its commands run in (08 §C4)
    health_path: str
    exec_commands: frozenset[str]  # argv[0] allowlist for agent exec.* tools (09 SC-39)
    egress_profile: str  # the registry profile its install command needs (08 §C8)
    build_dir: str  # where the production build writes, relative to the stack's root

    def detect(self, root: Path) -> bool: ...

    def install_cmd(self, root: Path) -> list[str] | None:
        """The dependency install for the stack in ``root``; None when it has none."""
        ...

    def compile_cmd(self) -> list[str]: ...

    def build_cmd(self) -> list[str] | None:
        """The production build (08 §B2 ``build``); None when the stack has none."""
        ...

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand: ...

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        """Whether the project has a suite of this kind (unit suites are always tried)."""
        ...

    def dev_cmd(self, port: int) -> list[str]: ...

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        """Environment a started server needs besides the database: stacks that take their
        port from the environment (Node's ``PORT``) say so here."""
        ...

    def prod_cmd(self, port: int) -> list[str]:
        """How a deployment starts the stack (08 §B2 ``runtime``): no reload, no dev server."""
        ...

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        """The stack's dependency audit as ``(tool, argv)`` printing a JSON report (08 §B2
        ``security``); None when the project has nothing to audit."""
        ...

    def migration(self, root: Path) -> Migration | None: ...

    def database_env(self, url: str) -> dict[str, str]:
        """The environment that points the stack at a ``postgresql://`` sandbox database
        (08 §C5), with the URL in the form its driver expects."""
        ...


def parse_junit(path: Path) -> TestReport | None:
    """A JUnit XML report (pytest, vitest, jest), or None when missing or unreadable."""
    if not path.is_file() or path.stat().st_size > MAX_REPORT_BYTES:
        return None
    try:
        root = ET.fromstring(path.read_bytes())  # noqa: S314 - size-capped, produced by the test run
    except ET.ParseError:
        return None
    cases: list[TestCase] = []
    total_time = 0.0
    for case in root.iter("testcase"):
        classname = case.get("classname", "")
        name = case.get("name", "")
        file_path = case.get("file") or (classname.replace(".", "/") + ".py" if classname else None)
        if file_path and file_path.startswith(SANDBOX_ROOT):
            # PHPUnit and others report absolute paths inside the sandbox: keep them relative
            # to the repository, as every other path the platform handles is.
            file_path = file_path.removeprefix(SANDBOX_ROOT)
        status: Literal["passed", "failed", "skipped", "error"] = "passed"
        message: str | None = None
        for child, outcome in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
            node = case.find(child)
            if node is not None:
                status = outcome  # type: ignore[assignment]
                message = (node.get("message") or node.text or "")[:4096] or None
                break
        seconds = float(case.get("time") or 0)
        total_time += seconds
        cases.append(
            TestCase(
                test_id=f"{classname}::{name}" if classname else name,
                name=name,
                file_path=file_path,
                status=status,
                duration_ms=round(seconds * 1000),
                failure_message=message,
            )
        )
    count = {
        s: sum(1 for c in cases if c.status == s) for s in ("passed", "failed", "skipped", "error")
    }
    return TestReport(
        total=len(cases),
        passed=count["passed"],
        failed=count["failed"],
        skipped=count["skipped"],
        errored=count["error"],
        duration_ms=round(total_time * 1000),
        cases=tuple(cases),
    )
