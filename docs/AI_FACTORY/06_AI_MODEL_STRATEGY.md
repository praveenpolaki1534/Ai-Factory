# 06 — AI Model Strategy

> **Status:** Approved baseline for Phase 2 · **Owner:** AI Platform Lead · **Last updated:** 2026-11-03
> **Scope:** LLM provider adapters, the model registry, tiered routing with `(model, effort)` decisions, fallbacks, retries, pricing and cost formulas, model evaluation, and data handling. This document owns everything under `platform/backend/aifp/llm/` except budgets and caching mechanics, which belong to [07](07_TOKEN_OPTIMIZATION.md).

---

## 1. Goals and non-goals

**Goals**
1. Use the **cheapest route that reliably completes the task**, measured as *cost per completed task*, not cost per request.
2. Support Anthropic, OpenAI, Google Gemini and any OpenAI-compatible endpoint (Ollama, vLLM, OpenRouter, Together, Groq) behind one interface (ADR-007).
3. Never hardcode credentials, never assume pricing, and never claim a model is free or cheap without a verified registry entry.
4. Make every model call attributable (org → project → run → task → agent execution), reproducible (prompt hash) and priced (`model_usage`, `cost_records`).
5. Survive provider failures: rate limits, outages, refusals and context overflow, all with bounded retries.

**Non-goals (v1)**
- Fine-tuning or hosting models. Self-hosted models are reached through OpenAI-compatible endpoints the operator runs.
- Automatic price scraping. Prices are entered and verified by an admin (§8).
- Per-call model switching inside one agent attempt. Routing is per attempt (§6.5).

## 2. Component map

```
platform/backend/aifp/llm/
├── types.py            # LLMRequest, LLMResponse, Usage, ToolSpec, StopReason, LLMError hierarchy
├── provider.py         # LLMProvider Protocol, ProviderCapabilities
├── adapters/
│   ├── anthropic.py    # official `anthropic` Python SDK
│   ├── openai.py       # official `openai` Python SDK
│   ├── gemini.py       # official `google-genai` SDK
│   └── openai_compat.py# OpenAI wire protocol against a configurable base_url (Ollama, vLLM, …)
├── registry.py         # ModelRegistry over model_providers / model_configurations / provider_credentials
├── router.py           # ModelRouter.select() → RouteDecision
├── health.py           # CircuitBreaker per (provider, model), probes
├── retry.py            # RetryPolicy (single source of retries; SDK retries disabled)
├── pricing.py          # cost computation, price tiers, batch factor
├── gateway.py          # LLMGateway.call(): reserve → route → call → settle → persist  (budget logic in 07)
└── evals/              # routing calibration harness (§10)
```

The sequence per call is defined in [03 §8.3](03_SYSTEM_ARCHITECTURE.md#83-agent-step-with-a-tool-call): `ContextBuilder.build()` → `ModelRouter.select()` → `BudgetManager.reserve()` → `LLMProvider.call()` → `BudgetManager.settle()` → persist `model_usage`, `cost_records`, `agent_messages` → emit `llm.usage` event.

## 3. Provider adapter contract [P2]

### 3.1 Normalized types

```python
# aifp/llm/types.py
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

class Role(StrEnum):
    USER = "user"; ASSISTANT = "assistant"; SYSTEM = "system"   # SYSTEM only where capability allows mid-conversation system

@dataclass(frozen=True)
class CacheHint:
    """Where the ContextBuilder (07) wants a cache breakpoint. Adapters translate or ignore."""
    ttl: Literal["5m", "1h"] = "5m"

@dataclass(frozen=True)
class ContentBlock:
    type: Literal["text", "image", "document", "tool_use", "tool_result", "thinking"]
    text: str | None = None
    data: dict[str, Any] | None = None        # image/document source, tool input/result payloads, opaque thinking blocks
    cache: CacheHint | None = None            # breakpoint *after* this block
    is_error: bool = False                    # tool_result error flag

@dataclass(frozen=True)
class Message:
    role: Role
    content: tuple[ContentBlock, ...]

@dataclass(frozen=True)
class ToolSpec:
    name: str                                 # canonical tool name, e.g. "fs.apply_patch" (adapter maps "." → "__" if the provider forbids dots)
    description: str
    input_schema: dict[str, Any]              # JSON Schema; additionalProperties: false, required: [...]
    strict: bool = True

@dataclass(frozen=True)
class OutputSchema:
    name: str
    json_schema: dict[str, Any]

@dataclass(frozen=True)
class LLMRequest:
    model_config_id: str                      # registry row; adapter resolves provider model id
    system: tuple[ContentBlock, ...]          # L1–L3 stable prefix (07 §3)
    messages: tuple[Message, ...]             # L4–L6 + conversation
    tools: tuple[ToolSpec, ...] = ()          # MUST be deterministically ordered (sorted by name) – cache stability
    tool_choice: Literal["auto", "none", "required"] = "auto"   # "required" is emulated when unsupported (§3.4)
    output_schema: OutputSchema | None = None # structured output for single-shot calls
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    max_tokens: int = 16_000
    stream: bool = True
    request_cache_ttl: Literal["5m", "1h"] | None = None  # top-level automatic caching, where supported
    metadata: dict[str, str] = field(default_factory=dict) # org_id, project_id, run_id, task_id, agent_execution_id (never sent as content)

class StopReason(StrEnum):
    END_TURN = "end_turn"; TOOL_USE = "tool_use"; MAX_TOKENS = "max_tokens"
    STOP_SEQUENCE = "stop_sequence"; PAUSE_TURN = "pause_turn"; REFUSAL = "refusal"
    CONTENT_FILTER = "content_filter"; OTHER = "other"

@dataclass(frozen=True)
class Usage:
    input_tokens: int                         # ALWAYS the uncached, full-price input portion
    output_tokens: int                        # includes reasoning tokens when the provider bills them as output
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0         # sum of all TTLs
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    reasoning_tokens: int | None = None       # informational; None when not reported
    source: Literal["reported", "estimated"] = "reported"

@dataclass(frozen=True)
class LLMResponse:
    content: tuple[ContentBlock, ...]         # full content incl. opaque thinking/tool_use blocks — append verbatim to history
    stop_reason: StopReason
    stop_details: dict[str, Any] | None       # e.g. refusal category
    usage: Usage
    provider_model_id: str                    # model that actually served (may differ after server-side fallback)
    provider_request_id: str | None
    latency_ms: int
    served_by_fallback: bool = False
```

**Normalization rules**
- `Usage.input_tokens` is always the **uncached** portion. If a provider reports cached tokens as a subset of total input, the adapter subtracts. The mapping per provider is pinned by a recorded fixture test at onboarding (`tests/llm/test_usage_mapping_<provider>.py`).
- Opaque blocks (thinking, server-side fallback markers) are preserved verbatim in `content`. The agent runtime appends `response.content`, never only the text. This keeps provider-side features (thinking replay, compaction) intact.
- `ToolSpec.name` uses canonical dotted names (00 §3.3). Adapters map them to provider-safe names (`fs.apply_patch` → `fs__apply_patch`) and map them back. The mapping is deterministic, so it never varies between requests.

### 3.2 Provider protocol

```python
# aifp/llm/provider.py
from typing import AsyncIterator, Protocol

@dataclass(frozen=True)
class ProviderCapabilities:
    tools: bool
    strict_tools: bool
    forced_tool_choice: bool          # False on claude-opus-5-5 / claude-sonnet-5-5 / claude-fable-5-1
    structured_output: bool           # native JSON-schema output
    vision: bool
    documents_pdf: bool
    thinking: Literal["none", "adaptive", "budget"]
    thinking_can_disable: bool        # False on claude-opus-5-5
    effort_levels: tuple[str, ...]    # () when unsupported
    default_effort: str | None        # "medium" on claude-opus-5-5 and claude-haiku-5-5, "high" on claude-sonnet-5-5
    assistant_prefill: bool           # False on current Claude models
    prompt_caching: Literal["explicit", "automatic", "both", "none", "unknown"]
    max_cache_breakpoints: int        # 4 on Anthropic
    min_cacheable_tokens: int | None  # 512 on current Claude 5.x models
    mid_conversation_system: bool
    token_counting: Literal["endpoint", "local", "heuristic"]
    batch_api: bool
    refusal_fallbacks: bool           # server-side `fallbacks` beta available for this model/platform
    max_input_tokens: int
    max_output_tokens: int

class StreamEvent(Protocol): ...      # text_delta | tool_input_delta | block_stop | usage | done

class LLMProvider(Protocol):
    provider_key: str                                          # "anthropic" | "openai" | "gemini" | "openai_compat"
    def capabilities(self, provider_model_id: str) -> ProviderCapabilities: ...
    async def call(self, req: LLMRequest) -> LLMResponse: ...  # non-streaming or stream-to-final internally
    def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]: ...
    async def count_tokens(self, req: LLMRequest) -> int | None: ...   # None → caller uses heuristic (07 §6)
    async def list_models(self) -> list[dict]: ...             # availability & context-window discovery
    async def health_probe(self, provider_model_id: str) -> bool: ...
```

The `LLMGateway` always uses streaming for requests with `max_tokens > 16_000` or when the UI shows live output. Large outputs (up to 128K tokens on current Claude models) require streaming to avoid HTTP timeouts.

### 3.3 Error normalization

```python
class LLMError(Exception):           # base; carries provider, model, request_id, http_status
    retryable: bool = False
class RateLimited(LLMError):          retryable = True    # 429; carries retry_after_s
class Overloaded(LLMError):           retryable = True    # 529 / provider "overloaded"
class ProviderUnavailable(LLMError):  retryable = True    # 5xx, connection reset, timeout
class ContextTooLarge(LLMError):      retryable = False   # 413 / "prompt too long" → ContextBuilder shrinks once (07 §5.6)
class InvalidRequest(LLMError):       retryable = False   # 400/422 — a bug; never retried, alerts
class AuthError(LLMError):            retryable = False   # 401/403 → credential marked invalid, provider circuit opened
class NotFound(LLMError):             retryable = False   # 404 model id → registry entry set `unavailable`
class Refused(LLMError):              retryable = False   # stop_reason=refusal after any server-side fallback (§7.4)
class BudgetDenied(LLMError):         retryable = False   # raised by BudgetManager before the call (07 §7)
```

Adapters catch the SDK's **typed** exceptions (most specific first) and never string-match messages. **SDK-internal retries are disabled** (`max_retries=0`), so `retry.py` is the single source of retry behaviour and every attempt gets its own `model_usage` row with `status`.

### 3.4 Structured output and the `task.report` tool

| Situation | Mechanism |
|---|---|
| Single-shot extraction/classification (requirements extraction, file triage, metadata) | `output_schema` → native structured output (Anthropic `output_config.format`; OpenAI/Gemini JSON-schema mode where the capability flag is true). The adapter validates against the schema; on failure, one repair call is made with the validation errors, then `InvalidRequest`. |
| Agent loops ending in a structured result | The role's final result is submitted via the `task.report` tool (04) with `strict: true`, using `tool_choice="auto"` and an explicit playbook instruction to finish by calling `task.report`. |
| Model needs to be forced to call a tool | If `forced_tool_choice` is true, the adapter sends the native forced choice. Otherwise (Opus 5.5, Sonnet 5.5, Fable 5.1) it sends `auto` plus a final short instruction; if the turn ends without the tool call, the runtime sends one corrective user message (max 2) before failing the attempt. |
| Prefill-based formatting | **Not used.** `assistant_prefill` is false on current Claude models; formats are enforced through schemas. |

Tool inputs are always parsed with a JSON parser and validated against the tool's schema before execution, never string-matched. Escaping can differ between models.

## 4. Provider adapter notes

### 4.1 Anthropic (`adapters/anthropic.py`) [P2]

Uses the official `anthropic` Python SDK only. No hand-written HTTP and no OpenAI-compatible shim.

| Concern | Behaviour |
|---|---|
| Models (seed) | `claude-haiku-5-5` (`t1_light`), `claude-sonnet-5-5` (`t2_balanced`), `claude-opus-5-5` (`t3_reasoning`), `claude-fable-5-1` (optional, disabled by default). Exact IDs as listed; never append date suffixes. |
| Context / output | 1M input context on current models; 128K max output (streaming required at that size). The registry refreshes `max_input_tokens`, `max_tokens` and `capabilities` from the Models API (`GET /v1/models`) daily. |
| Thinking | Adaptive thinking. Never send `budget_tokens`; it is rejected on current models. On `claude-opus-5-5`, thinking cannot be disabled, so lower **effort** instead. |
| Effort | `output_config.effort ∈ {low, medium, high, xhigh, max}`. Defaults differ: `claude-opus-5-5` and `claude-haiku-5-5` default to `medium`, `claude-sonnet-5-5` to `high`. The router **always sends effort explicitly** so behaviour never depends on provider defaults. |
| Prompt caching | Explicit `cache_control` breakpoints (max **4**), TTL `5m` (default) or `1h`; optional top-level automatic caching. Prefix order is `tools → system → messages`. Minimum cacheable prefix is **512 tokens** on current 5.x models (shorter prefixes silently don't cache). Caches are **per workspace and model-scoped**. Placement policy: [07 §3](07_TOKEN_OPTIMIZATION.md). |
| Usage mapping | `input_tokens` (uncached) → `Usage.input_tokens`; `cache_read_input_tokens`; `cache_creation_input_tokens` with the per-TTL breakdown (`cache_creation.ephemeral_5m_input_tokens`, `…_1h_…`) → `cache_write_*`. |
| Tool choice | `auto` / `none` only on Opus 5.5, Sonnet 5.5, Fable 5.1 (forced `any`/`tool` returns 400). `strict: true` on all platform tools. |
| Refusals | `stop_reason == "refusal"` with `stop_details.category`. Where `refusal_fallbacks` is true, the adapter sends the server-side `fallbacks` parameter (beta) so a declined request is retried server-side on a fallback model. `provider_model_id` then reports the serving model and `served_by_fallback=true`. See §7.4. |
| Token counting | `POST /v1/messages/count_tokens` (SDK `messages.count_tokens`). Never use `tiktoken` for Claude. |
| Batch | Message Batches API: **50% off all tokens including cache reads/writes**. Used for offline single-shot work only (07 §10). |
| Long sessions | Server-side compaction and context editing (`clear_tool_uses`) exist as betas. They are capability-flagged and **off by default** in v1; the platform's own history management is in 07 §5. |
| Errors | `RateLimitError` → `RateLimited` (with `retry-after`), `APIStatusError` 5xx/529 → `ProviderUnavailable`/`Overloaded`, `BadRequestError` → `InvalidRequest` (or `ContextTooLarge` when the error indicates prompt length), `AuthenticationError`/`PermissionDeniedError` → `AuthError`, `NotFoundError` → `NotFound`, `APIConnectionError` → `ProviderUnavailable`. |
| Data retention | `claude-fable-5-1` requires 30-day data retention and is not available under zero data retention unless authorized by Anthropic (registry flag `requires_retention_days: 30`, §11). |

### 4.2 OpenAI (`adapters/openai.py`) [P2]

- Official `openai` Python SDK. Chat/Responses endpoint selection is configured per model in the registry (`api_surface`).
- Capability flags (tools, strict schemas, structured output, vision, reasoning effort) are **set per model at onboarding from OpenAI's documentation and verified with the onboarding test suite (§8.3)**. They are not assumed.
- Caching: OpenAI applies provider-side prefix caching. Eligibility thresholds, discount rates and the usage field that reports cached tokens must be **verified against provider docs at onboarding** and recorded in the registry. The adapter normalizes cached tokens out of `input_tokens`.
- Token counting: `token_counting = "local"` only if a provider-endorsed local tokenizer is configured for that model family; otherwise `"heuristic"` (07 §6).

### 4.3 Google Gemini (`adapters/gemini.py`) [P2]

- Official `google-genai` SDK.
- Gemini offers context caching mechanisms whose minimum sizes, TTL semantics, storage charges and discounts **must be verified against provider docs at onboarding**. v1 uses only provider-automatic caching unless an explicit cache object strategy is verified and enabled (`prompt_caching="explicit"` for that model).
- Usage fields (prompt, candidates, cached-content and thinking token counts) are mapped by a recorded fixture test.

### 4.4 OpenAI-compatible (`adapters/openai_compat.py`) — Ollama, vLLM, OpenRouter, Together, Groq [P2]

- One adapter, many endpoints. `model_providers.base_url` plus an optional credential. Speaks the OpenAI Chat Completions wire protocol through the `openai` SDK with `base_url` override.
- **Capability flags default to the most conservative values** (`tools=False`, `structured_output=False`, `prompt_caching="unknown"`, `token_counting="heuristic"`) until an admin enables them after the onboarding suite passes against that endpoint.
- Usage may be missing or approximate. When the response lacks usage, the adapter estimates it (07 §6) and sets `Usage.source="estimated"`; the cost dashboard marks such rows.
- Self-hosted endpoints (Ollama, vLLM) use `pricing_kind = self_hosted` (§8.1). They are never labelled "free"; an optional infrastructure cost per hour or per MTok can be configured so dashboards show a real figure.
- **Network:** calls originate from `worker` (control plane) only (ADR-013). A self-hosted endpoint must be reachable from `worker` and is subject to the SSRF allowlist for provider base URLs (09).

## 5. Model registry [P2]

### 5.1 Records

Tables are defined in [05](05_DATABASE_DESIGN.md): `model_providers`, `provider_credentials`, `model_configurations`, `routing_policies`. Logical fields of a `model_configurations` row:

| Field | Type | Notes |
|---|---|---|
| `provider_id` | fk | → `model_providers` (adapter key, base_url, status) |
| `model_id` | text | Provider model string, e.g. `claude-sonnet-5-5` |
| `display_name` | text | |
| `max_input_tokens`, `max_output_tokens` | int | Refreshed from the provider models endpoint when available |
| `price_input_per_mtok`, `price_output_per_mtok` | numeric(10,4) USD | Base list price |
| `price_cache_read_per_mtok` | numeric | Explicit; not derived when the provider publishes it |
| `price_cache_write_5m_per_mtok`, `price_cache_write_1h_per_mtok` | numeric | Explicit or derived (1.25× / 2× base input for Anthropic) with `derived=true` marker |
| `price_tiers` | jsonb | Long-prompt pricing (e.g. Haiku 5.5 > 100K) — §8.2 |
| `batch_discount` | numeric | 0.5 for Anthropic Message Batches |
| `pricing_kind` | text | `api` \| `self_hosted` |
| `pricing_status` | text | `verified` \| `unverified` \| `stale` |
| `pricing_verified_at`, `pricing_source_url`, `pricing_verified_by` | timestamptz, text, fk user | Required for `verified` |
| `capabilities` | jsonb | Serialized `ProviderCapabilities` (§3.2) |
| `tier_eligibility` | text[] | Subset of `model_tier` values |
| `effort_levels_allowed` | text[] | Admin may restrict (e.g. disallow `max`) |
| `requires_retention_days` | int null | 30 for `claude-fable-5-1` |
| `availability_status` | text | `available` \| `degraded` \| `unavailable` \| `disabled` |
| `priority` | int | Lower = preferred within a tier |
| `enabled` | bool | Admin switch |

### 5.2 Seed file (`platform/backend/aifp/llm/seed/models.yaml`)

```yaml
schema_version: 1
providers:
  - key: anthropic
    adapter: anthropic
    base_url: null                      # SDK default
    credential_env: AIFP_ANTHROPIC_API_KEY   # bootstrap only; runtime keys live encrypted in provider_credentials
models:
  - provider: anthropic
    model_id: claude-haiku-5-5
    tier_eligibility: [t1_light]
    priority: 10
    pricing:
      kind: api
      currency: USD
      input_per_mtok: 0.10
      output_per_mtok: 0.50
      cache_read_per_mtok: 0.01          # derived 0.1x — VERIFY
      cache_write_5m_per_mtok: 0.125     # derived 1.25x — VERIFY
      cache_write_1h_per_mtok: 0.20      # derived 2x — VERIFY
      tiers:
        - above_prompt_tokens: 100000
          input_per_mtok: 0.50
          output_per_mtok: 2.50
          applies_to: whole_request      # VERIFY billing semantics at seeding (whole request vs marginal)
      batch_discount: 0.5
      source_url: https://platform.claude.com/docs/en/about-claude/pricing
      verified_at: null                  # MUST be set by an admin before budget-enforced routing uses it
    capabilities: { from_models_api: true, forced_tool_choice: true, default_effort: medium,
                    effort_levels: [low, medium, high, xhigh, max], min_cacheable_tokens: 512 }
  - provider: anthropic
    model_id: claude-sonnet-5-5
    tier_eligibility: [t2_balanced]
    priority: 10
    pricing: { kind: api, input_per_mtok: 2.00, output_per_mtok: 10.00, cache_read_per_mtok: 0.20,
               cache_write_5m_per_mtok: 2.50, cache_write_1h_per_mtok: 4.00,   # writes derived — VERIFY
               batch_discount: 0.5, source_url: https://platform.claude.com/docs/en/about-claude/pricing, verified_at: null }
    capabilities: { from_models_api: true, forced_tool_choice: false, default_effort: high, min_cacheable_tokens: 512 }
  - provider: anthropic
    model_id: claude-opus-5-5
    tier_eligibility: [t3_reasoning]
    priority: 10
    pricing: { kind: api, input_per_mtok: 4.00, output_per_mtok: 20.00, cache_read_per_mtok: 0.20,
               cache_write_5m_per_mtok: 5.00, cache_write_1h_per_mtok: 8.00,
               batch_discount: 0.5, source_url: https://platform.claude.com/docs/en/about-claude/pricing, verified_at: null }
    capabilities: { from_models_api: true, forced_tool_choice: false, thinking_can_disable: false,
                    default_effort: medium, min_cacheable_tokens: 512 }
  - provider: anthropic
    model_id: claude-fable-5-1
    enabled: false                       # admin opt-in only
    tier_eligibility: [t3_reasoning]
    priority: 90
    requires_retention_days: 30
    pricing: { kind: api, input_per_mtok: 10.00, output_per_mtok: 50.00, cache_read_per_mtok: 0.25,
               cache_write_5m_per_mtok: 12.50, cache_write_1h_per_mtok: 20.00,  # writes derived — VERIFY
               batch_discount: 0.5, source_url: https://platform.claude.com/docs/en/about-claude/pricing, verified_at: null }
    capabilities: { from_models_api: true, forced_tool_choice: false, min_cacheable_tokens: 512 }
# OpenAI / Gemini / OpenAI-compatible entries are added by admins via the UI or this file
# with pricing.verified_at and capability flags verified by the onboarding suite (§8.3).
```

The seed loader is idempotent and **never overwrites admin-edited prices**. It only inserts missing rows and refreshes capability fields marked `from_models_api`.

## 6. Routing [P2]

### 6.1 Decision unit

Routing selects a **`(model, effort)` pair**, plus generation parameters, for **one agent attempt**:

```python
@dataclass(frozen=True)
class RouteDecision:
    model_config_id: str
    provider_key: str
    provider_model_id: str
    tier: Literal["t1_light", "t2_balanced", "t3_reasoning"]
    effort: str | None
    max_tokens: int
    cache_ttl: Literal["5m", "1h"]             # from 07 §3.4 TTL policy
    fallback_chain: tuple[str, ...]            # model_config_ids, same tier first (§7.3)
    reason_codes: tuple[str, ...]              # e.g. ("default:implement_backend", "complexity:+1", "retry:escalate")
    estimated_cost_usd: float                  # from ContextBuilder estimate + max_tokens (07 §7.3)
```

Effort is a first-class lever. On current models, a stronger model at lower effort often matches a weaker model at higher effort. It also keeps one cache namespace (§6.5). The routing table therefore prefers **effort adjustments within a tier before tier changes**.

### 6.2 Inputs

| Input | Source |
|---|---|
| `task_type` | `execution_tasks.task_type` (vocabulary in §6.4; produced by the planner in 04/08) |
| `agent_role` | Canonical `agent_role` |
| Complexity score (0–100) | §6.3 |
| Required context tokens | `ContextBuilder` estimate (07 §5) |
| Capability needs | Tools, strict tools, vision (screenshots/Figma images), PDF documents, structured output |
| Attempt number and prior failure fingerprints | `agent_executions` history for the task |
| Model health | `CircuitBreaker` state, `availability_status` |
| Budget remaining | `BudgetManager.remaining(scope chain)` and policy (07 §7) |
| Org/project policy | `routing_policies` (§9) |

### 6.3 Complexity score

A deterministic heuristic computed by the orchestrator when the task is created and refined at attempt time. It is stored on the task as `complexity_score` with its feature breakdown.

| Feature | Points |
|---|---|
| Estimated files touched: 1 / 2–5 / 6–15 / > 15 | 0 / 10 / 20 / 30 |
| Cross-module edges touched (from `code_edges`, 14 §7) | +2 each, max 20 |
| Declared integration surface (≥ 2 services or external API) | +10 |
| Security-sensitive scope (auth, payments, secrets, permissions) | +15 |
| Migration with semantic mapping confidence < 0.7 (15) | +15 |
| Requirements count mapped to the task: > 5 | +5 |
| Prior attempt failed with a *different* fingerprint | +10 |
| Planner-declared `difficulty: hard` | +10 |

Bands: **0–29 low**, **30–59 medium**, **60–100 high**. The band adjusts effort first (§6.4 column "complexity adjustment"); tier is raised only by explicit rules.

### 6.4 Default routing table

`task_type` is the routing key. These defaults ship in `seed/routing.yaml` and can be overridden in `routing_policies`.

| `task_type` | Role | Tier | Effort (low / med / high complexity) | `max_tokens` | Notes |
|---|---|---|---|---|---|
| `classify_input` | orchestrator | t1 | low / low / medium | 2k | Mode detection, document type, intent |
| `extract_metadata` | requirements_analyst | t1 | low / low / medium | 4k | Single-shot, structured output, Batch-eligible |
| `triage_files` | research | t1 | low / low / low | 4k | File classification for indexing |
| `summarize_document` | requirements_analyst | t1 | low / medium / medium | 8k | Batch-eligible |
| `summarize_module` | documentation | t1 | low / medium / medium | 4k | Incremental summaries (14 §5); Batch-eligible |
| `extract_requirements` | requirements_analyst | t2 | medium / medium / high | 16k | Per document; structured output |
| `unify_spec` | requirements_analyst | t2 | medium / high / high | 32k | Conflicts, duplicates, gaps (14 §6) |
| `research_stack` | research | t2 | low / medium / high | 8k | `web.research` only if enabled |
| `design_architecture` | architect | t3 | medium / high / xhigh | 32k | Writes ARCHITECTURE.md + ADRs |
| `design_database` | database | t2 | medium / high / high | 32k | Escalate to t3 when > 30 entities |
| `design_ui` | uiux | t2 | medium / medium / high | 16k | Vision when screenshots/Figma exports exist |
| `generate_task_graph` | orchestrator | t3 | medium / medium / high | 32k | DAG validated by code (08) |
| `implement_backend` | backend_dev | t2 | medium / medium / high | 32k | Most volume; patch edits |
| `implement_frontend` | frontend_dev | t2 | medium / medium / high | 32k | |
| `implement_db_migration` | database | t2 | low / medium / high | 16k | |
| `integrate` | integrator | t2 | medium / high / high | 32k | |
| `generate_tests` | testing | t2 | low / medium / medium | 32k | |
| `debug_failure` | debugging | t2 | medium / high / high | 32k | Escalation path in §6.6 |
| `review_code` | code_review | t2 | medium / medium / high | 16k | Writer/judge separation (04) |
| `security_review` | security | t3 | medium / high / high | 16k | Refusal handling §7.4 |
| `generate_devops` | devops | t2 | low / low / medium | 16k | Templates from `aif-dockerize`/`aif-ci` |
| `generate_docs` | documentation | t2 | low / low / medium | 16k | Could run on t1 after evals (§10) |
| `analyze_repository` | research | t2 | medium / medium / high | 16k | Per-module analysis over the index |
| `extract_app_model` | migration | t3 | medium / high / xhigh | 32k | Migration IR (15) |
| `migrate_module` | migration | t2 | medium / high / high | 32k | t3 when mapping confidence < 0.7 |
| `equivalence_triage` | migration | t2 | medium / medium / high | 16k | Diff analysis of characterization tests |
| `impact_analysis` | architect | t2 | medium / high / high | 16k | Mode B feature impact |
| `failure_triage` | orchestrator | t2 | low / medium / medium | 4k | Classifies failures for reassignment |
| `scaffold` | integrator | t1 | low / low / medium | 8k | Mostly deterministic `adapter.init_project()`; LLM only fills templates |
| `final_validation` | orchestrator | t1 | low / low / low | 4k | Gates are code. The LLM only writes the delivery summary text, never gate status |

The vocabulary above is the canonical `task_type` enum in [03 §7.2](03_SYSTEM_ARCHITECTURE.md#72-canonical-enums) (planner-emittable plus system-created).

Any `task_type` not in the table uses `t2_balanced` / `medium` and emits a `routing.unmapped_task_type` warning.

### 6.5 Route per attempt, not per call

- One `agent_execution` uses **one `(model, effort)` pair for its whole lifetime**. Prompt caches are model-scoped, and changing effort mid-conversation can invalidate the cached message prefix (07 §3.6). Switching mid-attempt would discard the cache built over earlier turns.
- The only mid-attempt change is a **provider-failure fallback** (§7.3). It is recorded as a new `model_usage` segment with `reason_code = "fallback:<error>"`, and the context is rebuilt for the new model.
- Escalation happens **between** attempts (§6.6).

### 6.6 Escalation on retry

Aligned with 00 §3.5 (max 3 attempts; first retry same tier; then one escalation):

| Attempt | Route |
|---|---|
| 1 | Default route from §6.4 with complexity adjustment |
| 2 (retry) | Same tier. Effort raised one level (cap `high` on t2, `xhigh` on t3) if the failure was a quality failure (gate fail, invalid report). Effort unchanged if the failure was infrastructure (sandbox/provider). |
| 3 (final) | Escalate one tier (t1 → t2, t2 → t3) at that tier's medium-complexity effort. t3 tasks stay t3 at `xhigh`. |
| Stagnation (same error fingerprint on 2 consecutive attempts) | **No further attempts.** Task → `blocked` or `needs_human_input` (08). The router is not asked again. |

Budget can veto an escalation (§6.8).

**Claude Code sessions (`AIFP_AGENT_BACKEND=claude_session`).** A session is routed the same way. The task type's route under the organization's policy gives the tier and effort, attempt 2 raises the effort, and attempt 3 moves up one tier. The session then runs that tier's model as a Claude Code alias: `t1_light` haiku, `t2_balanced` sonnet, `t3_reasoning` opus. One-shot structured answers (planning, triage, extraction) are routed by their task type too. `AIFP_CLAUDE_SESSION_MODEL` still pins one model for every session. Before this, every session ran the account's default model (Opus), including tests, reviews and documentation.

### 6.7 Selection algorithm

```python
def select(task: TaskCtx, attempt: AttemptCtx) -> RouteDecision:
    policy  = routing_policies.resolve(org=task.org_id, project=task.project_id)      # §9
    default = policy.table.get(task.task_type) or FALLBACK_DEFAULT
    tier, effort = apply_complexity(default, task.complexity_score)                   # §6.3
    tier, effort = apply_escalation(tier, effort, attempt)                            # §6.6
    if policy.pinned_route_for(task.task_type):                                       # admin pin wins
        tier, effort = policy.pinned_route_for(task.task_type)

    candidates = registry.models(enabled=True, tier=tier)
    candidates = [m for m in candidates if
        m.availability_status in ("available", "degraded")
        and breaker.state(m) != "open"
        and m.provider_key in policy.allowed_providers
        and (not policy.zdr_required or m.requires_retention_days is None)
        and m.capabilities.satisfies(task.capability_needs)                          # tools, vision, pdf, structured
        and m.capabilities.max_input_tokens >= task.est_context_tokens * 1.10
        and (not budgets.enforced(task) or m.pricing_status == "verified")
        and effort_supported(m, effort)]
    if not candidates:
        candidates = widen(tier, policy)          # same-tier other providers → next tier up (never down here)
        if not candidates:
            raise NoRouteAvailable(task, reasons)  # task → waiting, run event "routing.no_candidate"

    best = min(candidates, key=lambda m: (
        degraded_penalty(m),                       # degraded sorts after available
        m.priority,
        est_cost(m, task, effort),                 # 07 §7.3
    ))
    decision = make_decision(best, effort, task)
    return budget_gate(decision, task, policy)     # §6.8 — may downgrade, pause or stop
```

Ties are broken by `model_config_id`, so routing is deterministic for identical inputs. Replay tests depend on this (11).

### 6.8 Budget-aware routing

The router asks the `BudgetManager` (07 §7) for the remaining amount on the scope chain before finalizing:

| Situation | Policy `stop` | Policy `pause_for_approval` | Policy `downgrade_tier` |
|---|---|---|---|
| Estimated cost fits | proceed | proceed | proceed |
| Estimate exceeds remaining at chosen tier but fits one tier down | `BudgetDenied` → run `budget_exhausted` | approval `budget_overrun` created, task `waiting` | re-select one tier down **only if** that `task_type` is marked `downgradable` (implementation, tests, docs; never `security_review`, `design_architecture`, `extract_app_model`) |
| Nothing fits | `BudgetDenied` | approval `budget_overrun` | approval `budget_overrun` |
| Escalation (attempt 3) would exceed the retry budget (≤ 30% of task budget) | skip escalation, task `blocked` | approval | retry at the same tier once if the retry budget allows, else `blocked` |

Every downgrade is recorded in `reason_codes` and surfaced in the agent monitor. A quality regression caused by budget is never invisible.

## 7. Reliability: health, fallbacks, retries, refusals

### 7.1 Retry policy (`retry.py`) [P2]

| Error class | Retries | Backoff |
|---|---|---|
| `RateLimited` | up to 3 | Honour `retry-after` (cap 60 s); else exponential |
| `Overloaded`, `ProviderUnavailable` | up to 3 | Exponential, base 1 s, factor 2, **full jitter**, cap 30 s |
| `ContextTooLarge` | 0 at transport; `ContextBuilder` shrinks once and the gateway re-issues (07 §5.6) | — |
| `InvalidRequest`, `AuthError`, `NotFound`, `Refused`, `BudgetDenied` | **never** | — |

- Each transport attempt is a separate `model_usage` row (`status = success | retryable_error | fatal_error`). Failed requests that consumed tokens are priced; this is the "failed request cost" metric (07 §11).
- Retries count against the **task's retry budget** (07 §7.5).
- After transport retries are exhausted, the gateway moves to the fallback chain (§7.3).

### 7.2 Circuit breaker and health (`health.py`) [P2]

Per `(provider, model_id)`:

- **Closed → Open** when there are ≥ 5 consecutive retryable failures, or a retryable error rate > 50% over the last 20 calls within 2 minutes. An `AuthError` opens the breaker for the whole **provider** and marks the credential `invalid`.
- **Open** for 60 s (doubling to max 15 min on repeated trips). Then **half-open**: one probe (`health_probe`, a 1-token request or a models-endpoint lookup) or one real low-priority call.
- Breaker state lives in process memory with a shared copy in Postgres (`model_configurations.availability_status`, updated at most every 10 s). All workers converge without Redis.
- A daily job refreshes model availability and context windows from provider model-listing endpoints (Anthropic Models API) and flags removed models as `unavailable`.

### 7.3 Fallback chains

`RouteDecision.fallback_chain` is computed at selection time:
1. Same tier, other enabled models (different provider first), passing all §6.7 filters.
2. If empty: the next tier **up**, only if the budget gate allows.
3. Never fall back **down** a tier for quality-critical task types (§6.8 list).

When the gateway switches to a fallback model mid-attempt, the prompt cache does not carry over (model-scoped). The context is rebuilt to the new model's limits. The cost of the cache rebuild is visible in the usage ledger.

### 7.4 Refusals

1. **Server-side first:** if `capabilities.refusal_fallbacks` is true (Anthropic beta), the adapter includes the `fallbacks` parameter. A declined turn may then be completed server-side by a fallback model, reported via `served_by_fallback` and `provider_model_id`.
2. **Final refusal** (`stop_reason == "refusal"` after any server-side fallback): raise `Refused` with `stop_details.category`. The attempt fails with `failure_kind = refusal`. **It is never retried with the same prompt.**
3. The orchestrator's `failure_triage` decides: (a) re-plan the task with narrower scope, or (b) mark `needs_human_input` with the category shown to the user. Security-review prompts that analyse vulnerable code are the most likely trigger. Their playbook frames the work as defensive review of the user's own code (04).

### 7.5 Provider outage behaviour

If every candidate for a task is unavailable, the task becomes `waiting` with reason `provider_unavailable`. The run continues with other ready tasks. Waiting tasks are retried when a breaker half-opens. The run never fails solely because of a transient provider outage shorter than the run's wall-clock limit (8 h).

## 8. Pricing and cost

### 8.1 Pricing kinds and statuses

- `pricing_kind = api`: list prices from the provider, entered with `source_url` and `verified_at`.
- `pricing_kind = self_hosted`: no per-token API charge. An optional `infra_cost_per_hour` or `infra_cost_per_mtok` is set by the operator. Dashboards show "self-hosted (infra cost: …)" or "self-hosted (cost not configured)". **Never "free".**
- `pricing_status`: `verified` (verified within 90 days), `stale` (> 90 days; still routable, with a warning banner), `unverified` (never verified; **excluded from budget-enforced routing**, allowed only when the project's budget enforcement is explicitly off).

### 8.2 Cost formula (`pricing.py`)

For one call with usage `u` on model `m`:

```
prompt_tokens = u.input_tokens + u.cache_read_input_tokens + u.cache_write_input_tokens
rates = m.price_tiers.select(prompt_tokens) or m.base_rates          # e.g. Haiku 5.5 above 100K prompt tokens
cost_usd = ( u.input_tokens         * rates.input
           + u.cache_read_input_tokens * rates.cache_read
           + u.cache_write_5m_tokens   * rates.cache_write_5m
           + u.cache_write_1h_tokens   * rates.cache_write_1h
           + u.output_tokens           * rates.output ) / 1_000_000
if batch: cost_usd *= (1 - m.batch_discount)                          # 0.5 → 50% off all tokens incl. cache
```

- Money is computed in `Decimal` and stored as `numeric(12,6)`.
- When cache rates are not explicitly published, defaults are derived (Anthropic: cache write 5m = 1.25× input, 1h = 2× input, read ≈ 0.1× input). The derived value is stored with `derived=true` and must be verified before `pricing_status = verified`.
- Haiku 5.5 long-prompt tier: billing semantics (whole request vs marginal tokens above 100K) are recorded in `price_tiers[].applies_to` and **must be confirmed at seeding**. Until confirmed, the cost engine uses the conservative interpretation (`whole_request`).
- `estimated_cost_usd` (pre-call) uses the same formula with `est_input`, an assumed cache-read share (from the last 20 calls of the same role in the project, default 0), and `max_tokens` as output, giving an upper bound (07 §7.3).

**Worked example (Opus 5.5, verified list prices):** 60k cached system prefix read + 8k uncached input + 3k output:
`(8,000×4 + 60,000×0.20 + 3,000×20) / 1e6 = (32,000 + 12,000 + 60,000)/1e6 = $0.104`.
Without caching, the same call would cost `(68,000×4 + 3,000×20)/1e6 = $0.332`.

### 8.3 Pricing verification and model onboarding process [P2, UI P9]

1. Admin adds or edits a model (UI or YAML). Status becomes `unverified`.
2. Admin enters prices from the provider's pricing page, the `source_url`, and confirms. `pricing_verified_at` and `pricing_verified_by` are set.
3. **Onboarding suite** runs automatically against the real endpoint with a small capped budget (default USD 0.50): a plain completion, a strict tool call, structured output, a streaming call, a repeated-prefix call to observe cache read tokens, and token counting where offered. Results set or confirm capability flags and pin the usage-field mapping fixture.
4. Model becomes routable when `enabled = true` and the suite passes.
5. A **monthly reconciliation** compares the ledger total per provider with the provider's invoice or billing export (manual upload in v1). A deviation > 3% opens an admin alert.
6. **Every 90 days** the status turns `stale` and the admin is prompted to re-verify.

## 9. Admin routing policies [P2 API, P9 UI]

`routing_policies` rows are scoped `organization` or `project` (project overrides org; org overrides platform defaults):

```yaml
scope: organization
organization_id: 0193f2…
allowed_providers: [anthropic, openai_compat]      # provider allowlist
zdr_required: false                                # true → exclude models with requires_retention_days
local_only: false                                  # true → only pricing_kind=self_hosted models (capability warnings shown)
max_effort: xhigh                                  # global effort ceiling
disabled_models: [claude-fable-5-1]
task_overrides:
  generate_docs:   { tier: t1_light, effort: medium }      # after eval evidence (§10)
  security_review: { tier: t3_reasoning, effort: high, pinned: true }
tier_models:                                       # preferred model per tier (else priority order)
  t2_balanced: claude-sonnet-5-5
downgradable_task_types: [implement_backend, implement_frontend, generate_tests, generate_docs, generate_devops]
```

Every policy change is audit-logged (`audit_logs`) and versioned. Each `agent_execution` stores the policy version it was routed under.

## 10. Model evaluation harness (routing calibration) [P4 baseline, P10 continuous]

Routing defaults are hypotheses. The harness turns them into measured decisions.

- **Golden tasks:** 10–20 per high-volume `task_type`, built from `platform/fixtures/` repositories with known-good outcomes. Each has deterministic gates (tests to pass, files expected, schema-valid report).
- **Candidate routes per task type:** for example `implement_backend`: `(sonnet-5-5, low|medium|high)`, `(opus-5-5, low|medium)`, `(haiku-5-5, high)`. Also evaluate the **simpler alternative to a cascade**: the top model at low effort.
- **Metrics per route:** success rate (all task gates pass), **cost per successful task** (total spend incl. failed attempts ÷ successes), p50/p95 latency, tokens in/out, cache-read share, retries per success.
- **Decision rule:** pick the cheapest route by cost-per-success whose success rate is ≥ (best route's success − 2 percentage points), with ≥ 20 samples. Results are written to `seed/routing.yaml` through a reviewed PR, never auto-applied.
- **Cost control:** each eval run has a hard USD cap (default USD 30). Single-shot task types run through the Batch API (50% off); agent-loop task types run live.
- **Schedule:** on every change to playbooks or routing defaults (PR label `routing-eval`), and weekly against production defaults. Regressions > 5 pp in success rate block the release.

## 11. Data handling

| Data sent to providers | Controls |
|---|---|
| Role playbooks, project spec, architecture, summaries | Platform-authored or user-provided; sent as needed |
| Source code excerpts, diffs, test output, logs | Retrieved minimally (14 §8); logs truncated to failing ranges (07 §5.5) |
| Document chunks | Untrusted content is delimited as data, not instructions (09) |
| Secrets | **Never sent.** A redaction pass (secret patterns shared with the export scrubber, 09) runs on every outgoing block. Values from `.env*` files are never read into context; only key names are. Redaction hits are counted per call. |
| PII | Optional org-level PII masking (emails, phones) for document chunks [Later] |

- **Provider allowlist and local-only mode** via `routing_policies` (§9).
- **Retention:** each provider's retention terms apply. `claude-fable-5-1` requires 30-day retention (not available under ZDR unless Anthropic authorizes it); it is excluded automatically when `zdr_required = true`.
- **Credentials:** provider keys are envelope-encrypted in `provider_credentials` and decrypted only inside `worker` at call time (ADR-013). They are never logged, never sent to sandboxes, and never returned by the API (masked to the last 4 characters).
- **Provenance:** each `agent_execution` stores `prompt_sha256` of the rendered stable prefix. Content-addressed snapshots of rendered playbooks follow the CLI's instruction-manifest concept, so any output can be traced to the exact instructions.

## 12. Observability

- Each `model_usage` row: provider, model, tier, effort, route `reason_codes`, `status`, tokens (uncached, cache read, cache write 5m/1h, output, reasoning), `estimated_cost_usd`, `cost_usd`, `latency_ms`, time-to-first-token, `provider_request_id`, `served_by_fallback`, `usage_source`, `prompt_sha256`.
- Metrics: `aifp_llm_calls_total{provider,model,status}`, `aifp_llm_latency_seconds`, `aifp_llm_cost_usd_total`, `aifp_llm_cache_read_tokens_total`, `aifp_breaker_state`, `aifp_routing_downgrades_total`.
- Alerts: breaker open > 10 min on a tier's only model; refusal rate > 2% for a role; cost-per-success up > 25% week over week; unverified-pricing model used.

## 13. Phase plan

| Phase | Deliverables |
|---|---|
| P2 | Types, Protocol, Anthropic + OpenAI-compatible adapters (OpenAI and Gemini behind flags), registry + seed loader, router with §6.4 table, retry policy, circuit breaker, cost engine, onboarding suite, `ReplayProvider` for tests (11) |
| P3 | Escalation rules wired to attempts; failure triage task type; refusal handling |
| P4 | Golden-task harness v1; first calibration of `implement_*`, `generate_tests`, `generate_docs` |
| P9 | Admin UI for providers, prices, verification, routing policies |
| P10 | Continuous evals, per-project learned overrides (proposal only, human-approved) |

### 13.1 Implementation status (P2 slice 1, "gateway core")

**Done** in `platform/backend/aifp/llm/`:
- `types.py` and `provider.py` (§3.1–3.3).
- `adapters/anthropic.py` (§4.1).
- `retry.py` (§7.1) and `health.py` (§7.2).
- `pricing.py` (§8.2) and `tokens.py` (07 §6).
- `resilient.py`: the transport half of `gateway.py` (retry → breaker → fallback chain, §7.1–7.4).
- The test doubles in `testing/` (11 §4).

**Additions and decisions:**
- **Types.**
  - `ContentBlock.type` also allows `"opaque"` for provider blocks the platform does not interpret (redacted thinking, fallback markers); adapters send them back verbatim.
  - `LLMResponse.usage_by_model` lists per-model usage when a server-side fallback served part of the call, so the ledger can price each model at its own rates.
  - `AllRoutesFailed` ends a call whose whole chain failed.
  - `ModelResolver` maps `model_config_id` to the provider model id; `StaticModels` stands in until the registry exists.
- **Anthropic adapter.**
  - Effort is always sent explicitly; when the request has none, the model's known default is used.
  - Thinking is `{"type": "adaptive"}`.
  - `"required"` tool choice is native `any` on Haiku 5.5. On Opus 5.5, Sonnet 5.5 and Fable 5.1 it becomes `auto` plus a final instruction.
  - At most 4 cache breakpoints, counting the top-level one.
  - Refusal fallbacks use `fallbacks: "default"` with beta `server-side-fallback-2026-07-01` on Opus 5.5, Sonnet 5.5 and Fable 5.1 (not Haiku 5.5, which has no server-side fallback). `served_by_fallback` comes from `usage.iterations`.
  - Requests stream when `stream=True` or `max_tokens > 16000`.
  - Requests a model cannot serve (unsupported effort, tools or structured output, too many breakpoints, `max_tokens` over the limit, colliding tool names) fail with `InvalidRequest` before any network call.
  - The only message inspection: a 400 whose text says the prompt is too long becomes `ContextTooLarge`, because the API has no separate error type for it.
  - Provider error text is redacted and truncated to 300 characters.
  - The seed capability table covers the four §5.2 models; anything else gets conservative flags.
- **Circuit breaker.**
  - The error-rate rule needs at least 10 calls in the 2-minute window, so a few early failures cannot open it.
  - Errors that are not the transport's fault (invalid request, refusal, missing model) count as "the provider answered".
  - State is in memory; the Postgres copy comes with the registry.
- **Resilient caller.**
  - `InvalidRequest`, `ContextTooLarge`, `Refused` and `BudgetDenied` raise at once (no retry, no fallback).
  - `AuthError` and `NotFound` move to the next target without retrying.
  - A `refusal` stop reason raises `Refused` after the attempt (with its usage) is recorded.
  - A per-call timeout (default 600 s) counts as `ProviderUnavailable`. Cancellation propagates.
- **Pricing.**
  - Long-prompt tiers apply to the whole request (the conservative reading).
  - A self-hosted model without an infra cost prices as `None` ("cost not configured"), never 0.

**Not yet** (later P2 slices):
- the registry, seed loader and admin API (§5, §9);
- the router (§6);
- budgets, the ledger and `gateway.py` wiring (07);
- OpenAI, Gemini and OpenAI-compatible adapters;
- the onboarding suite (§8.3);
- the `AIFP_LLM_PROVIDER_MODE` switch (11 §4);
- the shared breaker state.

The usage-mapping fixture (§3.1) is currently a mock-transport test (`tests/unit/test_llm_anthropic.py`); the onboarding suite will pin it with a real recording.

### 13.2 Implementation status (P2 slice 2, "registry and routing policies")

**Done:**
- `registry.py`: models visible to an organization (platform rows plus its own), create, edit, verify pricing, and `pricing_of()` for the cost engine. Missing cache prices fall back to conservative upper bounds (read = input, writes = 2 × input).
- `routing_rules.py`: the §6.4/§9 rule shapes and the platform → organization merge.
- `policies.py`: versioned policies; validation of named models against the registry.
- `seed/models.yaml` and `seed/routing.yaml` (§5.2, §6.4) with an idempotent loader.
- `python -m aifp.manage seed` and `platform-admin`; a compose `seed` service.
- `/orgs/{org_id}/models`, `/orgs/{org_id}/routing-policy`, `/admin/models` and `/admin/routing-policy` (13 §2.22, §2.26), plus a Models page in the UI.

**Decisions:**
- **Seed.** The seed only inserts: it never overwrites an admin's prices, switches or verification. Seeded models start `unverified`; the four §5.2 models are enabled except `claude-fable-5-1`. Capability flags come from the adapter's table (§13.1) until the Models API refresh and onboarding suite exist. Prices match 00 §3.6. The cache-write prices (and Haiku 5.5's cache-read price) are derived and listed in `price_derived` so the verifier checks them.
- **Enabling.** Enabling a model whose pricing is `unverified` answers `409 pricing_unverified`. A price change on an enabled model leaves it enabled but `unverified`, so routing skips it until it is verified again.
- **Org rules.** Organization rules may override `allowed_providers`, `zdr_required`, `local_only`, `max_effort`, `disabled_models` (a union with the platform list), `task_overrides`, `tier_models` and `downgradable_task_types`. The §6.4 table, `never_downgrade`, `batch_eligible` and `fallback` are platform-only.
- **Validation.** A `tier_models` entry must be visible, eligible for that tier, enabled and priced (verified or stale).
- **Shipped defaults.** Without a seeded platform policy, routing uses the shipped `seed/routing.yaml`.

**Not yet:** the router, the `simulate` endpoint and project policies (slice 3), the onboarding suite triggered by verification (§8.3 step 3), the daily Models API refresh and the job that marks prices `stale`.

### 13.3 Implementation status (P2 slice 3, "router, budgets, gateway")

**Done:**
- `router.py` (§6.1–§6.8): a pure function over the registry rows, the effective rules and a budget view.
- `budget.py` (07 §7).
- `gateway.py`: route → reserve → resilient call → one `model_usage` row per attempt → settle.
- `ledger.py`.
- `providers.py`: unseals the organization's key (else the platform's) in the worker and caches adapters per credential version.
- `POST /orgs/{org_id}/routing-policy/simulate`.
- A worker maintenance hook running the reservation reaper.

**Decisions:**
- **Rejection reasons.** `evaluate()` names why a model is rejected (`disabled`, `tier_ineligible`, `availability:*`, `breaker_open`, `provider_not_allowed`, `retention`, `not_local`, `disabled_by_policy`, `no_tools` and the other capability misses, `context_too_small` (input estimate × 1.10), `pricing_unverified`, `no_price`, `effort_unsupported`). `simulate` and `NoRouteAvailable.rejections` show the same list.
- **Effort.** It is sent only to models with effort levels; a model without them gets none and is not rejected.
- **Escalation.** At attempt 2 the effort cap is `high` on t1/t2 and `xhigh` on t3. Attempt 3 uses the task's medium-complexity effort on the tier above.
- **Budget gate.** The estimate is checked against the tightest remaining amount in the chain. A `downgrade_tier` scope that cannot downgrade a task reports `policy = pause_for_approval` (07 §7.6). The router does not apply the retry-budget veto (§6.8, last row); the budget manager enforces it at reservation (`scope = retry`).
- **Fallback chain.** Models whose provider cannot be built (no key, adapter not available yet) are left out of the chain with a warning; they do not fail the call.
- **Pricing a server-side fallback.** The served part is priced per model in `usage_by_model` with registry prices. A fallback model missing from the registry is priced at the routed model's rates, and `metadata.served_by` records what served.
- **Not yet in the router.** `cache_ttl` is always `5m` until the CachePlanner (07 §3.4). `ContextTooLarge` is not re-issued until the ContextBuilder (07 §5.6).
- **Health.** The api's `simulate` sees every model as healthy: breaker state lives in worker memory until the shared copy exists.
- **Gateway lifecycle.** A cancelled call is not settled by the gateway; its reservation expires and the reaper releases it.

**Not yet:** project routing policies (P3), the shared breaker copy, the `analyze`/`classify` jobs that call the gateway (P2 slice 4 / P3), and the OpenAI/Gemini/compatible adapters.

### 13.4 Implementation status (P2 slice 4, "caching, memory, analytics, classification")

**Done:**
- `caching.py`: the CachePlanner (07 §3.8). The gateway plans the request's cache breakpoints separately for each model in the chain (`Target.request`) and records each model's `cache_plan` and the role-prefix `prompt_sha256` on its usage rows.
- Usage rows also carry `metadata.agent_role` and `metadata.task_type`, which the `token_usage` rollup groups by (07 §11.5).
- The Anthropic adapter rejects a 1h breakpoint after a 5m one (07 §3.4).
- `AllRoutesFailed.unbuildable` marks the case where no model in the chain could even be built (no key or adapter), so a job can tell it from transient failures.
- The first job that calls the gateway: `classify_document` (`aifp/context/classify.py`, task type `classify_input`, role `orchestrator`, JSON-schema output). It runs only on workers with a key ring, which now hold one gateway per process (shared breaker and adapter cache).

**Not yet:** the router still returns `cache_ttl = 5m`; the 1h decision belongs to the scheduler (P3). `ContextTooLarge` is still not re-issued with a smaller context (07 §5.6, P3).

---
**Related:** [00 Index §3.6](00_INDEX.md#36-default-model-tiers-seed-verify-before-enabling) · [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [07 Token Optimization](07_TOKEN_OPTIMIZATION.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [11 Testing](11_TESTING_STRATEGY.md)
