"""What an export may contain (09 SC-44): path exclusions, the secret scan and the report."""

from __future__ import annotations

import pytest

from aifp.exports.rules import Options, exclusion, plan, scan, security_report

ALL = Options()
FAKE_KEY = "sk-ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"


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
