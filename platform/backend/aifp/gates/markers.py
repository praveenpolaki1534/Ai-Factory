"""Requirement markers on tests (08 §B4): which requirement a test verifies.

Generated pytest tests carry ``@pytest.mark.req("REQ-0012")`` on the function, on its class, or
as the module's ``pytestmark``. :func:`scan` reads the test files of a work directory with
``ast`` (nothing is imported or run) and returns ``test id -> requirement keys``, with ids in
the form the JUnit report produces (``tests.test_cart::test_add``,
``tests.test_cart.TestCart::test_add``). A test without a marker counts toward its gate but not
toward requirement coverage. TypeScript markers (``// @req REQ-0012``) arrive with the Node
adapters.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from aifp.indexing.extract import is_test_path

KEY = re.compile(r"^(?:REQ|US|AC)-[0-9]{3,5}(?:\.[0-9]{1,3})?$")
MAX_FILES = 2000
MAX_BYTES = 512 * 1024
SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"})


def _keys(decorators: list[ast.expr]) -> list[str]:
    found: list[str] = []
    for node in decorators:
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if not (isinstance(target, ast.Attribute) and target.attr == "req"):
            continue
        for arg in node.args:
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and KEY.match(arg.value)
            ):
                found.append(arg.value)
    return found


def _module_marks(tree: ast.Module) -> list[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            values = (
                node.value.elts if isinstance(node.value, ast.List | ast.Tuple) else [node.value]
            )
            return _keys(list(values))
    return []


def markers_in(path: str, source: str) -> dict[str, list[str]]:
    """``test id -> keys`` for one Python test file (relative POSIX ``path``)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    module = path[:-3].replace("/", ".") if path.endswith(".py") else path.replace("/", ".")
    base = _module_marks(tree)
    found: dict[str, list[str]] = {}

    def add(test_id: str, keys: list[str]) -> None:
        unique = list(dict.fromkeys(keys))
        if unique:
            found[test_id] = unique

    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
            "test"
        ):
            add(f"{module}::{node.name}", [*base, *_keys(node.decorator_list)])
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            class_keys = [*base, *_keys(node.decorator_list)]
            for item in node.body:
                if isinstance(
                    item, ast.FunctionDef | ast.AsyncFunctionDef
                ) and item.name.startswith("test"):
                    add(
                        f"{module}.{node.name}::{item.name}",
                        [*class_keys, *_keys(item.decorator_list)],
                    )
    return found


def scan(root: Path) -> dict[str, list[str]]:
    """Markers of every Python test file under ``root``."""
    found: dict[str, list[str]] = {}
    count = 0
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if any(part in SKIP_DIRS for part in relative.split("/")) or not is_test_path(relative):
            continue
        count += 1
        if count > MAX_FILES:
            break
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found.update(markers_in(relative, source))
    return found


def keys_for(test_id: str, markers: dict[str, list[str]]) -> list[str]:
    """The keys of a reported test; a parametrised id (``test_x[1]``) uses its function's."""
    return markers.get(test_id) or markers.get(test_id.split("[", 1)[0]) or []
