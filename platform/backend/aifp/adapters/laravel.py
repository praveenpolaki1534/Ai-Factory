"""Laravel adapter (08 §E3, 10 E7.8): PHP backends on Laravel, run in the ``php83`` sandbox image.

- detect: ``artisan`` at the root and ``laravel/framework`` in ``composer.json``;
- install: ``composer install`` through the egress proxy's ``composer`` profile. Packagist serves
  the metadata; most packages download from GitHub, an organization opt-in of the proxy
  (09 SC-32);
- compile: ``php -l`` over every PHP file of the application (``app``, ``bootstrap``, ``config``,
  ``database``, ``routes``, ``tests``): a syntax check, nothing of the project runs;
- tests: PHPUnit with a JUnit report and no result cache. Laravel's feature tests call the routes
  in-process, so the project's PHPUnit suites are its unit suite and there is no separate API
  suite;
- dev server: PHP's built-in server on ``public/``: it serves the files there and hands every
  other path to ``public/index.php``, Laravel's front controller. (``artisan serve`` would
  filter the environment, and Laravel's router script expects to start in ``public/``.)
  The start probe is Laravel 11's health route ``/up``;
- migrations: ``php artisan migrate`` (down one: ``migrate:rollback --step=1``);
- database: ``DB_CONNECTION=pgsql`` and ``DB_URL`` (Laravel 11 reads a URL);
- ``APP_KEY``: a new random key for every command, so a repository without one still boots and
  no key is ever shared between sandboxes.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Literal

from aifp.adapters.base import Migration, SuiteKind, TestCommand

SOURCE_DIRS = ("app", "bootstrap", "config", "database", "routes", "tests")
# `php -l` on every file below the source directories; exits 1 when one does not parse.
LINT = (
    "$bad = 0;"
    "foreach (" + json.dumps(list(SOURCE_DIRS)).replace('"', "'") + " as $dir) {"
    " if (!is_dir($dir)) { continue; }"
    " $files = new RecursiveIteratorIterator("
    "new RecursiveDirectoryIterator($dir, FilesystemIterator::SKIP_DOTS));"
    " foreach ($files as $file) {"
    "  if ($file->getExtension() !== 'php') { continue; }"
    "  $out = [];"
    "  exec('php -l ' . escapeshellarg($file->getPathname()) . ' 2>&1', $out, $code);"
    "  if ($code !== 0) { echo implode(PHP_EOL, $out), PHP_EOL; $bad++; }"
    " }"
    "}"
    "exit($bad === 0 ? 0 : 1);"
)


def app_key() -> str:
    """A throwaway ``APP_KEY`` for one command."""
    return "base64:" + base64.b64encode(os.urandom(32)).decode("ascii")


class LaravelAdapter:
    key = "laravel"
    kind = "backend"
    image = "php83"
    health_path = "/up"
    exec_commands = frozenset({"php", "composer"})
    build_dir = "public/build"
    egress_profile = "composer"

    def detect(self, root: Path) -> bool:
        manifest = root / "composer.json"
        if not (root / "artisan").is_file() or not manifest.is_file():
            return False
        try:
            data = json.loads(manifest.read_text(encoding="utf-8", errors="ignore"))
        except ValueError:
            return False
        required = {**(data.get("require") or {}), **(data.get("require-dev") or {})}
        return "laravel/framework" in required

    def install_cmd(self, root: Path) -> list[str] | None:
        if not (root / "composer.json").is_file():
            return None
        # An optimized autoloader looks classes up in a map instead of probing PSR-4 directories
        # file by file, which is what makes each request slow on a mounted workspace (about
        # 3 s for /up without it, 0.1 s with it). Classes added later still load through PSR-4.
        return [
            "composer", "install", "--no-interaction", "--no-progress", "--prefer-dist",
            "--optimize-autoloader",
        ]  # fmt: skip

    def compile_cmd(self) -> list[str]:
        return ["php", "-r", LINT]

    def build_cmd(self) -> list[str] | None:
        return None  # a PHP service has no build step; `runtime` starts it

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        argv = ["php", "vendor/bin/phpunit", "--do-not-cache-result",
                "--log-junit", report_path.as_posix()]  # fmt: skip
        return TestCommand(
            argv=argv,
            framework="phpunit",
            suite_kind=scope,
            env={"APP_ENV": "testing", "APP_KEY": app_key()},
        )

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        return scope == "unit"  # feature tests run in-process: no API or integration suite

    def dev_cmd(self, port: int) -> list[str]:
        return ["php", "-S", f"127.0.0.1:{port}", "-t", "public"]

    def prod_cmd(self, port: int) -> list[str]:
        return self.dev_cmd(port)  # the same server, with production settings (service_env)

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {
            "APP_KEY": app_key(),
            "APP_ENV": "production" if mode == "prod" else "local",
            "APP_DEBUG": "false" if mode == "prod" else "true",
            "APP_URL": f"http://127.0.0.1:{port}",
        }

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        return None  # `composer audit` asks Packagist: not yet routed through the proxy

    def migration(self, root: Path) -> Migration | None:
        if not (root / "database" / "migrations").is_dir():
            return None
        return Migration(
            up=["php", "artisan", "migrate", "--force", "--no-interaction"],
            down_one=["php", "artisan", "migrate:rollback", "--step=1", "--force",
                      "--no-interaction"],
            env_key="DB_URL",
            tool="artisan",
        )  # fmt: skip

    # The source's own seed data (P6 slice 8), an optional adapter capability: the seeder a
    # migration runs on the source's migrated database before reading the rows back.
    def seed_cmd(self, root: Path) -> list[str] | None:
        if not (root / "database" / "seeders" / "DatabaseSeeder.php").is_file():
            return None
        return ["php", "artisan", "db:seed", "--force", "--no-interaction"]

    # Runtime introspection (15 §5.2), an optional adapter capability: the application's own
    # routes as Laravel registers them (packages' routes excluded), written to ``$1``.
    introspection_tool = "artisan route:list"

    def introspect_cmd(self, output: str) -> list[str]:
        script = 'php artisan route:list --json --except-vendor > "$1"'
        return ["sh", "-c", script, "route-list", output]

    def database_env(self, url: str) -> dict[str, str]:
        return {"DB_CONNECTION": "pgsql", "DB_URL": url}
