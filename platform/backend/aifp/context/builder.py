"""ContextBuilder, P2 basic (07 §5, 14 §4).

Assembles the six context layers for one model call and says exactly what it left out:

- **Budget** (07 §5.2): ``C_total = min(cap[task_type], max_input - max_tokens - safety)``,
  ``C_initial = C_total / 2``; ``safety`` is 2% of the model's input window, at least 2k.
- **Selection** (07 §5.3): deduplicate by key (best representation, highest priority wins);
  L1 is always included; required items first (lowered to ``excerpt`` at most, otherwise
  :class:`ContextOverflow`); then each layer within its quota by priority, each item at the first
  representation that fits (raw, excerpt, summary, pointer); then leftover space upgrades the
  most valuable compressed or omitted items.
- **Order** (07 §3.1, §5.3): stable by ``(layer, key)``, never by priority, so the same inputs
  always give the same bytes and the cached prefix survives.
- **Layout**: L1, L2 and L3 become system blocks (BP1 after L1, BP2 after L3, or after L2 when
  there is no L3); L4 to L6 become the first user message (BP3 on its last block).
- **Manifest** (07 §5.4): budget, tokens per layer, items, drops and the prefix fingerprints at
  each breakpoint, stored with the agent execution (P3).

In P2 the caller supplies the candidates and their cheaper representations (``alternatives``).
Retrieval (14 §8), generated excerpts and the HistoryManager arrive with P3.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from aifp.context.memory import MemoryKind, ProjectMemory
from aifp.llm.caching import fingerprint
from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic
from aifp.llm.types import CacheHint, CacheTtl, ContentBlock, Message, Role, ToolSpec

Layer = Literal["L1", "L2", "L3", "L4", "L5", "L6"]
Representation = Literal["raw", "excerpt", "summary", "pointer"]

LAYERS: tuple[Layer, ...] = ("L1", "L2", "L3", "L4", "L5", "L6")
LADDER: tuple[Representation, ...] = ("raw", "excerpt", "summary", "pointer")
SYSTEM_LAYERS = frozenset({"L1", "L2", "L3"})
# 07 §5.3: soft shares of C_initial for the selectable layers, and hard ceilings (tokens).
LAYER_SHARES: dict[str, float] = {"L2": 1.0, "L3": 0.10, "L4": 0.30, "L5": 0.45, "L6": 0.15}
LAYER_CEILINGS: dict[str, int] = {"L1": 6_000, "L2": 2_000, "L3": 8_000, "L6": 8_000}

# 07 §5.2 default context caps per task type (tokens). Overridable per routing policy (P3).
_CAPS: dict[str, int] = {
    **dict.fromkeys(
        ("classify_input", "extract_metadata", "triage_files", "failure_triage"), 16_000
    ),
    **dict.fromkeys(("check_contradictions", "review_plan"), 32_000),
    "score_specification": 48_000,
    # A transformation dossier's sections read summaries, not code (18 §5): 64k is ample.
    **dict.fromkeys(
        (
            "reverse_engineer",
            "business_analysis",
            "market_research",
            "compliance_review",
            "architecture_options",
            "process_redesign",
            "opportunities",
            "cost_model",
            "strategy",
            "write_prd",
            "prototype_spec",
        ),
        64_000,
    ),
    **dict.fromkeys(
        ("summarize_document", "summarize_module", "generate_docs", "generate_devops"), 48_000
    ),
    **dict.fromkeys(
        (
            "generate_tests",
            "review_code",
            "integrate",
            "migrate_module",
            "equivalence_triage",
            "debug_failure",
            "impact_analysis",
            "analyze_repository",
            "research_stack",
        ),
        96_000,
    ),
    **dict.fromkeys(
        (
            "design_architecture",
            "design_database",
            "generate_task_graph",
            "unify_spec",
            "extract_requirements",
            "extract_app_model",
            "security_review",
        ),
        200_000,
    ),
}
DEFAULT_CAP = 48_000


def context_cap(task_type: str) -> int:
    if task_type.startswith("implement_"):
        return 96_000
    return _CAPS.get(task_type, DEFAULT_CAP)


@dataclass(frozen=True, slots=True)
class ContextItem:
    layer: Layer
    key: str  # stable identity, e.g. "file:backend/app/orders.py"
    source_ref: str  # path@commit, memory id@version, chunk id, log ref
    representation: Representation
    content: str
    tokens: int
    priority: float = 0.5  # 0..1
    content_sha256: str = ""
    required: bool = False  # never dropped, never below "excerpt"
    alternatives: tuple[ContextItem, ...] = ()  # cheaper representations of the same item

    @staticmethod
    def of(
        layer: Layer,
        key: str,
        content: str,
        *,
        source_ref: str = "",
        representation: Representation = "raw",
        priority: float = 0.5,
        required: bool = False,
        alternatives: Sequence[ContextItem] = (),
        heuristic: Heuristic = DEFAULT_HEURISTIC,
    ) -> ContextItem:
        return ContextItem(
            layer=layer,
            key=key,
            source_ref=source_ref,
            representation=representation,
            content=content,
            tokens=heuristic.text_tokens(len(content)),
            priority=priority,
            content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            required=required,
            alternatives=tuple(alternatives),
        )

    def ladder(self) -> list[ContextItem]:
        """This item and its alternatives, best representation first."""
        options = [self, *self.alternatives]
        return sorted(options, key=lambda item: LADDER.index(item.representation))


@dataclass(frozen=True, slots=True)
class Drop:
    key: str
    action: Literal["compressed", "omitted"]
    reason: str = "budget"
    from_repr: Representation | None = None
    to_repr: Representation | None = None

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "action": self.action, "reason": self.reason}
        if self.action == "compressed":
            out.update({"from": self.from_repr, "to": self.to_repr})
        return out


class ContextOverflow(Exception):  # noqa: N818 - the name 07 §5.3 uses
    """The required items do not fit even at ``excerpt``: the orchestrator splits the task (08)."""

    def __init__(self, keys: Sequence[str], tokens: int, budget: int) -> None:
        super().__init__(f"required context needs {tokens} tokens, budget is {budget}")
        self.keys = tuple(keys)
        self.tokens = tokens
        self.budget = budget


@dataclass(frozen=True, slots=True)
class ContextBudget:
    c_total: int
    c_initial: int


def context_budget(
    task_type: str, *, max_input_tokens: int, max_tokens: int, cap: int | None = None
) -> ContextBudget:
    safety = max(2_000, round(max_input_tokens * 0.02))
    c_total = max(0, min(cap or context_cap(task_type), max_input_tokens - max_tokens - safety))
    return ContextBudget(c_total=c_total, c_initial=c_total // 2)


@dataclass(frozen=True, slots=True)
class BuiltContext:
    system_blocks: tuple[ContentBlock, ...]
    first_user_message: Message
    manifest: dict[str, Any]
    est_input_tokens: int
    items: tuple[ContextItem, ...] = field(default=())


def dedupe(candidates: Iterable[ContextItem]) -> list[ContextItem]:
    """One item per key: the best representation, then the highest priority; required if any is."""
    best: dict[str, ContextItem] = {}
    for item in candidates:
        current = best.get(item.key)
        if current is None:
            best[item.key] = item
            continue
        rank = (LADDER.index(item.representation), -item.priority)
        keep = item if rank < (LADDER.index(current.representation), -current.priority) else current
        best[item.key] = replace(keep, required=item.required or current.required)
    return list(best.values())


def _fit(item: ContextItem, space: int, *, floor: Representation = "pointer") -> ContextItem | None:
    for option in item.ladder():
        if LADDER.index(option.representation) > LADDER.index(floor):
            break
        if option.tokens <= space:
            return option
    return None


def _sum(items: Iterable[ContextItem]) -> int:
    return sum(item.tokens for item in items)


def assemble(
    candidates: Iterable[ContextItem], budget: int, *, l1_ceiling: int | None = None
) -> tuple[list[ContextItem], list[Drop]]:
    """Choose items within ``budget`` tokens (07 §5.3). Returns them in cache order.
    ``l1_ceiling`` is the playbook budget of a role that has a larger one than the default
    (the reviewers, :func:`aifp.agents.playbooks.l1_budget`)."""
    items = dedupe(candidates)
    by_key = {item.key: item for item in items}
    chosen: dict[str, ContextItem] = {}

    l1 = [i for i in items if i.layer == "L1"]
    l1_limit = l1_ceiling or LAYER_CEILINGS["L1"]
    if _sum(l1) > l1_limit:
        msg = f"L1 is {_sum(l1)} tokens, over its {l1_limit} ceiling (playbook budget)"
        raise ValueError(msg)
    for item in l1:
        chosen[item.key] = item

    required = sorted((i for i in items if i.required and i.layer != "L1"), key=lambda i: i.key)
    for item in required:
        chosen[item.key] = item
    # Lower the least important required items to "excerpt" until they fit.
    for item in sorted(required, key=lambda i: (i.priority, i.key)):
        if _sum(chosen.values()) <= budget:
            break
        excerpt = next((o for o in item.ladder() if o.representation == "excerpt"), None)
        if excerpt is not None and excerpt.tokens < chosen[item.key].tokens:
            chosen[item.key] = excerpt
    used = _sum(chosen.values())
    if used > budget:
        raise ContextOverflow([i.key for i in required], used, budget)

    remaining = budget - used
    for layer in LAYERS[1:]:
        ceiling = LAYER_CEILINGS.get(layer)
        quota = round(LAYER_SHARES[layer] * budget)
        if ceiling is not None:
            quota = min(quota, ceiling)
        quota -= _sum(i for i in chosen.values() if i.layer == layer)
        optional = [i for i in items if i.layer == layer and i.key not in chosen]
        for item in sorted(optional, key=lambda i: (-i.priority, i.key)):
            fitted = _fit(item, max(0, min(quota, remaining)))
            if fitted is None:
                continue
            chosen[item.key] = fitted
            quota -= fitted.tokens
            remaining -= fitted.tokens

    # Backfill: spend what is left on the most valuable items that are missing or compressed.
    def headroom(layer: str) -> int:
        ceiling = LAYER_CEILINGS.get(layer)
        if ceiling is None:
            return remaining
        return min(remaining, ceiling - _sum(i for i in chosen.values() if i.layer == layer))

    for item in sorted(items, key=lambda i: (-i.priority, i.key)):
        current = chosen.get(item.key)
        if item.layer == "L1" or (current is not None and current.representation == "raw"):
            continue
        freed = current.tokens if current is not None else 0
        floor: Representation = "excerpt" if item.required else "pointer"
        better = _fit(item, headroom(item.layer) + freed, floor=floor)
        if better is None or (
            current is not None
            and LADDER.index(better.representation) >= LADDER.index(current.representation)
        ):
            continue
        chosen[item.key] = better
        remaining -= better.tokens - freed

    drops: list[Drop] = []
    for key in sorted(by_key):
        original = by_key[key]
        picked = chosen.get(key)
        if picked is None:
            drops.append(Drop(key, "omitted"))
        elif picked.representation != original.representation:
            drops.append(
                Drop(
                    key,
                    "compressed",
                    from_repr=original.representation,
                    to_repr=picked.representation,
                )
            )
    ordered = sorted(chosen.values(), key=lambda i: (LAYERS.index(i.layer), i.key))
    return ordered, drops


def render_item(item: ContextItem) -> str:
    """One item as deterministic text (no timestamps, no ids beyond the item's own refs)."""
    ref = f' ref="{item.source_ref}"' if item.source_ref else ""
    return (
        f'<context key="{item.key}"{ref} repr="{item.representation}">\n{item.content}\n</context>'
    )


def _layer_block(items: Sequence[ContextItem], layer: str) -> ContentBlock | None:
    texts = [render_item(i) for i in items if i.layer == layer]
    return ContentBlock.of_text("\n\n".join(texts)) if texts else None


def _with_hint(
    block: ContentBlock, ttl: CacheTtl, slot: Literal["bp1", "bp2", "bp3"]
) -> ContentBlock:
    return replace(block, cache=CacheHint(ttl, slot))


def build_context(
    candidates: Iterable[ContextItem],
    *,
    task_type: str,
    max_input_tokens: int,
    max_tokens: int,
    tools: tuple[ToolSpec, ...] = (),
    cap: int | None = None,
    l1_ceiling: int | None = None,
    bp1_ttl: CacheTtl = "5m",
    bp2_ttl: CacheTtl = "5m",
    heuristic: Heuristic = DEFAULT_HEURISTIC,
) -> BuiltContext:
    """Select, order and render the context for one call (07 §5).

    ``bp1_ttl`` / ``bp2_ttl`` are the scheduler's TTL decision (07 §3.4); BP3 is always ``5m``.
    """
    budget = context_budget(
        task_type, max_input_tokens=max_input_tokens, max_tokens=max_tokens, cap=cap
    )
    chosen, drops = assemble(candidates, budget.c_initial, l1_ceiling=l1_ceiling)
    l1, l2, l3 = (_layer_block(chosen, layer) for layer in ("L1", "L2", "L3"))
    system: list[ContentBlock] = []
    if l1 is not None:
        system.append(_with_hint(l1, bp1_ttl, "bp1"))
    if l2 is not None:
        system.append(l2)
    if l3 is not None:
        system.append(l3)
    if l2 is not None or l3 is not None:
        # A 1h BP2 behind a 5m BP1 would break the longer-TTL-first rule (07 §3.4).
        ttl2: CacheTtl = "5m" if l1 is not None and bp1_ttl == "5m" else bp2_ttl
        system[-1] = _with_hint(system[-1], ttl2, "bp2")
    user_blocks = [b for b in (_layer_block(chosen, layer) for layer in ("L4", "L5", "L6")) if b]
    if not user_blocks:
        msg = "a call needs task context (L4-L6); none was selected"
        raise ValueError(msg)
    user_blocks[-1] = _with_hint(user_blocks[-1], "5m", "bp3")
    first = Message(Role.USER, tuple(user_blocks))

    bp1_end = 1 if l1 is not None else 0
    prefix = {
        "bp1": fingerprint(tools, tuple(system[:bp1_end])).hex() if l1 is not None else None,
        "bp2": fingerprint(tools, tuple(system)).hex() if len(system) > bp1_end else None,
        "bp3": fingerprint(tools, (*system, *user_blocks)).hex(),
    }
    layer_tokens = {layer: _sum(i for i in chosen if i.layer == layer) for layer in LAYERS}
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "budget": {
            "c_total": budget.c_total,
            "c_initial": budget.c_initial,
            "used": _sum(chosen),
        },
        "layers": layer_tokens,
        "items": [
            {
                "key": i.key,
                "layer": i.layer,
                "repr": i.representation,
                "tokens": i.tokens,
                "ref": i.source_ref,
            }
            for i in chosen
        ],
        "drops": [d.as_json() for d in drops],
        "prefix_sha256": {k: v for k, v in prefix.items() if v is not None},
    }
    est = heuristic.tools_tokens(tools) + sum(
        heuristic.block_tokens(b) for b in (*system, *user_blocks)
    )
    return BuiltContext(
        system_blocks=tuple(system),
        first_user_message=first,
        manifest=manifest,
        est_input_tokens=est,
        items=tuple(chosen),
    )


# 14 §4: which layer each kind of memory feeds. Decisions enter L3 as an index (titles); their
# bodies are task-relevant and go to L5 through retrieval (P3).
MEMORY_LAYERS: dict[MemoryKind, Layer] = {
    MemoryKind.PROJECT_SUMMARY: "L2",
    MemoryKind.CONVENTION: "L2",
    MemoryKind.AGENT_NOTE: "L2",
    MemoryKind.GLOSSARY: "L2",
    MemoryKind.ARCHITECTURE_SUMMARY: "L3",
    MemoryKind.DECISION: "L3",
    MemoryKind.MODULE_SUMMARY: "L4",
    MemoryKind.UNIFIED_SPEC: "L5",
    MemoryKind.EXECUTION_SUMMARY: "L6",
    MemoryKind.KNOWN_ISSUE: "L6",
    MemoryKind.LEARNING: "L6",
}


def memory_item(
    entry: ProjectMemory, *, priority: float = 0.5, heuristic: Heuristic = DEFAULT_HEURISTIC
) -> ContextItem:
    """A current memory entry as a context item (``mem:<kind>:<scope_key>``, ref ``id@vN``)."""
    kind = MemoryKind(entry.kind)
    layer = MEMORY_LAYERS.get(kind)
    if layer is None:
        msg = f"memory kind {kind} is not context material"
        raise ValueError(msg)
    key = f"mem:{kind.value}:{entry.scope_key}" if entry.scope_key else f"mem:{kind.value}"
    return ContextItem(
        layer=layer,
        key=key,
        source_ref=f"project_memory/{entry.id}@v{entry.version}",
        representation="summary" if kind.value.endswith("_summary") else "raw",
        content=entry.content,
        tokens=entry.content_tokens or heuristic.text_tokens(len(entry.content)),
        priority=priority,
        content_sha256=entry.content_sha256.hex(),
    )
