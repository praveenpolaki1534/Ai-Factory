"""Local PostgreSQL 16 + pgvector without Docker or admin rights (development and tests only).

Fallback for workstations where Docker Desktop cannot start (01 §7). Uses the conda-forge
`postgresql=16` and `pgvector` builds, installed per-user with micromamba under `platform/.local/`
(git-ignored), so the extensions match the `pgvector/pgvector:pg16` image used by CI and
`just dev` (citext, pg_trgm, pgcrypto, vector). Roles come from the same
`deploy/postgres/init/01-roles.sql`. Authentication is local `trust` on 127.0.0.1 only: never use
this outside a developer machine.

    python deploy/scripts/local_postgres.py setup   # one-time: micromamba + PostgreSQL 16 + pgvector
    python deploy/scripts/local_postgres.py up      # init (first run), start, bootstrap; print URLs
    python deploy/scripts/local_postgres.py test    # run backend integration tests against it
    python deploy/scripts/local_postgres.py down    # stop
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2]
LOCAL = PLATFORM / ".local"
ENV_PREFIX = LOCAL / "pgenv"
DATA_DIR = LOCAL / "pgdata"
LOG_FILE = LOCAL / "pgdata.log"
ROLES_SQL = PLATFORM / "deploy" / "postgres" / "init" / "01-roles.sql"
PORT = int(os.environ.get("AIFP_LOCAL_PG_PORT", "54329"))
HOST = "127.0.0.1"
DATABASE = "aifp"
OWNER = "aifp_owner"

WINDOWS = os.name == "nt"
BIN = ENV_PREFIX / ("Library/bin" if WINDOWS else "bin")
EXE = ".exe" if WINDOWS else ""
MICROMAMBA = LOCAL / "bin" / f"micromamba{EXE}"
MICROMAMBA_URL = (
    "https://github.com/mamba-org/micromamba-releases/releases/latest/download/"
    + ("micromamba-win-64" if WINDOWS else "micromamba-linux-64")
)


def tool(name: str) -> str:
    path = BIN / f"{name}{EXE}"
    if not path.exists():
        msg = f"{path} not found; run `python deploy/scripts/local_postgres.py setup` first"
        raise SystemExit(msg)
    return str(path)


def run(*argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), check=check, capture_output=True, text=True)  # noqa: S603


def psql(sql: str, database: str = DATABASE) -> str:
    result = run(tool("psql"), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", HOST,
                 "-p", str(PORT), "-U", OWNER, "-d", database, "-c", sql)
    return result.stdout.strip()


def setup() -> None:
    if not MICROMAMBA.exists():
        MICROMAMBA.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(MICROMAMBA_URL, timeout=120) as response:  # noqa: S310
            MICROMAMBA.write_bytes(response.read())
        MICROMAMBA.chmod(0o755)
    if not (BIN / f"postgres{EXE}").exists():
        subprocess.run(  # noqa: S603
            [str(MICROMAMBA), "create", "-y", "-q", "-p", str(ENV_PREFIX), "-c", "conda-forge",
             "--override-channels", "postgresql=16", "pgvector"],
            check=True,
            env={**os.environ, "MAMBA_ROOT_PREFIX": str(LOCAL / "mamba")},
        )


def is_running() -> bool:
    return run(tool("pg_ctl"), "-D", str(DATA_DIR), "status", check=False).returncode == 0


def up() -> None:
    if not (DATA_DIR / "PG_VERSION").exists():
        run(tool("initdb"), "-D", str(DATA_DIR), "-U", OWNER, "--auth=trust", "-E", "UTF8",
            "--locale=C")
    if not is_running():
        # No pipes: the detached server inherits our handles, and a captured pipe would never
        # reach EOF (subprocess.run would hang on Windows). Output goes to LOG_FILE instead.
        subprocess.run(  # noqa: S603
            [tool("pg_ctl"), "-D", str(DATA_DIR), "-l", str(LOG_FILE), "-w",
             "-o", f"-p {PORT} -c listen_addresses={HOST}", "start"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if psql(f"SELECT 1 FROM pg_database WHERE datname = '{DATABASE}'", "postgres") != "1":
        psql(f"CREATE DATABASE {DATABASE} OWNER {OWNER}", "postgres")
    if psql("SELECT 1 FROM pg_roles WHERE rolname = 'aifp_app'") != "1":
        run(tool("psql"), "-X", "-v", "ON_ERROR_STOP=1", "-h", HOST, "-p", str(PORT), "-U", OWNER,
            "-d", DATABASE, "-f", str(ROLES_SQL))


def env_vars() -> dict[str, str]:
    base = f"{HOST}:{PORT}/{DATABASE}"
    app = f"postgresql+asyncpg://aifp_app:aifp_app_dev@{base}"
    owner = f"postgresql+asyncpg://{OWNER}:aifp_owner_dev@{base}"
    system = f"postgresql+asyncpg://aifp_system:aifp_system_dev@{base}"
    return {
        "AIFP_TEST_DATABASE_URL": app,
        "AIFP_TEST_DATABASE_MIGRATION_URL": owner,
        "AIFP_TEST_DATABASE_SYSTEM_URL": system,
        "AIFP_DATABASE_URL": app,
        "AIFP_DATABASE_MIGRATION_URL": owner,
        "AIFP_DATABASE_SYSTEM_URL": system,
    }


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "up"
    if command == "setup":
        setup()
        sys.stdout.write(f"PostgreSQL ready in {ENV_PREFIX}\n")
        return 0
    if command == "down":
        if is_running():
            run(tool("pg_ctl"), "-D", str(DATA_DIR), "-m", "fast", "stop")
        sys.stdout.write("local postgres stopped\n")
        return 0
    if command == "reset":
        if is_running():
            run(tool("pg_ctl"), "-D", str(DATA_DIR), "-m", "fast", "stop")
        shutil.rmtree(DATA_DIR, ignore_errors=True)
        sys.stdout.write("local postgres data removed\n")
        return 0

    up()
    variables = env_vars()
    if command in {"up", "env"}:
        sys.stdout.writelines(f"{key}={value}\n" for key, value in variables.items())
        return 0
    if command in {"test", "scenario"}:
        marker = "integration" if command == "test" else "scenario"
        result = subprocess.run(  # noqa: S603
            ["uv", "run", "--directory", str(PLATFORM / "backend"), "pytest",  # noqa: S607
             "-m", marker, *argv[2:]],
            env={**os.environ, **variables, "AIFP_REQUIRE_INTEGRATION": "1"},
            check=False,
        )
        return result.returncode
    sys.stderr.write(f"unknown command {command!r}; use setup | up | env | test | scenario | down | reset\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
