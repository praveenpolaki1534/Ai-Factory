"""Gates v0 building blocks (08 Parts B, C, E): JUnit parsing, the FastAPI adapter, the sandbox
backend guard and the local development backend."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from aifp.adapters import Stack, detect, exec_commands, frontend
from aifp.adapters.base import parse_junit
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.core.settings import Environment, Settings
from aifp.gates.runner import GateOutcome, _measure, _merged, _tail_blocker
from aifp.sandbox.client import LocalProcessSandbox, create_sandbox_client

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4">
  <testcase classname="tests.test_items" name="test_list" time="0.010"/>
  <testcase classname="tests.test_items" name="test_create" time="0.020">
    <failure message="assert 422 == 201">AssertionError</failure></testcase>
  <testcase classname="tests.test_items" name="test_skip" time="0">
    <skipped message="later"/></testcase>
  <testcase classname="tests.test_health" name="test_health" time="0.005">
    <error message="fixture boom"/></testcase>
</testsuite></testsuites>
"""


def test_junit_reports_are_parsed(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(JUNIT)
    report = parse_junit(path)
    assert report is not None
    assert (report.total, report.passed, report.failed, report.skipped, report.errored) == (
        4, 1, 1, 1, 1,
    )  # fmt: skip
    failed = next(c for c in report.cases if c.status == "failed")
    assert failed.test_id == "tests.test_items::test_create"
    assert failed.file_path == "tests/test_items.py"
    assert failed.failure_message == "assert 422 == 201"
    assert parse_junit(tmp_path / "missing.xml") is None
    (tmp_path / "bad.xml").write_text("<not closed")
    assert parse_junit(tmp_path / "bad.xml") is None


def test_fastapi_adapter_detects_and_builds_commands(tmp_path: Path) -> None:
    assert detect(tmp_path) is None
    (tmp_path / "requirements.txt").write_text("fastapi==0.162.0\nuvicorn\n")
    adapter = detect(tmp_path)
    assert isinstance(adapter, FastAPIAdapter)
    assert adapter.compile_cmd() == ["python", "-m", "compileall", "-q", "app"]
    tests = adapter.test_cmd(tmp_path / "r.xml")
    assert tests.argv[:3] == ["python", "-m", "pytest"]
    assert f"--junitxml={tmp_path / 'r.xml'}" in tests.argv
    dev = adapter.dev_cmd(8123)
    assert dev[:4] == ["python", "-m", "uvicorn", "app.main:app"]
    assert dev[dev.index("--port") + 1] == "8123"
    assert dev[dev.index("--host") + 1] == "127.0.0.1"


def test_local_backend_is_refused_outside_development() -> None:
    assert Settings(env=Environment.LOCAL, sandbox_backend="local").sandbox_backend == "local"
    with pytest.raises(ValidationError, match="not allowed"):
        Settings(env=Environment.STAGING, sandbox_backend="local", cookie_secure=True)
    with pytest.raises(ValidationError, match="SANDBOX_RUNNER_URL"):
        Settings(env=Environment.LOCAL, sandbox_backend="runner")
    assert create_sandbox_client("none") is None
    with pytest.raises(RuntimeError, match="SANDBOX_RUNNER_KEY"):
        create_sandbox_client("runner")


async def test_local_backend_runs_with_an_env_allowlist_and_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIFP_TEST_SECRET", "do-not-leak")
    sandbox = LocalProcessSandbox()
    script = "import os,sys; print(os.environ.get('AIFP_TEST_SECRET')); print(sys.executable)"
    result = await sandbox.exec(tmp_path, ["python", "-c", script], env={"EXTRA": "1"})
    assert (result.status, result.exit_code) == ("exited", 0)
    lines = result.stdout.split()
    assert lines[0] == "None"  # worker variables never reach the command
    assert lines[1].lower() == sys.executable.lower()  # "python" is the worker's interpreter
    failing = await sandbox.exec(tmp_path, ["python", "-c", "raise SystemExit(3)"])
    assert failing.exit_code == 3
    slow = await sandbox.exec(
        tmp_path, ["python", "-c", "import time; time.sleep(30)"], timeout_s=1
    )
    assert (slow.status, slow.exit_code) == ("timed_out", None)


def test_gate_result_v2_shape() -> None:
    outcome = GateOutcome(
        "unit_tests",
        "fail",
        blockers=[{"id": "unit-1", "severity": "error", "file": "tests/test_a.py", "summary": "x"}],
        exit_code=1,
        command=["pytest"],
        duration_ms=10,
    )
    result = outcome.result_v2()
    assert result["schema_version"] == 2
    assert result["blocking"] is True
    assert result["affected_files"] == ["tests/test_a.py"]
    assert result["evidence"]["exit_code"] == 1
    assert result["suggested_next"]["role"] == "debugging"
    assert GateOutcome("compile", "not_run", reason="no sandbox").result_v2()["blocking"] is False


def test_fastapi_adapter_plans_migrations_only_with_alembic(tmp_path: Path) -> None:
    adapter = FastAPIAdapter()
    assert adapter.migration(tmp_path) is None
    (tmp_path / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")
    plan = adapter.migration(tmp_path)
    assert plan is not None
    assert plan.down_one is not None
    assert (plan.up[-2:], plan.down_one[-2:]) == (["upgrade", "head"], ["downgrade", "-1"])
    assert (plan.env_key, plan.tool, plan.sqlite) == ("DATABASE_URL", "alembic", True)
    # The PostgreSQL URL of a sandbox database is rewritten for the stack's driver.
    assert adapter.database_env("postgresql://app:pw@db:5432/d_1") == {
        "DATABASE_URL": "postgresql+psycopg://app:pw@db:5432/d_1"
    }


async def test_local_backend_has_no_database_service(tmp_path: Path) -> None:
    assert await LocalProcessSandbox().database(tmp_path) is None


def test_fastapi_suites_are_separate_directories(tmp_path: Path) -> None:
    adapter = FastAPIAdapter()
    unit = adapter.test_cmd(Path("r.xml")).argv
    assert unit[-3:] == ["tests", "--ignore=tests/api", "--ignore=tests/integration"]
    api = adapter.test_cmd(Path("r.xml"), "api")
    assert (api.argv[-1], api.suite_kind) == ("tests/api", "api")
    assert adapter.test_cmd(Path("r.xml"), "integration").argv[-1] == "tests/integration"
    assert adapter.has_tests(tmp_path, "unit")
    assert not adapter.has_tests(tmp_path, "api")
    (tmp_path / "tests" / "api").mkdir(parents=True)
    assert adapter.has_tests(tmp_path, "api")
    assert not adapter.has_tests(tmp_path, "integration")


def test_react_vite_adapter_and_frontend_discovery(tmp_path: Path) -> None:
    adapter = ReactViteAdapter()
    assert (adapter.kind, adapter.image, adapter.egress_profile) == ("frontend", "node22", "npm")
    assert frontend(tmp_path) is None
    web = tmp_path / "frontend"
    web.mkdir()
    manifest = web / "package.json"
    manifest.write_text('{"dependencies": {"react": "18"}}', encoding="utf-8")
    assert not adapter.detect(web)  # React without Vite is another stack
    manifest.write_text("not json", encoding="utf-8")
    assert not adapter.detect(web)
    manifest.write_text(
        '{"dependencies": {"react": "18"}, "devDependencies": {"vite": "5"}}', encoding="utf-8"
    )
    assert adapter.detect(web)
    found = frontend(tmp_path)
    assert found is not None
    assert (found.adapter.key, found.root, found.path(tmp_path)) == (
        "react-vite-ts",
        "frontend",
        web,
    )
    assert detect(tmp_path) is None  # a frontend is never the backend
    assert exec_commands(tmp_path) == {"node", "npm", "npx"}
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("", encoding="utf-8")
    assert exec_commands(tmp_path) >= {"python", "pytest", "npm"}
    # A frontend-only project is the frontend at the root.
    (tmp_path / "package.json").write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
    assert frontend(tmp_path) == Stack(found.adapter, ".")

    # Through the organisation's dependency cache, without lifecycle scripts
    # (test_npm_install_cache).
    install = adapter.install_cmd(web)
    assert install is not None
    assert install[-5:] == [
        "npm",
        "install",
        "--no-package-lock",
        "--no-audit",
        "--no-fund",
    ]
    (web / "package-lock.json").write_text("{}", encoding="utf-8")
    install = adapter.install_cmd(web)
    assert install is not None
    assert install[-5:] == [
        "npm",
        "ci",
        "--prefer-offline",
        "--no-audit",
        "--no-fund",
    ]
    assert FastAPIAdapter().install_cmd(web) is None  # no requirements.txt
    assert adapter.compile_cmd() == ["npx", "--no-install", "tsc", "--noEmit", "-p", "."]
    assert adapter.build_cmd() == ["npm", "run", "build"]
    assert adapter.dev_cmd(5173)[-5:] == ["--host", "127.0.0.1", "--port", "5173", "--strictPort"]
    tests = adapter.test_cmd(Path("r.xml"))
    assert (tests.framework, tests.argv[-1]) == ("vitest", "--outputFile=r.xml")
    assert adapter.migration(web) is None
    assert adapter.database_env("postgresql://x") == {}
    assert FastAPIAdapter().build_cmd() is None


def test_a_gate_that_runs_per_stack_fails_when_one_fails(tmp_path: Path) -> None:
    ok = GateOutcome("compile", "pass", command=["python"], duration_ms=10)
    bad = GateOutcome(
        "compile",
        "fail",
        blockers=[{"id": "compile-1"}],
        command=["npx"],
        exit_code=2,
        duration_ms=5,
    )
    merged = _merged("compile", [ok, bad])
    assert (merged.status, merged.command, merged.exit_code, merged.duration_ms) == (
        "fail",
        ["npx"],
        2,
        15,
    )
    assert merged.blockers == [{"id": "compile-1"}]
    assert _merged("compile", [ok]) is ok
    assert _merged("compile", []).status == "not_run"
    assert _measure(tmp_path / "missing") == (0, 0)
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.js").write_text("12345", encoding="utf-8")
    assert _measure(tmp_path) == (1, 5)


def test_production_start_commands() -> None:
    backend = FastAPIAdapter().prod_cmd(8123)
    assert backend[:4] == ["python", "-m", "uvicorn", "app.main:app"]
    assert backend[backend.index("--workers") + 1] == "2"
    assert "--reload" not in backend
    assert backend[backend.index("--port") + 1] == "8123"


def test_log_scan_finds_failures_and_ignores_ordinary_text() -> None:
    from aifp.gates.logscan import MAX_FINDINGS, error_lines

    log = "\n".join(
        [
            "INFO:     Started server process [4242]",
            "INFO:     Application startup complete.",
            "ERROR:    payment provider unreachable",
            "INFO:     checked 12 rows, 0 errors",
            'INFO:     "GET /errors HTTP/1.1" 200 OK',
            "Traceback (most recent call last):",
            '  File "app/main.py", line 3, in <module>',
            "2026-11-12 10:00:00 CRITICAL - disk full",
            "[worker] FATAL: out of memory",
            "ERROR:root:cache warm-up failed",  # Python's default logging format
            "[ERROR] queue unreachable",
            "ERROR_BUDGET = 3",  # an identifier, not a level
        ]
    )
    found = [(f.rule, f.line) for f in error_lines(log)]
    assert found == [
        ("error_level", 3),
        ("traceback", 6),
        ("error_level", 8),
        ("error_level", 9),
        ("error_level", 10),
        ("error_level", 11),
    ]
    assert error_lines("INFO: fine\nwarning: slow\n") == []
    assert len(error_lines("ERROR: x\n" * 50)) == MAX_FINDINGS


def test_express_adapter_detects_a_node_backend_and_takes_its_port_from_the_environment(
    tmp_path: Path,
) -> None:
    from aifp.adapters.express import ExpressAdapter

    def manifest(**deps: str) -> None:
        (tmp_path / "package.json").write_text(json.dumps({"dependencies": deps}))

    assert detect(tmp_path) is None
    manifest(express="^5.0.0")
    adapter = detect(tmp_path)
    assert isinstance(adapter, ExpressAdapter)
    assert (adapter.kind, adapter.image, adapter.health_path) == ("backend", "node22", "/health")
    assert adapter.dev_cmd(3000) == ["npm", "run", "dev"]
    assert adapter.prod_cmd(3000) == ["npm", "run", "start"]
    assert adapter.service_env(3000, "dev") == {"PORT": "3000", "HOST": "127.0.0.1"}
    assert adapter.service_env(3000, "prod")["NODE_ENV"] == "production"
    install = adapter.install_cmd(tmp_path)
    assert install is not None
    assert install[4:] == [
        "npm",
        "install",
        "--no-package-lock",
        "--no-audit",
        "--no-fund",
    ]
    unit = adapter.test_cmd(tmp_path / "r.xml").argv
    assert "--exclude=tests/api/**" in unit
    assert adapter.test_cmd(tmp_path / "r.xml", "api").argv[-2:] == ["--dir", "tests/api"]
    assert not adapter.has_tests(tmp_path, "api")
    assert adapter.migration(tmp_path) is None
    assert adapter.database_env("postgresql://u@h/d") == {"DATABASE_URL": "postgresql://u@h/d"}
    # Other stacks keep their own adapters.
    manifest(express="^5.0.0", **{"@nestjs/core": "^11.0.0"})
    assert not adapter.detect(tmp_path)  # a NestJS project: see the next test
    manifest(express="^5.0.0", react="^19.0.0", vite="^7.0.0")
    assert detect(tmp_path) is None
    # FastAPI's arguments carry the port; it needs nothing from the environment.
    assert FastAPIAdapter().service_env(8000, "prod") == {}


def test_nestjs_adapter_wins_over_express_and_tests_with_jest(tmp_path: Path) -> None:
    from aifp.adapters.nestjs import NestAdapter

    # A NestJS project depends on express too (its default platform).
    deps = {"@nestjs/core": "^11.0.0", "@nestjs/platform-express": "^11.0.0", "express": "^5.0.0"}
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": deps}))
    adapter = detect(tmp_path)
    assert isinstance(adapter, NestAdapter)
    assert (adapter.key, adapter.kind, adapter.health_path) == ("nestjs", "backend", "/health")
    assert adapter.dev_cmd(3000) == ["npm", "run", "start:dev"]
    assert adapter.prod_cmd(3000) == ["npm", "run", "start:prod"]
    assert adapter.service_env(3000, "prod")["PORT"] == "3000"
    unit = adapter.test_cmd(Path("r.xml"))
    assert unit.framework == "jest"
    assert unit.argv[:4] == ["npx", "--no-install", "jest", "--ci"]
    assert "--reporters=jest-junit" in unit.argv
    assert unit.env == {"JEST_JUNIT_OUTPUT_FILE": "r.xml"}  # where the JUnit report goes
    e2e = adapter.test_cmd(Path("r.xml"), "integration")
    assert e2e.argv[-2:] == ["--config", "test/jest-e2e.json"]
    # The scaffold's e2e suite boots the app itself: it is the integration suite, and there is
    # no API suite against a started server.
    assert not adapter.has_tests(tmp_path, "integration")
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "jest-e2e.json").write_text("{}")
    assert adapter.has_tests(tmp_path, "integration")
    assert not adapter.has_tests(tmp_path, "api")


def test_nextjs_adapter_is_a_frontend_that_builds_into_dot_next(tmp_path: Path) -> None:
    from aifp.adapters.nextjs import NextAdapter

    web = tmp_path / "web"
    web.mkdir()
    deps = {"next": "^16.0.0", "react": "^19.0.0", "react-dom": "^19.0.0"}
    (web / "package.json").write_text(json.dumps({"dependencies": deps}))
    assert detect(tmp_path) is None  # not a backend
    stack = frontend(tmp_path)
    assert stack is not None
    assert isinstance(stack.adapter, NextAdapter)
    assert stack.root == "web"
    adapter = stack.adapter
    assert (adapter.kind, adapter.build_dir, adapter.health_path) == ("frontend", ".next", "/")
    assert adapter.dev_cmd(3001)[-4:] == ["--hostname", "127.0.0.1", "--port", "3001"]
    assert adapter.prod_cmd(3001)[:3] == ["npm", "run", "start"]
    assert adapter.build_cmd() == ["npm", "run", "build"]
    assert adapter.service_env(3001, "dev") == {}
    assert adapter.test_cmd(Path("r.xml")).framework == "vitest"
    # A Vite project is still the React/Vite adapter's; its build goes to dist/.
    (web / "package.json").write_text(
        json.dumps({"devDependencies": {"vite": "^7.0.0", "react": "^19.0.0"}})
    )
    vite = frontend(tmp_path)
    assert vite is not None
    assert vite.adapter.build_dir == "dist"


def test_node_adapters_plan_prisma_and_knex_migrations(tmp_path: Path) -> None:
    from aifp.adapters.express import ExpressAdapter

    def manifest(*names: str) -> None:
        deps = dict.fromkeys(("express", *names), "*")
        (tmp_path / "package.json").write_text(json.dumps({"devDependencies": deps}))

    adapter = ExpressAdapter()
    # Knex: the package and a knexfile; a downgrade exists.
    manifest("knex")
    assert adapter.migration(tmp_path) is None  # no knexfile yet
    (tmp_path / "knexfile.ts").write_text("export default {};", encoding="utf-8")
    knex = adapter.migration(tmp_path)
    assert knex is not None
    assert knex.up == ["npx", "--no-install", "knex", "migrate:latest"]
    assert knex.down_one == ["npx", "--no-install", "knex", "migrate:down"]
    assert (knex.tool, knex.env_key, knex.sqlite) == ("knex", "DATABASE_URL", False)
    # Prisma: the package and written migrations; it wins when both are present, and it has
    # no downgrade.
    manifest("knex", "prisma")
    assert adapter.migration(tmp_path) == knex  # a schema without migrations is not a plan
    (tmp_path / "prisma" / "migrations").mkdir(parents=True)
    prisma = adapter.migration(tmp_path)
    assert prisma is not None
    assert prisma.up == ["npx", "--no-install", "prisma", "migrate", "deploy"]
    assert (prisma.tool, prisma.down_one, prisma.sqlite) == ("prisma", None, False)


def test_a_failed_install_is_summarised_by_its_error_not_composers_usage() -> None:
    """Composer ends a failed command with its usage synopsis; the summary is the error above."""
    output = "\n".join(
        [
            "Installing dependencies from lock file (including require-dev)",
            "    Failed to download doctrine/inflector from dist: curl error 56 while"
            " downloading https://api.github.com/repos/doctrine/inflector/zipball/46351b6:"
            " CONNECT tunnel failed, response 403",
            "    Now trying to download from source",
            "In GitDownloader.php line 82:",
            "  fatal: unable to access 'https://github.com/doctrine/inflector.git/':"
            " CONNECT tunnel failed, response 403",
            "install [--prefer-source] [--prefer-dist] [--prefer-install PREFER-INSTALL]"
            " [--dry-run] [--download-only] [--dev] [--no-suggest] [--no-dev]"
            " [--no-autoloader] [--no-progress]",
        ]
    )
    blocker = _tail_blocker("install", output)
    assert blocker["summary"].startswith("fatal: unable to access")
    assert "response 403" in blocker["summary"]
    assert "install [--prefer-source]" in blocker["excerpt"]  # the whole tail stays in the excerpt


def test_a_summary_falls_back_to_the_last_line_when_none_names_a_problem() -> None:
    assert _tail_blocker("build", "step 1\nstep 2\nexit 2\n")["summary"] == "exit 2"
    assert _tail_blocker("build", "   \n")["summary"] == "build"
    pytest_tail = "tests/test_a.py::test_x FAILED\n1 failed, 3 passed in 0.52s"
    assert _tail_blocker("unit_tests", pytest_tail)["summary"] == "1 failed, 3 passed in 0.52s"


def test_a_frontend_test_report_names_the_test_file_as_it_is(tmp_path: Path) -> None:
    """vitest writes the file's path as the classname: it is not a dotted Python module."""
    from aifp.adapters.base import _file_of

    assert _file_of("src/auth/LoginPage.test.tsx") == "src/auth/LoginPage.test.tsx"
    assert _file_of("LoginPage.test.tsx") == "LoginPage.test.tsx"
    assert _file_of("tests.unit.test_orders") == "tests/unit/test_orders.py"
    assert _file_of("tests.unit.test_orders.TestTotals") == "tests/unit/test_orders/TestTotals.py"
    assert _file_of("") is None
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuites><testsuite><testcase classname="src/auth/LoginPage.test.tsx" '
        'name="signs in"><failure message="no heading"/></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    report = parse_junit(path)
    assert report is not None
    assert [c.file_path for c in report.cases] == ["src/auth/LoginPage.test.tsx"]
