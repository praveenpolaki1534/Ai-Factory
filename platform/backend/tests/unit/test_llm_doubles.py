"""Deterministic LLM doubles (11 §4): canonicaliser, replay/record, scripted, fault injection."""

from __future__ import annotations

import contextlib
import json
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aifp.llm.testing.canonical import canonical_request, request_sha256
from aifp.llm.testing.faults import Fault, FaultInjectionProvider
from aifp.llm.testing.replay import (
    RecordingProvider,
    ReplayError,
    ReplayMiss,
    ReplayProvider,
    load_recordings,
    write_recordings,
)
from aifp.llm.testing.scripted import (
    ScriptedProvider,
    ScriptExhaustedError,
    ScriptMismatchError,
    ScriptStep,
)
from aifp.llm.types import (
    CacheHint,
    ContentBlock,
    InvalidRequest,
    LLMRequest,
    Message,
    Overloaded,
    RateLimited,
    StopReason,
    ToolSpec,
)

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False, "required": []}
ALIASES = {"sonnet-cfg": "t2_balanced", "haiku-cfg": "t1_light"}


def alias(model_config_id: str) -> str:
    return ALIASES[model_config_id]


def req(text: str = "Implement the orders API", **overrides: Any) -> LLMRequest:
    values: dict[str, Any] = {
        "model_config_id": "sonnet-cfg",
        "system": (ContentBlock.of_text("You are backend_dev.", cache=CacheHint()),),
        "messages": (Message.user(text),),
        "tools": (ToolSpec("fs.read", "Read", SCHEMA), ToolSpec("task.report", "Report", SCHEMA)),
        "effort": "medium",
        "max_tokens": 32_000,
        "metadata": {"task_key": "backend_dev:orders-api", "attempt_no": "1"},
    }
    values.update(overrides)
    return LLMRequest(**values)


# --- canonicaliser -----------------------------------------------------------------------------


def test_volatile_values_are_replaced_and_ids_numbered_in_first_seen_order() -> None:
    run, task = str(uuid.uuid4()), str(uuid.uuid4())
    text = (
        f"run {run} task {task} again {run.upper()} at 2026-11-05T10:14:03.123Z "
        "preview http://localhost:41234/x tmp /tmp/aifp-7/out.txt in /srv/ws/acme/app.py "
        "file https://s3.example/b/k?X-Amz-Signature=abc123&X-Amz-Date=1"
    )
    canonical = canonical_request(
        req(text), model_alias="t2_balanced", roots={"/srv/ws/acme": "<workspace>"}
    )
    content = canonical["messages"][0]["content"][0]["text"]
    assert content == (
        "run <id:1> task <id:2> again <id:1> at <ts> preview http://localhost:<port>/x "
        "tmp <tmp> in <workspace>/app.py file <object>"
    )
    assert canonical["model"] == "t2_balanced"
    assert "metadata" not in canonical
    assert "stream" not in canonical


@settings(max_examples=50)
@given(st.uuids(), st.uuids())
def test_hash_is_stable_across_runs_with_different_ids(first: uuid.UUID, second: uuid.UUID) -> None:
    a = req(f"Continue run {first} for task {second}")
    b = req(f"Continue run {uuid.uuid4()} for task {uuid.uuid4()}")
    if first == second:
        return  # one id used twice is a different shape
    assert request_sha256(a, model_alias="x") == request_sha256(b, model_alias="x")


def test_hash_keeps_what_changes_behaviour_and_ignores_what_does_not() -> None:
    base = req()
    sha = request_sha256(base, model_alias="t2_balanced")
    ignored = [
        replace(base, metadata={"task_key": "other", "attempt_no": "9"}),
        replace(base, stream=False),
        replace(base, tools=tuple(reversed(base.tools))),  # sent sorted anyway
        replace(base, model_config_id="another-config-same-tier"),
    ]
    for variant in ignored:
        assert request_sha256(variant, model_alias="t2_balanced") == sha
    kept = [
        replace(base, max_tokens=16_000),
        replace(base, effort="high"),
        replace(base, system=(ContentBlock.of_text("You are backend_dev."),)),  # no cache marker
        replace(base, messages=(Message.user("Implement the orders API!"),)),
    ]
    for variant in kept:
        assert request_sha256(variant, model_alias="t2_balanced") != sha
    assert request_sha256(base, model_alias="t3_reasoning") != sha
    reordered = replace(
        base,
        tools=(ToolSpec("fs.read", "Read", dict(reversed(list(SCHEMA.items())))), *base.tools[1:]),
    )
    assert request_sha256(reordered, model_alias="t2_balanced") == sha  # JSON key order


# --- replay / record ---------------------------------------------------------------------------


def scripted(*answers: dict[str, Any]) -> ScriptedProvider:
    return ScriptedProvider(
        [ScriptStep(respond=a) for a in answers], provider_key_value="anthropic"
    )


async def recorded_session(tmp_path: Path) -> tuple[Path, ScriptedProvider]:
    inner = scripted(
        {
            "tool_calls": [{"name": "fs.read", "input": {"path": "app.py"}}],
            "usage": {"input_tokens": 3120, "output_tokens": 412, "cache_read_input_tokens": 18240},
        },
        {
            "text": "Done. Key was sk-ant-api03-LEAKED-secret-0123456789",
            "usage": {"input_tokens": 200, "output_tokens": 40},
        },
    )
    recorder = RecordingProvider(inner, alias_for=alias)
    await recorder.call(req())
    await recorder.call(req("Now write the report"))
    path = tmp_path / "recordings" / "TS-A" / "orders.jsonl"
    manifest = write_recordings(path, recorder.recorded, manifest={"suite": "TS-A"})
    assert json.loads(manifest.read_text())["recordings_sha256"]
    return path, inner


async def test_record_then_strict_replay_returns_identical_answers(tmp_path: Path) -> None:
    path, _ = await recorded_session(tmp_path)
    raw = path.read_text(encoding="utf-8")
    assert "LEAKED" not in raw  # responses are scrubbed before writing
    assert "[REDACTED]" in raw
    replay = ReplayProvider(load_recordings(path), alias_for=alias)

    first = await replay.call(req())
    assert first.stop_reason is StopReason.TOOL_USE
    assert first.tool_calls[0].data == {
        "id": "toolu_scripted_1_1",
        "name": "fs.read",
        "input": {"path": "app.py"},
    }
    assert first.usage.cache_read_input_tokens == 18240  # recorded usage, verbatim
    second = await replay.call(req("Now write the report"))
    assert second.text == "Done. Key was [REDACTED]"
    replay.assert_all_used()


async def test_replay_miss_reports_prompt_drift(tmp_path: Path) -> None:
    path, _ = await recorded_session(tmp_path)
    replay = ReplayProvider(load_recordings(path), alias_for=alias)
    with pytest.raises(ReplayMiss) as missed:
        await replay.call(req("Implement the orders API with pagination"))
    report = str(missed.value)
    assert "prompt drift" in report
    assert '-          "text": "Implement the orders API"' in report
    assert '+          "text": "Implement the orders API with pagination"' in report
    with pytest.raises(ReplayError, match="2 unused"):
        replay.assert_all_used()


async def test_replay_namespaces_tasks_and_rejects_duplicates(tmp_path: Path) -> None:
    path, _ = await recorded_session(tmp_path)
    recordings = load_recordings(path)
    with pytest.raises(ReplayError, match="duplicate"):
        ReplayProvider([*recordings, recordings[0]], alias_for=alias)
    replay = ReplayProvider(recordings, alias_for=alias)
    other_task = req(metadata={"task_key": "frontend_dev:cart", "attempt_no": "1"})
    with pytest.raises(ReplayMiss, match="nothing recorded for this task"):
        await replay.call(other_task)


# --- scripted ----------------------------------------------------------------------------------


SCRIPT = """
steps:
  - expect:
      tools_subset_of: [fs.read, fs.search, fs.apply_patch, exec.run, task.report]
      max_input_tokens: 60000
      last_user_contains: orders API
    respond:
      tool_calls: [{ name: fs.read, input: { path: "backend/app/orders.py" } }]
  - respond:
      tool_calls: [{ name: task.report, input: { status: completed } }]
"""


async def test_scripted_provider_checks_requests_and_answers_in_order() -> None:
    provider = ScriptedProvider.from_yaml(SCRIPT)
    first = await provider.call(req())
    assert (first.tool_calls[0].data or {})["name"] == "fs.read"
    assert first.usage.source == "estimated"
    second = await provider.call(req("Report now"))
    assert second.stop_reason is StopReason.TOOL_USE
    provider.assert_finished()
    with pytest.raises(ScriptExhaustedError):
        await provider.call(req())


async def test_scripted_mismatches_fail_loudly() -> None:
    strict = ScriptedProvider.from_yaml(SCRIPT)
    with pytest.raises(ScriptMismatchError, match="unexpected tools"):
        await strict.call(req(tools=(ToolSpec("exec.shell", "x", SCHEMA),)))
    with pytest.raises(ValueError, match="unknown expect key"):
        ScriptStep(respond={}, expect={"tools_maybe": []})
    with pytest.raises(ValueError, match="ContextBuilder"):
        ScriptStep(respond={}, expect={"context_layers_present": ["L1"]})
    unfinished = ScriptedProvider.from_yaml(SCRIPT)
    await unfinished.call(req())
    with pytest.raises(ScriptMismatchError, match="2 steps scripted, 1 called"):
        unfinished.assert_finished()


# --- fault injection ---------------------------------------------------------------------------


async def test_faults_by_index_and_shapes_of_bad_answers() -> None:
    inner = scripted(*({"text": f"ok {n}"} for n in range(10)))
    faulty = FaultInjectionProvider(
        inner,
        at={
            0: Fault("rate_limit_429", retry_after_s=2.0),
            1: "overloaded_529",
            2: "invalid_request_400",
            3: Fault("refusal", category="bio"),
            4: "malformed_tool_json",
            5: "truncated_max_tokens",
        },
    )
    with pytest.raises(RateLimited) as limited:
        await faulty.call(req())
    assert limited.value.retry_after_s == 2.0
    with pytest.raises(Overloaded):
        await faulty.call(req())
    with pytest.raises(InvalidRequest):
        await faulty.call(req())
    refusal = await faulty.call(req())
    assert refusal.stop_reason is StopReason.REFUSAL
    assert refusal.stop_details == {"type": "refusal", "category": "bio"}
    assert refusal.usage.output_tokens == 0
    malformed = await faulty.call(req())
    assert isinstance((malformed.tool_calls[0].data or {})["input"], str)  # not parseable JSON
    truncated = await faulty.call(req())
    assert truncated.stop_reason is StopReason.MAX_TOKENS
    assert (await faulty.call(req())).text == "ok 0"  # passes through to the inner provider
    assert [kind for _, kind in faulty.injected] == [
        "rate_limit_429",
        "overloaded_529",
        "invalid_request_400",
        "refusal",
        "malformed_tool_json",
        "truncated_max_tokens",
    ]


async def test_seeded_probability_is_reproducible() -> None:
    async def run(seed: int) -> list[tuple[int, str]]:
        inner = scripted(*({"text": "ok"} for _ in range(40)))
        faulty = FaultInjectionProvider(
            inner, probability=0.3, kinds=("overloaded_529", "server_error_5xx"), seed=seed
        )
        for _ in range(40):
            with contextlib.suppress(Exception):  # only the injection pattern matters here
                await faulty.call(req())
        return list(faulty.injected)

    first, again = await run(7), await run(7)
    assert first == again
    assert 0 < len(first) < 40
    assert first != await run(8)
