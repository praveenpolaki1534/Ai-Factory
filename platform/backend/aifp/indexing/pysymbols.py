"""Python symbols through the standard library's ``ast`` (14 §7.2 step 4, basic P3 extractor).

Per file: one ``module`` symbol, then its top-level classes, functions, ``UPPER_CASE`` constants
and type aliases, and the methods of its classes (nested classes included). Definitions under
module- or class-level ``if``/``try`` blocks count (``if TYPE_CHECKING:``, import fallbacks);
function bodies are not entered. In test files, ``test*`` functions and the ``test*`` methods of
``Test*`` classes are ``test`` symbols.
"""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath
from typing import Any

from aifp.indexing.symbols import (
    DOCSTRING_MAX,
    Import,
    Parsed,
    Symbol,
    clip,
    line_total,
    module_name,
    one_line,
    span_hash,
    split_lines,
)

_CONSTANT = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$|(^|/)tests?/")
Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except (ValueError, TypeError, AttributeError):  # malformed trees from odd syntax
        return "…"


def _type_params(node: Any) -> str:
    params = getattr(node, "type_params", None) or []
    return f"[{', '.join(_unparse(p) for p in params)}]" if params else ""


def _signature(node: Definition) -> str | None:
    if isinstance(node, ast.ClassDef):
        bases = [_unparse(b) for b in node.bases] + [_unparse(k) for k in node.keywords]
        head = f"class {node.name}{_type_params(node)}"
        return one_line(f"{head}({', '.join(bases)})" if bases else head)
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    text = f"{prefix} {node.name}{_type_params(node)}({_unparse(node.args)})"
    if node.returns is not None:
        text += f" -> {_unparse(node.returns)}"
    return one_line(text)


class _Collector:
    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.lines = split_lines(text)
        self.module = module_name(path)
        self.is_test_file = bool(_TEST_FILE.search(path)) or path.endswith("conftest.py")
        self.found: list[Symbol] = []

    def add(
        self,
        *,
        parent: int | None,
        kind: str,
        name: str,
        qualified: str,
        signature: str | None,
        docstring: str | None,
        start: int,
        end: int,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        key = len(self.found)
        end = max(start, end)
        self.found.append(
            Symbol(
                key=key,
                parent=parent,
                kind=kind,
                name=name,
                qualified_name=qualified,
                signature=signature,
                docstring=clip(docstring, DOCSTRING_MAX),
                start_line=start,
                end_line=end,
                content_sha256=span_hash(self.lines, start, end),
                metadata=metadata or {},
            )
        )
        return key

    def definition(
        self, node: Definition, parent: int, prefix: str, in_class: bool, test_class: bool
    ) -> None:
        start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        end = node.end_lineno or node.lineno
        metadata: dict[str, Any] = {}
        if node.decorator_list:
            metadata["decorators"] = [
                one_line(_unparse(d), 200) or "…" for d in node.decorator_list[:10]
            ]
        qualified = f"{prefix}.{node.name}"
        if isinstance(node, ast.ClassDef):
            key = self.add(
                parent=parent,
                kind="class",
                name=node.name,
                qualified=qualified,
                signature=_signature(node),
                docstring=ast.get_docstring(node),
                start=start,
                end=end,
                metadata=metadata,
            )
            is_test = self.is_test_file and node.name.startswith("Test")
            self.body(node.body, key, qualified, in_class=True, test_class=is_test)
            return
        if isinstance(node, ast.AsyncFunctionDef):
            metadata["async"] = True
        kind = "method" if in_class else "function"
        if self.is_test_file and node.name.startswith("test") and (not in_class or test_class):
            kind = "test"
        self.add(
            parent=parent,
            kind=kind,
            name=node.name,
            qualified=qualified,
            signature=_signature(node),
            docstring=ast.get_docstring(node),
            start=start,
            end=end,
            metadata=metadata,
        )

    def assignment(self, node: ast.Assign | ast.AnnAssign, parent: int, prefix: str) -> None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        alias = isinstance(node, ast.AnnAssign) and _unparse(node.annotation).endswith("TypeAlias")
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            if not (alias or _CONSTANT.match(target.id)):
                continue
            text = _unparse(node)
            self.add(
                parent=parent,
                kind="type" if alias else "constant",
                name=target.id,
                qualified=f"{prefix}.{target.id}",
                signature=one_line(text, 200),
                docstring=None,
                start=node.lineno,
                end=node.end_lineno or node.lineno,
            )

    def body(
        self,
        statements: list[ast.stmt],
        parent: int,
        prefix: str,
        *,
        in_class: bool,
        test_class: bool = False,
    ) -> None:
        for node in statements:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                self.definition(node, parent, prefix, in_class, test_class)
            elif isinstance(node, ast.Assign | ast.AnnAssign) and not in_class:
                self.assignment(node, parent, prefix)
            elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
                self.add(
                    parent=parent,
                    kind="type",
                    name=node.name.id,
                    qualified=f"{prefix}.{node.name.id}",
                    signature=one_line(_unparse(node), 200),
                    docstring=None,
                    start=node.lineno,
                    end=node.end_lineno or node.lineno,
                )
            elif isinstance(node, ast.If):
                self.body(node.body, parent, prefix, in_class=in_class, test_class=test_class)
                self.body(node.orelse, parent, prefix, in_class=in_class, test_class=test_class)
            elif isinstance(node, ast.Try | ast.TryStar):
                for block in (node.body, node.orelse, node.finalbody):
                    self.body(block, parent, prefix, in_class=in_class, test_class=test_class)
                for handler in node.handlers:
                    self.body(
                        handler.body, parent, prefix, in_class=in_class, test_class=test_class
                    )


def imports(path: str, tree: ast.Module) -> list[Import]:
    """Every ``import``/``from … import`` in the file (function bodies included), with relative
    imports made absolute against the file's package."""
    module = module_name(path)
    package = module if PurePosixPath(path).stem == "__init__" else module.rpartition(".")[0]
    found: set[Import] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(Import(alias.name, (), node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            target = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                if node.level - 1 > len(parts):
                    continue  # beyond the repository root
                base = parts[: len(parts) - (node.level - 1)]
                target = ".".join([*base, *([node.module] if node.module else [])])
            if target:
                found.add(Import(target, tuple(a.name for a in node.names), node.lineno))
    return sorted(found, key=lambda i: (i.line, i.target, i.names))


def parse(path: str, text: str) -> Parsed:
    """The file's symbols and imports, or nothing and the syntax error."""
    try:
        tree = ast.parse(text, filename=path)
    except (SyntaxError, ValueError) as exc:  # ValueError: NUL bytes
        line = getattr(exc, "lineno", None)
        message = getattr(exc, "msg", None) or str(exc)
        return Parsed([], [], f"line {line}: {message}" if line else message)
    collector = _Collector(path, text)
    module = collector.module
    root = collector.add(
        parent=None,
        kind="module",
        name=module.rsplit(".", 1)[-1],
        qualified=module,
        signature=None,
        docstring=ast.get_docstring(tree),
        start=1,
        end=line_total(collector.lines),
    )
    collector.body(tree.body, root, module, in_class=False)
    return Parsed(collector.found, imports(path, tree))
