"""The Laravel adapter (08 §E3, 10 E7.8): what it detects and the commands the gates run in the
``php83`` sandbox image. Running them is the docker test in
``tests/integration/test_gates_on_runner.py``."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from aifp.adapters import detect
from aifp.adapters.base import parse_junit
from aifp.adapters.laravel import LaravelAdapter

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
LARAVEL = LaravelAdapter()


def test_a_laravel_application_is_detected_and_nothing_else() -> None:
    assert isinstance(detect(FIXTURES / "laravel-mini"), LaravelAdapter)


def test_php_without_laravel_or_artisan_is_not_laravel(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "artisan").write_text("<?php", encoding="utf-8")
    (plain / "composer.json").write_text(json.dumps({"require": {"slim/slim": "^4"}}), "utf-8")
    assert not LARAVEL.detect(plain)
    no_artisan = tmp_path / "no-artisan"
    no_artisan.mkdir()
    (no_artisan / "composer.json").write_text(
        json.dumps({"require": {"laravel/framework": "^11"}}), "utf-8"
    )
    assert not LARAVEL.detect(no_artisan)
    (no_artisan / "artisan").write_text("<?php", encoding="utf-8")
    assert LARAVEL.detect(no_artisan)
    (no_artisan / "composer.json").write_text("{not json", encoding="utf-8")
    assert not LARAVEL.detect(no_artisan)


def test_the_commands_the_gates_run() -> None:
    root = FIXTURES / "laravel-mini"
    assert LARAVEL.image == "php83"
    assert LARAVEL.egress_profile == "composer"
    assert LARAVEL.install_cmd(root) == [
        "composer", "install", "--no-interaction", "--no-progress", "--prefer-dist",
        "--optimize-autoloader",
    ]  # fmt: skip
    argv = LARAVEL.compile_cmd()
    assert argv[:2] == ["php", "-r"]
    assert "php -l" in argv[2]
    assert "'app', 'bootstrap', 'config', 'database', 'routes', 'tests'" in argv[2]
    tests = LARAVEL.test_cmd(Path(".aifp-junit-1.xml"))
    assert tests.argv == ["php", "vendor/bin/phpunit", "--do-not-cache-result",
                          "--log-junit", ".aifp-junit-1.xml"]  # fmt: skip
    assert tests.framework == "phpunit"
    assert (LARAVEL.has_tests(root, "unit"), LARAVEL.has_tests(root, "api")) == (True, False)
    assert LARAVEL.dev_cmd(8123) == ["php", "-S", "127.0.0.1:8123", "-t", "public"]
    assert LARAVEL.health_path == "/up"
    plan = LARAVEL.migration(root)
    assert plan is not None
    assert plan.up == ["php", "artisan", "migrate", "--force", "--no-interaction"]
    assert plan.down_one is not None
    assert plan.down_one[:3] == ["php", "artisan", "migrate:rollback"]
    assert (plan.env_key, plan.tool) == ("DB_URL", "artisan")
    assert LARAVEL.database_env("postgresql://u:p@db:5432/d_1") == {
        "DB_CONNECTION": "pgsql",
        "DB_URL": "postgresql://u:p@db:5432/d_1",
    }


def test_every_command_gets_its_own_throwaway_key() -> None:
    first = LARAVEL.test_cmd(Path("r.xml")).env["APP_KEY"]
    second = LARAVEL.service_env(8000, "dev")["APP_KEY"]
    assert first != second
    for key in (first, second):
        assert key.startswith("base64:")
        assert len(base64.b64decode(key.removeprefix("base64:"))) == 32
    prod = LARAVEL.service_env(8000, "prod")
    assert (prod["APP_ENV"], prod["APP_DEBUG"]) == ("production", "false")
    # Only APP_* settings: the sandbox-runner passes that prefix to the application.
    assert all(k.startswith("APP_") for k in prod)


def test_report_paths_inside_the_sandbox_become_repository_paths(tmp_path: Path) -> None:
    report = tmp_path / "junit.xml"
    report.write_text(
        '<?xml version="1.0"?><testsuites><testsuite name="Feature">'
        '<testcase name="test_x" class="Tests\\Feature\\PostTest" '
        'classname="Tests.Feature.PostTest" file="/workspace/tests/Feature/PostTest.php" '
        'time="0.5"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    parsed = parse_junit(report)
    assert parsed is not None
    [case] = parsed.cases
    assert (case.test_id, case.file_path) == (
        "Tests.Feature.PostTest::test_x",
        "tests/Feature/PostTest.php",
    )


def test_the_seeder_a_migration_runs(tmp_path: Path) -> None:
    """P6 slice 8: Laravel's own DatabaseSeeder, when the application has one."""
    assert LARAVEL.seed_cmd(FIXTURES / "laravel-mini") == [
        "php", "artisan", "db:seed", "--force", "--no-interaction",
    ]  # fmt: skip
    assert LARAVEL.seed_cmd(tmp_path) is None
