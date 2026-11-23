"""Calibrated token heuristic for parts no counting endpoint has measured (07 §6).

``tokens ≈ chars / chars_per_token * (1 + margin)``, with ``chars_per_token = 3.5`` until nightly
calibration per model family exists, and a 15% margin (25% for providers that only offer the
heuristic and have no calibration data yet). Images and documents use a conservative constant per
item until a provider's per-image/per-page formula is verified. Reported usage always wins for
settlement (07 §7.4); this is for pre-call estimates only.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from aifp.llm.types import ContentBlock, LLMRequest, ToolSpec

DEFAULT_CHARS_PER_TOKEN = 3.5
DEFAULT_MARGIN = 0.15
UNCALIBRATED_MARGIN = 0.25


@dataclass(frozen=True, slots=True)
class Heuristic:
    chars_per_token: float = DEFAULT_CHARS_PER_TOKEN
    margin: float = DEFAULT_MARGIN
    tokens_per_image: int = 1_600
    tokens_per_document: int = 3_000

    def text_tokens(self, chars: int) -> int:
        if chars <= 0:
            return 0
        return math.ceil(chars / self.chars_per_token * (1 + self.margin))

    def block_tokens(self, block: ContentBlock) -> int:
        chars, is_image, is_document = _block_size(block)
        return (
            self.text_tokens(chars)
            + is_image * self.tokens_per_image
            + is_document * self.tokens_per_document
        )

    def tools_tokens(self, tools: tuple[ToolSpec, ...]) -> int:
        return self.text_tokens(
            sum(len(t.name) + len(t.description) + len(_json(t.input_schema)) for t in tools)
        )

    def request_tokens(self, request: LLMRequest) -> int:
        """Estimated input tokens of a whole request (system, messages, tools, schema)."""
        chars, images, documents = 0, 0, 0
        blocks = [*request.system, *(b for m in request.messages for b in m.content)]
        for block in blocks:
            text_chars, is_image, is_document = _block_size(block)
            chars += text_chars
            images += is_image
            documents += is_document
        for tool in request.tools:
            chars += len(tool.name) + len(tool.description) + len(_json(tool.input_schema))
        if request.output_schema is not None:
            chars += len(_json(request.output_schema.json_schema))
        return (
            self.text_tokens(chars)
            + images * self.tokens_per_image
            + documents * self.tokens_per_document
        )


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _block_size(block: ContentBlock) -> tuple[int, bool, bool]:
    if block.type == "image":
        return 0, True, False
    if block.type == "document":
        return 0, False, True
    chars = len(block.text or "")
    if block.type in {"tool_use", "tool_result"} and block.data:
        payload = block.data.get("input", block.data.get("content"))
        if block.type == "tool_result" and isinstance(payload, list):
            # A result with a picture (ContentBlock.of_tool_result_with_image): the text parts
            # by their length, the picture as one image, never by its base64.
            pictures = [p for p in payload if isinstance(p, dict) and p.get("type") == "image"]
            words = [p for p in payload if not (isinstance(p, dict) and p.get("type") == "image")]
            return chars + len(_json(words)), bool(pictures), False
        if payload is not None:
            chars += len(payload if isinstance(payload, str) else _json(payload))
    return chars, False, False


DEFAULT_HEURISTIC = Heuristic()
