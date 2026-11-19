"""PHP, C# and Java symbols through a lexical scanner (the basic extractor for the brace
languages, as :mod:`aifp.indexing.scripts` is for TS/JS; tree-sitter can replace both later).

1. :func:`mask` blanks comments and the contents of string literals (PHP heredocs and nowdocs,
   C# verbatim, raw and interpolated strings, Java text blocks), keeping every offset and newline,
   so brackets in literals cannot mislead. In PHP, text before the first ``<?php`` is blanked
   too, and in C# the preprocessor lines (``#nullable``, ``#region``).
2. A body (the file, a namespace block or a type) is read as a run of declaration heads: the
   text between one ``;``, ``{`` or ``}`` and the next at bracket depth 0 of that body.
3. A head that declares a type (``class``, ``interface``, ``trait``, ``enum``, ``record``,
   ``struct``, Java's ``@interface``) becomes a symbol spanning to its closing brace, and its body
   is read for members. Inside a type, a head that names a method or constructor (PHP needs the
   ``function`` keyword; in C# and Java the identifier before the first ``(`` with no ``=``
   before it) becomes a ``method``; a body-less one (abstract, interface, ``=>``) ends at its
   ``;``. At the top of a PHP file, ``function name(`` is a ``function``.
4. ``namespace`` (block or file-scoped) and Java ``package`` give the qualified names, dotted:
   ``App\\Http\\Controllers\\PostController`` is ``App.Http.Controllers.PostController``. Without
   one, the file's module name is the prefix.

Attributes and annotations before a declaration are part of its span, not of its signature. A
``/** … */`` comment or a run of C# ``///`` lines right above becomes the docstring. Imports are not
read yet (their resolution needs the namespace-to-file map). Approximate by design: odd code
yields missing symbols, never errors.
"""

from __future__ import annotations

import re
from typing import Any

from aifp.indexing.symbols import (
    DOCSTRING_MAX,
    Parsed,
    Symbol,
    clip,
    line_total,
    module_name,
    one_line,
    span_hash,
    split_lines,
)

_OPEN = {"(": ")", "[": "]", "{": "}"}
_TYPE = re.compile(
    r"(?<![\w$:>\\])(?:(?P<annotation>@)\s*)?"
    r"(?P<keyword>class|interface|trait|enum|record|struct)\s+"
    r"(?:(?:class|struct)\s+)?(?P<name>[A-Za-z_]\w*)"
)
_NAMESPACE = re.compile(r"^(?:namespace|package)\s+(?P<name>[\w.\\]+)\s*$")
_PHP_FUNCTION = re.compile(r"\bfunction\s+&?\s*(?P<name>[A-Za-z_]\w*)\s*\($")
_NAME_BEFORE_PAREN = re.compile(r"(?P<name>[A-Za-z_]\w*)\s*$")
_AFTER_PARAMETERS = re.compile(r"$|(?:throws|where|default)\b|:|=>")
_MODIFIER = re.compile(
    r"\b(public|private|protected|internal|static|abstract|async|final|override|virtual)\b"
)
_NOT_NAMES = frozenset(
    {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new", "fixed"}
)
_KINDS = {
    "class": ("class", None),
    "interface": ("interface", None),
    "trait": ("class", "trait"),
    "enum": ("type", "enum"),
    "record": ("class", "record"),
    "struct": ("class", "struct"),
}


def _string_end(src: str, i: int, language: str) -> int:
    """The end (exclusive) of the string literal starting at ``src[i]``."""
    n = len(src)
    if language in {"java", "csharp"} and src.startswith('"""', i):
        quotes = 3
        while i + quotes < n and src[i + quotes] == '"':
            quotes += 1
        end = src.find('"' * quotes, i + quotes)
        return n if end < 0 else end + quotes
    quote = src[i]
    j = i + 1
    while j < n:
        if src[j] == "\\" and language != "verbatim":
            j += 2
            continue
        if src[j] == quote:
            if language == "verbatim" and src.startswith(quote * 2, j):
                j += 2
                continue
            return j + 1
        if src[j] == "\n" and quote == "'" and language != "php":
            return j  # an unterminated char literal: stop at the line
        j += 1
    return n


def _heredoc_end(src: str, i: int) -> int | None:
    """The end of a PHP heredoc/nowdoc opening at ``src[i]`` (``<<<``), or None."""
    match = re.compile(r"<<<[ \t]*(['\"]?)([A-Za-z_]\w*)\1\r?\n").match(src, i)
    if match is None:
        return None
    close = re.compile(rf"^[ \t]*{match.group(2)}\b", re.MULTILINE).search(src, match.end())
    return len(src) if close is None else close.end()


def mask(src: str, language: str) -> str:
    """``src`` with comments, literal contents (and PHP's leading inline HTML) blanked."""
    out = list(src)
    n = len(src)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    i = 0
    if language == "php":
        opening = src.find("<?php")
        i = 0 if opening < 0 else opening + len("<?php")
        blank(0, i)
    while i < n:
        c = src[i]
        directive = (  # C# preprocessor lines (#nullable, #region, #if) hold no declarations
            language == "csharp" and c == "#" and not src[src.rfind("\n", 0, i) + 1 : i].strip()
        )
        if (
            src.startswith("//", i)
            or directive
            or (language == "php" and c == "#" and src[i + 1 : i + 2] != "[")
        ):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if language == "php" and src.startswith("<<<", i):
            end = _heredoc_end(src, i)
            if end is not None:
                blank(i, end)
                i = end
                continue
        if c in "\"'":
            kind = language
            start = i
            if language == "csharp":  # @"...", $@"...", @$"..." are verbatim
                prefix = src[max(0, i - 2) : i]
                if prefix.endswith("@") or prefix in {"@$", "$@"}:
                    kind = "verbatim"
            j = _string_end(src, i, kind)
            blank(start, j)
            i = j
            continue
        i += 1
    return "".join(out)


def _close(masked: str, i: int) -> int:
    """The index of the bracket closing ``masked[i]``; ``len(masked) - 1`` when never closed."""
    stack = [_OPEN[masked[i]]]
    for j in range(i + 1, len(masked)):
        ch = masked[j]
        if ch in _OPEN:
            stack.append(_OPEN[ch])
        elif ch in ")]}" and ch == stack[-1]:
            stack.pop()
            if not stack:
                return j
    return len(masked) - 1


def _without_type_parameters(prefix: str) -> str:
    """``prefix`` without a trailing ``<…>`` list (``Task<X> Get<T>`` -> ``Task<X> Get``)."""
    prefix = prefix.rstrip()
    if not prefix.endswith(">"):
        return prefix
    depth = 0
    for i in range(len(prefix) - 1, -1, -1):
        depth += {">": 1, "<": -1}.get(prefix[i], 0)
        if depth == 0:
            return prefix[:i]
    return prefix


def _skip_attributes(masked: str, start: int, stop: int) -> int:
    """The offset after the attributes/annotations that open ``masked[start:stop]``."""
    i = start
    while True:
        while i < stop and masked[i].isspace():
            i += 1
        if masked.startswith("#[", i) or (i < stop and masked[i] == "["):
            i = _close(masked, i + (1 if masked[i] == "#" else 0)) + 1
            continue
        match = re.compile(r"@(?!interface\b)[A-Za-z_][\w.]*").match(masked, i)
        if match is not None and match.end() <= stop:
            i = match.end()
            j = i
            while j < stop and masked[j] in " \t":
                j += 1
            if j < stop and masked[j] == "(":
                i = _close(masked, j) + 1
            continue
        return i


def _doc(lines: list[str], first_line: int) -> str | None:
    """The ``/** … */`` comment or the ``///`` lines right above line ``first_line`` (1-based)."""
    index = first_line - 2
    while index >= 0 and not lines[index].strip():
        index -= 1
    if index < 0:
        return None
    line = lines[index].strip()
    if line.startswith("///"):
        found = []
        while index >= 0 and lines[index].strip().startswith("///"):
            found.append(lines[index].strip()[3:].strip())
            index -= 1
        text = " ".join(reversed(found))
        return clip(re.sub(r"</?\w+[^>]*>", "", text), DOCSTRING_MAX)
    if not line.endswith("*/"):
        return None
    end = index
    while index >= 0 and "/**" not in lines[index]:
        if "/*" in lines[index] and index != end:
            return None
        index -= 1
    if index < 0:
        return None
    text = "\n".join(lines[index : end + 1])
    text = text.split("/**", 1)[1].rsplit("*/", 1)[0]
    body = [re.sub(r"^\s*\*\s?", "", part) for part in text.split("\n")]
    return clip(
        "\n".join(part for part in body if not part.lstrip().startswith("@")), DOCSTRING_MAX
    )


class _Scanner:
    def __init__(self, path: str, text: str, language: str) -> None:
        self.language = language
        self.lines = split_lines(text)
        self.text = "\n".join(self.lines)
        self.masked = mask(self.text, language)
        self.module = module_name(path)
        self.prefix = self.module
        self.starts: list[int] = []
        offset = 0
        for line in self.lines:
            self.starts.append(offset)
            offset += len(line) + 1
        self.found: list[Symbol] = []

    def line_of(self, offset: int) -> int:
        lo, hi = 0, len(self.starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def add(
        self,
        *,
        parent: int,
        kind: str,
        name: str,
        qualified: str,
        start: int,
        head: tuple[int, int],
        stop: int,
        metadata: dict[str, Any],
    ) -> int:
        key = len(self.found)
        first, last = self.line_of(start), self.line_of(stop)
        self.found.append(
            Symbol(
                key=key,
                parent=parent,
                kind=kind,
                name=name,
                qualified_name=qualified,
                signature=one_line(self.text[head[0] : head[1]]),
                docstring=_doc(self.lines, first),
                start_line=first,
                end_line=max(first, last),
                content_sha256=span_hash(self.lines, first, max(first, last)),
                metadata=metadata,
            )
        )
        return key

    def scan(self) -> list[Symbol]:
        total = line_total(self.lines)
        self.found.append(
            Symbol(
                key=0,
                parent=None,
                kind="module",
                name=self.module.rsplit(".", 1)[-1],
                qualified_name=self.module,
                signature=None,
                docstring=None,
                start_line=1,
                end_line=total,
                content_sha256=span_hash(self.lines, 1, total),
            )
        )
        self._body(0, len(self.masked), parent=0, owner=None)
        return self.found

    def _body(self, begin: int, end: int, *, parent: int, owner: str | None) -> None:
        """Read the heads in ``masked[begin:end]``; ``owner`` is the enclosing type's qualified
        name (None outside types)."""
        masked = self.masked
        head = begin
        i = begin
        while i < end:
            ch = masked[i]
            if ch in "([":
                i = _close(masked, i) + 1
                continue
            if ch == "{":
                close = min(_close(masked, i), end - 1)
                self._block(head, i, close, parent=parent, owner=owner)
                i = head = close + 1
                continue
            if ch in ";}":
                self._statement(head, i, parent=parent, owner=owner)
                head = i + 1
            i += 1

    def _head(self, head: int, end: int) -> tuple[int, int, str] | None:
        """(span start, declaration start, declaration text) of the head ``masked[head:end]``:
        the span starts at its first attribute, the declaration after the attributes."""
        first = len(self.masked[:end]) - len(self.masked[head:end].lstrip())
        start = _skip_attributes(self.masked, head, end)
        text = self.masked[start:end].strip()
        if not text:
            return None
        return first, self.masked.index(text[0], start), text

    def _block(self, head: int, brace: int, close: int, *, parent: int, owner: str | None) -> None:
        found = self._head(head, brace)
        if found is None:
            return
        first, start, text = found
        namespace = _NAMESPACE.match(text)
        if namespace is not None and owner is None:
            saved = self.prefix
            self.prefix = namespace.group("name").replace("\\", ".").strip(".")
            self._body(brace + 1, close, parent=parent, owner=None)
            self.prefix = saved
            return
        declared = _TYPE.search(text)
        if declared is not None and not set("(=") & set(text[: declared.start()]):
            self._type(declared, (first, start), brace, close, parent=parent, owner=owner)
            return
        if owner is not None or self.language == "php":
            self._callable(text, (first, start), brace, close, parent=parent, owner=owner)

    def _type(
        self,
        declared: re.Match[str],
        span: tuple[int, int],
        end_of_head: int,
        close: int,
        *,
        parent: int,
        owner: str | None,
    ) -> None:
        first, start = span
        keyword = "interface" if declared.group("annotation") else declared.group("keyword")
        kind, flavour = _KINDS[keyword]
        name = declared.group("name")
        qualified = f"{owner or self.prefix}.{name}"
        metadata: dict[str, Any] = {"declared": flavour} if flavour else {}
        if declared.group("annotation"):
            metadata["declared"] = "annotation"
        metadata.update(self._modifiers(self.masked[start:end_of_head]))
        key = self.add(
            parent=parent,
            kind=kind,
            name=name,
            qualified=qualified,
            start=first,
            head=(start, end_of_head),
            stop=close,
            metadata=metadata,
        )
        if self.masked[end_of_head] == "{":
            self._body(end_of_head + 1, close, parent=key, owner=qualified)

    def _callable(
        self,
        text: str,
        span: tuple[int, int],
        end_of_head: int,
        stop: int,
        *,
        parent: int,
        owner: str | None,
    ) -> None:
        first, start = span
        paren = text.find("(")
        if paren < 0 or (owner is None and self.language != "php"):
            return
        prefix = text[:paren]
        # The parameter list ends the head, but for a return type, throws/where clauses or an
        # expression body; anything else (``RED("r"), GREEN("g")``, a call chain) is no callable.
        if not _AFTER_PARAMETERS.match(text[_close(text, paren) + 1 :].strip()):
            return
        if self.language == "php":
            match = _PHP_FUNCTION.search(text[: paren + 1])
        elif "=" in prefix or not prefix.split() or "." in prefix.split()[-1]:
            return  # a field initializer, a lambda, a qualified call
        else:
            match = _NAME_BEFORE_PAREN.search(_without_type_parameters(prefix))
        name = match.group("name") if match else None
        if name is None or name in _NOT_NAMES:
            return
        kind = "method" if owner is not None else "function"
        metadata = self._modifiers(prefix)
        if name == "__construct" or (owner is not None and name == owner.rsplit(".", 1)[-1]):
            metadata["constructor"] = True
        signature_end = end_of_head
        arrow = self.masked.find("=>", start, end_of_head)
        if arrow >= 0 and self.masked[end_of_head] == ";":
            signature_end = arrow
        self.add(
            parent=parent,
            kind=kind,
            name=name,
            qualified=f"{owner or self.prefix}.{name}",
            start=first,
            head=(start, signature_end),
            stop=stop,
            metadata=metadata,
        )

    def _statement(self, head: int, end: int, *, parent: int, owner: str | None) -> None:
        found = self._head(head, end)
        if found is None:
            return
        first, start, text = found
        namespace = _NAMESPACE.match(text)
        if namespace is not None and owner is None:
            self.prefix = namespace.group("name").replace("\\", ".").strip(".")
            return
        declared = _TYPE.search(text)
        if declared is not None and not set("(=") & set(text[: declared.start()]):
            # a body-less record (``record Point(int X, int Y);``)
            self._type(declared, (first, start), end, end, parent=parent, owner=owner)
            return
        if owner is not None and self.masked[end] == ";":
            self._callable(text, (first, start), end, end, parent=parent, owner=owner)

    @staticmethod
    def _modifiers(head: str) -> dict[str, Any]:
        found = set(_MODIFIER.findall(head))
        metadata: dict[str, Any] = {}
        for visibility in ("public", "protected", "private", "internal"):
            if visibility in found:
                metadata["visibility"] = visibility
                break
        for flag in ("static", "abstract", "async"):
            if flag in found:
                metadata[flag] = True
        return metadata


def parse_php(path: str, text: str) -> Parsed:
    """The file's symbols; the scanner never fails, so there is no error."""
    return Parsed(_Scanner(path, text, "php").scan(), [])


def parse_csharp(path: str, text: str) -> Parsed:
    return Parsed(_Scanner(path, text, "csharp").scan(), [])


def parse_java(path: str, text: str) -> Parsed:
    return Parsed(_Scanner(path, text, "java").scan(), [])
