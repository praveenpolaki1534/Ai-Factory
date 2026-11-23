"""The basic ``security`` gate's parts (08 §B2): the secret scan of tracked files and the
dependency-audit report parsers."""

from __future__ import annotations

import json
from pathlib import Path

from aifp.adapters import kits
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.gates.security import parse_npm_audit, parse_pip_audit, scan_code, scan_files

FAKE_KEY = "sk-ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"


def test_html_set_from_data_without_a_sanitizer_blocks() -> None:
    unsafe = {
        "frontend/src/features/quiz/QuizRunner.tsx": (
            b"export function Question({ q }: Props) {\n"
            b"  return <div dangerouslySetInnerHTML={{ __html: q.text }} />;\n}\n"
        ),
        "frontend/src/legacy/notes.js": b"const box = el();\nbox.innerHTML = note.body;\n",
        "web/Lesson.vue": b'<template><div v-html="lesson.content"></div></template>\n',
    }
    blockers, _ = scan_code(unsafe)
    assert {(b["file"], b["line"]) for b in blockers} == {
        ("frontend/src/features/quiz/QuizRunner.tsx", 2),
        ("frontend/src/legacy/notes.js", 2),
        ("web/Lesson.vue", 1),
    }
    assert all(b["rules"] == ["html_without_sanitizer"] for b in blockers)

    safe = {
        # The kit's component: the one place HTML is set, through DOMPurify.
        "src/components/SafeHtml.tsx": (
            b"import DOMPurify from 'dompurify';\n"
            b"export const SafeHtml = ({ html }) => <div dangerouslySetInnerHTML={{ __html: "
            b"DOMPurify.sanitize(html) }} />;\n"
        ),
        "src/clear.ts": b"panel.innerHTML = '';\n",  # clearing an element
        "eslint.config.js": b"selector: \"JSXAttribute[name.name='dangerouslySetInnerHTML']\",\n",
        "src/Quiz.test.tsx": b"render(<div dangerouslySetInnerHTML={{ __html: x }} />);\n",
        "docs/notes.md": b"Never use dangerouslySetInnerHTML={{...}} directly.\n",
    }
    assert scan_code(safe) == ([], [])


def test_delivery_and_scalability_patterns_are_warnings() -> None:
    _, warnings = scan_code(
        {
            "Dockerfile": (
                b"FROM python:3.12-slim\n"
                b'CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0"]\n'
            ),
            "app/modules/documents/router.py": (
                b"from fastapi import BackgroundTasks\n"
                b"def upload(tasks: BackgroundTasks): tasks.add_task(extract)\n"
            ),
        }
    )
    assert sorted((w["file"], w["rules"][0]) for w in warnings) == [
        ("Dockerfile", "migrations_at_start"),
        ("Dockerfile", "single_process_server"),
        ("app/modules/documents/router.py", "background_tasks"),
    ]
    assert all(w["severity"] == "warning" for w in warnings)


def test_the_starter_kit_passes_its_own_code_checks() -> None:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    files = kits.render(kit, kits.variables("Academy LMS", "Courses", ["instructor"]))
    assert scan_code(files) == ([], [])


def test_the_secret_scan_names_paths_and_rules_never_values() -> None:
    blockers = scan_files(
        {
            "README.md": b"# Shop\n",
            "app/main.py": b"print('hi')\n",
            "app/settings.py": f'API_KEY = "{FAKE_KEY}"\n'.encode(),
            ".env": b"DATABASE_URL=postgres://u:p@db/x\n",
            ".env.example": b"API_KEY=\n",
            "deploy/server.pem": b"-----BEGIN CERTIFICATE-----\n",
            ".npmrc": b"//registry.npmjs.org/:_authToken=abc123\n",
            "node_modules/x/index.js": f"const k = '{FAKE_KEY}'".encode(),  # not source
        }
    )
    by_file = {b["file"]: b for b in blockers}
    assert set(by_file) == {".env", ".npmrc", "app/settings.py", "deploy/server.pem"}
    assert by_file[".env"]["rules"] == ["secret_file"]
    assert "anthropic_key" in by_file["app/settings.py"]["rules"]
    assert by_file[".npmrc"]["rules"] == ["registry_credentials"]
    assert all(b["severity"] == "error" and b["source"] == "secret_scan" for b in blockers)
    assert FAKE_KEY not in json.dumps(blockers)
    assert scan_files({"app/main.py": b"x = 1\n"}) == []


def test_pip_audit_reports_become_warnings() -> None:
    report = {
        "dependencies": [
            {"name": "fastapi", "version": "0.100.0", "vulns": []},
            {
                "name": "jinja2",
                "version": "3.1.2",
                "vulns": [{"id": "GHSA-h5c8-rqwp-cp95", "fix_versions": ["3.1.3"]}],
            },
        ]
    }
    audit = parse_pip_audit("Found 1 known vulnerability\n" + json.dumps(report))
    assert (audit.ran, audit.blockers) == (True, [])
    [warning] = audit.warnings
    assert warning["summary"] == "jinja2 3.1.2 is affected by GHSA-h5c8-rqwp-cp95; fixed in 3.1.3"
    assert (warning["severity"], warning["source"]) == ("warning", "dependency_audit")
    clean = parse_pip_audit(
        json.dumps({"dependencies": [{"name": "x", "version": "1", "vulns": []}]})
    )
    assert (clean.ran, clean.blockers, clean.warnings) == (True, [], [])
    # No report (the tool is missing or failed): not a clean bill of health.
    missing = parse_pip_audit("/usr/bin/python: No module named pip_audit")
    assert (missing.ran, missing.reason) == (False, "pip-audit produced no report")


def test_npm_audit_blocks_on_critical_and_high() -> None:
    report = {
        "vulnerabilities": {
            "lodash": {
                "severity": "high",
                "range": "<4.17.21",
                "via": [
                    {"title": "Command Injection", "url": "https://github.com/advisories/GHSA-35jh"}
                ],
                "fixAvailable": {"name": "lodash", "version": "4.17.21"},
            },
            "minimist": {"severity": "moderate", "range": "<1.2.6", "via": ["mkdirp"]},
            "vm2": {"severity": "critical", "range": "*", "via": [{"title": "Sandbox escape"}]},
        }
    }
    audit = parse_npm_audit(json.dumps(report))
    assert audit.ran
    assert [b["package"] for b in audit.blockers] == ["lodash", "vm2"]
    assert audit.blockers[0]["summary"] == (
        "lodash <4.17.21 is affected by https://github.com/advisories/GHSA-35jh (high); "
        "fixed in 4.17.21"
    )
    assert [w["package"] for w in audit.warnings] == ["minimist"]
    assert not parse_npm_audit("npm ERR! code ENOLOCK").ran


def test_adapters_audit_only_what_they_can(tmp_path: Path) -> None:
    assert FastAPIAdapter().audit_cmd(tmp_path) is None
    (tmp_path / "requirements.txt").write_text("fastapi\n")
    tool, argv = FastAPIAdapter().audit_cmd(tmp_path) or ("", [])
    assert tool == "pip-audit"
    assert argv[:3] == ["python", "-m", "pip_audit"]
    assert argv[argv.index("-f") + 1] == "json"
    assert ReactViteAdapter().audit_cmd(tmp_path) is None  # no lockfile
    (tmp_path / "package-lock.json").write_text("{}")
    assert ReactViteAdapter().audit_cmd(tmp_path) == ("npm audit", ["npm", "audit", "--json"])


def test_only_a_real_credential_blocks_and_the_starter_kit_is_clean() -> None:
    from aifp.gates.security import split_secrets

    files = {
        "app/settings.py": f'API_KEY = "{FAKE_KEY}"\n'.encode(),
        "app/defaults.py": b'ADMIN_PASSWORD = "Winter-2026-ok"\n',
        ".env.example": b"ADMIN_PASSWORD=Admin-Passw0rd!\n",
        "tests/conftest.py": b'PASSWORD = "Correct-Horse-9"\n',
        "frontend/src/forms.css": b"/* PasswordInput: show/hide inside the control. */\n",
        "frontend/eslint.config.js": b"const PASSWORD_MESSAGE = 'Use PasswordInput from here.';\n",
    }
    blockers, warnings = split_secrets(scan_files(files), files)
    assert [b["file"] for b in blockers] == ["app/settings.py"]
    # A password-like value in application code is worth a look; a fixture, a placeholder, a
    # comment and a message are not.
    assert [(w["file"], w["severity"]) for w in warnings] == [("app/defaults.py", "warning")]

    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    rendered = kits.render(kit, kits.variables("Academy LMS", "Courses", ["instructor"]))
    assert split_secrets(scan_files(rendered), rendered) == ([], [])


def test_dependency_advisories_alone_do_not_fail_a_builds_checkpoint() -> None:
    from types import SimpleNamespace

    from aifp.orchestrator.checkpoints import soften_audit

    advisory = {"source": "dependency_audit", "summary": "lodash: prototype pollution"}
    secret = {"source": "secret_scan", "summary": "app/settings.py contains a credential"}

    only = SimpleNamespace(gate_type="security", status="fail", blockers=[advisory], reason=None)
    assert soften_audit(only) is True
    assert (only.status, only.blockers) == ("warn", [advisory])  # still listed
    assert "1 dependency advisory" in only.reason

    mixed = SimpleNamespace(gate_type="security", status="fail", blockers=[advisory, secret])
    assert soften_audit(mixed) is False
    assert mixed.status == "fail"
    other = SimpleNamespace(gate_type="unit_tests", status="fail", blockers=[advisory])
    assert soften_audit(other) is False
