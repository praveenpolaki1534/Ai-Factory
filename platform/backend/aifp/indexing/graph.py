"""Dependency edges between files (14 §7.1, §7.2 step 6, basic P3 resolution).

:class:`Resolver` turns an :class:`~aifp.indexing.symbols.Import` into ``imports`` edges against
the set of files that exist:

- **Python:** the module is looked up by its dotted name, else by the shortest indexed module
  name that ends with it (``app.orders`` finds ``backend/app/orders.py`` in a ``src``-style
  layout). ``from pkg import name`` points at the submodule ``pkg.name`` when there is one.
- **Scripts:** relative specifiers are joined to the importing file's directory and probed with
  the usual extensions and ``index`` files (``./x.js`` also finds ``x.ts``). ``@/`` and ``~/``
  are tried under the nearest enclosing ``src`` directory. Anything else is a package.

Unresolved imports keep their target in ``dst_ref`` (``py:<module>``, ``path:<path>``,
``npm:<package>``) with ``external`` set for packages, so they can be resolved again when the
file appears. ``tests`` edges come from naming conventions (``test_x.py``/``x_test.py`` →
``x.py``, ``x.test.ts``/``x.spec.tsx`` → ``x.ts``…); a test file's imports also count as
coverage when edges are read (:mod:`aifp.indexing.lookup`). ``tsconfig`` paths, call graphs and
class hierarchies arrive with the full index (P5).
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from aifp.indexing.extract import is_test_path, language_of
from aifp.indexing.symbols import Import, module_name

SCRIPT_LANGUAGES = frozenset({"typescript", "javascript"})
SCRIPT_EXTENSIONS = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
EdgeKind = Literal["imports", "tests"]


@dataclass(frozen=True, slots=True)
class Edge:
    kind: EdgeKind
    src: str
    dst: str | None  # the target path; None while unresolved
    ref: str  # what was asked for: py:<module>, path:<path>, npm:<package>, or the test target
    metadata: dict[str, Any] = field(default_factory=dict)


def import_metadata(imp: Import, language: str) -> dict[str, Any]:
    """What an ``imports`` edge stores so it can be resolved again later."""
    return {"lang": language, "target": imp.target, "names": list(imp.names), "line": imp.line}


def import_from_metadata(metadata: dict[str, Any]) -> tuple[Import, str]:
    return (
        Import(
            str(metadata["target"]),
            tuple(str(n) for n in metadata.get("names") or ()),
            int(metadata.get("line") or 1),
        ),
        str(metadata.get("lang") or "python"),
    )


class Resolver:
    def __init__(self, paths: Iterable[str]) -> None:
        self.paths = frozenset(paths)
        self.modules: dict[str, list[str]] = {}
        self.tails: dict[str, list[str]] = {}
        self.src_roots: list[str] = []
        roots: set[str] = set()
        for path in self.paths:
            parts = path.split("/")
            for i, part in enumerate(parts[:-1]):
                if part == "src":
                    roots.add("/".join(parts[: i + 1]))
            if language_of(path) != "python":
                continue
            name = module_name(path)
            self.modules.setdefault(name, []).append(path)
            self.tails.setdefault(name.rsplit(".", 1)[-1], []).append(name)
        self.src_roots = sorted(roots, key=lambda r: (-len(r), r))

    # --- Python ---------------------------------------------------------------------------------

    def module_path(self, target: str) -> str | None:
        """The file of a Python module: an exact name, else the shortest name ending in it."""
        names = self.modules.get(target)
        if names is None:
            tail = target.rsplit(".", 1)[-1]
            matches = [n for n in self.tails.get(tail, ()) if n.endswith("." + target)]
            if not matches:
                return None
            names = self.modules[min(matches, key=lambda n: (len(n), n))]
        return min(names, key=lambda p: (p.endswith(".pyi"), p))  # prefer the source over stubs

    def _python(self, source: str, imp: Import) -> list[Edge]:
        meta = import_metadata(imp, "python")
        edges: list[Edge] = []
        plain: list[str] = []
        target = self.module_path(imp.target)
        for name in imp.names:
            sub = self.module_path(f"{imp.target}.{name}") if name != "*" else None
            if sub is not None and sub != target:
                edges.append(
                    Edge(
                        "imports",
                        source,
                        sub,
                        f"py:{imp.target}.{name}",
                        {**meta, "target": f"{imp.target}.{name}", "names": []},
                    )
                )
            else:
                plain.append(name)
        if edges and not plain:
            return edges
        meta = {**meta, "names": plain}
        if target is not None:
            return [*edges, Edge("imports", source, target, f"py:{imp.target}", meta)]
        first = imp.target.split(".", 1)[0]
        if first not in self.tails:  # no package or module of that name in the repository
            meta["external"] = True
        return [*edges, Edge("imports", source, None, f"py:{imp.target}", meta)]

    # --- scripts --------------------------------------------------------------------------------

    def _probe(self, base: str) -> str | None:
        candidates = [base, *(base + e for e in SCRIPT_EXTENSIONS)]
        candidates += [f"{base}/index{e}" for e in SCRIPT_EXTENSIONS]
        stem, dot, ext = base.rpartition(".")
        if dot and ext in {"js", "jsx", "mjs", "cjs"}:  # TS sources imported by their output name
            candidates += [f"{stem}.ts", f"{stem}.tsx", f"{stem}.mts", f"{stem}.cts"]
        return next((c for c in candidates if c in self.paths), None)

    def _script(self, source: str, imp: Import, language: str) -> Edge:
        meta = import_metadata(imp, language)
        spec = imp.target
        if spec.startswith("."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(source), spec))
            found = None if base == ".." or base.startswith("../") else self._probe(base)
            return Edge("imports", source, found, f"path:{found or base}", meta)
        if spec.startswith(("@/", "~/")):
            roots = sorted(self.src_roots, key=lambda r: (-_closeness(source, r + "/x"), r))
            for root in roots:
                found = self._probe(f"{root}/{spec[2:]}")
                if found is not None:
                    return Edge("imports", source, found, f"path:{found}", meta)
            return Edge("imports", source, None, f"path:{spec}", meta)
        parts = spec.split("/")
        package = "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]
        return Edge("imports", source, None, f"npm:{package}", {**meta, "external": True})

    def resolve(self, source: str, imp: Import, language: str) -> list[Edge]:
        if language == "python":
            return self._python(source, imp)
        if language in SCRIPT_LANGUAGES:
            return [self._script(source, imp, language)]
        return []


def file_edges(
    resolver: Resolver, path: str, language: str, imports: Iterable[Import]
) -> list[Edge]:
    """A file's ``imports`` edges, one per import and target."""
    edges: list[Edge] = []
    seen: set[tuple[str | None, str, int]] = set()
    for imp in imports:
        for edge in resolver.resolve(path, imp, language):
            key = (edge.dst, edge.ref, imp.line)
            if edge.dst != path and key not in seen:  # a file importing itself is noise
                seen.add(key)
                edges.append(edge)
    return edges


def _tested_names(name: str) -> list[str]:
    """File names a test file's name points at (``test_x.py`` -> ``x.py``)."""
    if name.endswith(".py"):
        stem = name[:-3]
        if stem.startswith("test_"):
            return [stem[5:] + ".py"]
        if stem.endswith("_test"):
            return [stem[:-5] + ".py"]
        return []
    for marker in (".test.", ".spec."):
        if marker in name:
            stem = name.split(marker, 1)[0]
            return [stem + e for e in SCRIPT_EXTENSIONS if e != ".d.ts"]
    return []


def _closeness(a: str, b: str) -> int:
    common = 0
    for x, y in zip(a.split("/")[:-1], b.split("/")[:-1], strict=False):
        if x != y:
            break
        common += 1
    return common


def name_tests(paths: Iterable[str]) -> list[Edge]:
    """``tests`` edges by naming convention; the closest file of the tested name wins."""
    everything = sorted(paths)
    by_name: dict[str, list[str]] = {}
    for path in everything:
        if not is_test_path(path):
            by_name.setdefault(PurePosixPath(path).name, []).append(path)
    edges: list[Edge] = []
    for path in everything:
        if not is_test_path(path):
            continue
        candidates = [
            c for n in _tested_names(PurePosixPath(path).name) for c in by_name.get(n, ())
        ]
        if candidates:
            best = min(candidates, key=lambda c: (-_closeness(path, c), len(c), c))
            edges.append(Edge("tests", path, best, best, {"via": "name"}))
    return edges
