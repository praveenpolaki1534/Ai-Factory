"""What the Node adapters share (08 §E3): reading ``package.json``, the npm commands and the
database migrations (Prisma, Knex).

``npx --no-install`` keeps a missing tool a clear failure instead of a download: a sandbox has no
network outside the install gate.

**Lifecycle scripts** (gap analysis G-20). A package's ``preinstall``/``install``/``postinstall``
script is code from the registry that runs during the install, with the registry network the
install has; the project's own scripts (``prepare``, ``postinstall``) are code the agent wrote.
An adapter that sets ``ignore_install_scripts`` installs with ``--ignore-scripts`` and then runs
``npm rebuild`` for the packages of :data:`SCRIPT_PACKAGES` that are in the tree, the ones known
to need their script (:data:`NPM_HARDENED`). It is a flag per adapter because it is only safe
where the stack's packages are known: on for the React/Vite frontend, whose tree needs none but
esbuild's (and esbuild gets it); off for the Node backends, where Prisma generates its client
and native modules (bcrypt, better-sqlite3) fetch or build their binary in theirs, and which
packages a generated backend uses is open. ``AIFP_NPM_IGNORE_SCRIPTS=false`` turns it off
everywhere.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand
from aifp.core.settings import get_settings

MAX_MANIFEST_BYTES = 1024 * 1024
# The npm install through the organisation's dependency cache. The sandbox runner mounts that
# cache and points npm's download cache into it (``npm_config_cache``); beside it, ``node-trees/``
# keeps the ``node_modules`` an install produced, as a tar file named by the machine, the Node
# version, the command and the files the install reads: ``package.json``, the lockfile,
# ``.npmrc`` and the Prisma schema (Prisma's client is generated into ``node_modules`` when it
# installs). Unpacking that file into an empty ``node_modules`` takes seconds where npm took more
# than a minute with every package downloaded already (72 of 75 s on a starter kit's frontend):
# writing the tree, not the network, is what an install spends its time on. A changed manifest
# or lockfile is another name, so npm installs it and its tree is kept; without a lockfile the
# tree kept is the one npm resolved first for that manifest, as a lockfile would pin it. A tree
# that does not unpack is removed and npm installs. A restored tree runs no install scripts of
# the project itself (``prepare``). Without the cache (no ``npm_config_cache``, or a folder that
# cannot be made) it is the plain command. The eight trees used last are kept. Run as
# ``sh -c NPM_INSTALL npm-install <npm argv>``.
NPM_INSTALL = """
t=${npm_config_cache:-}
if [ -z "$t" ] || ! mkdir -p "${t%/*}/node-trees" 2>/dev/null; then exec "$@"; fi
t=${t%/*}/node-trees
k=$({ uname -m; node --version; echo "$*"
  cat package.json package-lock.json .npmrc prisma/schema.prisma 2>/dev/null; } |
  sha256sum | cut -c1-40)
mkdir -p node_modules
if [ -f "$t/$k.tar" ] && [ -z "$(ls -A node_modules)" ]; then
  if tar -xf "$t/$k.tar" -C node_modules 2>/dev/null; then
    touch "$t/$k.tar"
    echo "node_modules restored from the dependency cache ($k)"
    exit 0
  fi
  find node_modules -mindepth 1 -delete
fi
"$@" || exit
if [ ! -f "$t/$k.tar" ]; then
  f=$(mktemp "$t/.$k.XXXXXX") &&
    { tar -cf "$f" -C node_modules . && mv -f "$f" "$t/$k.tar" || rm -f "$f"; }
fi
ls -1t "$t"/*.tar 2>/dev/null | tail -n +9 | xargs -r rm -f
find "$t" -name '.*' -type f -mmin +120 -delete 2>/dev/null
exit 0
"""
# Packages whose install script is run after an install without scripts: esbuild's places its
# native binary (Vite and Vitest need esbuild).
SCRIPT_PACKAGES: tuple[str, ...] = ("esbuild",)
# The install with scripts off, then the scripts of the named packages that are in the tree. Run
# as ``sh -c NPM_HARDENED npm-hardened <package>... -- <npm argv>``: only constant names reach
# the shell, never a name from a manifest.
NPM_HARDENED = """
keep=
while [ "$1" != "--" ]; do keep="$keep $1"; shift; done
shift
"$@" --ignore-scripts || exit
set --
for p in $keep; do [ -d "node_modules/$p" ] && set -- "$@" "$p"; done
[ $# -eq 0 ] || npm rebuild "$@"
"""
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


def _workspaces(directory: Path) -> list[str]:
    """The workspace patterns ``directory/package.json`` declares (npm's list, or Yarn's
    ``{"packages": [...]}``); empty when it declares none."""
    manifest = directory / "package.json"
    try:
        if not manifest.is_file() or manifest.stat().st_size > MAX_MANIFEST_BYTES:
            return []
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = data.get("workspaces") if isinstance(data, dict) else None
    if isinstance(found, dict):
        found = found.get("packages")
    return [p for p in found if isinstance(p, str)] if isinstance(found, list) else []


def workspace_root(root: Path, levels: int = 3) -> tuple[Path, list[str]] | None:
    """The npm workspace ``root`` is a member of, with its patterns: the nearest ancestor whose
    ``package.json`` lists a workspace matching ``root``, up to the repository's top.

    npm installs a member's packages in the workspace root's ``node_modules`` and runs its tools
    from there. Found on full-stack-fastapi-template (workspaces ``frontend`` and
    ``packages/*``): the dependency cache kept the member's own, nearly empty ``node_modules``,
    so every task after the baseline restored a tree without ``tsc`` and its compile gate
    failed."""
    parts: list[str] = []
    current = root
    for _ in range(levels):
        parent = current.parent
        if parent == current:
            return None
        parts.insert(0, current.name)
        patterns = _workspaces(parent)
        if any(fnmatch.fnmatchcase("/".join(parts), p.rstrip("/")) for p in patterns):
            return parent, patterns
        if (parent / ".git").exists():
            return None  # the repository's top: a workspace above it is not this project's
        current = parent
    return None


# A workspace pattern put into the install's shell command: path characters and `*` only.
_SAFE_PATTERN = re.compile(r"[A-Za-z0-9_@-][A-Za-z0-9._@/*-]*")


def npm_install(root: Path, *, ignore_scripts: bool = False) -> list[str]:
    """The dependency install of the Node project in ``root`` (:data:`NPM_INSTALL`).

    A member of an npm workspace installs from the workspace root, as npm does anyway, and the
    dependency cache keeps the root's ``node_modules``, named also by the workspaces' manifests
    (:func:`workspace_root`). With ``ignore_scripts``, without lifecycle scripts except those of
    :data:`SCRIPT_PACKAGES` (:data:`NPM_HARDENED`), unless ``AIFP_NPM_IGNORE_SCRIPTS`` is off.
    The command is part of the dependency cache's key, so a tree installed one way is never
    restored for the other."""
    member = workspace_root(root)
    where = member[0] if member is not None else root
    # A lockfile makes the install reproducible; without one npm resolves the ranges. With a
    # lockfile every package is named with its checksum, so `--prefer-offline` takes a cached
    # download as it is.
    if (where / "package-lock.json").is_file():
        argv = ["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"]
    else:
        # The install must not leave a lockfile behind: the next install would be `npm ci`
        # against a file no task wrote, and npm 10 refuses its own lockfile when two packages
        # disagree on an optional peer (jsdom and pdfjs-dist on canvas). No `--prefer-offline`
        # here: npm would resolve the ranges from cached package lists that may predate the
        # version a range now asks for, and fail instead of asking the registry again. The
        # lists are revalidated (mostly unchanged answers); the packages come from the cache.
        argv = ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]
    if ignore_scripts and get_settings().npm_ignore_scripts:
        argv = ["sh", "-c", NPM_HARDENED, "npm-hardened", *SCRIPT_PACKAGES, "--", *argv]
    if member is None:
        return ["sh", "-c", NPM_INSTALL, "npm-install", *argv]
    top, patterns = member
    up = "/".join([".."] * len(root.relative_to(top).parts))  # only `..`: safe in the shell
    globs = [p.rstrip("/") for p in patterns]
    if not all(_SAFE_PATTERN.fullmatch(g) and ".." not in g for g in globs):
        # A pattern the shell must not see: the root's install, without the cache.
        return ["sh", "-c", f'cd {up} || exit 1; exec "$@"', "npm-install", *argv]
    manifests = " ".join(f"{g}/package.json" for g in globs)
    script = f"\ncd {up} || exit 1" + NPM_INSTALL.replace(
        "cat package.json ", f"cat package.json {manifests} ", 1
    )
    return ["sh", "-c", script, "npm-install", *argv]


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
    # Off: a backend's packages may need their install scripts (Prisma's client, native modules).
    ignore_install_scripts = False

    def install_cmd(self, root: Path) -> list[str] | None:
        return npm_install(root, ignore_scripts=self.ignore_install_scripts)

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
