"""What an export may contain (09 SC-44): path exclusions, the secret scan and the report."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from aifp.exports.rules import (
    Options,
    Override,
    describe,
    exclusion,
    plan,
    scan,
    security_report,
)

ALL = Options()
FAKE_KEY = "sk-ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"
FIXTURE = b'import pytest\n\nDEFAULT_PASSWORD = "Fixture-Pass-42"\n'
DEV_URL = b"# Shop\n\nDATABASE_URL=postgresql://shop:shop@localhost:5432/shop\n"


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (".env", "secret_file"),
        ("backend/.env.production", "secret_file"),
        (".env.example", None),
        ("deploy/tls/server.pem", "secret_file"),
        ("keys/id_rsa.pub", "secret_file"),
        ("frontend/node_modules/react/index.js", "build_output"),
        ("backend/.venv/bin/python", "build_output"),
        ("app/dist/bundle.js", "build_output"),
        ("bin/Debug/app.dll", "build_output"),
        ("scripts/bin/run.sh", None),  # only a top-level bin/ or obj/ is .NET output
        ("server.log", "log"),
        ("src/build_info.py", None),
        ("README.md", None),
        (".ai-factory/DESCRIPTION.md", None),
        (".ai-factory/plans/1-plan.md", None),
        (".ai-factory/state.json", "internal"),
        (".ai-factory/memory/agent-notes.md", "internal"),
    ],
)
def test_path_rules(path: str, reason: str | None) -> None:
    assert exclusion(path, ALL) == reason


def test_options_leave_out_tests_and_context() -> None:
    lean = Options(include_ai_factory_context=False, include_tests=False)
    assert exclusion(".ai-factory/DESCRIPTION.md", lean) == "context_not_requested"
    assert exclusion(".ai-factory/state.json", lean) == "internal"
    for path in ("tests/test_api.py", "src/app.test.tsx", "app/orders_test.py", "e2e/home.spec.ts"):
        assert exclusion(path, lean) == "tests_not_requested"
        assert exclusion(path, ALL) is None
    assert exclusion("src/latest.py", lean) is None


def test_scan_names_the_rule_and_never_the_value() -> None:
    reason, rules = scan("app/settings.py", f'API_KEY = "{FAKE_KEY}"\n'.encode())
    assert reason is None
    assert "anthropic_key" in rules
    assert scan("app/settings.py", b'API_KEY = "${API_KEY}"\nDEBUG = True\n') == (None, ())
    assert scan("logo.png", b"\x89PNG\x00\x00" + FAKE_KEY.encode()) == (None, ())  # binary
    assert scan(".npmrc", b"//registry.npmjs.org/:_authToken=abc\n")[0] == "secret_file"
    assert scan(".npmrc", b"save-exact=true\n") == (None, ())
    assert scan("big.sql", b"x" * (2 * 1024 * 1024 + 1))[0] == "too_large_to_scan"


def test_plan_blocks_on_a_secret_and_reports_paths_only() -> None:
    contents = {
        "README.md": b"# Shop\n",
        "app/main.py": b"print('hi')\n",
        "app/settings.py": f'TOKEN = "{FAKE_KEY}"\n'.encode(),
        ".env.example": b"API_KEY=\n",
    }
    paths = [*contents, ".env", "node_modules/x/index.js", "gone.py"]
    result = plan(paths, contents, ALL)
    assert result.blocked
    [finding] = result.findings
    assert finding.path == "app/settings.py"
    assert FAKE_KEY not in repr(result)
    assert result.included == [".env.example", "README.md", "app/main.py"]
    assert result.excluded == {
        ".env": "secret_file",
        "gone.py": "unreadable",
        "node_modules/x/index.js": "build_output",
    }

    clean = plan(["README.md", ".env", "a.log"], {"README.md": b"# Shop\n"}, ALL)
    assert not clean.blocked
    report = security_report(clean, commit="c" * 40, version_no=3)
    assert "checkpoint v3" in report
    assert "- secret file: 1" in report
    assert "- log: 1" in report


def test_code_that_names_a_credential_is_not_one() -> None:
    component = (
        b"export const PasswordInput = forwardRef<HTMLInputElement, Props>(function Input() {\n"
        b"  return null;\n"
        b"});\n"
    )
    assert scan("src/PasswordInput.tsx", component) == (None, ())


def test_an_issued_credential_is_hard_and_the_rest_needs_a_review() -> None:
    contents = {"app/settings.py": f'TOKEN = "{FAKE_KEY}"\n'.encode(), "tests/conftest.py": FIXTURE}
    result = plan(contents, contents, ALL)
    assert (result.blocked, result.hard_block) == (True, True)
    hard, soft = result.findings
    assert (hard.path, hard.hard) == ("app/settings.py", True)
    assert (soft.path, soft.hard, soft.test) == ("tests/conftest.py", False, True)
    assert soft.lines == ((3, "credential_assignment"),)
    assert describe(soft) == {
        "path": "tests/conftest.py",
        "rules": ["credential_assignment"],
        "lines": [[3, "credential_assignment"]],
        "count": 1,
        "sha256": hashlib.sha256(FIXTURE).hexdigest(),
        "hard": False,
        "test": True,
    }
    assert "Fixture-Pass-42" not in repr(describe(soft))
    only_soft = plan(["tests/conftest.py"], {"tests/conftest.py": FIXTURE}, ALL)
    assert (only_soft.blocked, only_soft.hard_block) == (True, False)


def test_an_override_holds_for_the_content_it_names_and_never_for_an_issued_credential() -> None:
    contents = {
        "README.md": DEV_URL,
        "tests/conftest.py": FIXTURE,
        "app/settings.py": f'TOKEN = "{FAKE_KEY}"\n'.encode(),
    }
    reviewed = {path: hashlib.sha256(content).hexdigest() for path, content in contents.items()}
    result = plan(contents, contents, ALL, reviewed)
    # The issued credential still blocks; the two reviewed files are exported.
    assert [f.path for f in result.findings] == ["app/settings.py"]
    assert result.hard_block
    assert [f.path for f in result.overridden] == ["README.md", "tests/conftest.py"]
    assert result.included == ["README.md", "tests/conftest.py"]

    # A file whose content changed since the review is a new finding.
    changed = {**contents, "tests/conftest.py": FIXTURE + b'OTHER_PASSWORD = "Another-Pass-7"\n'}
    del changed["app/settings.py"]
    again = plan(changed, changed, ALL, reviewed)
    assert [f.path for f in again.findings] == ["tests/conftest.py"]
    assert not again.hard_block

    accepted = plan(["README.md"], {"README.md": DEV_URL}, ALL, reviewed)
    assert not accepted.blocked
    override = Override(
        justification="Development defaults\nand test fixtures, not real credentials.",
        at=datetime(2026, 11, 18, 10, 30, tzinfo=UTC),
        files=reviewed,
    )
    report = security_report(accepted, commit="c" * 40, version_no=4, override=override)
    assert "- Findings a maintainer reviewed and overrode: 1" in report
    assert "reviewed these on 2026-11-18 10:30 UTC" in report
    assert "> Development defaults and test fixtures, not real credentials." in report
    assert f"- `README.md` (sha256 `{reviewed['README.md'][:12]}`): line 3 (url_credentials)" in (
        report
    )
    assert "shop:shop" not in report
