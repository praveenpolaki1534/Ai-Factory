"""A migrated application's React app starts from the platform's design system.

Written by agents from scratch, migrated screens came out in the browser's default controls. The
migration's frontend-scaffold now copies the starter kit's frontend part (the components, styles,
sign-in layout and theme helpers, in the project's look) without a model, and every UI brief
tells the agents to build with it.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any

import pytest

from aifp.adapters import kits
from aifp.agents.planner import role_scopes
from aifp.analysis.extract import analyse
from aifp.migration import compat, plan, ui
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
IMPORT = re.compile(
    r"""^\s*(?:import|export)\b[^'"]*?from\s+['"]([^'"]+)['"]"""
    r"""|^\s*import\s+['"]([^'"]+)['"]""",
    re.M,
)
SUFFIXES = ("", ".ts", ".tsx", "/index.ts", "/index.tsx")


def _frontend() -> dict[str, bytes]:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    selected = kits.select(kits.render(kit, kits.variables("Mini Blog")), "frontend")
    assert selected is not None
    return selected


def test_the_frontend_part_is_the_design_system_without_the_kits_own_api() -> None:
    files = _frontend()
    assert all(path.startswith("frontend/") for path in files)
    assert {
        "frontend/package.json",
        "frontend/index.html",
        "frontend/src/components/Select.tsx",
        "frontend/src/components/DatePicker.tsx",
        "frontend/src/components/design-system.test.ts",
        "frontend/src/styles/style.css",
        "frontend/src/auth/AuthLayout.tsx",
        "frontend/src/app/theme.ts",
    } <= set(files)
    assert not {
        "frontend/src/api/client.ts",
        "frontend/src/auth/AuthContext.tsx",
        "frontend/src/auth/LoginPage.tsx",
        "frontend/src/layout/AppShell.tsx",
        "frontend/src/features/profile/api.ts",
        "frontend/src/main.tsx",
        "frontend/src/App.tsx",
        "frontend/src/test/utils.tsx",
    } & set(files)


def test_every_import_of_the_frontend_part_is_in_it() -> None:
    """What the part leaves out is never imported by what it keeps: it compiles on its own."""
    files = _frontend()
    missing: list[str] = []
    for path, data in files.items():
        if not path.endswith((".ts", ".tsx")):
            continue
        for found in IMPORT.finditer(data.decode("utf-8")):
            target = found.group(1) or found.group(2)
            if target.startswith("@/"):
                base = "frontend/src/" + target[2:]
            elif target.startswith("."):
                base = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            else:
                continue  # a package
            if not any(base + suffix in files for suffix in SUFFIXES):
                missing.append(f"{path} imports {target}")
    assert missing == []


def test_the_whole_kit_without_a_part_and_no_unknown_part() -> None:
    rendered = {"app/main.py": b"", "frontend/src/main.tsx": b""}
    assert kits.select(rendered, None) == rendered
    assert kits.select(rendered, "mobile") is None


@pytest.fixture(scope="module")
def laravel() -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    model = analyse(FIXTURES / "laravel-mini")["app_model"]
    matrix = compat.classify(model, "laravel")
    assert matrix is not None
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(plan.requirements(model, matrix), 1)}
    return model, matrix, keys


@pytest.mark.parametrize("choice", [None, {"mode": "modernize", "layout": "sidebar"}])
def test_the_react_app_starts_from_the_kit_and_every_ui_task_builds_with_it(
    laravel: tuple[dict[str, Any], dict[str, Any], dict[str, str]], choice: dict[str, Any] | None
) -> None:
    model, matrix, keys = laravel
    raw = plan.build(model, matrix, keys, source_stack="laravel", ui=choice)
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    by_key = {t.key: t for t in validated.tasks}
    scaffold = by_key["frontend-scaffold"]
    assert scaffold.kit == {"key": "fastapi-react", "part": "frontend", "values": {"roles": []}}
    assert scaffold.task_type == "scaffold"
    assert set(scaffold.gates) == {"install", "compile"}
    app = by_key["frontend-app"]
    assert "frontend-scaffold" in app.depends_on
    assert app.kit is None  # written by a model: the source's API and sign-in
    assert {"frontend/src/api/**", "frontend/src/auth/session.tsx"} <= set(app.owned_paths)
    assert "'./styles/style.css'" in app.spec
    shell = by_key["ui-shell"]
    assert "frontend-app" in shell.depends_on
    assert "frontend/src/layout/**" in shell.owned_paths
    assert "frontend/src/layout/AppShell.tsx" in shell.spec
    assert "Sidebar, NavGroup, NavItem" in shell.spec
    screens = [t for t in validated.tasks if t.key.startswith("screens-")]
    assert screens
    for task in screens:
        assert "design-system.test.ts" in task.spec
        assert "AuthLayout" in task.spec
        assert "Never a raw <button>, <input>, <select> or <textarea>" in task.spec
    assert "RequireSession" in by_key["frontend-integrate"].spec
    if choice is None:  # the same UI: the source's look, worn by the design system
        assert "leave frontend/src/styles/style.css" in shell.spec
    else:  # a modern layout: the project's look stays
        assert ui.KIT_LOOK in shell.spec
