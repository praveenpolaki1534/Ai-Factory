"""TypeScript/JavaScript symbols through a lexical scanner (basic P3 extractor; tree-sitter in P5).

1. :func:`mask` blanks comments, string, template and regex literals (``${…}`` code inside
   templates stays), keeping every offset and newline, so brackets in literals cannot mislead.
2. Declarations are found at the start of lines that open at bracket depth 0: functions,
   classes, interfaces, type aliases, enums, and ``const``/``let``/``var`` bindings whose value is
   a function (``hook`` for ``use*`` names, ``component`` for capitalised names in ``.tsx``/
   ``.jsx`` files) or whose name is ``UPPER_CASE`` (``constant``). Other bindings are skipped.
3. Members of top-level classes are found at depth 1 inside the class: methods, accessors and
   arrow-function fields.

Imports (``import … from``, ``export … from``, bare ``import '…'``, ``require(…)`` and
``import(…)``) are read from the original text where the mask shows code, not a comment or a
string.

Spans end at the statement's ``;``, or at the end of a line where brackets are balanced and
neither that line nor the next continues the expression. A leading ``/** … */`` comment becomes
the docstring. Approximate by design: odd code yields missing symbols, never errors.
"""

from __future__ import annotations

import re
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

_IDENT = r"[A-Za-z_$][\w$]*"
_DECL = re.compile(
    r"(?P<export>export\s+)?(?P<default>default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:"
    rf"(?P<async>async\s+)?function\s*\*?\s*(?P<function>{_IDENT})"
    rf"|class\s+(?P<class>{_IDENT})"
    rf"|interface\s+(?P<interface>{_IDENT})"
    rf"|type\s+(?P<type>{_IDENT})\s*(?:<[^=;]*>)?\s*=(?!=)"
    rf"|(?:const\s+)?enum\s+(?P<enum>{_IDENT})"
    rf"|(?:const|let|var)\s+(?P<variable>{_IDENT})\s*(?::[^=;]+)?=(?![=>])"
    r")"
)
_MODIFIERS = (
    r"(?:(?:public|private|protected|static|readonly|abstract|override|async|declare|accessor"
    r"|get|set)\s+)*"
)
_METHOD = re.compile(rf"{_MODIFIERS}(?:\*\s*)?(?P<name>#?{_IDENT})\s*(?:<[^>(]*>)?\s*\(")
_FIELD_FUNCTION = re.compile(
    rf"{_MODIFIERS}(?P<name>#?{_IDENT})\s*[?!]?\s*(?::[^=;]+)?=\s*(?:async\s+)?(?:<[^>]*>\s*)?"
    rf"(?:\([^;{{}}]*\)|{_IDENT})\s*(?::[^=;{{}}]+)?=>"
)
_FUNCTION_VALUE = re.compile(
    rf"\s*(?:async\s+)?(?:function\b|(?:<[^>]*>\s*)?(?:\([^;{{}}]*\)|{_IDENT})"
    rf"\s*(?::[^=;{{}}]+)?=>)",
    re.DOTALL,
)
_WRAPPED_COMPONENT = re.compile(r"\s*(?:(?:React\.)?(?:memo|forwardRef)\b|observer\b|styled\b)")
_CONSTANT = re.compile(r"^[A-Z][A-Z0-9_]*$")
_HOOK = re.compile(r"^use[A-Z0-9]")
_NOT_MEMBERS = frozenset(
    {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "new"}
)
_REGEX_AFTER = frozenset("(,=:[!&|?{};+-*%<>~^")
_REGEX_WORDS = frozenset(
    {
        "return",
        "typeof",
        "case",
        "do",
        "else",
        "in",
        "of",
        "new",
        "delete",
        "void",
        "throw",
        "instanceof",
        "yield",
        "await",
    }
)
_CONTINUES_AFTER = frozenset("=(,[{:|&?+-*.")
_IMPORT_FROM = re.compile(
    r"\b(?:import|export)\s+(?:type\s+)?(?P<clause>[\w$*{}\s,]*?)\s*\bfrom\s*"
    r"(?P<q>['\"])(?P<spec>[^'\"\n]+)(?P=q)"
)
_IMPORT_BARE = re.compile(r"\bimport\s*(?P<q>['\"])(?P<spec>[^'\"\n]+)(?P=q)")
_IMPORT_CALL = re.compile(r"\b(?:require|import)\s*\(\s*(?P<q>['\"])(?P<spec>[^'\"\n]+)(?P=q)\s*\)")
_BRACES = re.compile(r"\{([^}]*)\}")
_CONTINUES_BEFORE = frozenset(".|&?:+-=,")


def mask(src: str) -> str:
    """``src`` with comments and literal contents replaced by spaces (newlines kept)."""
    out = list(src)
    n = len(src)
    resume: list[int] = []  # brace depth at each open ``${``
    depth = 0
    i = 0
    in_template = False
    prev, word = "", ""

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = src[i]
        if in_template:
            if c == "\\":
                blank(i, i + 2)
                i += 2
            elif c == "`":
                blank(i, i + 1)
                i, in_template, prev, word = i + 1, False, "x", ""
            elif c == "$" and src.startswith("{", i + 1):
                blank(i, i + 2)
                resume.append(depth)
                i, in_template, prev, word = i + 2, False, "(", ""
            else:
                blank(i, i + 1)
                i += 1
            continue
        if src.startswith("//", i):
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
        if c in "\"'":
            j = i + 1
            while j < n and src[j] not in (c, "\n"):
                j += 2 if src[j] == "\\" else 1
            j = j + 1 if j < n and src[j] == c else j
            blank(i, j)
            i, prev, word = j, "x", ""
            continue
        if c == "`":
            blank(i, i + 1)
            i, in_template = i + 1, True
            continue
        if c == "/" and (prev in _REGEX_AFTER or not prev or word in _REGEX_WORDS):
            j, in_class = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    break
                j += 1
            if j < n and src[j] == "/":
                j += 1
                while j < n and src[j].isalpha():
                    j += 1
                blank(i, j)
                i, prev, word = j, "x", ""
                continue
        if c == "}" and resume and depth == resume[-1]:
            blank(i, i + 1)
            resume.pop()
            i, in_template = i + 1, True
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        if c.isalnum() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            prev, word, i = "w", src[i:j], j
            continue
        if not c.isspace():
            prev, word = c, ""
        i += 1
    return "".join(out)


def _nesting(masked: str) -> list[int]:
    """Bracket depth (all of ``([{``) at the start of each line."""
    starts = [0]
    nest = 0
    for c in masked:
        if c in "([{":
            nest += 1
        elif c in ")]}":
            nest = max(0, nest - 1)
        elif c == "\n":
            starts.append(nest)
    return starts


def _last_char(masked: str, end: int) -> str:
    j = end - 1
    while j >= 0 and masked[j] in " \t\r":
        j -= 1
    if j < 0 or masked[j] == "\n":
        return ""
    if masked[j] == ">" and j > 0 and masked[j - 1] == "=":
        return "="  # an arrow continues on the next line
    return masked[j] if masked[j] in _CONTINUES_AFTER else ""


def _next_char(masked: str, start: int) -> str:
    j = start
    while j < len(masked) and masked[j].isspace():
        j += 1
    return masked[j] if j < len(masked) else ""


def _statement_end(masked: str, start: int) -> int:
    """Offset of the last character of the statement starting at ``start``."""
    nest = 0
    i = start
    n = len(masked)
    while i < n:
        c = masked[i]
        if c in "([{":
            nest += 1
        elif c in ")]}":
            nest -= 1
            if nest < 0:
                return max(start, i - 1)
        elif c == ";" and nest == 0:
            return i
        elif (
            c == "\n"
            and nest == 0
            and not _last_char(masked, i)
            and _next_char(masked, i + 1) not in _CONTINUES_BEFORE
        ):
            return max(start, i - 1)
        i += 1
    return max(start, n - 1)


def _head_end(masked: str, start: int, stop: int) -> int:
    """Where a declaration's signature ends: its body, its ``=>``, or the end of its line."""
    nest = 0
    for i in range(start, stop + 1):
        c = masked[i]
        if c in "([":
            nest += 1
        elif c in ")]":
            nest -= 1
        elif nest == 0 and (c in "{;\n"):
            return i
        elif nest == 0 and masked.startswith("=>", i):
            return i + 2
    return stop + 1


def _jsdoc(lines: list[str], line_index: int) -> str | None:
    """The ``/** … */`` comment that ends on the line above (decorators may sit between)."""
    j = line_index - 1
    while j >= 0 and lines[j].strip().startswith("@"):
        j -= 1
    if j < 0 or not lines[j].strip().endswith("*/"):
        return None
    end = j
    while j >= 0 and "/**" not in lines[j]:
        j -= 1
    if j < 0:
        return None
    body = "\n".join(lines[j : end + 1])
    body = body[body.index("/**") + 3 : body.rindex("*/")]
    text: list[str] = []
    for raw in body.split("\n"):
        line = raw.strip().removeprefix("*").strip()
        if line.startswith("@"):
            break
        text.append(line)
    return clip("\n".join(text), DOCSTRING_MAX)


class _Scanner:
    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.lines = split_lines(text)
        self.text = "\n".join(self.lines)
        self.masked = mask(self.text)
        self.masked_lines = self.masked.split("\n")
        self.offsets: list[int] = []
        offset = 0
        for line in self.masked_lines:
            self.offsets.append(offset)
            offset += len(line) + 1
        self.nest = _nesting(self.masked)
        self.module = module_name(path)
        self.jsx = path.endswith((".tsx", ".jsx"))
        self.found: list[Symbol] = []

    def line_of(self, offset: int) -> int:
        """1-based line of an offset (binary search over line starts)."""
        lo, hi = 0, len(self.offsets) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.offsets[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def add(
        self,
        *,
        parent: int | None,
        kind: str,
        name: str,
        qualified: str,
        start: int,
        stop: int,
        line_index: int,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        key = len(self.found)
        first, last = self.line_of(start), self.line_of(stop)
        head = self.text[start : _head_end(self.masked, start, stop)]
        self.found.append(
            Symbol(
                key=key,
                parent=parent,
                kind=kind,
                name=name,
                qualified_name=qualified,
                signature=one_line(head),
                docstring=_jsdoc(self.lines, line_index),
                start_line=first,
                end_line=max(first, last),
                content_sha256=span_hash(self.lines, first, max(first, last)),
                metadata=metadata or {},
            )
        )
        return key

    def _kind(self, match: re.Match[str], line_offset: int) -> tuple[str, str] | None:
        for group in ("function", "class", "interface", "type", "enum"):
            name = match.group(group)
            if name is None:
                continue
            if group == "function":
                return self._function_kind(name), name
            if group == "enum":
                return "type", name
            return group, name
        name = match.group("variable")
        at = line_offset + match.end()
        value = self.masked[at : at + 400]
        if _FUNCTION_VALUE.match(value):
            return self._function_kind(name), name
        if self.jsx and name[:1].isupper() and _WRAPPED_COMPONENT.match(value):
            return "component", name
        if _CONSTANT.match(name):
            return "constant", name
        return None

    def _function_kind(self, name: str) -> str:
        if _HOOK.match(name):
            return "hook"
        if self.jsx and name[:1].isupper():
            return "component"
        return "function"

    def scan(self) -> list[Symbol]:
        root = 0
        total = line_total(self.lines)
        self.found.append(
            Symbol(
                key=root,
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
        index = 0
        while index < len(self.masked_lines):
            line = self.masked_lines[index]
            indent = len(line) - len(line.lstrip())
            match = _DECL.match(line, indent) if self.nest[index] == 0 and line.strip() else None
            found = self._kind(match, self.offsets[index]) if match is not None else None
            if match is None or found is None:
                index += 1
                continue
            kind, name = found
            start = self.offsets[index] + indent
            stop = _statement_end(self.masked, start)
            metadata: dict[str, Any] = {}
            if match.group("export"):
                metadata["exported"] = True
            if match.group("default"):
                metadata["default"] = True
            if match.group("async"):
                metadata["async"] = True
            key = self.add(
                parent=root,
                kind=kind,
                name=name,
                qualified=f"{self.module}.{name}",
                start=start,
                stop=stop,
                line_index=index,
                metadata=metadata,
            )
            last = self.line_of(stop) - 1
            if kind == "class":
                self._members(key, f"{self.module}.{name}", index + 1, last)
            index = max(index + 1, last + 1)
        return self.found

    def _members(self, parent: int, prefix: str, first: int, last: int) -> None:
        index = first
        while index <= last and index < len(self.masked_lines):
            line = self.masked_lines[index]
            indent = len(line) - len(line.lstrip())
            match = None
            if self.nest[index] == 1 and line.strip():
                match = _METHOD.match(line, indent) or _FIELD_FUNCTION.match(line, indent)
            name = match.group("name") if match is not None else None
            if match is None or name is None or name in _NOT_MEMBERS:
                index += 1
                continue
            start = self.offsets[index] + indent
            stop = _statement_end(self.masked, start)
            head = line[indent : match.end()]
            metadata: dict[str, Any] = {}
            if re.search(r"\bstatic\s", head):
                metadata["static"] = True
            if re.search(r"\basync\s", head):
                metadata["async"] = True
            self.add(
                parent=parent,
                kind="method",
                name=name,
                qualified=f"{prefix}.{name}",
                start=start,
                stop=stop,
                line_index=index,
                metadata=metadata,
            )
            index = max(index + 1, self.line_of(stop))


def _names(clause: str) -> tuple[str, ...]:
    """Imported names of an import clause: ``a, { b as c, type d }`` -> default, b, d."""
    names: list[str] = []
    braces = _BRACES.search(clause)
    if braces is not None:
        for item in braces.group(1).split(","):
            words = item.split()
            if words and words[0] == "type":
                words = words[1:]
            if words:
                names.append(words[0])
        clause = clause[: braces.start()] + clause[braces.end() :]
    for part in (p.strip() for p in clause.split(",")):
        if part.startswith("*"):
            names.append("*")
        elif re.fullmatch(_IDENT, part):
            names.append("default")
    return tuple(names)


def _imports(scanner: _Scanner) -> list[Import]:
    text, masked = scanner.text, scanner.masked
    found: set[Import] = set()
    for pattern in (_IMPORT_FROM, _IMPORT_BARE, _IMPORT_CALL):
        for match in pattern.finditer(text):
            if masked[match.start()] != text[match.start()]:
                continue  # inside a comment or a string
            clause = match.groupdict().get("clause") or ""
            found.add(Import(match.group("spec"), _names(clause), scanner.line_of(match.start())))
    return sorted(found, key=lambda i: (i.line, i.target, i.names))


def parse(path: str, text: str) -> Parsed:
    """The file's symbols and imports; the scanner never fails, so there is no error."""
    scanner = _Scanner(path, text)
    return Parsed(scanner.scan(), _imports(scanner))
