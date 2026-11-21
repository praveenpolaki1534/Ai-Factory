"""ASP.NET Core adapter (08 §E3, 10 E7.8): .NET 8 web backends, run in the ``dotnet8`` image.

- detect: a project file at the root with the web SDK (``Sdk="Microsoft.NET.Sdk.Web"``), else,
  when a solution sits at the root, the shallowest web-SDK project of its tree that is not a
  test project (``src/Api/Api.csproj``, the layout of most real repositories). Without a
  solution at the root a nested project is not looked for: a migration's target keeps its
  source under ``source/`` and must not be taken for a .NET application. ``run`` starts in the
  web project's directory (its content root: ``appsettings.json`` and files it opens by a
  relative path), and EF Core commands name the project that holds the migrations, with the
  web project as the startup project, when the two differ (``src/Data`` and ``src/Api``);
- install: ``dotnet restore`` through the egress proxy's ``nuget`` profile (nuget.org is on the
  default allowlist, 09 SC-32);
- compile: ``dotnet build`` of the solution, or of the project when there is no solution;
- tests: ``dotnet test`` with a TRX report per test project (the SDK's own format; a JUnit
  logger would be a package the project must reference);
- dev server: ``dotnet run`` on ``127.0.0.1:<port>`` in the Development environment; production:
  a Release build, then ``dotnet run --no-build`` in the Production environment;
- start probe: ``/health``. ASP.NET Core has no built-in health route; ``/health`` is the usual
  ``MapHealthChecks`` path, and an application without it fails the start gates (a migration's
  source application, which is not ours, is up when it answers at all);
- migrations: Entity Framework Core (``dotnet ef database update``; down one: to the previous
  migration, or ``0``). The project needs ``Microsoft.EntityFrameworkCore.Design``, as for
  ``dotnet ef`` anywhere. An application whose startup calls ``EnsureCreated`` makes its schema
  itself and bypasses its migrations: none are run;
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
# `$web`: the web project, as :func:`_web_project` finds it. The project file at the root, else,
# under a solution at the root, the shallowest web-SDK project that is not a test project
# (POSIX sh: the dotnet8 image's shell is dash).
_WEB_PROJECT = (
    "web=$(ls -1 *.csproj 2>/dev/null | head -n 1); "
    'if [ -z "$web" ] && ls *.sln >/dev/null 2>&1; then '
    "web=$(find . -name '*.csproj' -not -path '*/bin/*' -not -path '*/obj/*' "
    "-not -path '*/node_modules/*' -not -path './.git/*' 2>/dev/null "
    '| while IFS= read -r f; do grep -q Microsoft.NET.Sdk.Web "$f" '
    '&& ! grep -q Microsoft.NET.Test.Sdk "$f" && echo "$f"; done '
    "| awk -F/ '{print NF \" \" $0}' | sort -n | head -n 1 | cut -d' ' -f2-); "
    "web=${web#./}; fi; "
)
# `<argv> --project <the web project>`, run in the web project's directory: `dotnet run` refuses
# to guess when a solution sits beside the project, and the application reads its settings and
# relative files from the directory it starts in.
_ON_PROJECT = (
    _WEB_PROJECT
    + 'cd "$(dirname "${web:-.}")" || exit 1; exec "$@" ${web:+--project "$(basename "$web")"}'
)
# `dotnet ef <args> --project <the migrations' project> [--startup-project <the web project>]`:
# the migrations' project is the one holding the model snapshot, the web project when they are
# the same.
_ON_EF = (
    _WEB_PROJECT
    + "snap=$(find . -name '*ModelSnapshot.cs' -not -path '*/bin/*' -not -path '*/obj/*' "
    "2>/dev/null | sort | head -n 1); mig=''; "
    'if [ -n "$snap" ]; then d=$(dirname "$snap"); '
    'while [ "$d" != "." ] && ! ls "$d"/*.csproj >/dev/null 2>&1; do d=$(dirname "$d"); done; '
    'mig=$(ls -1 "$d"/*.csproj 2>/dev/null | head -n 1); mig=${mig#./}; fi; '
    'if [ -n "$mig" ] && [ -n "$web" ] && [ "$mig" != "$web" ]; then '
    'exec "$@" --project "$mig" --startup-project "$web"; fi; '
    'exec "$@" ${web:+--project "$web"}'
)
# `dotnet build <the web project> <args>`.
_BUILD_PROJECT = _WEB_PROJECT + 'exec dotnet build ${web:+"$web"} "$@"'
_SKIP = frozenset({"bin", "obj", "node_modules", ".git"})
_CONNECTION = re.compile(r"""GetConnectionString\(\s*"([A-Za-z0-9_.-]{1,40})"\s*\)""")
_ENV_NAME = re.compile(r"[^A-Z0-9_]")
DEFAULT_CONNECTION = "DefaultConnection"


def _on_solution(verb: str, *args: str) -> list[str]:
    return ["sh", "-c", _ON_SOLUTION, "dotnet", verb, *args]


def _on_project(*argv: str) -> list[str]:
    # $0 is the script's name; "$@" is the whole command, `dotnet` included.
    return ["sh", "-c", _ON_PROJECT, "dotnet", "dotnet", *argv]


def _on_ef(*argv: str) -> list[str]:
    return ["sh", "-c", _ON_EF, "dotnet", "dotnet", "ef", *argv]


def _sources(root: Path, pattern: str) -> list[Path]:
    return sorted(
        p
        for p in root.rglob(pattern)
        if not _SKIP.intersection(p.relative_to(root).parts) and p.is_file()
    )


def _is_web(project: Path) -> bool:
    text = project.read_text(encoding="utf-8", errors="ignore")
    return "Microsoft.NET.Sdk.Web" in text and "Microsoft.NET.Test.Sdk" not in text


def _web_project(root: Path) -> Path | None:
    """The web project the commands work on (the scripts' ``$web``): a web-SDK project file at
    the root, else, when a solution sits at the root, the shallowest web-SDK project of its tree
    that is not a test project."""
    for project in sorted(root.glob("*.csproj")):
        if _is_web(project):
            return project
    if not any(root.glob("*.sln")):
        return None
    nested = [p for p in _sources(root, "*.csproj") if p.parent != root and _is_web(p)]
    return min(
        nested,
        key=lambda p: (len(p.relative_to(root).parts), p.relative_to(root).as_posix()),
        default=None,
    )


def connection_name(root: Path) -> str:
    """The connection string the application reads: the first ``GetConnectionString("...")`` in
    its code, else the first one in ``appsettings.json``, else ASP.NET's template name."""
    for source in _sources(root, "*.cs"):
        found = _CONNECTION.search(source.read_text(encoding="utf-8", errors="ignore"))
        if found:
            return found.group(1)
    web = _web_project(root)
    folder = web.parent if web is not None else root  # the web project's settings
    settings = folder / "appsettings.json"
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


_ENSURE_CREATED = re.compile(r"\.EnsureCreated(?:Async)?\(")


def creates_its_schema(root: Path) -> bool:
    """Whether the application makes its database schema itself at startup with EF Core's
    ``EnsureCreated`` (in its ``Program.cs`` or ``Startup.cs``, test directories aside).
    EnsureCreated bypasses migrations, so the application never uses them: running them anyway
    only fails on a migrations toolchain it does not need (realworlddotnet references the EF Core
    6 design package beside EF Core 8, and ``dotnet ef`` cannot load it)."""
    web = _web_project(root)
    base = web.parent if web is not None else root
    for name in ("Program.cs", "Startup.cs"):
        for path in _sources(base, name):
            if any("test" in part.lower() for part in path.relative_to(base).parts[:-1]):
                continue
            if _ENSURE_CREATED.search(path.read_text(encoding="utf-8", errors="ignore")):
                return True
    return False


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
        if not ids or creates_its_schema(root):
            return None  # nothing to apply, or the application makes its schema itself
        previous = ids[-2] if len(ids) > 1 else "0"
        return Migration(
            up=_on_ef("database", "update"),
            down_one=_on_ef("database", "update", previous),
            env_key=connection_env_key(connection_name(root)),
            tool="ef-core",
            sqlite_url=f"Data Source={SANDBOX_ROOT}{{name}}",
        )

    def database_env(self, url: str) -> dict[str, str]:
        return {}  # never asked: database_service is False
