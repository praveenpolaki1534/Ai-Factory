"""File facts and symbols for the code index (14 §7.1, §7.2 steps 1-4).

:func:`analyse` turns one file's bytes into a :class:`FileFacts`: its language, the
vendored/generated/test/instruction flags, whether it is indexed at all, and its symbols.

The basic extractors cover Python (the standard library's ``ast``, :mod:`.pysymbols`),
TypeScript/JavaScript (a lexical scanner, :mod:`.scripts`) and, since P5 slice 15, PHP, C# and
Java (a lexical scanner for brace languages, :mod:`.braces`). Other languages are recorded without
symbols (``parse_status = 'skipped'``); tree-sitter grammars can replace the scanners later. Pure
functions: no I/O, safe to run in a thread.

With ``text_chunks`` an indexed file's text is also cut into the chunks of the full-text index
(:mod:`.fulltext`, G-19): every indexed text file, with or without a symbol extractor.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from aifp.indexing import braces, fulltext, pysymbols, scripts
from aifp.indexing.symbols import Import, Parsed, Symbol, sha256
from aifp.workspace.paths import is_instruction_file

ParseStatus = Literal["parsed", "skipped", "error"]
Parser = Callable[[str, str], Parsed]

MAX_PARSE_BYTES = 1024 * 1024  # larger files are listed but not indexed
MAX_READ_BYTES = 4 * 1024 * 1024  # larger blobs are not read at all; their hash derives from git

PARSERS: dict[str, Parser] = {
    "python": pysymbols.parse,
    "typescript": scripts.parse,
    "javascript": scripts.parse,
    "php": braces.parse_php,
    "csharp": braces.parse_csharp,
    "java": braces.parse_java,
}
LANGUAGES = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".php": "php",
    ".cs": "csharp",
    ".java": "java",
    ".kt": "kotlin",
    ".go": "go",
    ".rb": "ruby",
    ".rs": "rust",
    ".sql": "sql",
    ".vue": "vue",
    ".svelte": "svelte",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sh": "shell",
}
VENDORED_DIRS = frozenset(
    {"node_modules", "vendor", "bower_components", ".venv", "venv", "site-packages", "obj"}
)
GENERATED_DIRS = frozenset({"dist", ".next", ".nuxt", "coverage", "__pycache__"})
GENERATED_FILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "poetry.lock",
        "uv.lock",
        "Pipfile.lock",
        "composer.lock",
        "Cargo.lock",
        "go.sum",
    }
)
GENERATED_SUFFIXES = (".min.js", ".min.css", ".map", ".pyc")
TEST_DIRS = frozenset({"test", "tests", "__tests__", "e2e"})
_TEST_FILE = re.compile(
    r"(^test_.*\.py$|.*_test\.py$|^conftest\.py$|.*\.(test|spec)\.[cm]?[jt]sx?$)"
)


@dataclass(frozen=True, slots=True)
class FileFacts:
    path: str
    content_sha256: bytes
    language: str | None
    size_bytes: int
    line_count: int
    indexed: bool
    is_vendored: bool
    is_generated: bool
    is_test: bool
    is_instruction_file: bool
    parse_status: ParseStatus
    public_signature_hash: bytes | None
    symbols: tuple[Symbol, ...] = ()
    error: str | None = None
    imports: tuple[Import, ...] = ()
    chunks: tuple[fulltext.Chunk, ...] = ()  # only when asked for (analyse(text_chunks=True))


def language_of(path: str) -> str | None:
    return LANGUAGES.get(PurePosixPath(path).suffix.lower())


def _parts(path: str) -> list[str]:
    return path.split("/")


def _vendored(path: str) -> bool:
    return any(part in VENDORED_DIRS for part in _parts(path)[:-1])


def _generated(path: str) -> bool:
    name = _parts(path)[-1]
    return (
        name in GENERATED_FILES
        or name.endswith(GENERATED_SUFFIXES)
        or any(part in GENERATED_DIRS for part in _parts(path)[:-1])
    )


def parseable(path: str) -> bool:
    """True when the basic extractors produce symbols for this path."""
    return language_of(path) in PARSERS and not (_vendored(path) or _generated(path))


def is_test_path(path: str) -> bool:
    parts = _parts(path)
    return bool(_TEST_FILE.match(parts[-1])) or any(part in TEST_DIRS for part in parts[:-1])


def _instruction(path: str) -> bool:
    return is_instruction_file(path)


def blob_marker(blob_sha: str) -> bytes:
    """The stand-in content hash of a blob too large to read (it still changes with content)."""
    return sha256(b"git-blob:" + blob_sha.encode("ascii"))


def public_signature_hash(symbols: list[Symbol]) -> bytes:
    """Hash of the public, non-module signatures (drives summary staleness, 14 §5, §7.3)."""
    entries = sorted(
        f"{s.kind} {s.qualified_name} {s.signature or ''}"
        for s in symbols
        if s.kind != "module" and not s.name.startswith(("_", "#"))
    )
    return sha256("\n".join(entries).encode("utf-8"))


def _decode(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def analyse(
    path: str, data: bytes | None, *, size: int = 0, blob: str = "", text_chunks: bool = False
) -> FileFacts:
    """Facts for one file. ``data`` is None for blobs over :data:`MAX_READ_BYTES` (not read).
    ``text_chunks`` adds the full-text chunks of a file that is indexed."""
    language = language_of(path)
    vendored, generated = _vendored(path), _generated(path)

    def facts(
        digest: bytes,
        size_bytes: int,
        lines: int,
        *,
        indexed: bool,
        status: ParseStatus = "skipped",
        found: list[Symbol] | None = None,
        error: str | None = None,
        imports: list[Import] | None = None,
        body: str | None = None,
    ) -> FileFacts:
        return FileFacts(
            path=path,
            content_sha256=digest,
            language=language,
            size_bytes=size_bytes,
            line_count=lines,
            indexed=indexed,
            is_vendored=vendored,
            is_generated=generated,
            is_test=is_test_path(path),
            is_instruction_file=_instruction(path),
            parse_status=status,
            public_signature_hash=(
                None if found is None or error is not None else public_signature_hash(found)
            ),
            symbols=tuple(found or ()),
            error=error,
            imports=tuple(imports or ()),
            chunks=fulltext.chunks(body) if text_chunks and indexed and body else (),
        )

    if data is None:
        return facts(blob_marker(blob), size, 0, indexed=False)
    digest = sha256(data)
    text = _decode(data)
    if text is None or vendored or generated or len(data) > MAX_PARSE_BYTES:
        return facts(digest, len(data), 0 if text is None else _line_count(text), indexed=False)
    parser = PARSERS.get(language or "")
    if parser is None:
        return facts(digest, len(data), _line_count(text), indexed=True, body=text)
    parsed = parser(path, text)
    return facts(
        digest,
        len(data),
        _line_count(text),
        indexed=True,
        status="error" if parsed.error is not None else "parsed",
        found=parsed.symbols,
        error=parsed.error,
        imports=parsed.imports,
        body=text,
    )
