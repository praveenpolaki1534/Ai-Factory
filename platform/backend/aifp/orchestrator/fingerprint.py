"""Error fingerprints for stagnation detection (08 §A8).

``sha256(error_class | gate_type | normalize(top_error_message) | sorted(failing_test_ids))``.
``normalize`` lowercases and replaces UUIDs, timestamps, temporary paths, hex ids, line/column
numbers and other numbers with placeholders, then collapses whitespace, so two runs of the same
failure hash the same even when ids, times and paths differ.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), "<uuid>"),
    (
        re.compile(r"\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?"),
        "<time>",
    ),
    (
        re.compile(r"(?:/tmp|/var/folders|[a-z]:/users/[^/\s]+/appdata/local/temp)/[^\s:'\"]*"),
        "<tmp>",
    ),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{8,}\b"), "<hex>"),
    (re.compile(r"\bline \d+(?:, column \d+)?"), "line <n>"),
    (re.compile(r":\d+(?::\d+)?\b"), ":<n>"),
    (re.compile(r"\d+"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def normalize(message: str) -> str:
    text = message.lower().replace("\\", "/")
    for pattern, placeholder in _RULES:
        text = pattern.sub(placeholder, text)
    return text.strip()


def error_fingerprint(
    error_class: str,
    message: str,
    *,
    gate_type: str = "",
    failing_tests: Iterable[str] = (),
) -> str:
    parts = [error_class, gate_type, normalize(message), ",".join(sorted(set(failing_tests)))]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
