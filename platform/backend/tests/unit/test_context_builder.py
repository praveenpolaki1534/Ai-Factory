"""ContextBuilder, P2 basic (07 §5): budget, selection, ladder, overflow, manifest, layout."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from aifp.context.builder import (
    ContextItem,
    ContextOverflow,
    assemble,
    build_context,
    context_budget,
    context_cap,
    dedupe,
    memory_item,
)
from aifp.context.memory import ProjectMemory


def item(layer: str, key: str, tokens: int, **kwargs: Any) -> ContextItem:
    values: dict[str, Any] = {
        "layer": layer,
        "key": key,
        "source_ref": f"{key}@abc",
        "representation": "raw",
        "content": f"{key} " + "x" * tokens,
        "tokens": tokens,
    }
    values.update(kwargs)
    return ContextItem(**values)


def ladder(
    layer: str, key: str, raw: int, excerpt: int, summary: int, pointer: int, **kw: Any
) -> ContextItem:
    alts = (
        item(layer, key, excerpt, representation="excerpt"),
        item(layer, key, summary, representation="summary"),
        item(layer, key, pointer, representation="pointer"),
    )
    return item(layer, key, raw, alternatives=alts, **kw)


def test_caps_and_budget() -> None:
    assert context_cap("classify_input") == 16_000
    assert context_cap("implement_backend") == 96_000
    assert context_cap("design_architecture") == 200_000
    assert context_cap("something_new") == 48_000
    budget = context_budget("implement_api", max_input_tokens=1_000_000, max_tokens=32_000)
    assert (budget.c_total, budget.c_initial) == (96_000, 48_000)
    # A small window: max_input - max_tokens - safety (2% of the window, at least 2k).
    small = context_budget("design_database", max_input_tokens=100_000, max_tokens=16_000)
    assert small.c_total == 100_000 - 16_000 - 2_000


def test_dedupe_keeps_the_best_representation_and_required_flag() -> None:
    a = item("L5", "file:a.py", 50, representation="summary", priority=0.9)
    b = item("L5", "file:a.py", 500, representation="raw", priority=0.2, required=True)
    c = item("L5", "file:a.py", 120, representation="excerpt", priority=0.95)
    [only] = dedupe([a, b, c])
    assert only.representation == "raw"
    assert only.required


def test_required_items_fit_or_overflow() -> None:
    spec = item("L5", "task:spec", 300, required=True)
    target = ladder("L5", "file:target.py", 900, 400, 50, 5, required=True, priority=0.1)
    chosen, drops = assemble([spec, target], 800)
    by_key = {i.key: i for i in chosen}
    assert by_key["file:target.py"].representation == "excerpt"  # never below excerpt
    assert drops[0].as_json() == {
        "key": "file:target.py",
        "action": "compressed",
        "reason": "budget",
        "from": "raw",
        "to": "excerpt",
    }
    with pytest.raises(ContextOverflow) as caught:
        assemble([spec, target], 600)
    assert set(caught.value.keys) == {"task:spec", "file:target.py"}


def test_layer_quotas_ladder_and_backfill() -> None:
    budget = 10_000
    l4 = [
        ladder("L4", f"mod:{n}", 2_000, 800, 200, 10, priority=p)
        for n, p in (("a", 0.9), ("b", 0.5))
    ]
    l5 = [
        item("L5", "task:spec", 1_500, required=True),
        ladder("L5", "file:x.py", 4_000, 1_000, 300, 10, priority=0.8),
    ]
    l6 = [item("L6", "exec:digest", 9_000, priority=0.2)]  # over the L6 ceiling, no ladder
    chosen, drops = assemble([*l4, *l5, *l6], budget)
    reps = {i.key: i.representation for i in chosen}
    assert reps["task:spec"] == "raw"
    assert "exec:digest" not in reps
    assert {"key": "exec:digest", "action": "omitted", "reason": "budget"} in [
        d.as_json() for d in drops
    ]
    assert sum(i.tokens for i in chosen) <= budget
    # L4 quota is 3k: mod:a raw (2k), mod:b compressed; backfill upgrades what fits afterwards.
    assert reps["mod:a"] == "raw"
    assert reps["mod:b"] in {"raw", "excerpt"}
    assert reps["file:x.py"] in {"raw", "excerpt"}


def test_l1_over_its_ceiling_is_a_playbook_bug() -> None:
    with pytest.raises(ValueError, match="L1 is"):
        assemble([item("L1", "playbook", 7_000), item("L5", "task", 10)], 50_000)


def test_a_role_with_a_larger_playbook_budget_has_a_higher_l1_ceiling() -> None:
    candidates = [item("L1", "playbook", 16_000), item("L5", "task", 10)]
    chosen, _ = assemble(candidates, 50_000, l1_ceiling=18_000)
    assert [i.key for i in chosen if i.layer == "L1"] == ["playbook"]
    with pytest.raises(ValueError, match="over its 18000 ceiling"):
        assemble([item("L1", "playbook", 19_000)], 50_000, l1_ceiling=18_000)


def test_order_is_stable_by_layer_and_key_not_priority() -> None:
    items = [
        item("L5", "b", 10, priority=0.9),
        item("L4", "z", 10, priority=0.1),
        item("L5", "a", 10, priority=0.1),
        item("L2", "rules", 10),
    ]
    chosen, _ = assemble(items, 10_000)
    assert [(i.layer, i.key) for i in chosen] == [
        ("L2", "rules"),
        ("L4", "z"),
        ("L5", "a"),
        ("L5", "b"),
    ]
    reversed_chosen, _ = assemble(list(reversed(items)), 10_000)
    assert reversed_chosen == chosen


def _candidates() -> list[ContextItem]:
    return [
        ContextItem.of("L1", "playbook:backend_dev", "Platform rules. Role playbook. " * 100),
        ContextItem.of("L2", "mem:project_summary", "A shop. Python 3.12, FastAPI. " * 20),
        ContextItem.of("L3", "mem:architecture_summary", "Modules: orders, payments. " * 40),
        ContextItem.of("L4", "mem:module_summary:orders", "Orders module summary. " * 30),
        ContextItem.of(
            "L5", "task:spec", "Add a refund endpoint. Task id T-17. " * 10, required=True
        ),
        ContextItem.of("L6", "exec:last_failure", "test_refund failed: 404 " * 5),
    ]


def test_build_context_layout_hints_and_manifest() -> None:
    built = build_context(
        _candidates(),
        task_type="implement_backend",
        max_input_tokens=1_000_000,
        max_tokens=32_000,
        bp1_ttl="1h",
        bp2_ttl="1h",
    )
    system = built.system_blocks
    assert [b.cache.slot if b.cache else None for b in system] == ["bp1", None, "bp2"]
    assert [b.cache.ttl if b.cache else None for b in system] == ["1h", None, "1h"]
    user = built.first_user_message.content
    assert [b.cache.slot if b.cache else None for b in user] == [None, None, "bp3"]
    assert user[-1].cache is not None
    assert user[-1].cache.ttl == "5m"
    assert "playbook:backend_dev" in (system[0].text or "")
    assert "task:spec" in (user[1].text or "")
    manifest = built.manifest
    assert manifest["schema_version"] == 1
    assert manifest["budget"]["c_initial"] == 48_000
    assert set(manifest["prefix_sha256"]) == {"bp1", "bp2", "bp3"}
    assert manifest["layers"]["L5"] > 0
    assert manifest["drops"] == []
    assert manifest["items"][0]["key"] == "playbook:backend_dev"
    assert built.est_input_tokens >= manifest["budget"]["used"]


def test_bp2_is_lowered_behind_a_short_bp1() -> None:
    built = build_context(
        _candidates(),
        task_type="implement_backend",
        max_input_tokens=1_000_000,
        max_tokens=32_000,
        bp1_ttl="5m",
        bp2_ttl="1h",
    )
    assert built.system_blocks[-1].cache is not None
    assert built.system_blocks[-1].cache.ttl == "5m"


def test_a_call_without_task_context_is_refused() -> None:
    with pytest.raises(ValueError, match="task context"):
        build_context(
            [ContextItem.of("L1", "playbook", "rules")],
            task_type="classify_input",
            max_input_tokens=200_000,
            max_tokens=1_000,
        )


def test_memory_entries_map_to_layers() -> None:
    entry = cast(
        ProjectMemory,
        SimpleNamespace(
            id=uuid4(),
            kind="module_summary",
            scope_key="backend/app/orders",
            version=4,
            content="Orders: create, cancel, refund.",
            content_tokens=11,
            content_sha256=b"\x01" * 32,
        ),
    )
    ctx = memory_item(entry, priority=0.7)
    assert (ctx.layer, ctx.key, ctx.representation) == (
        "L4",
        "mem:module_summary:backend/app/orders",
        "summary",
    )
    assert ctx.source_ref == f"project_memory/{entry.id}@v4"
    status = cast(ProjectMemory, SimpleNamespace(**{**vars(entry), "kind": "task_status"}))
    with pytest.raises(ValueError, match="not context material"):
        memory_item(status)
