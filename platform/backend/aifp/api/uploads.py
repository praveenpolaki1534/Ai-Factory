"""Streaming multipart receiver (13 §1.10, 09 SC-24).

Request bodies are parsed incrementally: each file part is written to a temporary file while it is
hashed and counted, so memory use is bounded and size limits trip mid-stream. A file over the
per-file cap keeps being drained (so later files in the same request still arrive) but its bytes
are discarded and it is reported as too large; a request over the total cap is aborted at once.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import Request

from aifp.core.errors import FieldError, ProblemCode, problem
from aifp.documents.service import ReceivedFile

MAX_TEXT_FIELD_BYTES = 1024


@dataclass
class _Part:
    name: str | None = None
    filename: str | None = None
    content_type: str | None = None
    handle: IO[bytes] | None = None
    path: Path | None = None
    hasher: Any = field(default_factory=hashlib.sha256)
    size: int = 0
    too_large: bool = False
    text: bytearray = field(default_factory=bytearray)


@dataclass(frozen=True, slots=True)
class ReceivedForm:
    files: list[ReceivedFile]
    fields: dict[str, list[str]]


class _Collector:
    def __init__(
        self, tmp_dir: Path, *, file_field: str, max_files: int, max_file_bytes: int
    ) -> None:
        self.tmp_dir = tmp_dir
        self.file_field = file_field
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.parts: list[_Part] = []
        self.fields: dict[str, list[str]] = {}
        self._current = _Part()
        self._header_field = bytearray()
        self._header_value = bytearray()
        self._headers: dict[str, str] = {}

    # --- python-multipart callbacks ---------------------------------------------------------

    def on_part_begin(self) -> None:
        self._current = _Part()
        self._headers = {}

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_field += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def on_header_end(self) -> None:
        self._headers[self._header_field.decode("latin-1").lower()] = self._header_value.decode(
            "utf-8", "replace"
        )
        self._header_field.clear()
        self._header_value.clear()

    def on_headers_finished(self) -> None:
        _, options = parse_options_header(self._headers.get("content-disposition", ""))
        part = self._current
        part.name = _option(options, b"name")
        part.filename = _option(options, b"filename")
        part.content_type = self._headers.get("content-type")
        if part.filename is not None and part.name == self.file_field:
            if sum(1 for p in self.parts if p.handle is not None) >= self.max_files:
                raise problem(
                    ProblemCode.VALIDATION_FAILED,
                    422,
                    f"At most {self.max_files} files per request",
                )
            part.path = self.tmp_dir / f"part-{len(self.parts):03d}"
            part.handle = part.path.open("wb")

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        part = self._current
        chunk = data[start:end]
        if part.handle is not None:
            if part.too_large:
                part.size += len(chunk)
                return
            if part.size + len(chunk) > self.max_file_bytes:
                part.too_large = True
                part.size += len(chunk)
                part.handle.truncate(0)  # discard what we kept; the file is reported, not stored
                return
            part.handle.write(chunk)
            part.hasher.update(chunk)
            part.size += len(chunk)
        else:
            part.text += chunk
            if len(part.text) > MAX_TEXT_FIELD_BYTES:
                raise problem(ProblemCode.VALIDATION_FAILED, 422, "Form field too large")

    def on_part_end(self) -> None:
        part = self._current
        if part.handle is not None:
            part.handle.close()
            self.parts.append(part)
        elif part.name:
            self.fields.setdefault(part.name, []).append(
                part.text.decode("utf-8", "replace").strip()
            )

    def close_all(self) -> None:
        if self._current.handle is not None and not self._current.handle.closed:
            self._current.handle.close()


def _option(options: dict[bytes, bytes], key: bytes) -> str | None:
    value = options.get(key)
    return value.decode("utf-8", "replace") if value is not None else None


async def receive_multipart(
    request: Request,
    tmp_dir: Path,
    *,
    file_field: str = "files",
    max_files: int = 20,
    max_file_bytes: int,
    max_total_bytes: int,
) -> ReceivedForm:
    content_type, params = parse_options_header(request.headers.get("content-type", ""))
    boundary = params.get(b"boundary")
    if content_type != b"multipart/form-data" or not boundary:
        raise problem(
            ProblemCode.UNSUPPORTED_MEDIA_TYPE, 415, "Expected multipart/form-data with a boundary"
        )
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_total_bytes:
        raise _too_large(max_total_bytes)

    collector = _Collector(
        tmp_dir, file_field=file_field, max_files=max_files, max_file_bytes=max_file_bytes
    )
    callbacks: Any = {
        "on_part_begin": collector.on_part_begin,
        "on_header_field": collector.on_header_field,
        "on_header_value": collector.on_header_value,
        "on_header_end": collector.on_header_end,
        "on_headers_finished": collector.on_headers_finished,
        "on_part_data": collector.on_part_data,
        "on_part_end": collector.on_part_end,
    }
    parser = MultipartParser(boundary, callbacks)
    total = 0
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_total_bytes:
                raise _too_large(max_total_bytes)
            parser.write(chunk)
        parser.finalize()
    finally:
        collector.close_all()

    if not collector.parts:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            errors=(
                FieldError(
                    loc=("body", file_field), msg="At least one file is required", type="missing"
                ),
            ),
        )
    files = [
        ReceivedFile(
            path=part.path,
            raw_filename=part.filename,
            declared_media_type=part.content_type,
            size_bytes=part.size,
            sha256=part.hasher.digest(),
            too_large=part.too_large,
        )
        for part in collector.parts
        if part.path is not None
    ]
    return ReceivedForm(files=files, fields=collector.fields)


def _too_large(limit: int) -> Exception:
    return problem(
        ProblemCode.PAYLOAD_TOO_LARGE, 413, f"Request body exceeds {limit // (1024 * 1024)} MiB"
    )
