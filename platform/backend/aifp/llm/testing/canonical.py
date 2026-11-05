"""Request canonicalisation for replay keys (11 §4.2).

A canonical request keeps what changes model behaviour, cost or caching (content, tools, schemas,
``cache_control`` markers, ``max_tokens``, effort) and replaces what varies between identical runs:

| Volatile element                                  | Replacement                         |
|---------------------------------------------------|-------------------------------------|
| UUIDs and ULIDs (run/task/execution ids …)        | ``<id:N>`` in first-seen order      |
| ISO-8601 timestamps                               | ``<ts>``                            |
| Configured absolute roots (workspace, tmp …)      | their placeholder, e.g. ``<workspace>`` |
| ``/tmp/…`` paths                                  | ``<tmp>``                           |
| ``localhost``/loopback ports                      | ``<port>``                          |
| Presigned object URLs                             | ``<object>``                        |
| The model id                                      | the tier alias (``t2_balanced``)    |
| JSON key order                                    | sorted                              |

``metadata`` and ``stream`` are not part of the canonical form: neither reaches the model.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from aifp.llm.types import ContentBlock, LLMRequest

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ULID = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")
_ISO_TS = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b"
)
_LOOPBACK_PORT = re.compile(r"\b(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):\d{2,5}\b")
_PRESIGNED = re.compile(r"https?://[^\s\"'<>]+[?&](?:X-Amz-Signature|Signature)=[^\s\"'<>]+")
_TMP = re.compile(r"/tmp/[^\s\"'<>]*")  # noqa: S108 - matches /tmp paths; creates no file


class _Scrubber:
    def __init__(self, roots: Mapping[str, str]) -> None:
        # Longest root first, so a nested root wins over its parent.
        self._roots = sorted(roots.items(), key=lambda item: -len(item[0]))
        self._ids: dict[str, str] = {}

    def _id(self, match: re.Match[str]) -> str:
        value = match.group(0).lower()
        if value not in self._ids:
            self._ids[value] = f"<id:{len(self._ids) + 1}>"
        return self._ids[value]

    def text(self, value: str) -> str:
        for root, placeholder in self._roots:
            value = value.replace(root, placeholder)
        value = _PRESIGNED.sub("<object>", value)
        value = _UUID.sub(self._id, value)
        value = _ULID.sub(self._id, value)
        value = _ISO_TS.sub("<ts>", value)
        value = _LOOPBACK_PORT.sub(r"\1:<port>", value)
        return _TMP.sub("<tmp>", value)

    def walk(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {str(k): self.walk(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.walk(v) for v in value]
        return value


def _block(block: ContentBlock) -> dict[str, Any]:
    out: dict[str, Any] = {"type": block.type}
    if block.text is not None:
        out["text"] = block.text
    if block.data is not None:
        out["data"] = block.data
    if block.cache is not None:
        out["cache"] = block.cache.ttl
    if block.is_error:
        out["is_error"] = True
    return out


def canonical_request(
    request: LLMRequest, *, model_alias: str, roots: Mapping[str, str] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model_alias,
        "system": [_block(b) for b in request.system],
        "messages": [
            {"role": m.role.value, "content": [_block(b) for b in m.content]}
            for m in request.messages
        ],
        "tools": [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                "strict": t.strict,
            }
            for t in sorted(request.tools, key=lambda t: t.name)
        ],
        "tool_choice": request.tool_choice,
        "output_schema": (
            {"name": request.output_schema.name, "json_schema": request.output_schema.json_schema}
            if request.output_schema
            else None
        ),
        "effort": request.effort,
        "max_tokens": request.max_tokens,
        "request_cache_ttl": request.request_cache_ttl,
    }
    scrubbed: dict[str, Any] = _Scrubber(roots or {}).walk(body)
    return scrubbed


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def request_sha256(
    request: LLMRequest, *, model_alias: str, roots: Mapping[str, str] | None = None
) -> str:
    canonical = canonical_request(request, model_alias=model_alias, roots=roots)
    return hashlib.sha256(canonical_json(canonical).encode("utf-8")).hexdigest()
