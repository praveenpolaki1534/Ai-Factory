"""ASP.NET Core adapter (08 §E3, 10 E7.8): .NET 8 web backends, run in the ``dotnet8`` image.

- detect: a project file at the root with the web SDK (``Sdk="Microsoft.NET.Sdk.Web"``). A web
  project in a subdirectory of a solution (``src/Api/Api.csproj``) is not run yet;
- install: ``dotnet restore`` through the egress proxy's ``nuget`` profile (nuget.org is on the
  default allowlist, 09 SC-32);
- compile: ``dotnet build`` of the solution, or of the project when there is no solution;
- tests: ``dotnet test`` with a TRX report per test project (the SDK's own format; a JUnit
  logger would be a package the project must reference);
- dev server: ``dotnet run`` on ``127.0.0.1:<port>`` in the Development environment; production:
  a Release build, then ``dotnet run --no-build`` in the Production environment;
- start probe: ``/health``. ASP.NET Core has no built-in health route; ``/health`` is the usual
  ``MapHealthChecks`` path, and an application without it fails the start gates;
- migrations: Entity Framework Core (``dotnet ef database update``; down one: to the previous
  migration, or ``0``). The project needs ``Microsoft.EntityFrameworkCore.Design``, as for
  ``dotnet ef`` anywhere;
- database: a SQLite file (``Data Source=...``) in the connection string the code reads. The
  sandbox's PostgreSQL is not used: an EF Core project names its provider in code, usually SQL
  Server or SQLite, and the platform cannot switch it from outside. A project that only
  supports SQL Server fails its migrations, with EF Core's own message.

The solution or project a command works on is chosen inside the sandbox, in the stack's root,
by a fixed script with positional arguments: the adapter's command methods do not receive the
root (08 §E1).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

from aifp.adapters.base import SANDBOX_ROOT, Migration, SuiteKind, TestCommand

# `dotnet <verb> [the solution, else nothing] <args>`: the solution holds the test projects; with
# no solution the SDK finds the single project itself.
_ON_SOLUTION = (
    "verb=$1; shift; sln=$(ls -1 *.sln 2>/dev/null | head -n 1); "
    'exec dotnet "$verb" ${sln:+"$sln"} "$@"'
)
# `<argv> --project <the web project>`: `dotnet run` and `dotnet ef` refuse to guess when a
# solution sits beside the project.
_ON_PROJECT = 'p=$(ls -1 *.csproj 2>/dev/null | head -n 1); exec "$@" ${p:+--project "$p"}'
# `dotnet build <the web project> <args>`.
_BUILD_PROJECT = 'p=$(ls -1 *.csproj 2>/dev/null | head -n 1); exec dotnet build ${p:+"$p"} "$@"'
_SKIP = frozenset({"bin", "obj", "node_modules", ".git"})
_CONNECTION = re.compile(r"""GetConnectionString\(\s*"([A-Za-z0-9_.-]{1,40})"\s*\)""")
_ENV_NAME = re.compile(r"[^A-Z0-9_]")
DEFAULT_CONNECTION = "DefaultConnection"


def _on_solution(verb: str, *args: str) -> list[str]:
    return ["sh", "-c", _ON_SOLUTION, "dotnet", verb, *args]


def _on_project(*argv: str) -> list[str]:
    # $0 is the script's name; "$@" is the whole command, `dotnet` included.
    return ["sh", "-c", _ON_PROJECT, "dotnet", "dotnet", *argv]


def _sources(root: Path, pattern: str) -> list[Path]:
    return sorted(
        p
        for p in root.rglob(pattern)
        if not _SKIP.intersection(p.relative_to(root).parts) and p.is_file()
    )


def _web_project(root: Path) -> Path | None:
    for project in sorted(root.glob("*.csproj")):
        text = project.read_text(encoding="utf-8", errors="ignore")
        if "Microsoft.NET.Sdk.Web" in text:
            return project
    return None


def connection_name(root: Path) -> str:
    """The connection string the application reads: the first ``GetConnectionString("...")`` in
    its code, else the first one in ``appsettings.json``, else ASP.NET's template name."""
    for source in _sources(root, "*.cs"):
        found = _CONNECTION.search(source.read_text(encoding="utf-8", errors="ignore"))
        if found:
            return found.group(1)
    settings = root / "appsettings.json"
    if settings.is_file():
        try:
            data = json.loads(settings.read_text(encoding="utf-8-sig", errors="ignore"))
        except ValueError:
            data = {}
        names = list((data.get("ConnectionStrings") or {}) if isinstance(data, dict) else {})
        if names:
            return str(names[0])
    return DEFAULT_CONNECTION


def connection_env_key(name: str) -> str:
    """``ConnectionStrings:<name>`` as an environment variable. .NET configuration keys are
    case-insensitive, and the sandbox accepts upper-case keys only."""
    return "CONNECTIONSTRINGS__" + _ENV_NAME.sub("_", name.upper())


def migration_ids(root: Path) -> list[str]:
    """The project's EF Core migrations, oldest first (``<timestamp>_<Name>``)."""
    snapshots = _sources(root, "*ModelSnapshot.cs")
    if not snapshots:
        return []
    folder = snapshots[0].parent
    return sorted(
        p.stem
        for p in folder.glob("*.cs")
        if re.match(r"^\d{14}_\w+$", p.stem) and not p.name.endswith(".Designer.cs")
    )


class AspNetCoreAdapter:
    key = "aspnetcore"
    kind = "backend"
    image = "dotnet8"
    health_path = "/health"
    exec_commands = frozenset({"dotnet"})
    build_dir = "bin/Release"
    egress_profile = "nuget"
    database_service = False  # see the module docstring: a SQLite file, not the sidecar

    def detect(self, root: Path) -> bool:
        return _web_project(root) is not None

    def install_cmd(self, root: Path) -> list[str] | None:
        if not any(root.glob("*.csproj")) and not any(root.glob("*.sln")):
            return None
        return _on_solution("restore")

    def compile_cmd(self) -> list[str]:
        return _on_solution("build", "--no-restore", "-nologo", "-v", "quiet")

    def build_cmd(self) -> list[str] | None:
        # The production build `runtime` starts from (prod_cmd runs it without building again).
        return ["sh", "-c", _BUILD_PROJECT, "dotnet",
                "-c", "Release", "--no-restore", "-nologo", "-v", "quiet"]  # fmt: skip

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        # One TRX file per test project, named after the report path (see base.report_files).
        directory = report_path.parent.as_posix() or "."
        argv = _on_solution(
            "test", "--no-restore", "-nologo", "--results-directory", directory,
            "--logger", f"trx;LogFilePrefix={report_path.stem}",
        )  # fmt: skip
        return TestCommand(argv=argv, framework="vstest", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        if scope != "unit":  # WebApplicationFactory tests run in-process: one suite
            return False
        return any(
            "Microsoft.NET.Test.Sdk" in p.read_text(encoding="utf-8", errors="ignore")
            for p in _sources(root, "*.csproj")
        )

    def dev_cmd(self, port: int) -> list[str]:
        return _on_project("run", "--no-launch-profile", "--urls", f"http://127.0.0.1:{port}")

    def prod_cmd(self, port: int) -> list[str]:
        return _on_project("run", "--no-build", "-c", "Release", "--no-launch-profile",
                           "--urls", f"http://127.0.0.1:{port}")  # fmt: skip

    # The source's own seed data (P6 slice 14), an optional adapter capability: the application
    # started with ``--seed`` once its database is migrated (dotnet-mini creates its
    # administrator and a product, then stops). Only a project whose startup reads that switch.
    def seed_cmd(self, root: Path) -> list[str] | None:
        if not any(
            '"--seed"' in p.read_text("utf-8", "replace") for p in _sources(root, "Program.cs")
        ):
            return None
        return _on_project("run", "--no-build", "-c", "Release", "--no-launch-profile", "--",
                           "--seed")  # fmt: skip

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        environment = "Production" if mode == "prod" else "Development"
        return {"ASPNETCORE_ENVIRONMENT": environment, "DOTNET_ENVIRONMENT": environment}

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        return None  # `dotnet list package --vulnerable` asks nuget.org: not wired to the gate yet

    def migration(self, root: Path) -> Migration | None:
        ids = migration_ids(root)
        if not ids:
            return None
        previous = ids[-2] if len(ids) > 1 else "0"
        return Migration(
            up=_on_project("ef", "database", "update"),
            down_one=_on_project("ef", "database", "update", previous),
            env_key=connection_env_key(connection_name(root)),
            tool="ef-core",
            sqlite_url=f"Data Source={SANDBOX_ROOT}{{name}}",
        )

    def database_env(self, url: str) -> dict[str, str]:
        return {}  # never asked: database_service is False
