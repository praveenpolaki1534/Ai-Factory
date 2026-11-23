"""The adapter protocol and machine-readable test reports (08 §E1, §B3 rule 8).

Commands are argv lists, never shell strings built from values (a fixed script with positional
arguments, like the .NET adapter's, is still argv). Test counts come only from parsed reports: a
JUnit XML or TRX file the test command writes, never the agent's words or console text.
"""

from __future__ import annotations

import re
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
    # How the stack names a SQLite file (``{name}``, in the work directory): SQLAlchemy's URL by
    # default; ADO.NET's connection string for .NET, by its absolute path in the sandbox, as a
    # test host's working directory is its build output.
    sqlite_url: str = "sqlite:///./{name}"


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


def worker_cmd(adapter: TechnologyAdapter, root: Path) -> list[str] | None:
    """How the stack in ``root`` runs the application's background worker (what does the jobs a
    request queues: a bulk import, an email), when it has one the adapter can detect; None
    otherwise. An adapter opts in with a ``worker_cmd(root)`` method of its own. The browser
    gates start the worker beside the backend, with the same environment and database, so that
    a story built on a background job can pass end to end."""
    command = getattr(adapter, "worker_cmd", None)
    if not callable(command):
        return None
    argv: list[str] | None = command(root)
    return argv


def uses_database_service(adapter: TechnologyAdapter) -> bool:
    """Whether the stack can use the sandbox's PostgreSQL. A stack that cannot (an adapter with
    ``database_service = False``) gets a SQLite file for its migrations instead, and no sidecar
    is started for it."""
    return bool(getattr(adapter, "database_service", True))


TRX = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}"
_CS_FILE_SKIP = frozenset({"bin", "obj", "node_modules", ".git"})


def report_files(path: Path) -> list[Path]:
    """What a test command wrote for the report path it was given: that file, and the files
    named after it (``dotnet test`` writes one TRX file per test project, adding the target
    framework and a timestamp to the name it is given)."""
    files = [path] if path.is_file() else []
    files += sorted(p for p in path.parent.glob(f"{path.stem}*.trx") if p.is_file())
    return files


def read_report(path: Path, root: Path | None = None) -> TestReport | None:
    """The test report a command wrote (see :func:`report_files`): JUnit XML or Visual Studio
    TRX, merged when there are several; None when there is none or none can be read. ``root``
    is where a TRX report's test classes are looked up as source files."""
    reports = [r for f in report_files(path) if (r := _parse_report(f, root)) is not None]
    if not reports:
        return None
    if len(reports) == 1:
        return reports[0]
    cases = tuple(c for r in reports for c in r.cases)
    return TestReport(
        total=sum(r.total for r in reports),
        passed=sum(r.passed for r in reports),
        failed=sum(r.failed for r in reports),
        skipped=sum(r.skipped for r in reports),
        errored=sum(r.errored for r in reports),
        duration_ms=sum(r.duration_ms or 0 for r in reports),
        cases=cases,
    )


def _parse_report(path: Path, root: Path | None) -> TestReport | None:
    if not path.is_file() or path.stat().st_size > MAX_REPORT_BYTES:
        return None
    try:
        document = ET.fromstring(path.read_bytes())  # noqa: S314 - size-capped, from the test run
    except ET.ParseError:
        return None
    if document.tag == f"{TRX}TestRun":
        return _trx(document, root)
    return _junit(document)


def _trx(document: ET.Element, root: Path | None) -> TestReport:
    """A Visual Studio TRX report (``dotnet test --logger trx``: xUnit, NUnit, MSTest)."""
    methods = {
        unit.get("id"): unit.find(f"{TRX}TestMethod") for unit in document.iter(f"{TRX}UnitTest")
    }
    files = _ClassFiles(root)
    outcomes: dict[str, Literal["passed", "failed", "skipped", "error"]] = {
        "Passed": "passed",
        "Failed": "failed",
        "NotExecuted": "skipped",
        "Inconclusive": "skipped",
    }
    cases: list[TestCase] = []
    for result in document.iter(f"{TRX}UnitTestResult"):
        method = methods.get(result.get("testId"))
        classname = method.get("className", "") if method is not None else ""
        full = result.get("testName", "")
        # A theory's cases keep their arguments in the name: "Method(x: 1)".
        name = full.removeprefix(f"{classname}.") if classname else full
        message = result.find(f"{TRX}Output/{TRX}ErrorInfo/{TRX}Message")
        cases.append(
            TestCase(
                test_id=f"{classname}::{name}" if classname else name,
                name=name,
                file_path=files.of(classname),
                status=outcomes.get(result.get("outcome", ""), "error"),
                duration_ms=_trx_ms(result.get("duration")),
                failure_message=(message.text or "")[:4096] or None
                if message is not None
                else None,
            )
        )
    return _report(cases)


def _trx_ms(duration: str | None) -> int | None:
    """``hh:mm:ss.fffffff`` as milliseconds."""
    if not duration:
        return None
    try:
        hours, minutes, seconds = duration.split(":")
        return round((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)
    except ValueError:
        return None


class _ClassFiles:
    """The C# file that declares a test class, relative to ``root``: TRX names classes, not
    files, and a failing test's blocker names its file (the debugging task may change it)."""

    def __init__(self, root: Path | None) -> None:
        self.root = root
        self.sources: list[tuple[str, str]] | None = None

    def of(self, classname: str) -> str | None:
        if self.root is None or not classname:
            return None
        if self.sources is None:
            self.sources = []
            for path in sorted(self.root.rglob("*.cs")):
                relative = path.relative_to(self.root)
                if _CS_FILE_SKIP.intersection(relative.parts) or path.stat().st_size > 1 << 20:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                self.sources.append((relative.as_posix(), text))
        short = classname.rsplit(".", 1)[-1].split("`", 1)[0]
        pattern = re.compile(rf"\bclass\s+{re.escape(short)}\b")
        return next((rel for rel, text in self.sources if pattern.search(text)), None)


def parse_junit(path: Path) -> TestReport | None:
    """A JUnit XML report (pytest, vitest, jest, PHPUnit), or None when missing or unreadable."""
    if not path.is_file() or path.stat().st_size > MAX_REPORT_BYTES:
        return None
    try:
        root = ET.fromstring(path.read_bytes())  # noqa: S314 - size-capped, produced by the test run
    except ET.ParseError:
        return None
    return _junit(root)


_SOURCE_FILE = re.compile(r"\.(?:[cm]?[jt]sx?|py|php|cs|java|kt|rb|go)$")


def _file_of(classname: str) -> str | None:
    """The test file a JUnit ``classname`` names. pytest writes a dotted module
    (``tests.unit.test_orders``); vitest and jest write the file's own path
    (``src/auth/LoginPage.test.tsx``), which is kept as it is: read as a module it became
    ``src/auth/LoginPage/test/tsx.py``, a file that does not exist, in every blocker, debugging
    grant and learning made from a failing frontend test."""
    if not classname:
        return None
    if "/" in classname or _SOURCE_FILE.search(classname):
        return classname
    return classname.replace(".", "/") + ".py"


def _junit(root: ET.Element) -> TestReport:
    cases: list[TestCase] = []
    for case in root.iter("testcase"):
        classname = case.get("classname", "")
        name = case.get("name", "")
        file_path = case.get("file") or _file_of(classname)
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
    return _report(cases)


def _report(cases: list[TestCase]) -> TestReport:
    count = {
        s: sum(1 for c in cases if c.status == s) for s in ("passed", "failed", "skipped", "error")
    }
    return TestReport(
        total=len(cases),
        passed=count["passed"],
        failed=count["failed"],
        skipped=count["skipped"],
        errored=count["error"],
        duration_ms=sum(c.duration_ms or 0 for c in cases),
        cases=tuple(cases),
    )
