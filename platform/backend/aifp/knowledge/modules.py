"""The application's modules and how they depend on each other (17 §4 phase 4, FR-EXT-05).

Files are parsed with the code index's parsers (:mod:`aifp.indexing.extract`) and their imports
resolved with its resolver (:mod:`aifp.indexing.graph`). Files are grouped into modules by
directory: the largest group is split into its subdirectories until about
:data:`MAX_MODULES` modules remain, so a deep ``frontend/src/features/orders`` becomes a module
of its own while small directories stay together. Edges between files become edges between
modules.

Import resolution is complete for Python and JavaScript/TypeScript; PHP, C# and Java imports name
namespaces, which the resolver does not map to files yet, so their modules show files and
symbols but fewer edges.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from aifp.indexing.extract import analyse, language_of
from aifp.indexing.graph import Resolver
from aifp.knowledge.discovery import LEFT_OUT_DIRS

MAX_FILES = 8000
MAX_FILE_BYTES = 512 * 1024
MAX_MODULES = 40
MIN_SPLIT = 12
RESOLVED_LANGUAGES = ("python", "typescript", "javascript")
# Code, not markup or configuration: what a module is made of.
CODE_LANGUAGES = frozenset(
    {
        *RESOLVED_LANGUAGES,
        "php",
        "csharp",
        "java",
        "kotlin",
        "go",
        "ruby",
        "rust",
        "vue",
        "svelte",
        "scala",
        "swift",
        "dart",
    }
)
SYMBOL_KINDS = frozenset({"class", "function", "interface", "component", "method"})
ROOT = "(root)"
NODE_BUILTINS = frozenset(
    {
        "fs",
        "path",
        "os",
        "http",
        "https",
        "url",
        "util",
        "crypto",
        "stream",
        "events",
        "child_process",
        "assert",
        "buffer",
        "net",
        "zlib",
        "querystring",
        "readline",
        "tls",
        "dns",
        "worker_threads",
    }
)


def _package(ref: str) -> str | None:
    """The package an unresolved import names (``py:requests.adapters`` → ``requests``,
    ``npm:@tanstack/react-query/x`` → ``@tanstack/react-query``); None for the standard library."""
    kind, _, target = ref.partition(":")
    if kind == "py":
        top = target.split(".")[0]
        return None if not top or top in sys.stdlib_module_names else top
    if kind == "npm":
        parts = target.split("/")
        if target.startswith("node:") or parts[0] in NODE_BUILTINS:
            return None
        return "/".join(parts[:2]) if target.startswith("@") else parts[0]
    return None


def group(paths: Iterable[str], limit: int = MAX_MODULES) -> dict[str, str]:
    """``file → module``: directories split, largest first, while the count stays in ``limit``."""
    files = sorted(paths)
    groups: dict[str, list[str]] = defaultdict(list)
    for path in files:
        parts = PurePosixPath(path).parts
        groups[parts[0] if len(parts) > 1 else ROOT].append(path)

    def children(prefix: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        depth = len(PurePosixPath(prefix).parts)
        for path in groups[prefix]:
            parts = PurePosixPath(path).parts
            out[prefix if len(parts) <= depth + 1 else "/".join(parts[: depth + 1])].append(path)
        return out

    stuck: set[str] = set()
    for _ in range(500):
        candidates = [g for g in groups if g != ROOT and g not in stuck]
        if not candidates:
            break
        largest = max(candidates, key=lambda g: (len(groups[g]), g))
        split = children(largest)
        if len(split) == 1 and largest in split:  # nothing below: files only
            stuck.add(largest)
            continue
        free = len(split) == 1  # a single subdirectory: descend without adding a module
        if not free and (len(groups[largest]) < MIN_SPLIT or len(groups) - 1 + len(split) > limit):
            stuck.add(largest)
            continue
        del groups[largest]
        for name, members in split.items():
            groups[name].extend(members)
    return {path: name for name, members in groups.items() for path in members}


def graph(root: Path, paths: Iterable[str]) -> dict[str, Any]:
    """Modules, their dependencies and the most depended-on ones, for the files under ``root``."""
    chosen: list[str] = []
    for path in sorted(paths):
        parts = PurePosixPath(path).parts
        if any(p in LEFT_OUT_DIRS for p in parts[:-1]) or language_of(path) not in CODE_LANGUAGES:
            continue
        chosen.append(path)
        if len(chosen) >= MAX_FILES:
            break
    facts = {}
    for path in chosen:
        file = root.joinpath(*PurePosixPath(path).parts)
        try:
            size = file.stat().st_size
            data = file.read_bytes() if size <= MAX_FILE_BYTES else None
        except OSError:
            continue
        result = analyse(path, data, size=size)
        if not (result.is_vendored or result.is_generated):
            facts[path] = result
    resolver = Resolver(facts)
    file_edges: set[tuple[str, str]] = set()
    external: Counter[str] = Counter()
    for path, result in facts.items():
        for imp in result.imports:
            for edge in resolver.resolve(path, imp, result.language or ""):
                if edge.kind != "imports":
                    continue
                if edge.dst and edge.dst != path and edge.dst in facts:
                    file_edges.add((path, edge.dst))
                elif edge.metadata.get("external"):
                    package = _package(edge.ref)
                    if package:
                        external[package] += 1

    module_of = group(facts)
    in_degree: Counter[str] = Counter(dst for _, dst in file_edges)
    module_edges: Counter[tuple[str, str]] = Counter()
    for src, dst in file_edges:
        a, b = module_of[src], module_of[dst]
        if a != b:
            module_edges[(a, b)] += 1

    modules: dict[str, dict[str, Any]] = {}
    for path, result in facts.items():
        name = module_of[path]
        entry = modules.setdefault(
            name,
            {
                "name": name,
                "files": 0,
                "lines": 0,
                "tests": 0,
                "languages": Counter(),
                "symbols": [],
                "_files": [],
            },
        )
        entry["files"] += 1
        entry["lines"] += result.line_count
        entry["tests"] += int(result.is_test)
        if result.language:
            entry["languages"][result.language] += 1
        entry["_files"].append(path)
        if not result.is_test:
            for symbol in result.symbols:
                if (
                    symbol.parent is None
                    and symbol.kind in SYMBOL_KINDS
                    and len(entry["symbols"]) < 12
                ):
                    entry["symbols"].append(f"{symbol.kind} {symbol.name}")
    for entry in modules.values():
        name = entry["name"]
        entry["languages"] = dict(entry["languages"].most_common())
        entry["key_files"] = sorted(entry.pop("_files"), key=lambda p: (-in_degree[p], p))[:5]
        entry["depends_on"] = [
            {"module": b, "imports": n}
            for (a, b), n in sorted(module_edges.items(), key=lambda kv: (-kv[1], kv[0]))
            if a == name
        ][:12]
        entry["used_by"] = [
            {"module": a, "imports": n}
            for (a, b), n in sorted(module_edges.items(), key=lambda kv: (-kv[1], kv[0]))
            if b == name
        ][:12]
    ordered = sorted(modules.values(), key=lambda m: m["name"])
    hubs = sorted(
        (m for m in ordered if m["used_by"]), key=lambda m: (-len(m["used_by"]), m["name"])
    )[:10]
    languages = Counter(r.language for r in facts.values() if r.language)
    return {
        "modules": ordered,
        "hubs": [{"module": m["name"], "dependents": len(m["used_by"])} for m in hubs],
        "edges": len(file_edges),
        "external": [{"package": p, "imports": n} for p, n in external.most_common(30)],
        "files_parsed": len(facts),
        "partial_languages": sorted(set(languages) - set(RESOLVED_LANGUAGES)),
    }
