"""CachePlanner: cache breakpoints for one request on one model (07 §3.2-3.4).

The ContextBuilder marks the canonical breakpoints provider-neutrally: :class:`CacheHint` slots
``bp1`` (after L1), ``bp2`` (after L3), ``bp3`` (after the first user message), plus
``LLMRequest.request_cache_ttl`` for the rolling tail (BP4, top-level automatic caching). Before the
call the gateway plans them separately for every model in the fallback chain:

- ``prompt_caching`` capability: ``explicit`` keeps block markers, ``both`` keeps block markers and
  the top-level tail marker, ``automatic`` / ``none`` / ``unknown`` send no markers (the provider
  caches by layout, or not at all).
- A breakpoint whose prefix (tools, system, messages up to and including the marked block) is
  estimated below the model's ``min_cacheable_tokens`` is dropped: it would silently not cache.
  The estimate has no safety margin, so a breakpoint near the threshold is kept (a breakpoint
  that does not cache costs nothing).
- TTL: ``bp3`` and the tail are always ``5m``. ``1h`` is kept only on ``bp1``/``bp2``, and only
  when no ``5m`` breakpoint comes before it (longer TTLs first); otherwise it is lowered to ``5m``.
  Whether ``bp1`` *asks* for ``1h`` is the reuse rule (07 §3.4, :func:`role_ttl`): a role with
  at least :data:`ROLE_REUSE_TASKS` tasks in the run. ``bp2`` asks for ``5m``: nothing decides
  its reuse yet.
- At most ``max_cache_breakpoints``: extras are dropped from the end (tail first, then ``bp3``).
- Unlabelled hints get slots by position: system hints ``bp1`` then ``bp2``, message hints
  ``bp3``. A second hint for a slot that is already taken is dropped.

The plan is stored on every usage row (``model_usage.cache_plan``), for example
``{"bp1": "1h", "bp2": "5m", "bp3": "dropped:below_min_prefix", "auto": "5m"}``.
``prompt_sha256`` fingerprints the role-scoped prefix (tools and system blocks up to BP1, or the
whole system when there is no BP1), for the prefix-churn metric (07 §11.2). Cache hints are not part
of the fingerprint: it identifies content, not markers.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Literal

from aifp.llm.provider import ProviderCapabilities
from aifp.llm.tokens import Heuristic
from aifp.llm.types import CacheHint, CacheTtl, ContentBlock, LLMRequest, Message, ToolSpec

Slot = Literal["bp1", "bp2", "bp3"]
EXPLICIT_MODES = frozenset({"explicit", "both"})
LONG_TTL_SLOTS = frozenset({"bp1", "bp2"})
# Planning estimate: the central heuristic, no margin (see module docstring).
PLANNING_HEURISTIC = Heuristic(margin=0.0)


# 07 §3.4: the role prefix (tools and playbook, BP1) is worth the dearer one-hour cache write
# when at least this many tasks of the run use it. A one-hour write costs about 2x an input
# token against 1.25x for five minutes, and a read 0.1x: three tasks more than five minutes
# apart cost 3.75x with the short lifetime and 2.2x with the long one; fewer do not pay for it
# when they happen to run close together.
ROLE_REUSE_TASKS = 3


def role_ttl(role_tasks: int) -> CacheTtl:
    """The lifetime BP1 asks for, from the plan alone: ``1h`` when the run has at least
    :data:`ROLE_REUSE_TASKS` tasks of the role, else ``5m``. Counted over the whole run, not
    over what is left of it, so every task of the role asks for the same lifetime and the
    marker does not change under a prefix that is already cached. The planner still lowers or
    drops it for a model that cannot honour it (:meth:`CachePlanner.plan`)."""
    return "1h" if role_tasks >= ROLE_REUSE_TASKS else "5m"


def canonical_json(value: Any) -> str:
    """The one serialization for JSON embedded in prompts and fingerprints (07 §3.1)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _block_fingerprint(block: ContentBlock) -> dict[str, Any]:
    return {"type": block.type, "text": block.text, "data": block.data, "is_error": block.is_error}


def _tool_fingerprint(tool: ToolSpec) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "strict": tool.strict,
    }


def fingerprint(tools: tuple[ToolSpec, ...], blocks: tuple[ContentBlock, ...]) -> bytes:
    """SHA-256 of tools (sorted by name, as adapters send them) followed by ``blocks``."""
    payload = {
        "tools": [_tool_fingerprint(t) for t in sorted(tools, key=lambda t: t.name)],
        "blocks": [_block_fingerprint(b) for b in blocks],
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).digest()


def role_prefix_sha256(request: LLMRequest) -> bytes:
    """Fingerprint of tools + system through BP1 (the whole system when there is no BP1)."""
    end = len(request.system)
    for index, block in enumerate(request.system):
        if block.cache is not None and block.cache.slot in {"bp1", None}:
            end = index + 1
            break
    return fingerprint(request.tools, request.system[:end])


@dataclass(frozen=True, slots=True)
class PlannedRequest:
    request: LLMRequest
    plan: dict[str, str]  # slot -> "5m" | "1h" | "dropped:<reason>"; empty when nothing was hinted
    prompt_sha256: bytes


@dataclass(slots=True)
class _Mark:
    where: tuple[int, int]  # (-1, system index) or (message index, block index)
    slot: str
    hint: CacheHint
    prefix_tokens: int
    ttl: CacheTtl | None = None  # None = dropped
    reason: str | None = None


class CachePlanner:
    def __init__(self, heuristic: Heuristic = PLANNING_HEURISTIC) -> None:
        self._heuristic = heuristic

    def _marks(self, request: LLMRequest) -> tuple[list[_Mark], int]:
        marks: list[_Mark] = []
        taken: set[str] = set()
        running = self._heuristic.tools_tokens(request.tools)

        def add(where: tuple[int, int], hint: CacheHint, default: str) -> None:
            slot = hint.slot or default
            mark = _Mark(where, slot, hint, running)
            if slot in taken:
                mark.reason = "duplicate_slot"
            taken.add(slot)
            marks.append(mark)

        for index, block in enumerate(request.system):
            running += self._heuristic.block_tokens(block)
            if block.cache is not None:
                free = next((s for s in ("bp1", "bp2") if s not in taken), "extra")
                add((-1, index), block.cache, free)
        for m_index, message in enumerate(request.messages):
            for b_index, block in enumerate(message.content):
                running += self._heuristic.block_tokens(block)
                if block.cache is not None:
                    add((m_index, b_index), block.cache, "bp3")
        return marks, running

    def plan(self, request: LLMRequest, caps: ProviderCapabilities) -> PlannedRequest:
        marks, total_tokens = self._marks(request)
        explicit = caps.prompt_caching in EXPLICIT_MODES
        minimum = caps.min_cacheable_tokens or 0
        for mark in marks:
            if mark.reason is not None:
                continue
            if not explicit:
                mark.reason = "no_explicit_caching"
            elif mark.slot == "extra":
                mark.reason = "unknown_slot"
            elif mark.prefix_tokens < minimum:
                mark.reason = "below_min_prefix"
            else:
                mark.ttl = mark.hint.ttl if mark.slot in LONG_TTL_SLOTS else "5m"

        seen_short = False
        for mark in marks:  # longer TTLs must come first in the prefix (07 §3.4)
            if mark.ttl == "1h" and seen_short:
                mark.ttl = "5m"
            seen_short = seen_short or mark.ttl == "5m"

        auto: CacheTtl | None = None
        auto_reason: str | None = None
        if request.request_cache_ttl is not None:
            if caps.prompt_caching != "both":
                auto_reason = "no_automatic_marker"
            elif total_tokens < minimum:
                auto_reason = "below_min_prefix"
            else:
                auto = "5m"

        kept = [m for m in marks if m.ttl is not None]
        over = len(kept) + (auto is not None) - caps.max_cache_breakpoints
        if over > 0 and auto is not None:
            auto, auto_reason = None, "over_limit"
            over -= 1
        for mark in reversed(kept):
            if over <= 0:
                break
            mark.ttl, mark.reason = None, "over_limit"
            over -= 1

        plan: dict[str, str] = {}
        for mark in marks:
            plan.setdefault(mark.slot, mark.ttl or f"dropped:{mark.reason}")
        if request.request_cache_ttl is not None:
            plan["auto"] = auto or f"dropped:{auto_reason}"
        return PlannedRequest(
            request=_apply(request, marks, auto),
            plan=plan,
            prompt_sha256=role_prefix_sha256(request),
        )


def _apply(request: LLMRequest, marks: list[_Mark], auto: CacheTtl | None) -> LLMRequest:
    unchanged = auto == request.request_cache_ttl and all(
        m.ttl == m.hint.ttl and m.hint.slot == m.slot for m in marks
    )
    if unchanged:
        return request
    hints: dict[tuple[int, int], CacheHint | None] = {
        m.where: (CacheHint(m.ttl, m.slot) if m.ttl is not None and m.slot != "extra" else None)  # type: ignore[arg-type]
        for m in marks
    }
    system = tuple(
        replace(block, cache=hints[(-1, i)]) if (-1, i) in hints else block
        for i, block in enumerate(request.system)
    )
    messages: list[Message] = []
    for m_index, message in enumerate(request.messages):
        if not any((m_index, b) in hints for b in range(len(message.content))):
            messages.append(message)
            continue
        content = tuple(
            replace(block, cache=hints[(m_index, b)]) if (m_index, b) in hints else block
            for b, block in enumerate(message.content)
        )
        messages.append(replace(message, content=content))
    return replace(request, system=system, messages=tuple(messages), request_cache_ttl=auto)
