# 03 — System Architecture

> **Status:** Approved baseline for Phase 0–1 · **Owner:** Principal Architect · **Last updated:** 2026-11-03
> **Canonical document.** Entity names, enums, service names and ADR numbers defined here are the contract every other `docs/AI_FACTORY/*` file uses. Change them here first.

---

## 1. Context

The repository today contains the open-source **`ai-factory` CLI** (npm package, v2.21.0, TypeScript, MIT, upstream `github.com/lee-to/ai-factory`). It installs prompt "skills" and subagent definitions into third-party coding agents (Claude Code, Codex, Cursor, …). It has **no** server, database, web UI, LLM SDK, sandbox or orchestration runtime — the host coding agent supplies all of those. See [01_EXISTING_SYSTEM_AUDIT.md](01_EXISTING_SYSTEM_AUDIT.md).

**AI Factory Platform** (this architecture) is a new, server-hosted product built **alongside** the CLI in the same repository. It turns prompts, documents and repositories into tested, runnable applications using its own multi-agent runtime, its own LLM gateway and isolated execution sandboxes. It reuses the CLI's playbooks, gate contract, loop policy and security scanner as content and specifications, not as runtime code.

## 2. Architectural principles

1. **Deterministic orchestration, probabilistic workers.** Scheduling, state, budgets, file ownership and gates are plain code backed by PostgreSQL. LLMs make decisions only inside bounded agent steps.
2. **One stateful dependency in v1.** PostgreSQL is the system of record, job queue, event log and vector store. Redis, Temporal, Kafka, Kubernetes are deferred until a measured need (ADR-003, ADR-004).
3. **Untrusted by default.** Uploaded files, cloned repositories and generated code are untrusted. They are parsed in workers and executed only inside sandboxes. Sandboxes never see platform secrets or LLM credentials (ADR-005, ADR-013).
4. **Git is the workspace ledger.** Every project workspace is a git repository. Original sources are an immutable baseline commit; every agent change is a commit; checkpoints are refs. Diffs, rollback and comparisons come from git (ADR-008).
5. **Evidence over claims.** A task, gate or test is "passed" only when a recorded command exit code / structured result says so. No status is ever synthesized by the UI or an LLM.
6. **Pay for tokens once.** Stable prompt prefixes, layered context, retrieval instead of whole-repo prompts, patch-based edits, and tiered model routing are architectural features, not tuning (see 06, 07).
7. **Adapters at the edges.** LLM providers, technology stacks, storage backends and tools are adapters behind small interfaces. The orchestrator never contains stack-specific or provider-specific logic.
8. **Boring, replaceable tech.** Prefer well-known libraries; avoid frameworks that own the control flow unless they remove real code.

## 3. Architecture Decision Records (summary)

| ADR | Decision | Rationale | Revisit when |
|---|---|---|---|
| ADR-001 | Build the platform in a new top-level `platform/` workspace in this repo. Leave the CLI (`src/`, `skills/`, `subagents/`, `bin/`) unchanged. The only shared-file change is `"platform/**"` in the root `package.json` `knip.ignore` list, without which the CLI's repo-wide dead-code lint reports platform files. Platform CI's `cli-guard` job keeps the CLI build and lint green. | The prompt requires working in the existing repo. Isolation keeps upstream merges conflict-free. | The CLI is forked away from upstream. |
| ADR-002 | Backend: **Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2**. Frontend: **React + TypeScript + Vite**, TanStack Query, Tailwind + shadcn/ui, Monaco, react-resizable-panels. | FastAPI is the recommended stack. Python has the strongest ecosystem for document parsing, tree-sitter indexing and LLM SDKs. Existing TS code is CLI-specific and reused via subprocess/content, not imports. | — |
| ADR-003 | **PostgreSQL 16 + pgvector** is the only stateful service in v1: data, job queue (`FOR UPDATE SKIP LOCKED`), event fan-out (`LISTEN/NOTIFY` + `run_events` table), embeddings. Redis is deferred. | Minimises infrastructure cost and failure modes. | Queue throughput > ~200 jobs/s or SSE fan-out > ~2k concurrent clients. |
| ADR-004 | **Custom durable orchestrator** (task DAG in Postgres, leases + heartbeats, idempotent attempts) instead of Temporal / LangGraph / Celery canvas. | Orchestration is tightly coupled to file ownership, budgets, approvals and gates; a framework would still need all of that custom code. | > 500 concurrent runs or multi-region workers. |
| ADR-005 | **Docker sandboxes** managed by a dedicated `sandbox-runner` service, the *only* component with Docker API access. Production uses the gVisor `runsc` runtime on a separate sandbox host. Network `none` by default, with an allowlisted egress proxy for package registries. | Strong-enough isolation at low cost; clean path to Kubernetes + gVisor/Kata later. | Multi-tenant scale beyond a few sandbox hosts. |
| ADR-006 | **`preview-gateway`**: a small Node.js (TypeScript) reverse proxy serving `https://{preview_id}.{PREVIEW_DOMAIN}` with signed, short-lived preview tokens. `PREVIEW_DOMAIN` is a **separate registrable domain** from the app. | WebSocket/HMR proxying is first-class in Node. A separate domain prevents generated apps from reading platform cookies. | — |
| ADR-007 | **Thin native LLM provider adapters** (Anthropic, OpenAI, Google Gemini, OpenAI-compatible — covers Ollama, vLLM, OpenRouter, Together, Groq) behind one `LLMProvider` interface. No LiteLLM in the core path. | Exact control of provider-specific prompt caching, usage fields, structured output and error semantics, which cost accounting depends on. | — |
| ADR-008 | **Workspace = git repo per project** on a workspace volume. Baseline commit for imported sources, run branch per execution run, git worktree per parallel task, merge at integration checkpoints, checkpoints = annotated tags. | Free diffs, history, rollback and safe parallel edits. Mirrors the CLI's `implement-coordinator` worktree model. | — |
| ADR-009 | **Code index** with tree-sitter (symbols, imports, routes) plus Postgres full-text search. Embeddings via pgvector are optional per project, incremental by content hash. | Cheap, deterministic retrieval first; semantic retrieval only where it adds recall. | — |
| ADR-010 | **Document ingestion** with permissive-licence parsers: `pypdf` + `pdfplumber` (PDF), `python-docx`, `openpyxl`, stdlib CSV/JSON, `PyYAML`, `openapi-spec-validator`, optional Tesseract OCR. Images and screenshots go to vision-capable models. **PyMuPDF is excluded** (AGPL). | Licence safety for a hosted product. | — |
| ADR-011 | Real-time updates: **SSE** for run/agent/log events (resumable with `Last-Event-ID`). **WebSocket** only for the interactive terminal. | SSE is simpler, proxy-friendly and auto-reconnecting. | — |
| ADR-012 | Auth: email + password (argon2id), server-side sessions in an HttpOnly, Secure, SameSite=Lax cookie, CSRF double-submit token, hashed personal API tokens. OIDC SSO in a later phase. | Simplest secure browser auth; no JWT revocation problem. | Enterprise SSO demand (Phase 9+). |
| ADR-013 | **LLM calls run in the control plane, never in sandboxes.** Provider keys are envelope-encrypted: a per-secret AES-256-GCM data key, wrapped with an RSA-3072 (OAEP) master key pair. `api` holds only the public key, so it can seal but never unseal. `worker` holds the private key (env in v1, KMS later) and unseals only at call time (09). | Generated or untrusted code can never exfiltrate credentials. A compromised `api` cannot read stored keys. | — |
| ADR-014 | Object storage via an `ObjectStore` interface: local filesystem in dev; S3-compatible (MinIO self-hosted, S3, R2) in prod. Uploads, exports, logs and archived workspaces go there. | Low cost, portable. | — |
| ADR-015 | Generated projects keep a **CLI-compatible `.ai-factory/` context folder** (DESCRIPTION.md, ARCHITECTURE.md, ROADMAP.md, RULES.md, plans/). The database is authoritative; `.ai-factory/` is a projection written to the workspace. | Exported apps can be continued in Claude Code/Codex with the existing `/aif-*` skills. This is unique reuse value. | — |
| ADR-016 | *Proposed* ([adr/0016](adr/0016-claude-code-runtime-and-handoff.md)): customers never connect Claude **subscription** logins to the hosted platform. Claude Code / the Agent SDK may become an optional agent runtime, paid with the org's own API key through our gateway (keys stay outside sandboxes). Customers can continue a project in **their own** Claude Code via the ADR-015 hand-off. | Anthropic does not allow third-party products to offer claude.ai login without prior approval; the gateway/proxy pattern is documented and supported. | Decide before P3; reopen if Anthropic approves subscription login for this product. |

## 4. System context

```
        ┌──────────────┐          ┌───────────────────────────┐
        │ Platform user│─HTTPS──▶ │      AI Factory Platform    │──HTTPS──▶ LLM providers
        │ (browser)    │◀─SSE/WS─ │ (web, api, worker, sandbox, │            (Anthropic, OpenAI,
        └──────────────┘          │  preview-gateway, postgres) │             Gemini, Ollama/compatible)
               │                  └───────────────────────────┘
               │ opens preview            │            │
               ▼                          │            └──HTTPS (allowlisted)──▶ Package registries
     https://{id}.PREVIEW_DOMAIN          │                                        (npm, PyPI, Packagist, NuGet, Maven)
                                          └──HTTPS (validated)──▶ Git hosts (GitHub, GitLab, Bitbucket)
```

## 5. Containers (runtime services)

```
                         ┌────────────────────────── control plane ─────────────────────────────┐
 Browser ──HTTPS──▶ [web: static SPA]                                                            │
    │                    │                                                                       │
    └────HTTPS/SSE/WS──▶ [api: FastAPI] ──SQL──▶ [postgres+pgvector] ◀──SQL── [worker × N]        │
                         │   │                         ▲  LISTEN/NOTIFY          │  │  │           │
                         │   └──▶ [object store] ◀─────┼─────────────────────────┘  │  │           │
                         │                             │                            │  └─HTTPS──▶ LLM providers
                         └────────────── internal mTLS/HMAC ───────────────┐        │              │
                                                                           ▼        ▼              │
                         ┌──────────────── sandbox host ──────────────────────────────────────┐   │
 Browser ──HTTPS──▶ [preview-gateway] ──internal net──▶ [sandbox containers (gVisor)] ◀── [sandbox-runner] │
                         └────────────────────────────────────────────────────────────────────┘
```

| Service | Tech | Responsibilities | Holds secrets? | Scales |
|---|---|---|---|---|
| `web` | React + TS SPA, served by nginx (prod) / Vite (dev) | All UI. No business logic beyond presentation. | No | CDN / static |
| `api` | FastAPI (uvicorn) | Auth, RBAC, REST `/api/v1`, uploads (streamed to object store), SSE event streams, terminal WS relay, read models, admin. Enqueues jobs; never runs agents. | DB creds, session secret, master *public* key, preview signing key | Stateless, horizontal |
| `worker` | Python process, same codebase as `api` | Job claim loop; **orchestrator** scheduler; **agent runtime**; LLM gateway (router, budgets, adapters); ingestion; indexing; repository import; export packaging. | DB creds, master *private* key | Horizontal (N processes × M async slots) |
| `sandbox-runner` | FastAPI internal service + Docker SDK | Create/start/stop/destroy sandboxes, exec commands with limits, stream logs, port registration, workspace volume mounts, cleanup reaper. Accepts only HMAC-signed requests from `worker`/`api`. | Docker socket (root-equivalent; isolated host) | One per sandbox host |
| `preview-gateway` | Node.js TS (`http-proxy`), ~300 LOC | Resolve `{preview_id}` → container address via the `sandbox-runner` route table over `sandbox_internal` (cached 30 s; the gateway has no route to `api`/control network). Verify the Ed25519 preview token, proxy HTTP + WebSocket (HMR), inject no identity/request headers (only the two security response headers of 09 SC-36), enforce idle timeout. | Ed25519 public keys only | Horizontal |
| `postgres` | PostgreSQL 16 + pgvector | System of record, queue, events, vectors. | — | Vertical; read replica later |
| object store | Local FS / MinIO / S3 / R2 | Originals of uploads, extracted text blobs, exports, archived logs, workspace snapshots. | — | Managed |

Process model: in development, `api` and `worker` can run in one process (`AIFP_EMBEDDED_WORKER=1`) for simplicity. In production they are separate containers.

## 6. Repository layout

```
ai-factory/
├── src/ skills/ subagents/ bin/ schemas/ mcp/ scripts/   # existing CLI — unchanged (ADR-001)
├── docs/
│   └── AI_FACTORY/                                     # these documents
└── platform/
    ├── backend/                     # Python package `aifp` (api + worker share it)
    │   ├── pyproject.toml           # uv-managed; ruff, mypy --strict, pytest
    │   ├── aifp/
    │   │   ├── main_api.py          # FastAPI app factory
    │   │   ├── main_worker.py       # worker entrypoint
    │   │   ├── core/                # settings, db session, security (crypto, hashing), logging, errors, ids
    │   │   ├── iam/                 # users, orgs, members, sessions, api tokens, RBAC policies
    │   │   ├── projects/            # projects, sources, versions/checkpoints, lifecycle state machine
    │   │   ├── documents/           # upload, ingestion pipeline, chunking, requirement extraction
    │   │   ├── requirements/        # requirements, traceability matrix, unified spec
    │   │   ├── orchestrator/        # run planner, DAG, scheduler, leases, approvals, run events
    │   │   ├── agents/              # role registry, agent runtime loop, playbook loader, tool gateway
    │   │   │   └── tools/           # fs, git, exec, search, http_test, db, browser (permissioned)
    │   │   ├── llm/                 # provider adapters, model registry, router, budget manager, usage ledger
    │   │   ├── context/             # memory layers, summaries, context builder, retrieval
    │   │   ├── indexing/            # tree-sitter symbol index, dependency graph, embeddings
    │   │   ├── workspace/           # git workspace service, worktrees, file ownership leases, diffs
    │   │   ├── stacks/              # TechnologyAdapter implementations (react, nextjs, fastapi, express, nestjs, laravel, dotnet, spring, …)
    │   │   ├── migration/           # application model (IR), mappings, equivalence testing, reports
    │   │   ├── quality/             # quality gates, gate-result v2 parser, test result normalisers
    │   │   ├── sandbox/             # sandbox-runner client, preview sessions
    │   │   ├── delivery/            # export ZIP, git export, reports, secret scrubbing
    │   │   ├── analytics/           # usage rollups, dashboards read models
    │   │   ├── jobs/                # PG job queue (enqueue/claim/heartbeat/retry)
    │   │   └── api/v1/              # routers per resource, schemas (Pydantic), SSE, WS
    │   ├── migrations/              # Alembic
    │   └── tests/                   # unit / integration / scenario (see 11)
    ├── sandbox-runner/              # Python service (separate image, minimal deps)
    ├── preview-gateway/             # Node TS service
    ├── frontend/                    # React app
    ├── sandbox-images/              # base images: node22, python312, php83-composer, dotnet8, jdk21, polyglot
    ├── playbooks/                   # platform-specific playbooks + manifest mapping roles → CLI skills/*
    ├── fixtures/                    # tiny deterministic test repos & documents (laravel-mini, dotnet-mini, express-mini, prd-samples/…)
    └── deploy/                      # docker-compose.{dev,prod}.yml, nginx, env templates, gVisor notes
```

**Dependency rule (backend):** `api` → domain packages → `core`. `orchestrator` depends on `agents` interfaces, not implementations. `agents` depends on `llm`, `context`, `workspace`, `sandbox` through interfaces. `stacks/*` and `llm/adapters/*` are leaf plugins. No domain package imports `api`. This is enforced with `import-linter` in CI.

## 7. Canonical domain vocabulary (contract)

### 7.1 Core entities

Full columns are in [05_DATABASE_DESIGN.md](05_DATABASE_DESIGN.md). All tenant-owned rows carry `organization_id`. Primary keys are UUIDv7. Timestamps are `timestamptz` (UTC).

| Area | Entities |
|---|---|
| Identity & tenancy | `users`, `organizations`, `organization_members`, `user_sessions`, `user_tokens` (verification/reset/invite), `api_tokens`, `project_members` |
| Projects | `projects`, `project_sources`, `project_versions` (checkpoints), `project_documents`, `document_chunks`, `project_env_secrets` (sealed, never exported) |
| Requirements | `project_requirements`, `requirement_links` (traceability), `project_architectures`, `project_modules` |
| Orchestration | `execution_runs`, `execution_tasks`, `task_dependencies`, `agent_definitions`, `agent_executions` (one per task attempt), `agent_messages`, `task_artifacts`, `run_events`, `approvals`, `human_questions`, `file_leases` |
| Memory & index | `project_memory`, `codebase_indexes`, `code_files`, `code_symbols`, `code_edges`, `embeddings` (optional) |
| LLM | `model_providers`, `provider_credentials`, `model_configurations`, `routing_policies`, `model_usage` (one per LLM call), `token_usage` (rollups), `cost_records` (ledger), `budgets` |
| Execution | `sandbox_environments`, `sandbox_execs` (every command; target of all `evidence_ref`s), `preview_sessions`, `test_runs`, `test_results`, `quality_gate_results` |
| Migration & delivery | `migration_jobs`, `migration_reports`, `deployment_jobs`, `export_jobs` |
| Platform | `jobs` (queue), `idempotency_keys`, `audit_logs` |

### 7.2 Canonical enums

| Enum | Values |
|---|---|
| `project_mode` | `build`, `modernize`, `migrate`, `extend` ([17](17_EXTEND_EXISTING_APPLICATION.md)) |
| `project_status` | `created`, `analyzing`, `planning`, `architecture_ready`, `developing`, `integrating`, `testing`, `debugging`, `reviewing`, `completed`, `failed`, `paused` |
| `run_kind` | `analyze`, `plan`, `build`, `feature`, `modernize`, `migrate`, `test`, `fix`, `export` |
| `run_status` | `queued`, `running`, `paused`, `waiting_approval`, `completed`, `failed`, `cancelled`, `budget_exhausted` |
| `task_status` | `pending`, `ready`, `running`, `waiting`, `retrying`, `completed`, `failed`, `blocked`, `cancelled`, `skipped` |
| `agent_role` | `orchestrator`, `requirements_analyst`, `research`, `architect`, `database`, `uiux`, `frontend_dev`, `backend_dev`, `integrator`, `migration`, `testing`, `debugging`, `code_review`, `devops`, `documentation`, `security` |
| `task_type` (planner-emittable) | `extract_requirements`, `research_stack`, `design_architecture`, `design_database`, `design_ui`, `scaffold`, `implement_backend`, `implement_frontend`, `implement_db_migration`, `integrate`, `generate_tests`, `debug_failure`, `review_code`, `security_review`, `generate_devops`, `generate_docs`, `extract_app_model`, `migrate_module`, `impact_analysis` |
| `task_type` (system-created only) | `classify_input`, `extract_metadata`, `triage_files`, `summarize_document`, `summarize_module`, `unify_spec`, `generate_task_graph`, `analyze_repository`, `equivalence_triage`, `failure_triage`, `final_validation` |
| `model_tier` | `t1_light`, `t2_balanced`, `t3_reasoning` |
| `gate_type` | `requirements_coverage`, `install`, `compile`, `db_migration`, `backend_start`, `frontend_start`, `unit_tests`, `api_tests`, `integration_tests`, `e2e_tests`, `regression_tests`, `security`, `code_review`, `build`, `runtime`, `equivalence` (migration) |
| `gate_status` | `pass`, `warn`, `fail`, `not_run`, `error` |
| `impl_status` (requirement) | `implemented`, `partial`, `not_implemented`, `blocked`, `needs_human_input` |
| `sandbox_status` | `provisioning`, `ready`, `running`, `stopped`, `failed`, `destroyed` |
| `approval_kind` | `plan`, `budget_overrun`, `destructive_db_change`, `deployment`, `external_side_effect`, `network_egress`, `dependency_major_upgrade` |
| `budget_policy` | `stop`, `pause_for_approval`, `downgrade_tier` |

UI labels map 1:1. For example, task `waiting` shows as "Waiting" and `completed` as "Completed".

### 7.3 Hierarchy

```
organization ─< project ─< execution_run ─< execution_task ─< agent_execution ─< agent_message
                   │            │                 │                  └─< model_usage ─< cost_records
                   │            │                 ├─< task_artifacts / quality_gate_results / test_runs
                   │            └─< run_events (append-only, SSE source)
                   ├─< project_sources / project_documents ─< document_chunks
                   ├─< project_requirements ─< requirement_links ──▶ (task | file path | test | gate)
                   ├─< project_versions (git checkpoints)
                   ├─< sandbox_environments ─< preview_sessions
                   └─ project_memory, codebase_indexes ─< code_symbols / code_edges
```

## 8. Key flows

### 8.1 Create project and ingest references
1. `POST /api/v1/projects` → project `created`.
2. `POST /api/v1/projects/{id}/documents` (multipart, streamed) → original saved to the object store, `project_documents` row `uploaded`, job `ingest_document` enqueued.
3. `worker` claims the job: validate (type sniffing, size, archive limits) → extract text/structure → segment into `document_chunks` → injection scan (reused `security-scan.py` rules) → metadata → `ingested`. Events are emitted to `run_events` → SSE → UI shows per-file status.
4. Once all documents are ingested, `POST /analyze` creates an `analyze` run. The Requirements Analyst builds the unified specification and the traceability skeleton (see 04, 14).

### 8.2 Build run (happy path)
```
api: POST /projects/{id}/execute  ──▶ execution_run(queued) + job(run_orchestrate)
worker/orchestrator:
  plan phase   → tasks: requirements → architecture → database → task_generation (DAG emitted by LLM, validated by code)
  [approval: plan]  (if project.settings.require_plan_approval)
  build phase  → ready set computed; tasks with disjoint file leases run in parallel (frontend_dev ∥ backend_dev …)
                 each task: worktree → agent loop (LLM ⇄ tools) → commit → task gates → merge at checkpoint
  integrate    → integrator task + gates install/compile/db_migration/backend_start/frontend_start
  verify       → testing → (fail) debugging loop (bounded) → code_review → security → devops
  final        → requirements_coverage + all mandatory gates → checkpoint tag → project completed | failed
```

### 8.3 Agent step with a tool call
`agent runtime` → `ContextBuilder.build(task)` (layers L1–L6, budgeted) → `ModelRouter.select()` → `BudgetManager.reserve()` → `LLMProvider.call()` → tool calls are validated against the role's tool allowlist by the `ToolGateway` → executed via `WorkspaceService` (file ops, enforced leases) or `SandboxClient.exec()` (commands) → results returned to the model → `BudgetManager.settle()` → `model_usage` + `cost_records` + `agent_messages` persisted → `run_events` emitted.

### 8.4 Sandbox exec and preview
`worker` → `sandbox-runner POST /sandboxes` (image from the stack adapter, limits, workspace volume mounted read-write at `/workspace`) → `POST /sandboxes/{id}/exec` (argv, cwd, env allowlist, timeout) → streamed stdout/stderr → logs persisted and emitted. Preview: adapter dev command started as a long-running process → `worker` registers the route on `sandbox-runner` → `preview_sessions` row → `api` issues a single-use Ed25519 token → UI iframe `https://{preview_id}.{PREVIEW_DOMAIN}/__aifp/auth?t=<token>` → gateway verifies, sets the host-only `aifp_pv` cookie, redirects to `/`, proxies (08 D3–D4, 09 SC-34…36).

### 8.5 Export
`GET /projects/{id}/export` → job `export_project` → `git archive` of the selected checkpoint → secret scan + exclusion rules (`.env*`, keys, `.ai-factory/` internal files) → add README / `.env.example` / reports → ZIP to object store → signed download URL.

## 9. Storage layout

| Data | Location | Notes |
|---|---|---|
| Relational state, events, queue, vectors | Postgres | RLS on tenant tables (defence in depth, see 09) |
| Uploaded originals, extracted blobs | `objects/{org}/{project}/documents/{doc_id}/…` | Immutable; never modified after upload |
| Workspaces | `WORKSPACE_ROOT/{org}/{project}/repo` (git) + `…/worktrees/{task_id}` | On the sandbox host volume (shared with `worker` via NFS/bind in single-host v1) |
| Logs | Live: `run_events`. Archived: `objects/…/logs/{run_id}.jsonl.gz` | Events older than 30 days are compacted to objects |
| Exports | `objects/…/exports/{export_id}.zip` | Signed URL, 24 h expiry |

## 10. Eventing and real-time

- Every state change writes a `run_events` row (`id bigserial`, `project_id`, `run_id`, `type`, `payload jsonb`, `created_at`) **in the same transaction** as the change. Then `NOTIFY project_events, '<project_id>:<event_id>'`.
- `api` SSE handler: `LISTEN project_events` (one connection per api process, fan-out in memory). It filters by the subscriber's project and authorisation, and backfills from `run_events WHERE id > Last-Event-ID`.
- Event types (prefix-namespaced): `project.*`, `document.*`, `run.*`, `task.*`, `agent.*` (step, tool_call, message), `llm.usage`, `gate.*`, `test.*`, `sandbox.*`, `preview.*`, `log.lines` (batched), `approval.*`, `budget.*`, `question.*`, `export.*`. The payload catalogue is authoritative in 13 §3.
- Logs at high volume are batched (≤ 10 lines or 250 ms per event) to protect Postgres.

## 11. Reuse map (existing repo → platform)

| Existing asset | Location | Platform use | Phase |
|---|---|---|---|
| 34 `aif-*` skills (~28.5k lines Markdown) | `skills/` | **Agent playbooks.** `PlaybookLoader` renders selected sections and `references/` per role. They are never loaded whole (token cost). | 3 |
| Bundled subagent roles (coordinator, worker, sidecars, loop roles) | `subagents/claude/agents/*.md` | Role responsibilities, writer/judge separation and sidecar pattern, adapted into `agent_definitions`. | 3 |
| Dependency-layer scheduling + worktree-per-parallel-task + merge | `subagents/claude/agents/implement-coordinator.md` | Orchestrator ready-set algorithm and integration checkpoints (ADR-008). | 3 |
| `aif-gate-result` v1 JSON contract | `docs/quality-gates.md` | Base of gate-result **v2** (adds gate types, evidence refs). The v1 parser is kept for CLI-produced reports. | 3, 8 |
| Reflex loop stop precedence (threshold → no_major_issues → user_stop → stagnation → budget → iteration_limit) | `docs/loop.md`, `skills/aif-loop` | Bounded self-correction policy for debug/fix cycles. | 8 |
| Plan file formats (fast/full/ultra), immutable `Original Request` | `docs/plan-files.md`, `skills/aif-plan` | Plan artifact written to `.ai-factory/plans/` in generated projects (ADR-015). | 3 |
| `.ai-factory/` context layout | `AGENTS.md` | Project memory projection (ADR-015). | 2, 9 |
| Prompt-injection / exfiltration scanner | `skills/aif-skill-generator/scripts/security-scan.py` | Scan uploaded docs and repo instruction files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, …) before they enter agent context; scan custom playbooks/plugins. | 5, 8 |
| Command catalog (npm/Composer scripts, safe-argv rules) | `src/core/command-catalog.ts` | Executed as `ai-factory commands --json` **inside** Node/PHP sandbox images for command discovery. `safeArgv` rules ported to the Python command validator. | 5 |
| Instruction manifest (content-addressed instruction snapshots) | `src/core/instruction-manifest.ts` | Prompt provenance: the sha256 of each rendered system prompt is stored per `agent_execution`. | 2 |
| Extension schema + tool permissions | `schemas/extension.schema.json`, `src/core/tool-permissions.ts` | Model for platform plugin manifests and per-tool grants. | 10 |
| Recorded-response deterministic tests | `scripts/test-review-check.mjs`, `skills/aif-review/tests` | Pattern for the `ReplayProvider` used in platform tests (see 11). | 2 |
| Stack detection pipeline | `skills/aif-build-automation/SKILL.md` §2 | Ordering spec for `TechnologyAdapter.detect()`. | 5 |
| Docker/deploy templates | `skills/aif-dockerize/templates/*.sh` | DevOps agent templates for generated projects. | 9 |
| MCP templates (playwright, github, postgres) | `mcp/templates/` | Future MCP tools; Playwright for e2e in sandboxes. | 8, 10 |

## 12. Technology adapters (summary)

Each stack adapter implements `TechnologyAdapter` (full spec in [08_EXECUTION_ENGINE.md](08_EXECUTION_ENGINE.md)): `detect()`, `init_project()`, `sandbox_image()`, `install_cmd()`, `build_cmd()`, `test_cmd()`, `dev_cmd()` + `dev_port`, `migrate_cmd()`, `lint_cmd()`, `env_template()`, `parse_test_report()`, `runtime_probe()`, plus migration capability descriptors. v1 ships adapters for: React (Vite, TS), Next.js, FastAPI, Express, NestJS, PostgreSQL/SQLite (DB adapters). Laravel, ASP.NET Core and Spring Boot ship as **source analysers** for migration (Phase 6), with run support where the runtime image allows.

## 13. Cross-cutting concerns

- **Configuration:** `pydantic-settings`, env-only, prefixed `AIFP_`. `.env.example` documents every key. No config in the DB except tenant-level settings.
- **Logging:** structured JSON (`structlog`) with `request_id`, `org_id`, `project_id`, `run_id`, `task_id`, `agent_execution_id`. Secrets are redacted by a processor.
- **Tracing/metrics:** OpenTelemetry SDK, OTLP export optional. Prometheus `/metrics` on api/worker/sandbox-runner (internal only).
- **Errors:** RFC 9457 `application/problem+json` with stable `type` codes (see 13).
- **Time & IDs:** UTC everywhere. UUIDv7 IDs. Human-readable run numbers per project (`run_no`).
- **Idempotency:** run-starting POSTs accept `Idempotency-Key`. Job handlers are idempotent on `(job_type, dedupe_key)`.

## 14. Scalability path

| Stage | Trigger | Change |
|---|---|---|
| v1 single host | ≤ ~10 concurrent runs | Compose on one VM; sandbox-runner on the same host (dev/staging) or a second VM (prod). |
| v1.5 split | Sandbox CPU contention | Dedicated sandbox hosts (N × sandbox-runner), workspace volumes local to the sandbox host, worker reaches files via the sandbox-runner file API. |
| v2 | > ~50 concurrent runs | Kubernetes: api/worker Deployments, sandboxes as Pods with gVisor RuntimeClass, Redis for SSE fan-out, PG read replica, partitioned event tables. |

## 15. Explicitly out of scope for v1

Kubernetes, Redis, Temporal, multi-region, marketplace/billing, live deployments to customer clouds (DevOps agent *generates* configs only; deployment jobs require approval and arrive in Phase 9 as opt-in), real-time collaborative editing, mobile app targets, Windows-only runtimes (.NET Framework 4.x apps are analysed statically only, see 15).

---
**Related:** [01 Audit](01_EXISTING_SYSTEM_AUDIT.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [08 Execution](08_EXECUTION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [12 Deployment](12_DEPLOYMENT_ARCHITECTURE.md)
