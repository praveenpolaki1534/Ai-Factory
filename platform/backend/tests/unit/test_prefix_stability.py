"""Prefix stability (07 §3.6): the same task renders byte-identically up to BP3.

Rendering the same task twice, with the candidates arriving in a different order and the
volatile layers (L6) changed, must give identical provider request bytes for tools, system and
the first user message's stable layers. Run on every change to prompt assembly.
"""

from __future__ import annotations

import json
import random
from typing import Any

import httpx2

from aifp.context.builder import ContextItem, build_context
from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES, AnthropicProvider
from aifp.llm.caching import CachePlanner, canonical_json
from aifp.llm.provider import StaticModels
from aifp.llm.types import LLMRequest, ToolSpec

TOOLS = (
    ToolSpec(
        "fs.read",
        "Read a file",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    ),
    ToolSpec(
        "exec.run",
        "Run a command",
        {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
    ),
)


def candidates(failure: str) -> list[ContextItem]:
    spec = canonical_json({"task": "refund endpoint", "accept": ["POST /refunds", "audited"]})
    return [
        ContextItem.of("L1", "playbook:backend_dev", "Rules. Use tools carefully. " * 150),
        ContextItem.of("L2", "mem:convention", "Use repository pattern. " * 40),
        ContextItem.of("L2", "mem:project_summary", "A shop on FastAPI. " * 40),
        ContextItem.of("L3", "mem:architecture_summary", "orders -> payments. " * 80),
        ContextItem.of("L4", "mem:module_summary:orders", "Orders summary. " * 50),
        ContextItem.of("L4", "mem:module_summary:payments", "Payments summary. " * 50),
        ContextItem.of("L5", "task:spec", spec, required=True),
        ContextItem.of("L6", "exec:last_failure", failure),
    ]


def render(items: list[ContextItem]) -> dict[str, Any]:
    built = build_context(
        items, task_type="implement_backend", max_input_tokens=1_000_000, max_tokens=32_000
    )
    request = LLMRequest(
        model_config_id="opus",
        system=built.system_blocks,
        messages=(built.first_user_message,),
        tools=TOOLS,
        request_cache_ttl="5m",
        stream=False,
        max_tokens=32_000,
    )
    planned = CachePlanner().plan(request, CLAUDE_CAPABILITIES["claude-opus-5-5"])
    seen: list[httpx2.Request] = []
    llm = AnthropicProvider(
        api_key="sk-ant-api03-EXAMPLE-prefix-0123456789",
        models=StaticModels({"opus": "claude-opus-5-5"}),
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(seen.append)),  # type: ignore[arg-type]
    )
    params, _beta, _names = llm._params(planned.request, "claude-opus-5-5")
    return {"params": params, "manifest": built.manifest, "plan": planned.plan}


def test_same_task_renders_identical_bytes_up_to_bp3() -> None:
    first = render(candidates("test_refund failed: 404"))
    shuffled = candidates("test_refund failed: 404")
    random.Random(7).shuffle(shuffled)
    second = render(shuffled)
    assert json.dumps(first["params"], sort_keys=True) == json.dumps(
        second["params"], sort_keys=True
    )
    assert first["manifest"]["prefix_sha256"] == second["manifest"]["prefix_sha256"]
    assert first["plan"] == {"bp1": "5m", "bp2": "5m", "bp3": "5m", "auto": "5m"}


def test_volatile_layers_change_only_the_attempt_prefix() -> None:
    first = render(candidates("test_refund failed: 404"))
    retry = render(candidates("test_refund failed: 500 after fix"))
    a, b = first["params"], retry["params"]
    assert canonical_json(a["tools"]) == canonical_json(b["tools"])
    assert canonical_json(a["system"]) == canonical_json(b["system"])  # BP1 and BP2 survive
    assert a["messages"] != b["messages"]
    hashes_a = first["manifest"]["prefix_sha256"]
    hashes_b = retry["manifest"]["prefix_sha256"]
    assert (hashes_a["bp1"], hashes_a["bp2"]) == (hashes_b["bp1"], hashes_b["bp2"])
    assert hashes_a["bp3"] != hashes_b["bp3"]


def test_l1_has_no_tenant_material() -> None:
    """L1 is rendered only from platform content: two projects share the BP1 prefix bytes."""
    one = render(candidates("x"))
    other = [
        c
        if c.layer == "L1"
        else ContextItem.of(c.layer, c.key, c.content + " (another project)", required=c.required)
        for c in candidates("x")
    ]
    two = render(other)
    assert one["params"]["system"][0] == two["params"]["system"][0]
    assert one["manifest"]["prefix_sha256"]["bp1"] == two["manifest"]["prefix_sha256"]["bp1"]
    assert one["params"]["system"][1] != two["params"]["system"][1]
