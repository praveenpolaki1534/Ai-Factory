"""``ReplayProvider`` and the recorder that feeds it (11 §4.2).

**Key.** ``"{seq}:{provider}:{model_alias}:{sha256(canonical_request)}"``. ``seq`` is the 0-based
call index within one agent execution, namespaced by ``(task_key, attempt_no)`` taken from the
request metadata (default ``("default", "1")``), so parallel tasks do not interfere. A recording is
looked up by namespace and key.

**Strict replay** (the CI default):
- an unknown key raises :class:`ReplayMiss` with a *prompt-drift report*: a unified diff between the
  closest recorded canonical request and the current one;
- duplicate recordings fail at load;
- :meth:`ReplayProvider.assert_all_used` fails on recordings nobody asked for.

Recorded usage is returned verbatim, so cost and budget accounting run deterministically.

**Record mode.** :class:`RecordingProvider` wraps a real provider and captures each call.
Responses and requests are scrubbed with the log redaction rules before they are written. The
export secret scanner (09 SC-16) replaces this in P5. Spend limits come from the budget manager
(``AIFP_RECORD_BUDGET_USD``, a later P2 slice).

The record format (``recordings/<suite>/<scenario>.jsonl`` plus ``manifest.json``) follows 11 §4.2.
One addition: ``request_canonical`` holds the full canonical request, which the drift report needs.
"""

from __future__ import annotations

import difflib
import hashlib
import json
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aifp.core.logging import redact_text
from aifp.llm.provider import (
    CONSERVATIVE,
    Done,
    LLMProvider,
    ProviderCapabilities,
    StreamEvent,
    UsageUpdate,
)
from aifp.llm.testing.canonical import canonical_json, canonical_request
from aifp.llm.types import (
    CacheHint,
    ContentBlock,
    LLMRequest,
    LLMResponse,
    StopReason,
    Usage,
)

SCHEMA_VERSION = 1
_DRIFT_LINES = 200

AliasFor = Callable[[str], str]


class ReplayMiss(Exception):  # noqa: N818 - the name used in 11 §4.2
    """No recording for this request. A test failure, never a provider error (no retry/fallback)."""


class ReplayError(Exception):
    """Broken recordings: duplicate keys or unused records."""


def namespace_of(request: LLMRequest) -> tuple[str, str]:
    return request.metadata.get("task_key", "default"), request.metadata.get("attempt_no", "1")


def replay_key(seq: int, provider: str, alias: str, sha: str) -> str:
    return f"{seq}:{provider}:{alias}:{sha}"


# --- (de)serialisation --------------------------------------------------------------------------


def block_to_dict(block: ContentBlock) -> dict[str, Any]:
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


def block_from_dict(raw: Mapping[str, Any]) -> ContentBlock:
    return ContentBlock(
        type=raw["type"],
        text=raw.get("text"),
        data=raw.get("data"),
        cache=CacheHint(raw["cache"]) if raw.get("cache") else None,
        is_error=bool(raw.get("is_error", False)),
    )


def usage_to_dict(usage: Usage) -> dict[str, Any]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_input_tokens": usage.cache_read_input_tokens,
        "cache_write_input_tokens": usage.cache_write_input_tokens,
        "cache_write_5m_tokens": usage.cache_write_5m_tokens,
        "cache_write_1h_tokens": usage.cache_write_1h_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
    }


def usage_from_dict(raw: Mapping[str, Any]) -> Usage:
    write_total = int(raw.get("cache_write_input_tokens", 0))
    return Usage(
        input_tokens=int(raw["input_tokens"]),
        output_tokens=int(raw["output_tokens"]),
        cache_read_input_tokens=int(raw.get("cache_read_input_tokens", 0)),
        cache_write_input_tokens=write_total,
        cache_write_5m_tokens=int(raw.get("cache_write_5m_tokens", write_total)),
        cache_write_1h_tokens=int(raw.get("cache_write_1h_tokens", 0)),
        reasoning_tokens=raw.get("reasoning_tokens"),
    )


@dataclass(frozen=True, slots=True)
class Recording:
    key: str
    task_key: str
    attempt_no: str
    request_canonical_sha256: str
    request_canonical: dict[str, Any]
    response: dict[str, Any]  # {"content": [...], "stop_reason": ..., "stop_details": ...}
    usage: dict[str, Any]
    recorded_model_id: str
    recorded_at: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "key": self.key,
                "task_key": self.task_key,
                "attempt_no": self.attempt_no,
                "request_canonical_sha256": self.request_canonical_sha256,
                "request_canonical": self.request_canonical,
                "response": self.response,
                "usage": self.usage,
                "recorded_model_id": self.recorded_model_id,
                "recorded_at": self.recorded_at,
            },
            sort_keys=True,
            ensure_ascii=False,
        )

    @staticmethod
    def from_json(line: str) -> Recording:
        raw = json.loads(line)
        return Recording(
            key=raw["key"],
            task_key=str(raw["task_key"]),
            attempt_no=str(raw["attempt_no"]),
            request_canonical_sha256=raw["request_canonical_sha256"],
            request_canonical=raw.get("request_canonical", {}),
            response=raw["response"],
            usage=raw["usage"],
            recorded_model_id=raw["recorded_model_id"],
            recorded_at=raw["recorded_at"],
        )

    def to_response(self) -> LLMResponse:
        content = tuple(block_from_dict(b) for b in self.response.get("content", []))
        return LLMResponse(
            content=content,
            stop_reason=StopReason(self.response.get("stop_reason", "end_turn")),
            stop_details=self.response.get("stop_details"),
            usage=usage_from_dict(self.usage),
            provider_model_id=self.recorded_model_id,
            provider_request_id=None,
            latency_ms=0,
            served_by_fallback=bool(self.response.get("served_by_fallback", False)),
        )


def load_recordings(path: Path) -> list[Recording]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Recording.from_json(line) for line in lines if line.strip()]


def write_recordings(
    path: Path, recordings: Iterable[Recording], *, manifest: Mapping[str, Any]
) -> Path:
    """Write ``<scenario>.jsonl`` and ``manifest.json`` (with ``recordings_sha256``) beside it."""
    body = "".join(f"{r.to_json()}\n" for r in recordings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    full = {
        "schema_version": SCHEMA_VERSION,
        **manifest,
        "recordings_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }
    manifest_path = path.parent / "manifest.json"
    manifest_path.write_text(
        json.dumps(full, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest_path


# --- replay -------------------------------------------------------------------------------------


@dataclass
class ReplayProvider:
    recordings: Iterable[Recording]
    alias_for: AliasFor
    provider_key_value: str = "anthropic"
    roots: Mapping[str, str] = field(default_factory=dict)
    caps: ProviderCapabilities = CONSERVATIVE
    _by_key: dict[tuple[str, str, str], Recording] = field(init=False, default_factory=dict)
    _used: set[tuple[str, str, str]] = field(init=False, default_factory=set)
    _seq: dict[tuple[str, str], int] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        for recording in self.recordings:
            index = (recording.task_key, recording.attempt_no, recording.key)
            if index in self._by_key:
                msg = f"duplicate recording {recording.key} for {recording.task_key}"
                raise ReplayError(msg)
            self._by_key[index] = recording

    @property
    def provider_key(self) -> str:
        return self.provider_key_value

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return self.caps

    async def call(self, req: LLMRequest) -> LLMResponse:
        task_key, attempt_no = namespace_of(req)
        seq = self._seq.get((task_key, attempt_no), 0)
        self._seq[(task_key, attempt_no)] = seq + 1
        alias = self.alias_for(req.model_config_id)
        canonical = canonical_request(req, model_alias=alias, roots=self.roots)
        sha = hashlib.sha256(canonical_json(canonical).encode("utf-8")).hexdigest()
        key = replay_key(seq, self.provider_key, alias, sha)
        index = (task_key, attempt_no, key)
        recording = self._by_key.get(index)
        if recording is None:
            raise ReplayMiss(self._drift_report(task_key, attempt_no, seq, key, canonical))
        self._used.add(index)
        return recording.to_response()

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        response = await self.call(req)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        return None

    async def list_models(self) -> list[dict[str, Any]]:
        return []

    async def health_probe(self, provider_model_id: str) -> bool:
        return True

    def assert_all_used(self) -> None:
        unused = sorted(f"{t}/{a} {k}" for (t, a, k) in set(self._by_key) - self._used)
        if unused:
            msg = f"{len(unused)} unused recording(s): " + "; ".join(unused[:10])
            raise ReplayError(msg)

    def _drift_report(
        self, task_key: str, attempt_no: str, seq: int, key: str, canonical: dict[str, Any]
    ) -> str:
        same_ns = [r for (t, a, _), r in self._by_key.items() if (t, a) == (task_key, attempt_no)]
        prefix = f"{seq}:"
        candidates = [r for r in same_ns if r.key.startswith(prefix)] or same_ns
        header = f"no recording for {task_key}/{attempt_no} key {key}"
        if not candidates:
            return f"{header}; nothing recorded for this task"
        current = json.dumps(canonical, indent=2, sort_keys=True).splitlines()

        def distance(recording: Recording) -> float:
            recorded = json.dumps(recording.request_canonical, indent=2, sort_keys=True)
            return -difflib.SequenceMatcher(None, recorded.splitlines(), current).ratio()

        closest = min(candidates, key=distance)
        recorded = json.dumps(closest.request_canonical, indent=2, sort_keys=True).splitlines()
        diff = list(
            difflib.unified_diff(
                recorded, current, f"recorded {closest.key}", "current request", lineterm=""
            )
        )
        if len(diff) > _DRIFT_LINES:
            diff = [*diff[:_DRIFT_LINES], f"... {len(diff) - _DRIFT_LINES} more lines"]
        return header + "\nprompt drift against the closest recording:\n" + "\n".join(diff)


# --- record mode --------------------------------------------------------------------------------


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(v) for v in value]
    return value


@dataclass
class RecordingProvider:
    """Wraps a real provider in record mode and keeps one :class:`Recording` per call."""

    inner: LLMProvider
    alias_for: AliasFor
    roots: Mapping[str, str] = field(default_factory=dict)
    recorded: list[Recording] = field(default_factory=list)
    _seq: dict[tuple[str, str], int] = field(init=False, default_factory=dict)

    @property
    def provider_key(self) -> str:
        return self.inner.provider_key

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return self.inner.capabilities(provider_model_id)

    async def call(self, req: LLMRequest) -> LLMResponse:
        response = await self.inner.call(req)
        task_key, attempt_no = namespace_of(req)
        seq = self._seq.get((task_key, attempt_no), 0)
        self._seq[(task_key, attempt_no)] = seq + 1
        alias = self.alias_for(req.model_config_id)
        canonical = canonical_request(req, model_alias=alias, roots=self.roots)
        sha = hashlib.sha256(canonical_json(canonical).encode("utf-8")).hexdigest()
        self.recorded.append(
            Recording(
                key=replay_key(seq, self.provider_key, alias, sha),
                task_key=task_key,
                attempt_no=attempt_no,
                request_canonical_sha256=sha,
                request_canonical=_scrub(canonical),
                response=_scrub(
                    {
                        "content": [block_to_dict(b) for b in response.content],
                        "stop_reason": response.stop_reason.value,
                        "stop_details": response.stop_details,
                        "served_by_fallback": response.served_by_fallback,
                    }
                ),
                usage=usage_to_dict(response.usage),
                recorded_model_id=response.provider_model_id,
                recorded_at=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            )
        )
        return response

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        response = await self.call(req)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        return await self.inner.count_tokens(req)

    async def list_models(self) -> list[dict[str, Any]]:
        return await self.inner.list_models()

    async def health_probe(self, provider_model_id: str) -> bool:
        return await self.inner.health_probe(provider_model_id)
