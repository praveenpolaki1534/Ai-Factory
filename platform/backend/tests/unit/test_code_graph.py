"""Import extraction and resolution for the code index's edges (14 §7.1-7.2): Python and TS/JS
imports, module and path resolution, external packages, and naming-convention test links."""

from __future__ import annotations

from typing import Any

from aifp.indexing.extract import analyse
from aifp.indexing.graph import Resolver, file_edges, import_from_metadata, name_tests
from aifp.indexing.symbols import Import


def imports(path: str, source: str) -> list[tuple[str, tuple[str, ...], int]]:
    return [(i.target, i.names, i.line) for i in analyse(path, source.encode()).imports]


def test_python_imports() -> None:
    source = (
        "import os, app.db\n"
        "from app.orders import OrderService, create\n"
        "from . import models\n"
        "from .service import run\n"
        "from ..core import settings\n"
        "\n"
        "def f():\n"
        "    from typing import Any\n"
    )
    assert imports("app/orders/api.py", source) == [
        ("app.db", (), 1),
        ("os", (), 1),
        ("app.orders", ("OrderService", "create"), 2),
        ("app.orders", ("models",), 3),
        ("app.orders.service", ("run",), 4),
        ("app.core", ("settings",), 5),
        ("typing", ("Any",), 8),
    ]
    # In a package's __init__, "." is the package itself.
    assert imports("app/orders/__init__.py", "from .service import run\n") == [
        ("app.orders.service", ("run",), 1)
    ]
    assert imports("top.py", "from .. import x\n") == []  # beyond the repository root


def test_script_imports() -> None:
    source = (
        "import React, { useState, type FC } from 'react';\n"
        'import * as api from "./api";\n'
        "import './styles.css';\n"
        "export { Button as Btn, Icon } from './components';\n"
        "export * from '@scope/pkg/sub';\n"
        "const lazy = import('./Lazy');\n"
        "const fs = require('fs');\n"
        "// import x from './commented';\n"
        "const s = \"import y from './in-a-string'\";\n"
    )
    assert imports("web/src/App.tsx", source) == [
        ("react", ("useState", "FC", "default"), 1),
        ("./api", ("*",), 2),
        ("./styles.css", (), 3),
        ("./components", ("Button", "Icon"), 4),
        ("@scope/pkg/sub", ("*",), 5),
        ("./Lazy", (), 6),
        ("fs", (), 7),
    ]


PATHS = [
    "backend/app/__init__.py",
    "backend/app/orders/__init__.py",
    "backend/app/orders/service.py",
    "backend/app/orders/models.py",
    "backend/app/db.py",
    "backend/tests/test_service.py",
    "web/src/App.tsx",
    "web/src/api.ts",
    "web/src/components/index.ts",
    "web/src/lib/format.ts",
    "web/src/__tests__/api.test.ts",
]


def resolve(
    source: str, target: str, names: tuple[str, ...] = (), language: str = "python"
) -> list[tuple[str | None, str, Any, bool]]:
    edges = Resolver(PATHS).resolve(source, Import(target, names, 3), language)
    return [
        (e.dst, e.ref, e.metadata.get("names"), bool(e.metadata.get("external"))) for e in edges
    ]


def test_python_resolution() -> None:
    src = "backend/app/api.py"
    # A src-style layout: "app.db" is backend/app/db.py.
    assert resolve(src, "app.db") == [("backend/app/db.py", "py:app.db", [], False)]
    # A submodule named in "from pkg import sub" is its own edge; other names stay on the package.
    assert resolve(src, "app.orders", ("models", "OrderService")) == [
        ("backend/app/orders/models.py", "py:app.orders.models", [], False),
        ("backend/app/orders/__init__.py", "py:app.orders", ["OrderService"], False),
    ]
    assert resolve(src, "fastapi.responses", ("JSONResponse",)) == [
        (None, "py:fastapi.responses", ["JSONResponse"], True)
    ]
    # A missing module of the project's own package is unresolved, not external.
    assert resolve(src, "app.missing") == [(None, "py:app.missing", [], False)]


def test_script_resolution() -> None:
    app = "web/src/App.tsx"
    assert resolve(app, "./api", ("*",), "typescript") == [
        ("web/src/api.ts", "path:web/src/api.ts", ["*"], False)
    ]
    assert resolve(app, "./components", (), "typescript")[0][0] == "web/src/components/index.ts"
    assert resolve(app, "./api.js", (), "typescript")[0][0] == "web/src/api.ts"
    assert resolve(app, "@/lib/format", (), "typescript")[0][0] == "web/src/lib/format.ts"
    assert resolve(app, "./gone", (), "typescript") == [(None, "path:web/src/gone", [], False)]
    assert resolve(app, "@scope/pkg/sub", (), "typescript") == [(None, "npm:@scope/pkg", [], True)]
    assert resolve(app, "react", (), "typescript") == [(None, "npm:react", [], True)]


def test_edges_round_trip_through_metadata() -> None:
    resolver = Resolver(PATHS)
    edges = file_edges(
        resolver,
        "backend/app/api.py",
        "python",
        [Import("app.orders", ("models",), 2), Import("app.db", (), 1)],
    )
    again = [
        e.dst
        for edge in edges
        for e in resolver.resolve(edge.src, *import_from_metadata(edge.metadata))
    ]
    assert again == [e.dst for e in edges]


def test_name_tests() -> None:
    edges = {(e.src, e.dst) for e in name_tests([*PATHS, "other/service.py"])}
    assert edges == {
        ("backend/tests/test_service.py", "backend/app/orders/service.py"),  # the closer one
        ("web/src/__tests__/api.test.ts", "web/src/api.ts"),
    }
