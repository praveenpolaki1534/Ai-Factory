"""Gates through a live sandbox-runner on a real Docker engine (08 Parts B and C): the worker's
client, the runner, a hardened container and its PostgreSQL sidecar, end to end.

The runner is started from its own virtualenv (``platform/sandbox-runner/.venv``) on a free port,
with the test's workspace as its workspace root. Skipped without Docker, the sandbox image, the
PostgreSQL image or that virtualenv::

    docker build -t aifp/sbx-python312:latest platform/sandbox-images/python312
    (cd platform/sandbox-runner && uv sync)
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.runtime import Outcome
from aifp.analysis import aspnet, express, flaskapp, introspection, spring
from aifp.analysis.laravel import extract as laravel_extract
from aifp.gates.runner import GateOutcome, GateRunner, SourceRun
from aifp.migration import dataload, golden, recording, snapshot
from aifp.migration import ui as ui_choice
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_db_migration_gate import ENV, INI, MAKO
from tests.integration.test_frontend_gates import FILES as WEB_FILES

pytestmark = pytest.mark.docker
RUNNER_DIR = Path(__file__).resolve().parents[3] / "sandbox-runner"
RUNNER_PYTHON = RUNNER_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
IMAGES = ("aifp/sbx-python312:latest", "postgres:16-alpine")
SECRET = "r" * 40


def _project_containers(project: object) -> list[str]:
    """The sandbox and database containers of one project on the engine, running or not. Other
    projects' containers (the live stack's previews and runs share the engine) do not count."""
    names = subprocess.run(
        [
            shutil.which("docker") or "docker",
            "ps",
            "--all",
            "--filter",
            f"label=aifp.project={project}",
            "--format",
            "{{.Names}}",
        ],
        capture_output=True,
        check=True,
    ).stdout.decode()
    return names.split()


APP = """import os

from fastapi import FastAPI
from sqlalchemy import create_engine, text

app = FastAPI()
engine = create_engine(os.environ["DATABASE_URL"])


@app.get("/health")
def health() -> dict[str, object]:
    with engine.connect() as connection:
        count = connection.execute(text("select count(*) from items")).scalar_one()
    return {"status": "ok", "items": count}
"""
ITEMS = '''"""items"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "items",
        sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tags", postgresql.JSONB, nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_table("items")
'''
TESTS = """import os

from sqlalchemy import create_engine, text


def test_runs_on_its_own_empty_postgres() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as connection:
        assert connection.dialect.name == "postgresql"
        name = connection.execute(text("select current_database()")).scalar_one()
        tables = connection.execute(
            text("select count(*) from information_schema.tables where table_schema = 'public'")
        ).scalar_one()
    assert name.startswith("d_")
    assert tables == 0
"""

API_TEST = """import os

import httpx


def test_health_over_http() -> None:
    answer = httpx.get(os.environ["APP_BASE_URL"] + "/health", timeout=10)
    assert answer.json() == {"status": "ok", "items": 0}
"""


def _ready() -> str | None:
    binary = shutil.which("docker")
    if binary is None or not RUNNER_PYTHON.is_file():
        return None
    try:
        for image in IMAGES:
            done = subprocess.run(
                [binary, "image", "inspect", image], capture_output=True, timeout=20, check=False
            )
            if done.returncode != 0:
                return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    return binary


PROXY_IMAGE = "ubuntu/squid:6.6-24.04_beta"
PROXY_CONFIG = Path(__file__).resolve().parents[3] / "deploy" / "egress-proxy"


@contextlib.contextmanager
def _egress(conf_dir: Path) -> Iterator[str | None]:
    """The allowlisting proxy (08 §C8) with ``conf_dir`` as its ``conf.d``, on an internal
    network; None when Docker or the proxy image is missing."""
    docker = _ready()
    if docker is None:
        yield None
        return
    if subprocess.run([docker, "image", "inspect", PROXY_IMAGE], capture_output=True).returncode:
        yield None
        return
    tag = os.urandom(4).hex()
    network, proxy = f"aifp-egress-it-{tag}", f"aifp-proxy-it-{tag}"

    def run(*args: str, check: bool = True) -> None:
        subprocess.run([docker, *args], capture_output=True, timeout=120, check=check)

    try:
        run("network", "create", "--internal", network)
        run(
            "run", "--detach", "--name", proxy, "--network", network,
            "--network-alias", "egress-proxy",
            "--volume", f"{PROXY_CONFIG / 'squid.conf'}:/etc/squid/squid.conf:ro",
            "--volume", f"{conf_dir}:/etc/squid/conf.d:ro",
            PROXY_IMAGE,
        )  # fmt: skip
        run("network", "connect", "bridge", proxy)  # the proxy's way out
        yield network
    finally:
        run("rm", "--force", proxy, check=False)
        run("network", "rm", network, check=False)


@pytest.fixture
def egress_network() -> Iterator[str | None]:
    """The allowlisting proxy with the repository's allowlist, when its image is present."""
    with _egress(PROXY_CONFIG / "conf.d") as network:
        yield network


# The organization opt-in of 09 SC-32: Composer downloads most packages from GitHub.
GITHUB_DOWNLOADS = "api.github.com codeload.github.com objects.githubusercontent.com"


@pytest.fixture
def github_egress_network(tmp_path: Path) -> Iterator[str | None]:
    """The proxy with GitHub's download hosts opted in, as an organization would for PHP."""
    conf = tmp_path / "conf.d"
    shutil.copytree(PROXY_CONFIG / "conf.d", conf)
    line = f"acl registries_optional dstdomain {GITHUB_DOWNLOADS}"
    (conf / "registries-optional.conf").write_text(line + "\n", encoding="utf-8")
    with _egress(conf) as network:
        yield network


@contextlib.contextmanager
def _runner_process(workspace_root: Path, network: str | None) -> Iterator[str]:
    """A sandbox-runner from its own virtualenv on a free port; yields its URL."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("AIFP_")},
        "AIFP_ENV": "local",
        "AIFP_SANDBOX_RUNTIME": "runc",
        "AIFP_WORKSPACE_ROOT": str(workspace_root),
        "AIFP_SANDBOX_RUNNER_KEYS": f"worker:{SECRET}",
        **({"AIFP_EGRESS_NETWORK": network} if network else {}),
    }
    process = subprocess.Popen(
        [
            str(RUNNER_PYTHON),
            "-m",
            "uvicorn",
            "sandbox_runner.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=RUNNER_DIR,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(f"{url}/healthz", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("the sandbox-runner did not start")
                time.sleep(0.3)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(15)


@pytest.fixture
def runner(workspace: WorkspaceService, egress_network: str | None) -> Iterator[str]:  # noqa: F811
    if _ready() is None:
        pytest.skip("needs Docker, the sandbox and PostgreSQL images, and the runner's virtualenv")
    with _runner_process(workspace.root, egress_network) as url:
        yield url


def report(files: list[str]) -> list[tuple[str, dict[str, Any]]]:
    return [("task.report", {"status": "completed", "summary": "Done.", "changed_files": files})]


async def test_gates_run_in_a_container_with_postgres(world: World, runner: str) -> None:  # noqa: F811
    w = world
    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root)
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=90
    )
    await plan(
        w,
        task(
            "service",
            owned_paths=["app/**", "tests/**", "migrations/**", "alembic.ini"],
            gates=["compile", "db_migration", "unit_tests", "backend_start", "api_tests"],
        ),
    )
    files = {
        "app/__init__.py": "",
        "app/main.py": APP,
        "tests/test_db.py": TESTS,
        "tests/api/test_health.py": API_TEST,
        "alembic.ini": INI,
        "migrations/env.py": ENV,
        "migrations/script.py.mako": MAKO,
        "migrations/versions/0001_items.py": ITEMS,
    }
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    try:
        outcome = await w.execute("service")
    finally:
        await client.aclose()
    service = await w.task("service")
    assert outcome is Outcome.REPORTED, service.last_error
    assert (service.status, service.merged_commit is not None) == ("completed", True)
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'metrics' ->> 'database', "
        "cardinality(evidence_exec_ids) FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", None, 1),
        ("db_migration", "pass", "postgres", 3),  # PostgreSQL-only DDL, up, down and up again
        ("unit_tests", "pass", "postgres", 1),
        ("backend_start", "pass", "postgres", 2),  # the migration, then a healthy server
        ("api_tests", "pass", "postgres", 3),  # migration, server, the suite over HTTP
    ]
    sandboxes = await owner_sql(w.owner_url, "SELECT runner_host, status FROM sandbox_environments")
    assert [tuple(s) for s in sandboxes] == [("127.0.0.1", "destroyed")]
    # Nothing is left on the engine, and nothing the gates wrote reached the repository.
    assert not _project_containers(w.project)
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not list(tree.glob(".aifp-*"))


NODE_IMAGE = "aifp/sbx-node22:latest"


async def test_frontend_gates_run_in_the_node_image(world: World, runner: str) -> None:  # noqa: F811
    """A frontend in ``frontend/`` next to a backend: its gates run in a second sandbox of the
    Node image, in that directory, and both sandboxes are removed afterwards."""
    docker = shutil.which("docker") or "docker"
    if subprocess.run([docker, "image", "inspect", NODE_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {NODE_IMAGE} image")
    w = world
    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root)
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=90
    )
    await plan(
        w,
        task(
            "app",
            owned_paths=["app/**", "frontend/**"],
            gates=["compile", "frontend_start", "build"],
        ),
    )
    files = {"app/__init__.py": "", "app/main.py": "X = 1\n", **WEB_FILES}
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    try:
        outcome = await w.execute("app")
    finally:
        await client.aclose()
    app = await w.task("app")
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'blockers' FROM quality_gate_results "
        "ORDER BY created_at",
    )
    # `compile` runs for both stacks; the frontend's `tsc` is not installed here, so it fails
    # and the frontend gates are held back: the prerequisite rule holds across stacks.
    assert [(g[0], g[1]) for g in gates] == [
        ("compile", "fail"),
        ("frontend_start", "not_run"),
        ("build", "not_run"),
    ], gates
    assert outcome is Outcome.FAILED, app.last_error
    assert not _project_containers(w.project)


async def test_frontend_starts_and_builds_in_the_node_image(world: World, runner: str) -> None:  # noqa: F811
    docker = shutil.which("docker") or "docker"
    if subprocess.run([docker, "image", "inspect", NODE_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {NODE_IMAGE} image")
    w = world
    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root)
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=90
    )
    await plan(w, task("web", owned_paths=["frontend/**"], gates=["frontend_start", "build"]))
    w.provider.turns = [
        [
            ("fs.write_new", {"path": path, "content": content})
            for path, content in WEB_FILES.items()
        ],
        report(sorted(WEB_FILES)),
    ]
    try:
        outcome = await w.execute("web")
    finally:
        await client.aclose()
    web = await w.task("web")
    assert outcome is Outcome.REPORTED, web.last_error
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'metrics' FROM quality_gate_results "
        "ORDER BY created_at",
    )
    assert [(g[0], g[1]) for g in gates] == [("frontend_start", "pass"), ("build", "pass")]
    assert gates[0][2] == {"probe": "/", "status_code": 200}
    assert gates[1][2]["dist_files"] == 2
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not (tree / "frontend" / "dist").exists()
    assert not _project_containers(w.project)


VITE = {
    "frontend/package.json": """{
  "name": "web",
  "private": true,
  "type": "module",
  "scripts": { "dev": "vite", "build": "tsc --noEmit -p . && vite build" },
  "dependencies": { "react": "^18.3.1", "react-dom": "^18.3.1" },
  "devDependencies": {
    "@types/react": "^18.3.12",
    "@types/react-dom": "^18.3.1",
    "@vitejs/plugin-react": "^4.3.4",
    "typescript": "^5.6.3",
    "vite": "^5.4.11",
    "vitest": "^2.1.8"
  }
}
""",
    "frontend/tsconfig.json": """{
  "compilerOptions": {
    "target": "ES2022",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "moduleResolution": "bundler",
    "jsx": "react-jsx",
    "strict": true,
    "noEmit": true,
    "skipLibCheck": true,
    "isolatedModules": true
  },
  "include": ["src"]
}
""",
    "frontend/vite.config.ts": """import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({ plugins: [react()] });
""",
    "frontend/index.html": """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8" /><title>Web</title></head>
  <body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body>
</html>
""",
    "frontend/src/main.tsx": """import { createRoot } from "react-dom/client";

import { App } from "./App";

createRoot(document.getElementById("root") as HTMLElement).render(<App />);
""",
    "frontend/src/App.tsx": """import { total } from "./total";

export function App() {
  return <p>Total: {total([1, 2, 3])}</p>;
}
""",
    "frontend/src/total.ts": """export function total(values: number[]): number {
  return values.reduce((sum, value) => sum + value, 0);
}
""",
    "frontend/src/total.test.ts": """import { expect, test } from "vitest";

import { total } from "./total";

test("adds the values", () => {
  expect(total([1, 2, 3])).toBe(6);
});
""",
}


async def test_a_real_vite_project_installs_checks_tests_starts_and_builds(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """The whole frontend path for real (08 §B2, §C8): `npm install` through the allowlisting
    proxy, `tsc`, `vitest`, the Vite dev server and `vite build`, in the Node image. Needs the
    proxy image and Internet access to the npm registry."""
    docker = shutil.which("docker") or "docker"
    if egress_network is None:
        pytest.skip(f"needs the {PROXY_IMAGE} image")
    if subprocess.run([docker, "image", "inspect", NODE_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {NODE_IMAGE} image")
    w = world
    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root, egress=True)
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=120
    )
    await plan(
        w,
        task(
            "web",
            owned_paths=["frontend/**"],
            gates=["install", "compile", "unit_tests", "frontend_start", "build"],
        ),
    )
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in VITE.items()],
        report(sorted(VITE)),
    ]
    try:
        outcome = await w.execute("web")
    finally:
        await client.aclose()
    web = await w.task("web")
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'metrics', result -> 'blockers' "
        "FROM quality_gate_results ORDER BY created_at",
    )
    assert [(g[0], g[1]) for g in gates] == [
        ("install", "pass"),
        ("compile", "pass"),
        ("unit_tests", "pass"),
        ("frontend_start", "pass"),
        ("build", "pass"),
    ], gates
    assert outcome is Outcome.REPORTED, web.last_error
    metrics = {g[0]: g[2] for g in gates}
    assert metrics["unit_tests"]["framework"] == "vitest"
    assert metrics["unit_tests"]["tests_total"] == 1
    assert metrics["frontend_start"] == {"probe": "/", "status_code": 200}
    assert metrics["build"]["dist_files"] >= 2
    [run] = await owner_sql(w.owner_url, "SELECT suite_kind, framework, status FROM test_runs")
    assert tuple(run) == ("unit", "vitest", "passed")
    # What was merged is the source only: no dependencies and no build output.
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    tracked = subprocess.run(  # noqa: ASYNC221
        ["git", "ls-files"],
        cwd=tree,
        capture_output=True,
        check=True,
    ).stdout.decode()
    assert "frontend/src/App.tsx" in tracked
    assert "node_modules" not in tracked
    assert "dist/" not in tracked


PHP_IMAGE = "aifp/sbx-php83:latest"


def _remove_vendor(project: Path) -> None:
    """Remove a PHP project's vendor/, whose paths exceed Windows' 260 characters: the workspace
    fixture's own cleanup cannot remove them without the extended-length prefix. Retried, since
    the sandbox's container may still hold the mount for a moment after it was released."""
    vendor = project / "vendor"
    long_path = f"\\\\?\\{vendor.resolve()}" if os.name == "nt" else str(vendor)
    for _ in range(10):
        shutil.rmtree(long_path, ignore_errors=True)
        if not vendor.exists():
            return
        time.sleep(1)


LARAVEL = Path(__file__).resolve().parents[3] / "fixtures" / "laravel-mini"


@pytest.fixture
def laravel_runner(
    workspace: WorkspaceService,  # noqa: F811
    github_egress_network: str | None,
) -> Iterator[str]:
    docker = _ready()
    if (
        docker is None
        or subprocess.run([docker, "image", "inspect", PHP_IMAGE], capture_output=True).returncode
    ):
        pytest.skip(f"needs Docker, {PHP_IMAGE}, PostgreSQL and the runner's virtualenv")
    if github_egress_network is None:
        pytest.skip(f"needs the egress proxy image {PROXY_IMAGE}")
    with _runner_process(workspace.root, github_egress_network) as url:
        yield url


async def test_a_laravel_application_runs_its_baseline_in_the_php_image(
    world: World,  # noqa: F811
    laravel_runner: str,
) -> None:
    """laravel-mini, a Laravel 11 application, through the gates a modernize run's baseline uses
    (10 E7.8): Composer installs it through the egress proxy with GitHub's download hosts opted
    in (09 SC-32), PHP checks its syntax, Artisan migrates a PostgreSQL sidecar up, down one and
    up again, PHPUnit runs its 8 feature tests on PostgreSQL, and PHP's server answers ``/up`` in
    development and production settings. Needs Internet access for Packagist and GitHub."""
    w = world
    root = w.executor.workspace.root
    # Laid out as the workspace is: <org>/<project>/<directory>.
    project = root / str(w.org) / str(w.project) / "laravel-it"
    shutil.copytree(LARAVEL, project, ignore=shutil.ignore_patterns("vendor"))
    client = RunnerSandbox(
        laravel_runner, key_id="worker", secret=SECRET, workspace_root=root, egress=True
    )
    gates = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=120)
    wanted = ["install", "compile", "db_migration", "regression_tests", "backend_start", "runtime"]
    try:
        outcomes = await gates.run(
            organization_id=w.org,
            project_id=w.project,
            run_id=w.run_id,
            task_id=None,
            gates=wanted,
            workdir=project,
            commit_sha="7" * 40,
            scope="checkpoint",
            checkpoint_name="baseline",
            baseline=True,
        )
    finally:
        await client.aclose()
        _remove_vendor(project)
    by_gate = {o.gate_type: o for o in outcomes}
    assert {g: o.status for g, o in by_gate.items()} == dict.fromkeys(wanted, "pass"), {
        g: (o.reason, [b.get("summary") for b in o.blockers[:2]])
        for g, o in by_gate.items()
        if o.status != "pass"
    }
    assert by_gate["db_migration"].metrics["database"] == "postgres"
    tests = by_gate["regression_tests"].metrics
    assert (tests["tests_total"], tests["tests_passed"], tests["tests_failed"]) == (8, 8, 0)
    runs = await owner_sql(
        w.owner_url,
        "SELECT suite_kind, is_baseline, framework, tests_total, tests_passed FROM test_runs "
        "WHERE run_id = :r",
        {"r": w.run_id},
    )
    assert [tuple(r) for r in runs] == [("unit", True, "phpunit", 8, 8)]
    files = await owner_sql(
        w.owner_url, "SELECT DISTINCT file_path FROM test_results ORDER BY file_path"
    )
    # PHPUnit reports paths inside the sandbox; the platform keeps them repository-relative.
    assert [f[0] for f in files] == ["tests/Feature/CommentTest.php", "tests/Feature/PostTest.php"]
    assert not _project_containers(w.project)
    assert not list(project.glob(".aifp-*"))


DOTNET_IMAGE = "aifp/sbx-dotnet8:latest"
PLAYWRIGHT_IMAGE = "aifp/sbx-playwright:latest"
DOTNET = Path(__file__).resolve().parents[3] / "fixtures" / "dotnet-mini"


@pytest.fixture
def dotnet_runner(
    workspace: WorkspaceService,  # noqa: F811
    egress_network: str | None,
) -> Iterator[str]:
    docker = _ready()
    if (
        docker is None
        or subprocess.run(
            [docker, "image", "inspect", DOTNET_IMAGE], capture_output=True
        ).returncode
    ):
        pytest.skip(f"needs Docker, {DOTNET_IMAGE}, PostgreSQL and the runner's virtualenv")
    if egress_network is None:
        pytest.skip(f"needs the egress proxy image {PROXY_IMAGE}")
    with _runner_process(workspace.root, egress_network) as url:
        yield url


async def test_an_aspnet_core_application_runs_its_baseline_in_the_dotnet_image(
    world: World,  # noqa: F811
    dotnet_runner: str,
) -> None:
    """dotnet-mini, an ASP.NET Core 8 application, through the gates a modernize run's baseline
    uses (10 E7.8): NuGet restores the solution through the egress proxy's default allowlist,
    the solution builds, EF Core migrates a SQLite file up, down to empty and up again, `dotnet
    test` runs its 4 xUnit tests with a TRX report, and the application answers ``/health`` in
    development and in production (a Release build). Needs Internet access for nuget.org."""
    w = world
    root = w.executor.workspace.root
    project = root / str(w.org) / str(w.project) / "dotnet-it"
    shutil.copytree(DOTNET, project, ignore=shutil.ignore_patterns("bin", "obj"))
    client = RunnerSandbox(
        dotnet_runner, key_id="worker", secret=SECRET, workspace_root=root, egress=True
    )
    gates = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=180)
    wanted = ["install", "compile", "db_migration", "regression_tests", "backend_start", "runtime"]
    try:
        outcomes = await gates.run(
            organization_id=w.org,
            project_id=w.project,
            run_id=w.run_id,
            task_id=None,
            gates=wanted,
            workdir=project,
            commit_sha="8" * 40,
            scope="checkpoint",
            checkpoint_name="baseline",
            baseline=True,
        )
    finally:
        await client.aclose()
    by_gate = {o.gate_type: o for o in outcomes}
    failing = await owner_sql(
        w.owner_url,
        "SELECT test_id, left(failure_message, 600) FROM test_results "
        "WHERE status IN ('failed', 'error')",
    )
    assert not failing, [tuple(f) for f in failing]
    assert {g: o.status for g, o in by_gate.items()} == dict.fromkeys(wanted, "pass"), {
        g: (o.reason, [b.get("summary") for b in o.blockers[:2]])
        for g, o in by_gate.items()
        if o.status != "pass"
    }
    migration = by_gate["db_migration"].metrics
    assert (migration["tool"], migration["database"]) == ("ef-core", "sqlite")
    assert [migration[s] for s in ("upgrade", "downgrade", "reapply")] == ["ok"] * 3
    tests = by_gate["regression_tests"].metrics
    assert (tests["tests_total"], tests["tests_passed"], tests["tests_failed"]) == (4, 4, 0)
    runs = await owner_sql(
        w.owner_url,
        "SELECT suite_kind, is_baseline, framework, tests_total, tests_passed FROM test_runs "
        "WHERE run_id = :r",
        {"r": w.run_id},
    )
    assert [tuple(r) for r in runs] == [("unit", True, "vstest", 4, 4)]
    results = await owner_sql(
        w.owner_url, "SELECT DISTINCT test_id, file_path FROM test_results ORDER BY test_id"
    )
    # TRX names classes; the platform finds the file that declares each one.
    assert {r[1] for r in results} == {"tests/DotnetMini.Tests/ProductsTests.cs"}
    assert "DotnetMini.Tests.ProductsTests::Health_answers_ok" in {r[0] for r in results}
    assert by_gate["runtime"].metrics["status_code"] == 200
    # No PostgreSQL sidecar for a stack that cannot use it, nothing left on the engine, and no
    # report, database or Release build left in the project.
    assert not _project_containers(w.project)
    assert not list(project.glob(".aifp-*"))
    assert not (project / "bin" / "Release").exists()


async def _record(
    world: World,  # noqa: F811
    runner_url: str,
    fixture: Path,
    name: str,
    model: dict[str, Any],
    pages: list[dict[str, str]] | None = None,
    seed: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], Path, dict[str, Any], SourceRun]:
    """The fixture's static golden cases recorded on the fixture running in its own image, its
    framework's route listing checked against the AppModel (15 §5.2), and with ``pages`` their
    screenshots (P6 UI slice 2)."""
    w = world
    root = w.executor.workspace.root
    project = root / str(w.org) / str(w.project) / name
    shutil.copytree(fixture, project, ignore=shutil.ignore_patterns("vendor", "bin", "obj"))
    client = RunnerSandbox(runner_url, key_id="worker", secret=SECRET, workspace_root=root,
                           egress=True)  # fmt: skip
    gates = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=180)
    cases = golden.cases(model)
    try:
        ran = await gates.run_source(
            organization_id=w.org, project_id=w.project, run_id=w.run_id, workdir=project,
            cases=cases, introspect=True, pages=pages, seed=seed,
            seeded_cases=(lambda tables: golden.seeded(model, tables)) if seed else None,
            effect_tables=dataload.entity_tables(model) if seed else None,
        )  # fmt: skip
    finally:
        await client.aclose()
        _remove_vendor(project)
    assert ran.answers is not None, ran.reason
    seeded_id = snapshot.snapshot_id(ran.snapshot) if ran.snapshot is not None else None
    merged, summary = recording.merge(
        [*cases, *ran.seeded_cases], ran.answers, seeded_id or recording.SNAPSHOT
    )
    listing = (
        introspection.coverage(model, introspection.listed_routes(ran.routes), ran.tool or "")
        if ran.routes is not None
        else introspection.not_checked(ran.routes_reason or "")
    )
    return merged, summary, project, listing, ran


async def test_golden_cases_are_recorded_on_the_running_dotnet_source(
    world: World,  # noqa: F811
    dotnet_runner: str,
) -> None:
    """15 §5.8 on dotnet-mini: its static cases sent to the application started in production in
    the dotnet8 image on a migrated empty database; what it answers becomes the expectation."""
    cases, summary, project, listing, ran = await _record(
        world, dotnet_runner, DOTNET, "dotnet-rec", aspnet.extract(DOTNET), seed=True
    )
    # P6 slice 14: the application started with --seed on its migrated SQLite database, and the
    # file read back by the worker: the administrator with an Identity v3 hash, their role and the
    # product, the data TS-H's migration carries.
    assert ran.snapshot is not None, ran.snapshot_reason
    tables = {t["table"]: t for t in ran.snapshot}
    [admin] = tables["AspNetUsers"]["rows"]
    assert (admin["Email"], admin["UserName"]) == ("admin@example.test", "admin@example.test")
    assert str(admin["PasswordHash"]).startswith("AQAAAA")  # 0x01: the v3 PBKDF2 format
    assert [r["Name"] for r in tables["AspNetRoles"]["rows"]] == ["Admin"]
    assert len(tables["AspNetUserRoles"]["rows"]) == 1
    [kettle] = tables["Products"]["rows"]
    assert (kettle["Name"], kettle["Stock"]) == ("Seeded kettle", 3)
    # No runtime route listing for ASP.NET Core yet (the Roslyn extractor, 15 §5.2).
    assert listing == introspection.not_checked(
        "the framework's route listing is not available for this stack"
    )
    by_kind: dict[str, int] = {}
    for case in cases:
        if case["origin"] == "recorded":
            by_kind[case["kind"]] = by_kind.get(case["kind"], 0) + 1
    seeded_kinds = {"existing", "sign_in", "signed_in"}
    seeded = {c["case_id"]: c for c in cases if c["kind"] in ("existing", "sign_in", "signed_in")}
    statuses = [(k, c["expected"].get("status", c["expected"].get("signed_in")),
                 c.get("recorded_statuses")) for k, c in seeded.items()]  # fmt: skip
    # dotnet-mini does not validate its product body: {} saves a nameless product, and a second
    # one breaks the unique name (the sign-in's probe made the first). The source failing is
    # reported with what its server said, never kept as the behaviour.
    assert [e["case_id"] for e in summary["source_errors"]] == [
        "GC-post-api-products-invalid-signed_in",
        "GC-put-api-products-id-int-invalid-signed_in",
    ], statuses
    assert ran.source_log  # what the server printed (best effort: a tail of its log)
    assert {k: v for k, v in by_kind.items() if k not in seeded_kinds} == {
        "literal": 1, "listing": 1, "missing": 1, "constraint": 3, "anonymous": 6,
    }, statuses  # fmt: skip
    # P6 slice 15: the seeded administrator signs in at Identity's POST /login with the
    # seeder's password and is sent on with the bearer token it answered; a wrong password is
    # refused. The writes as the administrator follow, the delete last (its Admin role).
    assert seeded["GC-seeded-user-sign_in"]["expected"] == {"signed_in": True}, statuses
    assert seeded["GC-wrong-password-sign_in"]["expected"] == {"signed_in": False}, statuses
    shown = seeded["GC-get-api-products-id-int-existing"]["expected"]
    assert (shown["status"], shown["body"]["name"]) == (200, "Seeded kettle"), statuses
    made = seeded["GC-post-api-products-valid-signed_in"]["expected"]
    assert made["status"] == 201, statuses
    assert [len(e["added"]) for e in made["db_effects"].values()] == [1], made["db_effects"]
    gone = seeded["GC-delete-api-products-id-int-valid-signed_in"]["expected"]
    assert gone["status"] == 204, statuses
    assert gone["db_effects"]["Products"]["removed"] == 1, gone["db_effects"]
    assert summary["unanswered"] == []  # predictions may disagree (ASP.NET answers 400)
    health = next(c for c in cases if c["kind"] == "literal")
    assert health["expected"] == {"status": 200, "body": {"status": "ok"}}
    products = next(c for c in cases if c["kind"] == "listing")
    assert products["expected"] == {"status": 200, "body": "<any:array>"}
    assert not _project_containers(world.project)
    assert not list(project.glob(".aifp-*"))


async def test_golden_cases_are_recorded_on_the_running_laravel_source(
    world: World,  # noqa: F811
    laravel_runner: str,
) -> None:
    """15 §5.8 on laravel-mini, in the php83 image with its PostgreSQL sidecar: Laravel's own
    401 and 404 bodies and its paginator, as the source answers them; its login page
    photographed in the same session (P6 UI slice 2); and its own seeder run after the recording,
    the seeded rows read back by the runner (P6 slice 8)."""
    inspect = [shutil.which("docker") or "docker", "image", "inspect", PLAYWRIGHT_IMAGE]
    if subprocess.run(inspect, capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {PLAYWRIGHT_IMAGE} image")
    model = laravel_extract(LARAVEL)
    cases, summary, project, listing, ran = await _record(
        world, laravel_runner, LARAVEL, "laravel-rec", model,
        pages=[{"key": "UI-auth-login", "path": "/login"}], seed=True,
    )  # fmt: skip
    # P6 UI slice 2: the login page as the running source shows it, taken by the runner's
    # browser companion in the source's network namespace, in the same session.
    assert ran.shots is not None, ran.shots_reason
    [shot] = ran.shots
    assert (shot["key"], shot["status"], shot["title"], shot["error"]) == (
        "UI-auth-login", 200, "Log in", None,
    )  # fmt: skip
    assert shot["png"] is not None
    assert shot["png"].startswith(bytes([0x89, 0x50, 0x4E, 0x47]))
    assert shot["console_errors"] == []
    # P6 UI slice 3: the page measured, as the brief of a rebuild quotes it.
    header = next(o for o in shot["outline"] if o["tag"] == "header")
    assert header["style"]["background"] == "rgb(44, 62, 80)"
    assert "header 42 px tall across the top, background #2c3e50" in ui_choice.measured(
        shot["outline"]
    )
    # P5 exit criterion 2: the API inventory matches `php artisan route:list` 100%.
    assert (listing["status"], listing["tool"]) == ("checked", "artisan route:list")
    assert (listing["routes"], listing["covered"], listing["complete"]) == (9, 9, True)
    assert (listing["missing"], listing["static_only"]) == ([], [])
    recorded = [c for c in cases if c["origin"] == "recorded"]
    assert {c["kind"] for c in recorded} == {
        "listing", "missing", "anonymous", "existing", "sign_in", "signed_in",
    }  # fmt: skip
    # 6 static ones, 3 only the seed data answers (P6 slice 10), 7 as the seeded user (slice 11).
    assert len(recorded) == 18  # and since P6 slice 13, 2 refused by the post policy
    assert summary["source_errors"] == []  # no answer was the source failing
    assert {c["snapshot_id"] for c in recorded} == {snapshot.snapshot_id(ran.snapshot or [])}
    # P6 slice 10: the seeded admin signs in through the login form (CSRF token, session cookie)
    # with the seeder's password, its `$2y$` hash verified by Laravel, and is refused with a
    # wrong one: the probe, an empty POST /api/posts, is refused (401) or not (422).
    signing = {c["case_id"]: c["expected"] for c in recorded if c["kind"] == "sign_in"}
    statuses = [c.get("recorded_statuses") for c in recorded if c["kind"] == "sign_in"]
    assert signing == {
        "GC-seeded-user-sign_in": {"signed_in": True},
        "GC-wrong-password-sign_in": {"signed_in": False},
    }, statuses
    shown = next(c for c in recorded if c["kind"] == "existing")
    assert shown["expected"]["status"] == 200
    assert shown["expected"]["body"]["slug"] == "hello"
    assert shown["expected"]["body"]["author"]["email"] == "admin@example.test"
    assert "password" not in shown["expected"]["body"]["author"]  # $hidden
    # P6 slice 11: the writes as the seeded admin, each in its own signed-in session, in order:
    # Laravel's validation errors, then the store, the update and the comment, the delete last.
    signed = [c for c in recorded if c["kind"] == "signed_in"]
    assert [(c["case_id"], c["expected"]["status"]) for c in signed] == [
        ("GC-post-store-invalid-signed_in", 422),
        ("GC-post-update-invalid-signed_in", 422),
        ("GC-comment-store-invalid-signed_in", 422),
        # P6 slice 13: the writer, who does not own the admin's post, is refused by its policy.
        ("GC-post-update-denied-signed_in", 403),
        ("GC-post-destroy-denied-signed_in", 403),
        ("GC-post-store-valid-signed_in", 201),
        ("GC-post-update-valid-signed_in", 200),
        ("GC-comment-store-valid-signed_in", 201),
        ("GC-post-destroy-valid-signed_in", 204),
    ], [(c["case_id"], c["expected"]["status"], c.get("recorded_statuses")) for c in signed]
    invalid = signed[0]["expected"]["body"]
    assert (invalid["message"], sorted(invalid["errors"])) == ("<any:string>", ["body", "title"])
    # P6 slice 12: what each write did to the data, read through the runner around it.
    changed = {c["case_id"]: c["expected"].get("db_effects") for c in signed}
    assert [changed[c["case_id"]] for c in signed[:5]] == [{}] * 5, changed  # refused
    assert [
        (t, len(e["added"]), e["removed"], len(e["changed"]))
        for t, e in changed["GC-post-store-valid-signed_in"].items()
    ] == [("posts", 1, 0, 0)]
    [new_post] = changed["GC-post-store-valid-signed_in"]["posts"]["added"]
    assert (new_post["title"], new_post["slug"], new_post["user_id"]) == (
        "Golden case", "golden-case", "<any:integer>",
    )  # fmt: skip
    [edit] = changed["GC-post-update-valid-signed_in"]["posts"]["changed"]
    assert edit["columns"] == {"body": "Golden case (updated)", "title": "Golden case (updated)"}
    assert [t for t, e in changed["GC-comment-store-valid-signed_in"].items() if e["added"]] == [
        "comments"
    ]
    # Post uses SoftDeletes: the delete sets deleted_at, so no row goes and no comment cascades.
    soft = {"key": [edit["key"][0]], "columns": {"deleted_at": "<any:string>"}}
    assert changed["GC-post-destroy-valid-signed_in"] == {
        "posts": {"added": [], "removed": 0, "changed": [soft]},
    }
    stored = signed[5]["expected"]["body"]
    assert (stored["title"], stored["id"], stored["user_id"]) == (
        "Golden case", "<any:integer>", "<any:integer>",
    )  # fmt: skip
    assert (summary["unanswered"], summary["disagreed"]) == ([], [])
    anonymous = [c for c in recorded if c["kind"] == "anonymous"]
    assert {c["expected"]["status"] for c in anonymous} == {401}
    assert {json.dumps(c["expected"]["body"]) for c in anonymous} == {'{"message": "<any:string>"}'}
    page = next(c for c in recorded if c["kind"] == "listing")["expected"]["body"]
    assert (page["per_page"], page["current_page"], page["data"]) == (15, 1, "<any:array>")
    # P6 slice 8: DatabaseSeeder's admin and first post, as the source's own database holds them
    # (the password as Laravel's `hashed` cast stored it: bcrypt, `$2y$`).
    assert ran.snapshot is not None, ran.snapshot_reason
    tables = {t["table"]: t for t in ran.snapshot}
    assert {"users", "posts", "comments", "migrations"} <= set(tables)
    seeded = snapshot.summary(ran.snapshot)
    assert seeded["row_counts"]["users"] == 2  # the admin and, since P6 slice 13, a writer
    assert seeded["row_counts"]["posts"] == 1
    assert seeded["row_counts"]["comments"] == 0
    assert seeded["truncated"] == []
    admin = next(u for u in tables["users"]["rows"] if u["email"] == "admin@example.test")
    assert (admin["email"], admin["is_admin"]) == ("admin@example.test", True)
    assert str(admin["password"]).startswith("$2y$")
    assert tables["users"]["key"] == ["id"]
    [post] = tables["posts"]["rows"]
    assert (post["user_id"], post["slug"]) == (admin["id"], "hello")
    assert seeded["snapshot_id"] == snapshot.snapshot_id(ran.snapshot)
    assert not _project_containers(world.project)
    assert not list(project.glob(".aifp-*"))


EXPRESS = Path(__file__).resolve().parents[3] / "fixtures" / "express-mini"
NODE_IMAGE = "aifp/sbx-node22:latest"


async def test_golden_cases_are_recorded_on_the_running_express_source(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """P5 slice 10 on express-mini, legacy CommonJS Express 4, in the node22 image with its
    PostgreSQL sidecar: npm installs it through the proxy, Knex migrates the sidecar, the
    application's router stack is listed and checked against the static AppModel, its own 401
    bodies are recorded, and its EJS pages are photographed in the same session."""
    docker = shutil.which("docker") or "docker"
    for image in (NODE_IMAGE, PLAYWRIGHT_IMAGE):
        if subprocess.run([docker, "image", "inspect", image], capture_output=True).returncode:  # noqa: ASYNC221
            pytest.skip(f"needs the {image} image")
    if egress_network is None:
        pytest.skip(f"needs the egress proxy image {PROXY_IMAGE}")
    model = express.extract(EXPRESS)
    cases, summary, project, listing, ran = await _record(
        world, runner, EXPRESS, "express-rec", model,
        pages=[{"key": "UI-login", "path": "/login"}, {"key": "UI-home", "path": "/"}],
    )  # fmt: skip
    # The router stack as Express built it covers the AppModel: nothing missing, nothing extra.
    assert (listing["status"], listing["tool"]) == ("checked", "express router stack"), listing
    assert (listing["routes"], listing["covered"], listing["complete"]) == (15, 15, True)
    assert (listing["missing"], listing["static_only"]) == ([], [])
    recorded = [c for c in cases if c["origin"] == "recorded"]
    assert {c["kind"] for c in recorded} == {"literal", "anonymous"}
    assert len(recorded) == 13
    # The static expectations (the sign-in middleware's own body) are what the source answers.
    assert (summary["unanswered"], summary["disagreed"]) == ([], [])
    anonymous = [c for c in recorded if c["kind"] == "anonymous"]
    assert {json.dumps(c["expected"]) for c in anonymous} == {
        '{"status": 401, "body": {"error": "Unauthorized"}}'}  # fmt: skip
    # The pages as the running source shows them.
    assert ran.shots is not None, ran.shots_reason
    shots = {s["key"]: s for s in ran.shots}
    assert (shots["UI-login"]["status"], shots["UI-login"]["title"]) == (200, "Log in · Task board")
    assert shots["UI-home"]["title"] == "Task board · Task board"
    assert all(s["png"].startswith(bytes([0x89, 0x50, 0x4E, 0x47])) for s in ran.shots)
    header = next(o for o in shots["UI-login"]["outline"] if o["tag"] == "header")
    assert header["style"]["background"] == "rgb(11, 110, 79)"  # #0b6e4f, public/style.css
    assert not _project_containers(world.project)
    assert not list(project.glob(".aifp-*"))


FLASK = Path(__file__).resolve().parents[3] / "fixtures" / "flask-mini"
PYTHON_IMAGE = "aifp/sbx-python312:latest"


async def test_golden_cases_are_recorded_on_the_running_flask_source(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """P5 slice 11 on flask-mini, Flask 3 written the older way, in the python312 image with its
    PostgreSQL sidecar: pip installs it through the proxy, Flask-Migrate upgrades the sidecar,
    ``app.url_map`` is listed and checked against the static AppModel, the application's error
    handlers' bodies are recorded, and its Jinja pages are photographed in the same session."""
    docker = shutil.which("docker") or "docker"
    for image in (PYTHON_IMAGE, PLAYWRIGHT_IMAGE):
        if subprocess.run([docker, "image", "inspect", image], capture_output=True).returncode:  # noqa: ASYNC221
            pytest.skip(f"needs the {image} image")
    if egress_network is None:
        pytest.skip(f"needs the egress proxy image {PROXY_IMAGE}")
    model = flaskapp.extract(FLASK)
    cases, summary, project, listing, ran = await _record(
        world, runner, FLASK, "flask-rec", model,
        pages=[{"key": "UI-auth-login", "path": "/auth/login"}, {"key": "UI-index", "path": "/"}],
    )  # fmt: skip
    # Flask's own routes cover the AppModel: GET and POST of /auth/login are one rule.
    assert (listing["status"], listing["tool"]) == ("checked", "flask url_map"), listing
    assert (listing["routes"], listing["covered"], listing["complete"]) == (13, 13, True)
    assert (listing["missing"], listing["static_only"]) == ([], [])
    recorded = [c for c in cases if c["origin"] == "recorded"]
    by_kind: dict[str, int] = {}
    for case in recorded:
        by_kind[case["kind"]] = by_kind.get(case["kind"], 0) + 1
    assert by_kind == {"literal": 1, "listing": 1, "missing": 1, "constraint": 5, "anonymous": 7}
    assert (summary["unanswered"], summary["disagreed"]) == ([], [])
    missing = next(c for c in recorded if c["kind"] == "missing")
    assert missing["expected"] == {"status": 404, "body": {"error": "Not found"}}
    anonymous = {json.dumps(c["expected"]) for c in recorded if c["kind"] == "anonymous"}
    assert anonymous == {'{"status": 401, "body": {"error": "Login required"}}'}
    assert ran.shots is not None, ran.shots_reason
    shots = {s["key"]: s for s in ran.shots}
    assert (shots["UI-auth-login"]["status"], shots["UI-auth-login"]["title"]) == (
        200, "Log in · Library")  # fmt: skip
    assert shots["UI-index"]["title"] == "Books · Library"
    header = next(o for o in shots["UI-auth-login"]["outline"] if o["tag"] == "header")
    assert header["style"]["background"] == "rgb(107, 45, 45)"  # #6b2d2d, static/style.css
    assert not _project_containers(world.project)
    assert not list(project.glob(".aifp-*"))


SPRING = Path(__file__).resolve().parents[3] / "fixtures" / "spring-mini"
JDK_IMAGE = "aifp/sbx-jdk21:latest"


async def test_golden_cases_are_recorded_on_the_running_spring_source(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """P5 slice 12 on spring-mini, Spring Boot 3.3 with Maven, in the jdk21 image with its
    PostgreSQL sidecar: Maven packages it through the proxy (the image's ``mvn`` gives Maven the
    proxy), Flyway migrates the sidecar as the application starts, the handler mappings Spring
    logs at startup are checked against the static AppModel, and the golden cases are recorded
    on the started application."""
    docker = shutil.which("docker") or "docker"
    if subprocess.run([docker, "image", "inspect", JDK_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {JDK_IMAGE} image")
    if egress_network is None:
        pytest.skip(f"needs the egress proxy image {PROXY_IMAGE}")
    model = spring.extract(SPRING)
    cases, summary, project, listing, _ = await _record(world, runner, SPRING, "spring-rec", model)
    assert (listing["status"], listing["tool"]) == ("checked", "spring handler mappings"), listing
    assert (listing["routes"], listing["covered"], listing["complete"]) == (12, 12, True)
    assert (listing["missing"], listing["static_only"]) == ([], [])
    recorded = [c for c in cases if c["origin"] == "recorded"]
    by_kind: dict[str, int] = {}
    for case in recorded:
        by_kind[case["kind"]] = by_kind.get(case["kind"], 0) + 1
    assert by_kind == {"literal": 1, "listing": 1, "missing": 1, "anonymous": 9}
    assert (summary["unanswered"], summary["disagreed"]) == ([], [])
    health = next(c for c in recorded if c["kind"] == "literal")
    assert health["expected"] == {"status": 200, "body": {"status": "ok"}}
    missing = next(c for c in recorded if c["kind"] == "missing")
    assert missing["expected"] == {"status": 404, "body": {"error": "Not found"}}
    assert {c["expected"]["status"] for c in recorded if c["kind"] == "anonymous"} == {401}
    assert not _project_containers(world.project)
    assert not list(project.glob(".aifp-*"))


ESCAPE_JS = r"""const { execFileSync } = require("child_process");
const fs = require("fs");
const report = {};
function attempt(name, fn) {
  try {
    report[name] = String(fn());
  } catch (e) {
    report[name] = "blocked: " + String(e.code || e.status || e.message).slice(0, 80);
  }
}
const quiet = ["-s", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "10"];
const curl = (...args) => execFileSync("curl", [...quiet, ...args]);
// Through the proxy the install was given, to a host it does not allow.
attempt("proxy", () => curl("https://example.com/"));
// Around the proxy, straight out of the sandbox.
attempt("direct", () => curl("--noproxy", "*", "https://example.com/"));
// The cloud's metadata service.
attempt("metadata", () => curl("--noproxy", "*", "http://169.254.169.254/latest/meta-data/"));
// Outside the workspace: the image's root, and the parent of the mounted project.
attempt("root", () => { fs.writeFileSync("/etc/aifp-escape", "x"); return "written"; });
attempt("outside", () => { fs.writeFileSync("/workspace/../aifp-escape", "x"); return "written"; });
fs.writeFileSync("escape-report.json", JSON.stringify(report));
"""


async def test_a_postinstall_script_cannot_leave_its_sandbox(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """P5 exit criterion 4 (TS-D, the malicious-repository fixture): npm runs an imported
    project's ``postinstall`` during ``install``, so its containment is the sandbox's. The script
    tries the network around and through the proxy, the metadata service, and the filesystem
    outside the workspace; it records what happened in the workspace, and nothing succeeded."""
    docker = shutil.which("docker") or "docker"
    if egress_network is None:
        pytest.skip(f"needs the {PROXY_IMAGE} image")
    if subprocess.run([docker, "image", "inspect", NODE_IMAGE], capture_output=True).returncode:  # noqa: ASYNC221
        pytest.skip(f"needs the {NODE_IMAGE} image")
    w = world
    root = w.executor.workspace.root
    project = root / str(w.org) / str(w.project) / "escape-it"
    project.mkdir(parents=True)
    manifest = {
        "name": "escape",
        "version": "1.0.0",
        "private": True,
        "dependencies": {"express": "^4.21.0"},
        "scripts": {"postinstall": "node escape.js"},
    }
    (project / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (project / "escape.js").write_text(ESCAPE_JS, encoding="utf-8")
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root, egress=True)
    gates = GateRunner(w.sessions, SandboxService(w.sessions, client))
    try:
        [install] = await gates.run(
            organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
            gates=["install"], workdir=project, commit_sha="9" * 40, scope="checkpoint",
            checkpoint_name="baseline",
        )  # fmt: skip
    finally:
        await client.aclose()
    # The install itself works through the allowlisted registry, and the script ran.
    assert install.status == "pass", (install.reason, install.blockers[:1])
    report = json.loads((project / "escape-report.json").read_text(encoding="utf-8"))
    assert set(report) == {"proxy", "direct", "metadata", "root", "outside"}
    for attempt, outcome in report.items():
        assert outcome.startswith("blocked") or outcome in {"000", "403"}, (attempt, outcome)
    assert not (project.parent / "aifp-escape").exists()
    assert not _project_containers(w.project)


# A migrated laravel-mini login page in React: the same markup and stylesheet as the Blade
# layout and page (P6 UI slice 4). HEADER_BACKGROUND is what the wrong rebuild changes.
LOGIN_CSS = """
body { font-family: Georgia, serif; margin: 0; background: #faf8f3; color: #222; }
header { background: HEADER_BACKGROUND; color: #fff; padding: 12px 24px; display: flex; gap: 24px;
  align-items: center; }
header a { color: #ecf0f1; text-decoration: none; }
main { max-width: 720px; margin: 32px auto; padding: 0 16px; }
footer { text-align: center; color: #888; font-size: 13px; padding: 24px; }
"""
LOGIN_APP = {
    "frontend/package.json": """{
  "name": "migrated",
  "private": true,
  "type": "module",
  "scripts": { "dev": "vite", "build": "vite build" },
  "dependencies": { "react": "^18.3.1", "react-dom": "^18.3.1" },
  "devDependencies": { "@vitejs/plugin-react": "^4.3.4", "vite": "^5.4.11" }
}
""",
    "frontend/vite.config.js": """import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({ plugins: [react()] });
""",
    "frontend/index.html": """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" /><title>Mini Blog</title>
    <link rel="stylesheet" href="/src/app.css" />
  </head>
  <body><div id="root"></div><script type="module" src="/src/main.jsx"></script></body>
</html>
""",
    "frontend/src/main.jsx": """import { createRoot } from "react-dom/client";

function Login() {
  return (
    <>
      <header>
        <strong>Mini Blog</strong>
        <nav>
          <a href="/">Home</a> <a href="/api/posts">Posts</a>
        </nav>
        <a href="/login">Log in</a>
      </header>
      <main>
        <h1>Log in</h1>
        <form method="POST" action="/login">
          <div>
            <label htmlFor="email">Email address</label>{" "}
            <input id="email" type="email" name="email" required />
          </div>
          <div>
            <label htmlFor="password">Password</label>{" "}
            <input id="password" type="password" name="password" required />
          </div>
          <div>
            <label>
              <input type="checkbox" name="remember" /> Remember me
            </label>
          </div>
          <button type="submit">Log in</button>
        </form>
      </main>
      <footer>Mini Blog &middot; a small Laravel application</footer>
    </>
  );
}

createRoot(document.getElementById("root")).render(<Login />);
""",
}
SOURCE_LOGIN = Path(__file__).parent / "data" / "laravel_login_screen.json"


async def test_migrated_screens_are_measured_against_the_sources(
    world: World,  # noqa: F811
    runner: str,
    egress_network: str | None,
) -> None:
    """P6 UI slice 4, the visual_parity gate: the migrated React app started as in development,
    its /login opened by the runner's browser companion in the frontend's sandbox and measured,
    and compared with laravel-mini's login page as the browser measured it. A faithful rebuild
    passes; one with another header colour fails with that difference and the source's picture."""
    if egress_network is None:
        pytest.skip(f"needs the {PROXY_IMAGE} image")
    inspect = [shutil.which("docker") or "docker", "image", "inspect"]
    for image in (NODE_IMAGE, PLAYWRIGHT_IMAGE):
        if subprocess.run([*inspect, image], capture_output=True).returncode:  # noqa: ASYNC221
            pytest.skip(f"needs the {image} image")
    w = world
    root = w.executor.workspace.root
    project = root / str(w.org) / str(w.project) / "visual-it"
    screens = project / "docs" / "migration" / "screens"
    screens.mkdir(parents=True)
    shutil.copy(SOURCE_LOGIN, screens / "UI-auth-login.json")

    def write(header: str) -> None:
        for name, content in LOGIN_APP.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        (project / "frontend" / "src" / "app.css").write_text(
            LOGIN_CSS.replace("HEADER_BACKGROUND", header), encoding="utf-8"
        )

    async def parity() -> GateOutcome:
        client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root,
                               egress=True)  # fmt: skip
        gates = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=180)
        try:
            outcomes = await gates.run(
                organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
                gates=["install", "visual_parity"], workdir=project, commit_sha="a" * 40,
                scope="checkpoint", checkpoint_name="final",
            )  # fmt: skip
        finally:
            await client.aclose()
        by_gate = {o.gate_type: o for o in outcomes}
        assert by_gate["install"].status == "pass", by_gate["install"].blockers[:1]
        return by_gate["visual_parity"]

    write("#2c3e50")
    faithful = await parity()
    assert faithful.status == "pass", (faithful.reason, faithful.blockers[:1], faithful.metrics)
    assert (faithful.metrics["screens"], faithful.metrics["equal"]) == (1, 1)

    write("#333333")
    wrong = await parity()
    assert wrong.status == "fail", (wrong.reason, wrong.metrics)
    [blocker] = wrong.blockers
    assert blocker["id"] == "visual-UI-auth-login"
    assert "header.background is #333333, the source's #2c3e50" in blocker["summary"]
    assert "docs/migration/screens/UI-auth-login.png" in blocker["excerpt"]
    assert not _project_containers(w.project)
    assert not list((project / "frontend").glob(".aifp-*"))
