# 07 — Token Optimization Engine

> **Status:** Approved baseline for Phase 2 · **Owner:** AI Platform Lead · **Last updated:** 2026-11-03
> **Scope:** prompt caching, the context builder's budget allocation and compression, in-attempt history management, token estimation, the hierarchical Token Budget Manager, patch-based editing, output-token hygiene, Batch API use, and usage analytics.
> **Not here:** the definition of context layers L1–L6, memory stores, code index and retrieval ([14](14_PROJECT_CONTEXT_MANAGEMENT.md)); providers, routing and pricing ([06](06_AI_MODEL_STRATEGY.md)); DB DDL ([05](05_DATABASE_DESIGN.md)).

---

## 1. Principles

1. **Correctness first.** No optimization may remove context an agent needs to complete the task correctly. Every reduction is recorded (§5.4), so a failure can be traced to missing context.
2. **Stable prefix, volatile tail.** Prompts are laid out so the expensive, reusable part is byte-identical across calls and cached; only the tail changes.
3. **Retrieve, don't dump.** No call ever contains the whole repository. Context is assembled per task from the index and memory (14).
4. **Edit, don't rewrite.** Files are changed with patches; whole-file regeneration is the exception (§8).
5. **Measure cost per completed outcome**, not per request (06 §1). A cheap call that causes a retry is not cheap.
6. **Bounded everything.** Every scope has a token and USD budget, and every loop has a limit (00 §3.5).

## 2. KPIs and targets

Targets are initial hypotheses. They are measured from P4 and re-baselined in P10.

| KPI | Definition | Target P4 (MVP) | Target P10 (GA) |
|---|---|---|---|
| Token-weighted cache hit ratio (agent loops) | `cache_read / (input_uncached + cache_read + cache_write)` | ≥ 60% | ≥ 75% |
| Prefix cache request hit rate | Share of calls after the first in an attempt with `cache_read_input_tokens > 0` | ≥ 90% | ≥ 97% |
| Initial context per implementation attempt | Tokens in the first request of `implement_*` attempts (p50) | ≤ 40k | ≤ 30k |
| Retry cost share | Cost of attempts ≥ 2 ÷ total cost | ≤ 25% | ≤ 15% |
| Failed request cost share | Cost of calls with `status ≠ success` ÷ total | ≤ 5% | ≤ 2% |
| Patch output saving | Output tokens of patch edits vs equivalent full rewrites on files > 200 lines | ≥ 60% | ≥ 75% |
| Run estimate accuracy | Share of runs whose actual cost is within ±35% of the plan-time estimate | ≥ 60% | ≥ 80% |
| Cost per completed feature | §11.2 | baseline measured | −30% vs P4 baseline |

## 3. Prompt caching [P2]

### 3.1 Canonical prompt layout

All providers receive prompts in this order. The content of each layer is defined in 14 §4.

```
┌─ tools ─────────────────────────────────────────────────────────────┐
│ role tool set, sorted by canonical name, schemas with sorted keys   │   stable per (role, playbook revision)
├─ system ────────────────────────────────────────────────────────────┤
│ L1  platform rules + role playbook (rendered, no tenant data)       │ ◀ BP1  (role-scoped, shareable)
│ L2  project instructions (DESCRIPTION, RULES, stack, conventions)    │
│ L3  architecture summary + relevant ADRs/decisions                   │ ◀ BP2  (project-scoped)
├─ messages ──────────────────────────────────────────────────────────┤
│ user#1:  L4 module context · L5 task context · L6 recent execution   │ ◀ BP3  (attempt-scoped)
│ assistant / tool_result turns …                                      │
│ latest turn                                                          │ ◀ BP4  (rolling: top-level automatic caching)
└─────────────────────────────────────────────────────────────────────┘
```

Rules:
- **L1 contains zero tenant data.** It is rendered only from platform-authored content (playbooks, platform rules, tool usage guidance). The same role on the same model and playbook revision therefore produces a byte-identical prefix across projects and runs, and the cache is shared. L2+ may contain tenant data and is only reusable by the same project.
- **Tool sets are fixed per role**, not varied per task. Task-specific restrictions (lease paths, read-only mode) are enforced by the ToolGateway at execution time (04), not by changing the `tools` array. Changing the array would invalidate every downstream cache.
- Nothing time-varying (timestamps, run IDs, attempt numbers, random IDs) appears before BP3. Identifiers the model needs are placed in L5.
- JSON embedded in prompts (schemas, specs) is serialized with sorted keys and fixed separators (`json.dumps(obj, sort_keys=True, separators=(",", ":"))`).

### 3.2 Breakpoint placement per provider

| Provider | Mechanism | Placement |
|---|---|---|
| Anthropic | Explicit `cache_control` on content blocks, **max 4 breakpoints**, prefix order `tools → system → messages`; optional top-level automatic caching for the growing tail | BP1 on the last L1 system block, BP2 on the last L3 system block, BP3 on the last block of user#1, BP4 via top-level automatic caching (moves with the conversation). The CachePlanner (§3.8) checks that the prefix before each explicit breakpoint is ≥ the model's `min_cacheable_tokens` (512 on current 5.x models); a breakpoint on a shorter prefix is dropped (it would silently not cache) and the slot reused. |
| OpenAI | Provider-side automatic prefix caching | Layout alone; no markers. Thresholds and reporting field **verified at onboarding** (06 §4.2). |
| Gemini | Implicit caching and/or explicit cache objects | Layout alone in v1; explicit cache objects only if verified and enabled per model (06 §4.3). |
| OpenAI-compatible | Unknown / server-specific (e.g. vLLM prefix caching) | Layout alone; savings are measured, never assumed. |

`CacheHint` objects on `ContentBlock`s (06 §3.1) express BP1–BP3 provider-neutrally; adapters translate or ignore them.

### 3.3 Cost economics (Anthropic, verified list multipliers)

Cache writes cost 1.25× base input (5-minute TTL) or 2× (1-hour TTL). Cache reads cost ~0.1× base input (0.05× on `claude-opus-5-5`, 0.025× on `claude-fable-5-1`). Break-even:
- **5-minute TTL:** 2 requests. `1.25 + 0.1 = 1.35×` vs `2×` uncached.
- **1-hour TTL:** 3 requests. `2 + 0.2 = 2.2×` vs `3×` uncached.

An agent attempt with 15 turns over a 30k-token stable prefix on `claude-opus-5-5` pays one 5m write (30k × $5) plus 14 reads (30k × $0.20 each). That is `$0.15 + $0.084 = $0.234`, against `15 × 30k × $4 = $1.80` uncached, for the prefix alone.

### 3.4 TTL policy

The deciding quantity is the **start-to-start gap between requests sharing the prefix**. TTL is measured from the start of the request that writes or reads the entry; a read refreshes it.

| Breakpoint | Default TTL | Use 1 h when… |
|---|---|---|
| BP1 (role) | 5m | The scheduler has ≥ 3 more pending/ready tasks for the same `(role, model, playbook revision)` in the org within the next hour, **and** typical gaps between them exceed 5 minutes (e.g. tasks separated by long test runs) |
| BP2 (project) | 5m | Same rule scoped to the project |
| BP3 (attempt) | 5m | Never. Turns within an attempt are seconds to minutes apart; a long tool execution (> 4 min) is followed by a fresh request whose cost is accepted |
| BP4 (tail) | 5m | Never |

Constraint: a longer-TTL entry must come before shorter-TTL entries in the prefix. The layout satisfies this naturally (BP1/BP2 may be 1h; BP3/BP4 are always 5m). The adapter rejects any configuration that violates it.

The `CachePlanner` (`aifp/llm/caching.py`, called by the gateway) records each decision in `model_usage.cache_plan` (e.g. `{"bp1":"1h","bp2":"5m","bp3":"5m","auto":"5m"}`) so TTL policy can be evaluated against observed reads.

### 3.5 Warm-up and keep-alive

- **No speculative warm-up by default.** The first real request of an attempt writes the cache; later turns read it.
- **Parallel fan-out warm-up:** when the scheduler starts N ≥ 3 tasks of the same role simultaneously, it delays N−1 of them by the first task's time-to-first-token (bounded at 5 s). The first task writes BP1 and the others read it instead of each paying a write. This is cheap and measurable.
- **Keep-alive** (re-sending the stable prefix with a minimal request shortly before expiry) is allowed only for prefixes with measured reuse and gaps between 5 and 60 minutes, and only where it is measured to be cheaper than a 1h TTL. The request shape for a provider's pre-warm must be verified against that provider's documentation. [P10]

### 3.6 Silent cache invalidators (review checklist)

Every PR touching prompt assembly runs `tests/unit/test_prefix_stability.py`, which renders the same task twice and asserts byte-identical output up to BP3. Checklist:

| Invalidator | Prevention |
|---|---|
| Timestamps, dates, UUIDs, run/attempt numbers in L1–L3 | Lint rule on templates. Such values live only in L5/L6 |
| Unsorted JSON or dict-ordering differences | Canonical JSON serializer |
| Tool array order or contents varying per task | Fixed per-role tool set, sorted (§3.1) |
| Template whitespace/newline drift | Templates rendered with a fixed Jinja2 environment (`trim_blocks`, `lstrip_blocks`, `keep_trailing_newline=False`) |
| Model switch mid-attempt | Routing per attempt (06 §6.5). Fallback rebuild is logged as `cache_rebuild` |
| Effort change mid-attempt | Effort fixed per attempt (06 §6.5) |
| Different API credential/workspace for the same project | Caches are per provider workspace. Credential selection is sticky per project |
| Image or document re-encoding | Images stored and sent as the same bytes (sha256 checked) |
| Playbook revision changes | Expected. The `prompt_sha256` change is visible in the analytics "prefix churn" metric |

### 3.7 Verification

- Every response's `cache_read_input_tokens` and `cache_creation_input_tokens` (or the provider equivalent) is stored in `model_usage`.
- **Alert:** a role whose second-and-later calls in an attempt show `cache_read_input_tokens == 0` on more than 20% of attempts over 1 hour indicates an invalidator.
- The agent monitor shows per-call cached vs uncached input, so engineers can see caching working.

### 3.8 Implementation status (P2 slice 4)

**Done:**
- `aifp/llm/caching.py`, the CachePlanner. Before the call, the gateway plans the breakpoints separately for each model in the fallback chain:
  - **Capability.** `explicit` keeps block markers, and `both` also keeps the top-level tail marker. `automatic`, `none` and `unknown` send no markers.
  - **Minimum prefix.** A breakpoint whose estimated prefix is below `min_cacheable_tokens` is dropped. The estimate uses no safety margin, so a borderline breakpoint is kept; one that does not cache costs nothing.
  - **TTL.** BP3 and the tail are always 5m. A 1h breakpoint is lowered to 5m when it would follow a 5m one.
  - **Breakpoint limit.** Extras over the model's limit are dropped from the end: the tail first, then BP3.
- `CacheHint.slot` (`bp1`/`bp2`/`bp3`) names a breakpoint. Unlabelled hints get slots by position.
- `cache_plan` is recorded per usage row, for example `{"bp1":"5m","bp3":"5m","auto":"dropped:below_min_prefix"}`. `prompt_sha256` is the role-prefix fingerprint: tools plus system through BP1, without the markers.
- The adapter rejects a 1h breakpoint after a 5m one.
- The prefix-stability test passes. It renders the same task with shuffled inputs and changed L6, and checks that the bytes up to BP2 stay identical and the BP3 hash changes. A second project shares the BP1 bytes.

**Not yet:**
- 1h TTL decisions: the scheduler's reuse rule (P3).
- Fan-out warm-up (P3).
- `prefix_tokens` from the counting endpoint (§6).
- The cache-read alert (§3.7).
- The live smoke: two calls, the second showing `cache_read_input_tokens > 0`. It needs a real key and the owner's approval.

## 4. Context layers (reference)

The six layers (L1 global/role, L2 project, L3 architecture, L4 module, L5 task, L6 recent execution), their sources and update triggers are defined in [14 §4](14_PROJECT_CONTEXT_MANAGEMENT.md#4-the-six-context-layers). This document defines **how much of each** goes into a call and **in what form**.

## 5. Context Builder [P2 basic, P3 full]

### 5.1 Interface

```python
@dataclass(frozen=True)
class ContextItem:
    layer: Literal["L1", "L2", "L3", "L4", "L5", "L6"]
    key: str                              # stable identity, e.g. "file:backend/app/orders.py", "mem:module_summary:backend/app"
    source_ref: str                       # path@commit, memory id@version, chunk id, log ref
    representation: Literal["raw", "excerpt", "summary", "pointer"]
    content: str
    tokens: int
    priority: float                       # 0..1 from retrieval scoring (14 §8) and layer rules
    content_sha256: str
    required: bool = False                # cannot be dropped (e.g. the task spec, files the task must edit)

@dataclass(frozen=True)
class BuiltContext:
    system_blocks: tuple[ContentBlock, ...]   # L1–L3 with CacheHints
    first_user_message: Message               # L4–L6
    manifest: "ContextManifest"               # §5.4
    est_input_tokens: int

class ContextBuilder(Protocol):
    async def build(self, task: TaskCtx, route: RouteDecision) -> BuiltContext: ...
```

### 5.2 Context budget

```
C_total   = min(task_type_context_cap[task_type], route.max_input_tokens − route.max_tokens − safety)
C_initial = 0.5 × C_total            # first request; the rest is headroom for tool results and turns
safety    = 2% of model max_input_tokens (min 2k)
```

Default `task_type_context_cap` (tokens; overridable in `routing_policies`):

| Task types | Cap |
|---|---|
| `classify_input`, `extract_metadata`, `triage_files`, `failure_triage` | 16k |
| `summarize_document`, `summarize_module`, `generate_docs`, `generate_devops` | 48k |
| `implement_*`, `generate_tests`, `review_code`, `integrate`, `migrate_module`, `equivalence_triage` | 96k |
| `debug_failure`, `impact_analysis`, `analyze_repository`, `research_stack` | 96k |
| `design_architecture`, `design_database`, `generate_task_graph`, `unify_spec`, `extract_requirements`, `extract_app_model`, `security_review` | 200k |

Caps are far below current 1M-token windows on purpose. Large windows are a safety margin, not a target, and every token in context is paid on every uncached turn.

### 5.3 Allocation and selection algorithm

Per-layer share of `C_initial` (soft, redistributed when a layer under-uses):

| Layer | Share | Hard ceiling | Typical representation |
|---|---|---|---|
| L1 | fixed | 6k (per-role playbook budget, audit item A-03) | raw (rendered playbook sections) |
| L2 | fixed | 2k | raw |
| L3 | 10% | 8k | summary + relevant ADR excerpts |
| L4 | 30% | — | excerpts/summaries of related modules |
| L5 | 45% | — | raw spec, raw target files/symbols, interfaces, tests |
| L6 | 15% | 8k | event digest, last failure excerpt, last diff |

```python
def assemble(candidates: list[ContextItem], budget: int) -> tuple[list[ContextItem], list[Drop]]:
    items = dedupe(candidates)                       # §5.5
    required = [c for c in items if c.required]
    if tokens(required) > budget:
        raise ContextOverflow(required)              # task too big → orchestrator splits it (08); never truncate silently
    chosen, drops = list(required), []
    remaining = budget - tokens(required)
    # layer quotas first, then global fill by value density
    for layer in ("L3", "L4", "L5", "L6"):
        quota = layer_quota(layer, budget)
        for item in sorted(layer_items(items, layer), key=lambda c: -c.priority):
            fitted = fit(item, min(quota, remaining))   # tries raw → excerpt → summary → pointer (§5.6)
            if fitted:
                chosen.append(fitted); quota -= fitted.tokens; remaining -= fitted.tokens
                if fitted.representation != item.representation:
                    drops.append(Drop(item.key, "compressed", item.representation, fitted.representation))
            else:
                drops.append(Drop(item.key, "omitted", reason="budget"))
    backfill_unused_quota(chosen, drops, remaining)   # spend leftovers on highest-density dropped items
    return order_for_cache(chosen), drops             # stable sort: layer, then key
```

Ordering inside a layer is **stable by key**, not by priority, so identical inputs give identical bytes (cache stability).

### 5.4 Context manifest (never-silent truncation)

Every `agent_execution` stores a manifest in `agent_executions.context_manifest` (jsonb, defined in 05):

```json
{
  "schema_version": 1,
  "budget": { "c_total": 96000, "c_initial": 48000, "used": 41230 },
  "layers": { "L1": 5310, "L2": 1180, "L3": 3920, "L4": 11240, "L5": 16880, "L6": 2700 },
  "items": [
    { "key": "file:backend/app/orders.py", "layer": "L5", "repr": "raw", "tokens": 2410, "ref": "backend/app/orders.py@3f9c1e2" },
    { "key": "mem:module_summary:frontend/src/cart", "layer": "L4", "repr": "summary", "tokens": 380, "ref": "project_memory/0193…@v4" }
  ],
  "drops": [
    { "key": "file:backend/app/payments.py", "action": "compressed", "from": "raw", "to": "pointer", "reason": "budget" },
    { "key": "test:tests/test_orders_e2e.py", "action": "omitted", "reason": "budget" }
  ],
  "prefix_sha256": { "bp1": "9ab1…", "bp2": "77c0…", "bp3": "e41d…" }
}
```

- The **pointer** representation always names what was left out ("`backend/app/payments.py` — 412 lines, symbols: `charge`, `refund`; read with `fs.read` if needed"). The agent can recover anything that was compressed.
- The debugging agent and failure triage read the previous attempt's manifest. "Needed context was dropped" is a first-class failure hypothesis, and attempt 2 boosts the priority of dropped items that relate to the failure.

### 5.5 Deduplication

- Items are keyed by `key` and `content_sha256`. The same file appearing via symbol search, graph expansion and test lookup is included once, at its best representation.
- If a raw file is included, its summary is dropped. If a symbol excerpt is fully contained in an included raw file, the excerpt is dropped.
- L3 decisions already quoted in L2 RULES are not repeated.
- Document chunks with near-duplicate text (MinHash similarity ≥ 0.9, computed at ingestion, 14 §6) are collapsed to one with all source refs listed.

### 5.6 Compression ladder

| Step | Representation | How produced | Typical size vs raw |
|---|---|---|---|
| 1 | `raw` | File or chunk content at the indexed commit | 100% |
| 2 | `excerpt` | Symbol spans from `code_symbols` (definition plus signature-only for siblings), or ±20 lines around relevant lines | 10–40% |
| 3 | `summary` | `code_files.summary` / `project_memory` module summary (14 §5), maintained incrementally | 2–10% |
| 4 | `pointer` | Path, size, top symbols, one-line purpose | < 1% |

`fit(item, space)` tries each step in order and returns the first that fits. Items marked `required` (files the task must edit, the task spec, failing test output) never go below `excerpt`; if they cannot fit at `excerpt`, `ContextOverflow` is raised and the orchestrator splits the task (08).

On `ContextTooLarge` from a provider (an estimate was wrong): rebuild once with `C_initial × 0.7` and estimator margin +10 pp, then fail the attempt with `failure_kind = context_overflow`.

### 5.7 In-attempt history management

The conversation inside an attempt grows with tool results. The `HistoryManager` keeps the sent history under `C_total`:

1. **Log pointers, not logs.** `exec.run` and `exec.logs` results return at most the last 200 lines **or** the failing range detected by the stack adapter's parser (stack traces, test failure blocks), plus `log_ref`. Full logs stay in object storage and `run_events`; the agent can page through them with `exec.logs(log_ref, from, to)`.
2. **Large reads are bounded.** `fs.read` returns ≤ 400 lines per call with an explicit continuation hint.
3. **Old tool-result clearing.** When the history exceeds 85% of `C_total`, tool results older than the last 6 turns are replaced by a one-line stub (`[cleared: fs.read backend/app/orders.py@3f9c1e2, 2,410 tokens — re-read if needed]`). Tool-use blocks and the model's own text are kept. This invalidates the BP4 tail cache once; BP1–BP3 are unaffected.
4. **Attempt summary checkpoint.** If after clearing the history still exceeds 85%, the attempt ends with a structured `task.report` of status `partial`, and a fresh attempt continues from the summary plus the workspace state. This counts as a continuation, not a retry, so it doesn't consume a retry slot, but it does consume task budget.
5. Provider-side compaction and context editing (Anthropic betas) are capability-flagged and **off in v1**. They may replace step 3 in P10 if evals show equal success at lower cost.

### 5.8 Implementation status (P2 basic)

**Done:** `aifp/context/builder.py`:
- `context_budget`: §5.2 caps per task type, safety 2% of the model's input window (minimum 2k).
- `assemble`, the §5.3 selection:
  - Items are deduplicated by key, keeping the best representation.
  - L1 is always included. Over 6k tokens is a playbook bug and raises.
  - Required items are lowered to `excerpt` at most, otherwise `ContextOverflow` is raised.
  - Each layer is filled within its quota through the ladder, and leftover space then upgrades the most valuable compressed or omitted items.
- `build_context`, the layout:
  - L1–L3 go into system blocks, with BP1 after L1 and BP2 after L3 (or after L2 when there is no L3).
  - L4–L6 go into the first user message, with BP3 on its last block.
  - Order is stable by `(layer, key)`.
  - The output includes the §5.4 manifest, with prefix hashes at each breakpoint.
- `memory_item` maps current `project_memory` entries to layers (14 §4).

**Since P3 slice 22:** agent attempts get code candidates from retrieval (14 §8, `aifp/agents/codecontext.py`) with generated representations:
- `raw` is the worktree file with its sha256, so `fs.apply_patch` can use it without a read;
- `excerpt` is an outline of signatures and first docstring lines, with the symbols the task names in full (the first 30 lines for files without symbols);
- `pointer` is the path, line count and top-level symbols.

Required owned files never go below `excerpt`. Neighbours in L4 start at `excerpt`. Manifests are stored in `agent_executions.context_manifest` by the task executor.

**Since P3 slice 23:**
- **The HistoryManager** (`aifp/agents/history.py`, §5.7 steps 3-4). Before every model call it checks the request against 85% of the attempt's `C_total`, using the builder's token heuristic.
  - Over that limit, tool results older than the last 6 tool turns become stubs such as `[cleared: fs.read app/orders.py, 1315 tokens; call it again if you need it]`, and an `agent.history_cleared` event is emitted. The model's text, its tool calls and results under 50 tokens are kept.
  - Still over it, the attempt ends `context_full`. The executor marks the execution `interrupted` and keeps it as the task's current execution, then continues at once with a `[wip]` commit and the 14 §12.2 digest, which says the previous run filled its context.
  - This replaces the structured `partial` report: the digest already carries the work, so no model call is spent writing one.
  - The third checkpoint in one attempt is a counted `context_overflow` failure.
- **`ContextTooLarge`** (§5.6). On the first call, the first message is rebuilt at 70% of `C_total`; later in the attempt, everything but the last two tool turns is cleared. A second refusal is a counted `context_overflow` failure.

**Not yet:**
- `summary` representations (they wait for file and module summaries, 14 §5);
- §5.5 containment and MinHash deduplication;
- the +10 pp estimator margin on the rebuild.

## 6. Token estimation [P2]

| Source | When |
|---|---|
| Provider counting endpoint (Anthropic `POST /v1/messages/count_tokens`) | Once per `(prefix_sha256, model)` for L1–L3; the result is cached in memory and in `model_usage.prefix_tokens`. Never `tiktoken` for Claude. |
| Calibrated heuristic | Volatile parts (L4–L6, tool results). `tokens ≈ chars / r_family × (1 + margin)`. Initial `r_family = 3.5` chars/token. Recalibrated nightly per model family from `model_usage` (actual input tokens vs request characters, trimmed mean). |
| Margin | **15%** by default, 25% for providers with `token_counting = "heuristic"` and no calibration data yet. |
| Reported usage | Always authoritative for settlement (§7.4). |

Images and PDFs use the provider's published per-image or per-page formula where verified, otherwise a conservative constant per item (configurable) plus margin.

## 7. Token Budget Manager [P2 unit, P3 run-level]

### 7.1 Scope hierarchy

```
organization (monthly period)
  └─ project (lifetime, or monthly when configured)
       └─ execution_run
            └─ execution_task
                 └─ agent_execution (attempt)
```

Each scope can have a `budgets` row (05) with `limit_usd`, `limit_tokens`, `policy ∈ {stop, pause_for_approval, downgrade_tier}`, `warn_threshold_pct` (default 80) and running counters (`reserved_usd`, `spent_usd`, `reserved_tokens`, `spent_tokens`). Missing rows inherit defaults (00 §3.5):

| Scope | Default limit | Default policy |
|---|---|---|
| organization | none unless set by an org admin | `stop` |
| project | USD 25 | `pause_for_approval` |
| run | none (bounded by project) | inherits project |
| task | 400k tokens (input + output, all attempts) | `stop` for that task (task → `blocked`) |
| attempt | `max_tool_turns = 40` + task remaining | — |
| retry budget | ≤ 30% of task budget across attempts ≥ 2 | §7.5 |

### 7.2 Configurable limits (exposed in project settings and admin)

`max_tokens_per_task`, `max_tokens_per_agent_role` (per run), `max_tokens_per_project`, `max_project_budget_usd`, `max_retry_budget_pct`, `max_llm_calls_per_run` (default 3,000), `max_tool_turns_per_attempt` (default 40), `budget_policy`, `warn_threshold_pct`.

Project settings today (13 §2.5): `max_llm_calls_per_run` (§7.7a), and `max_tokens_per_task` and `max_tokens_per_agent_role` (§7.7b). The project's USD limit, policy and warning threshold are set through the budgets API (§7.6a), and the retry share is the budget row's `max_retry_budget_pct`.

### 7.3 Reservation

Before every model call, `BudgetManager.reserve()` runs inside one database transaction:

```
reserve_usd    = est_input_uncached × p_in + est_cache_read × p_cache_read + est_cache_write × p_cache_write
               + max_tokens × p_out                       # upper bound on output
reserve_tokens = est_input_total + max_tokens

BEGIN;
  SELECT … FROM budgets WHERE scope IN (chain) ORDER BY scope_level FOR UPDATE;   -- fixed lock order, no deadlocks
  for each scope: available = limit − spent − reserved
  if all scopes have reserve ≤ available:
       UPDATE budgets SET reserved_usd += reserve_usd, reserved_tokens += reserve_tokens …;
       INSERT cost_records(kind='reservation', amount_usd=reserve_usd, expires_at=now()+15 min, …);
  else apply policy of the *innermost* exhausted scope (§7.6)
COMMIT;
```

`est_cache_read` uses the attempt's own prefix tokens after the first call (BP1–BP3 known), or the project's recent cache-read share for the first call, defaulting to 0. An over-estimate is safe; it only reserves more.

### 7.4 Settlement

`BudgetManager.settle(reservation_id, usage)` computes the actual cost (06 §8.2). In one transaction it moves `reserved → spent` with actual values on every scope in the chain, inserts `cost_records(kind='settlement')`, and links them to `model_usage`. Failed transport attempts are settled with whatever usage the provider reports; when none is reported, they are settled at zero tokens with `usage_source = 'unknown'` and flagged.

**Crash safety:** reservations carry `expires_at`. A reaper job (every minute) closes expired reservations. Since P8 slice 8 (E8.4), a call that recorded its `model_usage` rows before its worker died is **settled** with exactly their cost and tokens: the money was spent, so the budgets count it, and any warning it crosses reaches the project. The settlement's note says the reaper made it. A reservation whose call recorded nothing is released (`kind='release'`) and any rows marked `settlement_missing`. A reservation is closed once (unique index), so a stalled call that settles after the reaper is refused rather than counted twice. A worker crash therefore never leaks budget permanently, nor leaves recorded spend uncounted. A crash in the moment between the provider answering and the usage row being written still loses that one call's record.

Settlement and reservation updates write `budget.*` events. Warnings are emitted once per threshold crossing (80%, 90%, 100%) per scope.

### 7.5 Retry budget

For a task with budget `B_task`:
- `spent_first_attempt` = spend of attempt 1; `spent_retries` = spend of attempts ≥ 2.
- Before reserving for any call in attempt ≥ 2: require `spent_retries + reserve ≤ max_retry_budget_pct × B_task` (default 30%).
- If violated, the call is denied with `BudgetDenied(scope="retry")`. The task becomes `blocked` with reason `retry_budget_exhausted`, regardless of the project policy. Retries are the most common source of runaway cost.

### 7.6 Policies on exhaustion

| Policy | Effect |
|---|---|
| `stop` | `BudgetDenied`. The current attempt ends `failed` (`failure_kind = budget`). At project/run scope, the run becomes `budget_exhausted` and no new tasks are scheduled. In-flight attempts finish their current call (already reserved) and then stop. |
| `pause_for_approval` | An `approvals` row (`kind = budget_overrun`) is created with the current spend, the estimate to completion (§11.4) and a proposed increase. The run becomes `waiting_approval`, tasks needing budget become `waiting`, and the user is notified. Approve → limit raised (audit-logged) → run resumes. Reject → `budget_exhausted`. |
| `downgrade_tier` | The router re-selects one tier down for `downgradable` task types (06 §6.8). Non-downgradable tasks fall back to `pause_for_approval`. Each downgrade is recorded and shown in the agent monitor. |

This implements acceptance scenario **AS-08** and test suite **TS-O**.

### 7.6a Implementation status (P2 slice 3)

`platform/backend/aifp/llm/budget.py` implements §7.1 (organization monthly, project lifetime and task chains, created on first use with the defaults), §7.3 reserve, §7.4 settle and release plus the one-minute reaper, the §7.5 retry budget (`scope = retry`), the §7.6 policy of the innermost exhausted scope (carried by `BudgetDenied.policy`), and `budget.warning` / `budget.exhausted` events once per crossing.

Notes:
- **Estimate.** The reservation estimate is the router's 06 §8.2 upper bound: heuristic input (§6) plus `max_tokens` output, with no assumed cache-read share yet.
- **Concurrency.** Fifty concurrent reservations never exceed a limit, and twenty concurrent gateway calls overspend by at most one in-flight reservation (P2 exit 3); both are tested against PostgreSQL.
- **Exhausted budgets.** Once spend reaches the limit, further reservations are refused, even for an estimate of zero.
- **Raising a limit.** It lifts `exhausted_at` and re-arms warnings from the level the spend is now at. A limit below what is already spent is refused (`422`).
- **Not yet:**
  - run budgets (they arrived in P3 slice 17: `/execute` `budget_usd` creates one under the project's, with its policy; the `pause_for_approval` approvals arrived in slice 14, §7.6b);
  - the per-role and per-run limits of §7.2 (`max_llm_calls_per_run` arrived in P3 slice 15, §7.7a; `max_tokens_per_task` and `max_tokens_per_agent_role` in slice 24, §7.7b);
  - a cache-read share in the estimate.

### 7.6b Implementation status (P3 slice 14): budgets during a run

`platform/backend/aifp/orchestrator/budgets.py` applies §7.6 to runs. The `budget_overrun` approval is in `approvals.py` (08 §A12), with the API in 13 §2.13.

- **A refused attempt.** The gateway's `BudgetDenied` reaches the orchestrator with its policy, scope and budget. The attempt ends `budget_denied`:
  - **task budget** (400k tokens): the task is `blocked` with `task_budget_exhausted`;
  - **retry budget** (§7.5): `blocked` with `retry_budget_exhausted`, whatever the project policy;
  - **project budget, policy `pause_for_approval`** (or `downgrade_tier` when no cheaper tier fits, 06 §6.8): one `budget_overrun` approval per run. The run is `waiting_approval` and the task `waiting` for it. The attempt is not counted;
  - **policy `stop`, or the organization budget** (only its owner can raise it): the run is `budget_exhausted` and the task `ready` again. The attempt is not counted.
- **Before spending.** The tick checks the run's organization, project and run budgets before it queues the planner and before it dispatches. A used-up budget (spend at the limit) suspends the run in the same way, so nothing new starts. Running attempts finish their current call and are refused at their next reservation.
- **Planner and triage.** When the gateway refuses them, the run is suspended in the same way. Planning starts again after the approval or resume, and a refused triage round is given back and requested again.
- **The approval** shows:
  - the budget, its spend and reservations;
  - the run's spend and the tasks done and left;
  - an estimate to completion: the run's spend plus its average spend per completed task times the tasks left (§11.4, without the history-based ranges);
  - a suggested increase: the shortfall of that estimate, at least 20% of the limit and USD 5, rounded up to a dollar.
- **Deciding.** Approving takes `increase_usd`. The limit is raised (audited as `budget.update`), the run continues and its waiting tasks are ready. A rejection, or expiry after 7 days, leaves the run `budget_exhausted`.
- **Starting and resuming.**
  - Starting a run is `402 budget_exhausted` when a used-up budget has no approval path. With an approval path the run starts and asks.
  - Resuming a `budget_exhausted` run is `402` until the budget is raised.
- **Events.** `budget.exhausted` from the orchestrator names the scope, the policy and the approval. Settlement's warnings and its 100% crossing now also carry `scope_type` and `scope_id` (13 §3.3).
- **Run budgets** (P3 slice 17). A run started with `budget_usd` has its own row between the project and its tasks. It counts in every check above at scope `run`, and an approval raises it.
- **Not yet:**
  - the per-role limits of §7.2 (they arrived in P3 slice 24, §7.7b);
  - history-based estimate ranges;
  - notifying maintainers outside the event stream.

### 7.7 Infinite-loop prevention

| Guard | Default | Action |
|---|---|---|
| Tool turns per attempt | 40 | Attempt ends `failed` (`turn_limit`) |
| Identical tool call (same tool + canonical args hash) | 3 times in one attempt | Attempt aborted (`repetition`) |
| No-progress turns (no workspace change, no new file read, no new tool result content) | 8 consecutive | Attempt aborted (`no_progress`) |
| Attempts per task | 3 | Task `failed`/`blocked` |
| Same error fingerprint on consecutive attempts | 2 | Task `blocked` / `needs_human_input` (stagnation) |
| Debug cycles per failing gate | 3 | Gate stays `fail`; task `blocked` |
| LLM calls per run | 3,000 | Run `paused` with reason `call_limit` |
| Run wall-clock | 8 h | Cancellation path; run `failed` / `wall_clock_exceeded` (08 §A9) |

Error fingerprints are computed by the stack adapter (08): normalized error type plus top non-library frame plus failing test id, with volatile tokens (addresses, temp paths, timestamps) removed.

### 7.7a Implementation status (P3 slice 15)

In-attempt guards are in `platform/backend/aifp/agents/guards.py`. The run's call limit is in `aifp/orchestrator/guards.py`.

- **Repetition.** The same tool with the same canonical arguments a third time, while nothing was written in between, ends the attempt before that call runs.
  - A successful write starts the count afresh, so reading a file again or re-running the tests after an edit is not a loop.
  - The control tools (`task.report`, `task.request_change`, `human.ask`) have their own limits.
- **No progress.** Eight tool turns in a row that write nothing and return nothing not already seen in the attempt. Fields that change on every call (`exec_ref`, `duration_ms`) do not make a result new.
- **In-attempt stagnation** (04 §7.3). The same failing `exec.run` three times: a non-zero exit or a timeout, compared by the command and a fingerprint of its output.
- **Attempt wall clock** (08 §A9). 45 minutes, checked before each model call: `attempt_timeout`.
- **Counted.** These four end the attempt as a counted failure (04 §12), so the task retries or, on the same fingerprint twice, is blocked for stagnation.
- **Calls per run.**
  - **Counting.** The worker's gateway counts every model call made for a run (agents, planner, triage) in `execution_runs.llm_calls`. It does so in the transaction that reserves the call's budget, so a refused call is not counted.
  - **The limit.** It is the project setting `max_llm_calls_per_run` (default 3,000). The call over it is refused. The run is `paused` with `paused_reason = call_limit`, and the refused attempt returns to `ready` uncounted. A refused planner starts again after the resume, and a refused triage round is given back.
  - **The tick** also checks the limit before it plans or dispatches.
  - **Resuming** is `409` until the limit is raised.
- **Run wall clock.** It stays as 08 §A9 describes, a failure with `wall_clock_exceeded` (the table above was aligned with it).
- **Since P3 slice 24** (§7.7b): the per-role and per-task token limits of §7.2 and the 2-hour task total of 08 §A9.

### 7.7b Implementation status (P3 slice 24): token limits per task and per role, and the task total

The role limit is in `platform/backend/aifp/orchestrator/guards.py`, beside the call limit. The task total is in `aifp/orchestrator/tasktime.py`.

- **Tokens per task.** The project setting `max_tokens_per_task` (default 400,000) is the token limit of a task's budget row when the row is created, at the task's first model call. A task that already called a model keeps the limit it started with.
- **Tokens per agent role.**
  - **The setting.** `max_tokens_per_agent_role` maps the roles that run tasks to a token limit per run, for example `{"debugging": 500000}`. Roles not listed have no limit, which is the default. A PATCH replaces the whole map; `{}` removes every limit.
  - **Counting.** A role's tokens in a run are what its tasks' budgets have spent and reserved (input plus output, every attempt). A call counts from its reservation and is corrected at settlement. Planner and triage calls have no task and are not counted.
  - **The check.** The gateway runs a reserve guard after the call's reservation, in the same transaction. When the role's tokens with this call are over its limit, the call is refused (`RoleTokenLimitReached`) and the reservation and the call count roll back. Every reservation in a project locks the project's budget row first, so concurrent calls are checked one after another and a role never goes over its limit.
  - **Refused.** The run is `paused` with `paused_reason = role_token_limit`, and `summary.paused_limit` names the role, its limit and the tokens the refused call needed. The attempt returns to `ready` uncounted, as at the call limit. Running attempts of other roles finish.
  - **The tick** holds back ready tasks of a role whose tokens are used up. When one of them is ready, nothing starts and the run pauses the same way.
  - **Resuming** is `409` until the role's limit is at least what the refused call needed.
- **The task total** (08 §A9, `execution_tasks.timeout_s`, 2 hours). It is the summed wall clock of the task's executions. Time between attempts (backoff, questions, approvals, pauses) does not count.
  - An attempt is given the time the task has left. Its loop guard stops it before the model call that would start past it (`task_timeout`).
  - A task with no time left fails when its attempt is claimed, before any execution starts.
  - A failure that would retry the task fails it instead, and the attempt's own error stays in `last_error.last_attempt`.
  - `task_timeout` is terminal: the task is `failed`, and triage may take it over (04 §10.5).
  - A manual retry gives the task at least one attempt's 45 minutes beyond the time it used. A re-planned change gives it a fresh 2 hours.
- **Not yet:** `max_tool_turns_per_attempt` as a setting (the runtime's 40 turns), `max_tokens_per_project` (the project budget has a USD limit only), and per-run limits for planner and triage calls beyond the call limit.

## 8. Patch-based editing [P3]

### 8.1 `fs.apply_patch` input

```json
{
  "path": "backend/app/orders.py",
  "expected_sha256": "3f9c1e2…",
  "edits": [
    { "search": "def create_order(payload: OrderIn) -> Order:\n    total = sum(i.price for i in payload.items)\n",
      "replace": "def create_order(payload: OrderIn) -> Order:\n    total = sum(i.price * i.quantity for i in payload.items)\n" }
  ],
  "rewrite_reason": null
}
```

Alternative form for multi-hunk changes: `{ "path": …, "expected_sha256": …, "unified_diff": "@@ -40,7 +40,7 @@ …" }`.

### 8.2 Application rules

1. **Optimistic concurrency:** `expected_sha256` must match the file's current content hash (as returned by the agent's last `fs.read`). On mismatch, the tool returns `stale_file` with a fresh excerpt.
2. **Exact match:** each `search` must occur exactly once (or exactly `occurrence` times). There is no fuzzy auto-apply. On no match, the tool returns the 3 closest candidate regions (line numbers and a diff preview) so the model can correct the search text cheaply.
3. **Whitespace tolerance:** a match ignoring trailing whitespace and line-ending differences is accepted only if it is unique. The result is flagged `normalized_match` in the tool result.
4. **Lease check:** the path must be within the task's write lease (enforced by the ToolGateway/WorkspaceService, 04/08).
5. **Post-apply validation** (synchronous, cheap): a tree-sitter parse of the new content. If the number of `ERROR` nodes increases, the edit is **rejected** and the parse error location returned. Formatters and linters run at task-gate time in the sandbox, not per edit.
6. **Diff recording:** each successful patch is recorded as a tool result with `+n/−m` line counts. The task's full diff (`git diff` of the task commit) is stored as a `task_artifacts` row of type `diff`.

### 8.3 New files and rewrites

- `fs.write_new` is allowed only for paths that do not exist. On an existing path it returns `exists` and directs the model to `fs.apply_patch`.
- **Whole-file replacement** through `fs.apply_patch` (a single edit whose `search` covers the entire file) is allowed without justification for files ≤ 200 lines. For larger files, `rewrite_reason` is required. Rewrites changing > 50% of a > 200-line file are counted in the `rewrite_ratio` metric and flagged in code review.
- Structural edits (rename symbol across files, add import, insert method) may later be expressed as an `ast_edits` variant of `fs.apply_patch` using tree-sitter queries. [Later]

### 8.4a Implementation status (P3 slice 2)

**Done:** `aifp/workspace/files.py`:
- the optimistic `expected_sha256`;
- exact matching with `occurrence`;
- a unique whitespace- and line-ending-normalised match, flagged `normalized_match`;
- the three closest candidates on `no_match`;
- `ambiguous_match` with line numbers;
- `rewrite_reason` required to replace all of a file over 200 lines;
- `+n/−m` counts;
- atomic per-file writes;
- `fs.write_new` only for paths that don't exist.

**Not yet:**
- **Syntax check.** It covers Python (`ast`) and JSON only: an edit is rejected when a file that parsed before no longer parses. The tree-sitter check for other languages comes later.
- **Unified-diff input** is not supported yet.
- **Diff artifact.** The task's diff stored as a `task_artifacts` row comes with the task executor.

### 8.4 Why it matters

Output tokens are the most expensive tokens (5× input on all seeded Claude models). A 3-line change to a 600-line file costs ~100 output tokens as a patch (search + replace text) versus ~6,000 as a rewrite. Patches also make review diffs small and reduce accidental regressions.

## 9. Output-token hygiene

- `max_tokens` per task type comes from the routing table (06 §6.4). It is a ceiling, never a target.
- `task.report` schemas (04) are compact: enumerated statuses, file lists, short `summary` (≤ 120 words), and links instead of restated content. Reports never echo file contents or test logs.
- Playbook rules (L1) instruct: no preamble, no restating the task, no narration of tool calls, code changes only through tools.
- Effort is lowered for simple task types (06 §6.4). On current Claude models, lower effort means fewer and more consolidated tool calls and less output.
- Streaming is used for long outputs; partial outputs are not re-requested in full after a `max_tokens` stop. Instead, a continuation turn is sent.

## 10. Batch API for offline work [P4]

Message Batches (Anthropic) give **50% off all tokens including cache reads and writes**. Results arrive asynchronously and in any order; they are keyed by `custom_id`.

| Workload | Batch? |
|---|---|
| Module/file summaries after initial indexing (14 §5) | Yes |
| Document summaries and metadata extraction for large uploads | Yes, when the user is not waiting on the result (the analyze run continues with other tasks) |
| Routing calibration and golden-task evals (single-shot task types) | Yes (06 §10) |
| Agent loops, interactive tasks, anything on the run's critical path | No |

Implementation: a `batch_llm` job type collects requests up to a size/time threshold (default 200 requests or 2 minutes), submits a batch, and polls until it ends. Each result is settled individually against its reservation. Reservations for batch requests are made at the **discounted** rate with a 24-hour `expires_at`. If a run becomes blocked waiting on a batch item, the orchestrator may cancel that item and re-issue it live; the cost delta is recorded.

## 11. Usage analytics [P2 ledger, P4 dashboards]

### 11.1 Data flow

`model_usage` (one row per transport call) → `cost_records` (ledger: reservation / settlement / release / adjustment) → **`token_usage` rollups**, refreshed incrementally every minute by a watermark job (`max(model_usage.id)` processed). Rollup grain: `(organization_id, project_id, run_id, agent_role, model_config_id, day)`.

### 11.2 Metrics and formulas

| Metric (master prompt §7H) | Formula / source |
|---|---|
| Input tokens | `Σ input_tokens` (uncached) — shown alongside total input `Σ(input + cache_read + cache_write)` |
| Output tokens | `Σ output_tokens` |
| Cached input tokens | `Σ cache_read_input_tokens`; writes shown separately (`Σ cache_write_input_tokens`) |
| Model cost | `Σ cost_usd` grouped by `model_config_id` |
| Agent cost | `Σ cost_usd` grouped by `agent_role` (and by `agent_execution_id` for drill-down) |
| Task cost | `Σ cost_usd` over the task's agent executions (all attempts), split into first-attempt and retry cost |
| Project cost | `Σ cost_usd` for the project, incl. ingestion, indexing and batch jobs |
| Cache hit ratio | Token-weighted: `Σ cache_read / Σ(input + cache_read + cache_write)`. Also request hit rate (§2) |
| Cache savings (USD) | `Σ cache_read × (p_in − p_cache_read) − Σ cache_write_5m × (p_cw5 − p_in) − Σ cache_write_1h × (p_cw1h − p_in)` |
| Failed request cost | `Σ cost_usd where status ≠ success` + cost of attempts whose `agent_execution` ended `failed` (reported separately) |
| Cost per completed feature | For each requirement of kind `feature` with `impl_status = implemented`: `Σ` cost of tasks linked via `requirement_links`, splitting a task's cost equally across the requirements it is linked to; plus a pro-rata share of shared tasks (architecture, integration) by linked-task count. Reported as mean and p90 |
| Retry cost share | `Σ cost(attempt_no ≥ 2) / Σ cost` |
| Estimate accuracy | Per call: `cost_usd / estimated_cost_usd`. Per run: `actual / plan_estimate` (§11.4) |
| Prefix churn | Distinct `prompt_sha256` per role per day (playbook or rendering changes) |
| Budget remaining | `limit − spent − reserved` per scope |

### 11.3 Dashboards (UI §12.G of the master prompt) [P4 basic, P9 full]

- **Project cost dashboard:** totals (input, output, cached, cost), cost by agent, by model, by task (sortable), trend per day, cache effectiveness (ratio and savings), budget gauge per scope, failed request cost, cost per completed feature, estimated vs actual.
- **Agent monitor columns** (per agent execution): model, tier, effort, tokens in/cached/out, cost, retries, route reason codes, downgrade flags.
- **Org admin:** spend by project and provider, pricing status warnings (unverified/stale models), cache hit ratio by role, top-10 most expensive tasks.

All figures come from the ledger. The UI never computes cost from token counts itself.

### 11.4 Estimated vs actual

- **Plan-time estimate** (shown before the user starts a build/migrate run and in the `pause_for_approval` dialog):
  `Σ_tasks [ (ctx_est × (1 − ĉ) × p_in + ctx_est × ĉ × p_cache_read) × T̂ + out_est × p_out × T̂ ] × Â`
  where `ctx_est` is the task type's typical initial context, `ĉ` the expected cache share (from project or org history, default 0.5 for agent loops), `T̂` the expected turns per attempt for the task type, `out_est` the expected output per turn and `Â` the expected attempts (default 1.3). All defaults are learned from history per task type. The UI shows a **range** (p25–p75 of the historical distribution), not a single number.
- **Remaining-to-completion estimate** updates after each task completes: actual spend + estimate for remaining tasks.
- Accuracy is tracked as a KPI (§2).

### 11.5 Implementation status (P2 slice 4)

**Done:**
- **Rollup.** `aifp/analytics/rollup.py` runs as a worker maintenance task every 60 s, one worker at a time. It reads new `model_usage` rows past the watermark in `maintenance_watermarks`, plus a 5-minute overlap that catches rows committed late. It then recomputes every touched group and upserts it, so the job is idempotent.
  - `agent_role` comes from `model_usage.metadata.agent_role`.
  - `tier` is the highest tier in the group.
  - Days are UTC.
- **Project reports.** `GET /projects/{id}/usage` and `/cost` read `model_usage` live (13 §2.21).
- **Organization report.** `GET /orgs/{id}/usage` reads the rollups.
- **Cache savings.** They use each model's base list rates and the §11.2 formula, including the cache-write premium. A model without input prices, or a self-hosted one, contributes none.
- **UI.** An "AI usage" card on the project page.

**Not yet:** cost per completed feature, retry cost share, estimate accuracy and prefix churn views (they need runs and tasks, P3/P4), the estimator calibration job (§6), and the dashboards (§11.3, P4/P9).

## 12. Phase plan

| Phase | Deliverables |
|---|---|
| P2 | Canonical layout, `CacheHint`, Anthropic breakpoints and TTL policy, prefix-stability test, token estimator + calibration job, Budget Manager (reserve/settle/reaper), policies, ledger and `token_usage` rollups |
| P3 | Context Builder with allocation, ladder and manifest; HistoryManager; loop guards; `fs.apply_patch` and `fs.write_new` semantics |
| P4 | Batch job type; project cost dashboard; plan-time estimates; KPI baseline |
| P9 | Full cost dashboards and admin views |
| P10 | TTL-policy tuning from observed reads; keep-alive (if measured beneficial); provider compaction/context editing evaluation; `ast_edits` |

---
**Related:** [06 AI Model Strategy](06_AI_MODEL_STRATEGY.md) · [14 Project Context Management](14_PROJECT_CONTEXT_MANAGEMENT.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [11 Testing](11_TESTING_STRATEGY.md)
