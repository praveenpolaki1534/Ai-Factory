"""The starter kit's deployment files (E9.5, P9 slice 7): the operations scripts adapted from the
dockerize templates come with every new application, parse, use only the services its
docker-compose.yml defines, keep backups out of git and the image, and pass the export's secret
scan (a finding there would block every project's source export)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from aifp.adapters import kits
from aifp.exports import rules

pytestmark = pytest.mark.unit

SCRIPTS = ("common", "deploy", "update", "rollback", "backup", "health-check", "logs")


def rendered() -> dict[str, bytes]:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    values = kits.variables("Academy LMS", "A learning platform.", ["Instructor", "Student"])
    return kits.render(kit, values)


def test_every_application_gets_the_operations_scripts() -> None:
    files = rendered()
    for name in SCRIPTS:
        assert f"deploy/scripts/{name}.sh" in files, name
    deploy = files["deploy/scripts/deploy.sh"].decode()
    assert "Academy LMS is running" in deploy  # the placeholders are the project's


def working_bash() -> str | None:
    """A bash that runs (on Windows, ``bash`` may be the WSL launcher with no Linux behind it)."""
    for candidate in (shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe"):
        if candidate and Path(candidate).exists():
            probe = subprocess.run([candidate, "-c", "true"], capture_output=True, check=False)
            if probe.returncode == 0:
                return candidate
    return None


def test_the_scripts_parse(tmp_path: Path) -> None:
    bash = working_bash()
    if bash is None:
        pytest.skip("no working bash on this machine")
    for name in SCRIPTS:
        script = tmp_path / f"{name}.sh"
        script.write_bytes(rendered()[f"deploy/scripts/{name}.sh"])
        checked = subprocess.run(
            [bash, "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert checked.returncode == 0, (name, checked.stderr)


def test_the_scripts_use_the_compose_files_services() -> None:
    files = rendered()
    compose = yaml.safe_load(files["docker-compose.yml"])
    services = set(compose["services"])
    assert {"db", "redis", "migrate", "api", "worker", "web"} <= services
    common = files["deploy/scripts/common.sh"].decode()
    [app_services] = re.findall(r"APP_SERVICES=\(([^)]*)\)", common)
    assert set(app_services.split()) <= services
    for name in SCRIPTS:
        text = files[f"deploy/scripts/{name}.sh"].decode()
        assert "compose.production.yml" not in text, name
        assert not re.search(r"(?<!docker-)compose\.yml", text), name
        # The templates' single "app" service is api, worker and web here.
        compose_on_app = r"\bdc\s+(?:ps|logs|up|exec|stop|run|restart)(?:\s+-\S+)*\s+app\b"
        assert not re.search(compose_on_app, text), name
        if name != "common":
            assert text.startswith("#!/usr/bin/env bash\n"), name
            assert "set -" in text, name
            assert 'source "$(dirname "${BASH_SOURCE[0]}")/common.sh"' in text, name
    # Containers running the API image but serving nothing do not report the API's health.
    assert compose["services"]["worker"]["healthcheck"] == {"disable": True}
    assert compose["services"]["migrate"]["healthcheck"] == {"disable": True}


def test_backups_stay_out_of_git_and_the_image() -> None:
    files = rendered()
    assert "backups/" in files[".gitignore"].decode().splitlines()
    ignored = files[".dockerignore"].decode().splitlines()
    assert {"backups", "deploy"} <= set(ignored)


def test_the_deployment_files_pass_the_export_secret_scan() -> None:
    files = rendered()
    for path, data in files.items():
        if path.startswith(("deploy/", ".github/")) or path in {"docker-compose.yml", "README.md"}:
            assert rules.exclusion(path, rules.Options()) is None, path
            reason, found = rules.scan(path, data)
            assert (reason, found) == (None, ()), path
