"""Upload type identification and archive inspection (09 SC-24, SC-25; 13 §1.10).

Pure functions over a file on disk; no third-party parsers run here (SC-26 parsers run later, in the
worker, in a resource-limited subprocess). Decisions:

- The type comes from magic bytes and content structure; the client's Content-Type and the
  extension are advisory, but the extension must agree with the sniffed type.
- Non-archive files that end with a complete ZIP directory are rejected as polyglots.
- ZIP inspection reads the central directory only. Declared sizes bound the ratio here; actual
  decompressed bytes are counted again during extraction (P5), never trusting headers.
"""

from __future__ import annotations

import re
import stat
import struct
import unicodedata
import zipfile
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

MIB = 1024 * 1024

DOCUMENT_MAX = 50 * MIB
IMAGE_MAX = 20 * MIB
SOURCE_MAX = 5 * MIB
IMAGE_MAX_PIXELS = 50_000_000
ZIP_MAX_PATH_BYTES = 1024
ZIP_MAX_DEPTH = 64

_HEAD_BYTES = 4096
_EOCD = b"PK\x05\x06"
_EOCD_SIZE = 22
_MAX_COMMENT = 0xFFFF

TEXT_EXTENSIONS = {
    "txt": "text/plain",
    "md": "text/markdown",
    "markdown": "text/markdown",
    "csv": "text/csv",
    "json": "application/json",
    "yaml": "application/yaml",
    "yml": "application/yaml",
}
SOURCE_EXTENSIONS = frozenset(
    [
        "py",
        "ts",
        "tsx",
        "js",
        "jsx",
        "mjs",
        "cjs",
        "java",
        "kt",
        "kts",
        "cs",
        "vb",
        "fs",
        "php",
        "rb",
        "go",
        "rs",
        "c",
        "h",
        "cc",
        "cpp",
        "hpp",
        "swift",
        "scala",
        "sql",
        "html",
        "htm",
        "css",
        "scss",
        "sass",
        "less",
        "vue",
        "svelte",
        "xml",
        "toml",
        "ini",
        "cfg",
        "conf",
        "env.example",
        "sh",
        "ps1",
        "bat",
        "gradle",
        "dockerfile",
        "tf",
        "hcl",
        "proto",
        "graphql",
        "gql",
        "lua",
        "pl",
        "r",
        "dart",
        "ex",
        "exs",
        "erl",
        "clj",
    ]
)
NESTED_ARCHIVE_EXTENSIONS = frozenset(
    {"zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "jar", "war"}
)
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Category(StrEnum):
    DOCUMENT = "document"
    IMAGE = "image"
    ARCHIVE = "archive"
    SOURCE = "source"


class RejectReason(StrEnum):
    UNSUPPORTED_TYPE = "unsupported_type"
    EXTENSION_MISMATCH = "extension_mismatch"
    TOO_LARGE = "too_large"
    EMPTY = "empty"
    NOT_UTF8 = "not_utf8"
    BINARY_TEXT = "binary_text"
    POLYGLOT = "polyglot"
    CORRUPT = "corrupt"
    IMAGE_TOO_LARGE = "image_too_large"
    ARCHIVE_UNSAFE = "archive_unsafe"


@dataclass(frozen=True, slots=True)
class Rejection:
    reason: RejectReason
    message: str


@dataclass(frozen=True, slots=True)
class Sniffed:
    media_type: str
    extension: str | None
    category: Category
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_entries: int = 50_000
    max_uncompressed: int = 2048 * MIB
    max_ratio: int = 100
    max_compressed: int = 200 * MIB


def sanitize_filename(name: str | None) -> str:
    """Display name only: last path component, NFC, no control characters, at most 255 chars."""
    raw = (name or "").replace("\\", "/").split("/")[-1]
    cleaned = _CONTROL.sub("", unicodedata.normalize("NFC", raw)).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:255] or "upload"


def extension_of(filename: str) -> str | None:
    lowered = filename.lower()
    if lowered.endswith(".env.example"):
        return "env.example"
    if lowered == "dockerfile":
        return "dockerfile"
    suffix = PurePosixPath(lowered).suffix
    return suffix[1:] if len(suffix) > 1 else None


def identify(path: Path, filename: str, limits: ArchiveLimits | None = None) -> Sniffed | Rejection:
    """Classify an uploaded file or explain why it is rejected."""
    limits = limits or ArchiveLimits()
    size = path.stat().st_size
    if size == 0:
        return Rejection(RejectReason.EMPTY, "The file is empty")
    ext = extension_of(filename)
    with path.open("rb") as handle:
        head = handle.read(_HEAD_BYTES)

    binary = _binary_type(head)
    if binary == "zip":
        return _identify_zip(path, ext, size, limits)
    if binary is not None:
        return _identify_binary(path, binary, ext, size)

    if ext in TEXT_EXTENSIONS or ext in SOURCE_EXTENSIONS:
        category = Category.DOCUMENT if ext in TEXT_EXTENSIONS else Category.SOURCE
        limit = DOCUMENT_MAX if category is Category.DOCUMENT else SOURCE_MAX
        if size > limit:
            return Rejection(
                RejectReason.TOO_LARGE, f"Text files are limited to {limit // MIB} MiB"
            )
        problem = _check_utf8_text(path)
        if problem is not None:
            return problem
        if _has_zip_trailer(path, size):
            return Rejection(RejectReason.POLYGLOT, "The file contains an embedded archive")
        media_type = TEXT_EXTENSIONS.get(ext, "text/plain")
        return Sniffed(media_type=media_type, extension=ext, category=category)
    return Rejection(RejectReason.UNSUPPORTED_TYPE, "This file type is not accepted")


# --- binary formats ---------------------------------------------------------------------------

_BINARY_EXTENSIONS: dict[str, tuple[set[str], str, Category, int]] = {
    "pdf": ({"pdf"}, "application/pdf", Category.DOCUMENT, DOCUMENT_MAX),
    "png": ({"png"}, "image/png", Category.IMAGE, IMAGE_MAX),
    "jpeg": ({"jpg", "jpeg"}, "image/jpeg", Category.IMAGE, IMAGE_MAX),
    "gif": ({"gif"}, "image/gif", Category.IMAGE, IMAGE_MAX),
    "webp": ({"webp"}, "image/webp", Category.IMAGE, IMAGE_MAX),
}


def _binary_type(head: bytes) -> str | None:
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    for magic in (b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"MZ", b"\x7fELF"):
        if head.startswith(magic):
            return "other_binary"
    if b"\x00" in head:
        return "other_binary"
    return None


def _identify_binary(path: Path, kind: str, ext: str | None, size: int) -> Sniffed | Rejection:
    if kind not in _BINARY_EXTENSIONS:
        return Rejection(RejectReason.UNSUPPORTED_TYPE, "This file type is not accepted")
    allowed_ext, media_type, category, limit = _BINARY_EXTENSIONS[kind]
    if ext not in allowed_ext:
        return Rejection(
            RejectReason.EXTENSION_MISMATCH,
            f"The file content is {kind.upper()} but the extension is .{ext or '(none)'}",
        )
    if size > limit:
        return Rejection(
            RejectReason.TOO_LARGE, f"{kind.upper()} files are limited to {limit // MIB} MiB"
        )
    if _has_zip_trailer(path, size):
        return Rejection(RejectReason.POLYGLOT, "The file contains an embedded archive")
    metadata: dict[str, Any] = {}
    if category is Category.IMAGE:
        dimensions = image_dimensions(path, kind)
        if dimensions is None:
            return Rejection(RejectReason.CORRUPT, "The image header could not be read")
        width, height = dimensions
        if width * height > IMAGE_MAX_PIXELS:
            return Rejection(RejectReason.IMAGE_TOO_LARGE, "Images are limited to 50 megapixels")
        metadata = {"width": width, "height": height}
    return Sniffed(media_type=media_type, extension=ext, category=category, metadata=metadata)


def _has_zip_trailer(path: Path, size: int) -> bool:
    """True if the file ends with a structurally valid ZIP end-of-central-directory record."""
    window = min(size, _EOCD_SIZE + _MAX_COMMENT)
    with path.open("rb") as handle:
        handle.seek(size - window)
        tail = handle.read(window)
    position = tail.rfind(_EOCD)
    while position != -1:
        if position + _EOCD_SIZE <= len(tail):
            comment_length = struct.unpack_from("<H", tail, position + 20)[0]
            if position + _EOCD_SIZE + comment_length == len(tail):
                return True
        position = tail.rfind(_EOCD, 0, position)
    return False


def _check_utf8_text(path: Path) -> Rejection | None:
    import codecs

    decoder = codecs.getincrementaldecoder("utf-8")()
    with path.open("rb") as handle:
        while chunk := handle.read(64 * 1024):
            if b"\x00" in chunk:
                return Rejection(RejectReason.BINARY_TEXT, "Text files must not contain NUL bytes")
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError:
                return Rejection(RejectReason.NOT_UTF8, "Text files must be UTF-8 encoded")
    try:
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return Rejection(RejectReason.NOT_UTF8, "Text files must be UTF-8 encoded")
    return None


def image_dimensions(path: Path, kind: str) -> tuple[int, int] | None:
    """Width and height from the header; no pixel decoding."""
    with path.open("rb") as handle:
        data = handle.read(64 * 1024)
    try:
        if kind == "png" and data[12:16] == b"IHDR":
            width, height = struct.unpack(">II", data[16:24])
            return width, height
        if kind == "gif":
            width, height = struct.unpack("<HH", data[6:10])
            return width, height
        if kind == "webp":
            return _webp_dimensions(data)
        if kind == "jpeg":
            return _jpeg_dimensions(path)
    except struct.error:
        return None
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X":
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def _jpeg_dimensions(path: Path) -> tuple[int, int] | None:
    with path.open("rb") as handle:
        handle.read(2)  # SOI
        while True:
            byte = handle.read(1)
            while byte and byte != b"\xff":
                byte = handle.read(1)
            while byte == b"\xff":
                byte = handle.read(1)
            if not byte:
                return None
            marker = byte[0]
            if marker in {0xD8, 0x01} or 0xD0 <= marker <= 0xD7:
                continue
            length_bytes = handle.read(2)
            if len(length_bytes) != 2:
                return None
            length = struct.unpack(">H", length_bytes)[0]
            if marker in _SOF_MARKERS:
                segment = handle.read(5)
                if len(segment) != 5:
                    return None
                height, width = struct.unpack(">HH", segment[1:5])
                return width, height
            handle.seek(length - 2, 1)


# --- ZIP-based formats ------------------------------------------------------------------------


def _identify_zip(
    path: Path, ext: str | None, size: int, limits: ArchiveLimits
) -> Sniffed | Rejection:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return Rejection(RejectReason.CORRUPT, "The archive is damaged or not a ZIP file")

    names = {info.filename for info in infos}
    office = _office_kind(names, ext)
    if office is not None:
        kind, media_type, macro = office
        if ext != kind:
            return Rejection(
                RejectReason.EXTENSION_MISMATCH,
                f"The file content is {kind.upper()} but the extension is .{ext or '(none)'}",
            )
        if size > DOCUMENT_MAX:
            return Rejection(RejectReason.TOO_LARGE, "Documents are limited to 50 MiB")
        problem = inspect_zip_entries(infos, limits)
        if problem is not None:
            return problem
        office_metadata: dict[str, Any] = {"macro_present": True} if macro else {}
        return Sniffed(
            media_type=media_type,
            extension=ext,
            category=Category.DOCUMENT,
            metadata=office_metadata,
        )

    if ext != "zip":
        return Rejection(
            RejectReason.EXTENSION_MISMATCH,
            f"The file content is ZIP but the extension is .{ext or '(none)'}",
        )
    if size > limits.max_compressed:
        return Rejection(
            RejectReason.TOO_LARGE, f"Archives are limited to {limits.max_compressed // MIB} MiB"
        )
    problem = inspect_zip_entries(infos, limits)
    if problem is not None:
        return problem
    nested = sum(1 for info in infos if extension_of(info.filename) in NESTED_ARCHIVE_EXTENSIONS)
    metadata: dict[str, Any] = {
        "entries": len(infos),
        "uncompressed_bytes_declared": sum(info.file_size for info in infos),
        "nested_archives": nested,
    }
    return Sniffed(
        media_type="application/zip", extension="zip", category=Category.ARCHIVE, metadata=metadata
    )


def _office_kind(names: set[str], ext: str | None) -> tuple[str, str, bool] | None:
    if "[Content_Types].xml" not in names:
        return None
    if "word/document.xml" in names:
        macro = "word/vbaProject.bin" in names or ext == "docm"
        kind = "docm" if macro else "docx"
        media = (
            "application/vnd.ms-word.document.macroEnabled.12"
            if macro
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        return kind, media, macro
    if "xl/workbook.xml" in names:
        macro = "xl/vbaProject.bin" in names or ext == "xlsm"
        kind = "xlsm" if macro else "xlsx"
        media = (
            "application/vnd.ms-excel.sheet.macroEnabled.12"
            if macro
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        return kind, media, macro
    return None


def inspect_zip_entries(infos: list[zipfile.ZipInfo], limits: ArchiveLimits) -> Rejection | None:
    """SC-25 checks on the central directory. Returns the first violation, if any."""
    if len(infos) > limits.max_entries:
        return _unsafe(f"Too many entries ({len(infos)} > {limits.max_entries})")
    total_uncompressed = 0
    total_compressed = 0
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        problem = _check_entry_name(name)
        if problem is not None:
            return _unsafe(f"Unsafe entry path: {problem}")
        # Unix mode lives in the high 16 bits. Many writers (including Python's zipfile and
        # Windows tools) record no file-type bits at all; only an explicit non-regular type
        # (symlink, device, FIFO, socket) is rejected.
        file_type = stat.S_IFMT(info.external_attr >> 16)
        if file_type and file_type not in {stat.S_IFREG, stat.S_IFDIR}:
            return _unsafe("Archive contains a symbolic link or special file")
        if info.flag_bits & 0x1:
            return _unsafe("Encrypted archive entries cannot be inspected")
        folded = unicodedata.normalize("NFC", name.rstrip("/")).casefold()
        if folded in seen:
            return _unsafe("Archive contains entries whose names differ only by case")
        seen.add(folded)
        total_uncompressed += info.file_size
        total_compressed += info.compress_size
        if info.file_size > limits.max_ratio * max(info.compress_size, 1):
            return _unsafe("An entry exceeds the maximum compression ratio")
    if total_uncompressed > limits.max_uncompressed:
        return _unsafe("The archive expands beyond the size limit")
    if total_uncompressed > limits.max_ratio * max(total_compressed, 1):
        return _unsafe("The archive exceeds the maximum compression ratio")
    return None


def _check_entry_name(name: str) -> str | None:
    if "\x00" in name:
        return "NUL byte"
    if len(name.encode("utf-8")) > ZIP_MAX_PATH_BYTES:
        return "path too long"
    normalized = unicodedata.normalize("NFC", name).replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return "absolute path"
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        return "parent directory reference"
    if len(parts) > ZIP_MAX_DEPTH:
        return "directory nesting too deep"
    if any(_WINDOWS_RESERVED.match(part) for part in parts):
        return "reserved device name"
    return None


def _unsafe(message: str) -> Rejection:
    return Rejection(RejectReason.ARCHIVE_UNSAFE, message)
