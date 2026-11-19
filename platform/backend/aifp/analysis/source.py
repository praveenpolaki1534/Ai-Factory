"""Reading C-like source text (PHP, C#, JavaScript) without a parser: comments blanked out with
line numbers kept, string literals, matching brackets and top-level argument lists.

It is a lexical reading. It is right for the declarative code the extractors look at (route
tables, attributes, migrations, property declarations) and conservative elsewhere: a construct
it cannot read is reported by the extractor as a gap, never guessed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 512 * 1024
SKIPPED_DIRS = frozenset(
    {".git", "vendor", "node_modules", "bin", "obj", "storage", ".idea", ".vs", "dist", "build",
     "target", ".gradle", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
     "coverage", ".next", ".nuxt"}
)  # fmt: skip
_OPEN = {"(": ")", "[": "]", "{": "}"}
# String delimiters. The backtick is for JavaScript's template literals; PHP and C# sources
# the extractors read have no backtick outside a string.
QUOTES = "'\"`"


@dataclass(frozen=True, slots=True)
class Source:
    """A file's text with its comments blanked out (same length, same line numbers)."""

    path: str  # relative, POSIX
    text: str  # comments replaced by spaces
    raw: str

    def line(self, index: int) -> int:
        return self.text.count("\n", 0, index) + 1

    def ref(self, index: int, end: int | None = None) -> str:
        first = self.line(index)
        last = self.line(end) if end is not None else first
        return f"{self.path}:{first}" if last == first else f"{self.path}:{first}-{last}"


def files(root: Path, suffixes: tuple[str, ...]) -> Iterator[Path]:
    """Source files under ``root`` with one of ``suffixes``, outside dependency and build
    directories, in a stable order."""
    for path in sorted(root.rglob("*")):
        if not path.is_file() or not path.name.endswith(suffixes):
            continue
        parts = path.relative_to(root).parts
        if any(p in SKIPPED_DIRS for p in parts[:-1]):
            continue
        yield path


def load(root: Path, path: Path, *, hash_comments: bool = False) -> Source | None:
    """The file as a :class:`Source`, or None when it is too large or not text."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    raw = raw.replace("\r\n", "\n")
    rel = path.relative_to(root).as_posix()
    return Source(rel, blank_comments(raw, hash_comments=hash_comments), raw)


def string_end(text: str, i: int) -> int:
    """The index after the string literal that starts at ``text[i]`` (a quote). C# verbatim
    strings (``@"..."``, where ``""`` is a quote) are recognised by the ``@`` before them."""
    quote = text[i]
    verbatim = quote == '"' and i > 0 and text[i - 1] == "@"
    j = i + 1
    n = len(text)
    while j < n:
        ch = text[j]
        if verbatim:
            if ch == '"':
                if j + 1 < n and text[j + 1] == '"':
                    j += 2
                    continue
                return j + 1
        elif ch == "\\":
            j += 2
            continue
        elif ch == quote:
            return j + 1
        j += 1
    return n


def blank_comments(text: str, *, hash_comments: bool) -> str:
    """``text`` with ``//`` and ``/* */`` comments (and ``#`` ones for PHP, but not ``#[``
    attributes) replaced by spaces; newlines are kept so line numbers do not move."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in QUOTES:
            i = string_end(text, i)
            continue
        if text.startswith("//", i) or (
            hash_comments and ch == "#" and not text.startswith("#[", i)
        ):
            end = text.find("\n", i)
            end = n if end < 0 else end
            for k in range(i, end):
                out[k] = " "
            i = end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            for k in range(i, end):
                if out[k] != "\n":
                    out[k] = " "
            i = end
            continue
        i += 1
    return "".join(out)


def close_of(text: str, i: int) -> int:
    """The index of the bracket that closes ``text[i]`` (one of ``([{``), skipping strings;
    ``len(text)`` when it is never closed."""
    stack = [_OPEN[text[i]]]
    j = i + 1
    n = len(text)
    while j < n and stack:
        ch = text[j]
        if ch in QUOTES:
            j = string_end(text, j)
            continue
        if ch in _OPEN:
            stack.append(_OPEN[ch])
        elif ch == stack[-1]:
            stack.pop()
            if not stack:
                return j
        j += 1
    return n


def split_top(text: str, sep: str = ",") -> list[str]:
    """``text`` split at ``sep`` outside brackets and strings, each part stripped; empty parts
    (a trailing comma) are dropped."""
    parts: list[str] = []
    depth = 0
    start = 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in QUOTES:
            i = string_end(text, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
        i += 1
    parts.append(text[start:].strip())
    return [p for p in parts if p]


_SIMPLE_STRING = re.compile(r"""^(['"`])(.*)\1$""", re.DOTALL)


def literal(text: str) -> str | None:
    """The value of a plain string literal (no interpolation), else None."""
    m = _SIMPLE_STRING.match(text.strip())
    if m is None:
        return None
    quote, body = m.group(1), m.group(2)
    if quote == '"' and "$" in body:
        return None  # PHP interpolation: not a fixed value (a C# $"..." never matches)
    if quote == "`" and "${" in body:
        return None  # a JavaScript template with placeholders
    return body.replace("\\" + quote, quote).replace("\\\\", "\\")


def array_items(text: str) -> list[tuple[str | None, str]]:
    """A PHP array literal (``[...]`` or ``array(...)``) as ``(key or None, value text)``."""
    body = text.strip()
    if body.startswith("array(") and body.endswith(")"):
        body = body[6:-1]
    elif body.startswith("[") and body.endswith("]"):
        body = body[1:-1]
    else:
        return []
    items: list[tuple[str | None, str]] = []
    for part in split_top(body):
        pieces = _split_arrow(part)
        if pieces is None:
            items.append((None, part))
        else:
            items.append((literal(pieces[0]) or pieces[0], pieces[1]))
    return items


def _split_arrow(part: str) -> tuple[str, str] | None:
    i, n = 0, len(part)
    depth = 0
    while i < n - 1:
        ch = part[i]
        if ch in QUOTES:
            i = string_end(part, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and part.startswith("=>", i):
            return part[:i].strip(), part[i + 2 :].strip()
        i += 1
    return None


def strings_in(text: str) -> list[str]:
    """Every plain string literal in ``text`` (an array of names, a middleware list)."""
    found: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] in QUOTES:
            end = string_end(text, i)
            value = literal(text[i:end])
            if value is not None:
                found.append(value)
            i = end
            continue
        i += 1
    return found


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def plural(word: str) -> str:
    """English plural as Laravel and EF Core name tables (the common cases)."""
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    return word + "s"


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 3:
        return word[:-3] + "y"
    if re.search(r"(ses|xes|zes|ches|shes)$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", snake(text).lower()).strip("-")
    return value or "x"
