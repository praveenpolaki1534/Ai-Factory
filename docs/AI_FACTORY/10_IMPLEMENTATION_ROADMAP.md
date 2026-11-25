# 10 — Implementation Roadmap

> **Status:** Approved baseline for development · **Owner:** Technical Product Manager + Principal Architect · **Last updated:** 2026-11-03
> Phases, weeks, milestones, AS/TS mappings and limits follow [00_INDEX.md §3](00_INDEX.md#3-shared-conventions-normative-for-all-documents). Requirements IDs refer to [02_PRODUCT_REQUIREMENTS.md](02_PRODUCT_REQUIREMENTS.md).

---

## 1. Strategy

### 1.1 Principles
1. **Vertical slice first.** By M1 (W10), one thin path works end to end with real execution: prompt → plan → agent writes code → code runs in a sandbox → a real test passes → checkpoint. Everything after that widens the slice. Nothing is built "for later" without a consumer.
2. **Dependency-aware ordering.** Phases follow the master prompt's 1–10 numbering, with two deliberate deviations (00 §3.2):
   - **Sandbox MVP pulled into P3.** Testing and debugging agents, and every evidence-based gate, need real execution. Without it, P3–P4 would produce unverifiable output.
   - **P7 runs in parallel (W13–W16)** on the platform/DevOps track. It depends only on the P3 sandbox MVP and the P4 basic preview, so it does not block P5/P6.
   A *basic* preview and a *basic* ZIP export are also pulled into P4 so the MVP (M2) can demonstrate AS-01 and AS-09.
3. **Evidence-based "done".** A task, epic or phase is done only when its exit criteria are shown by automated evidence: CI runs, scenario suites (TS-*), gate result v2 records, or a recorded demo. "Code written" is not done.
4. **Working software at all times.** `main` always builds, and `make dev` always starts the platform. Feature flags hide incomplete features. Fake buttons, hardcoded statuses and simulated success are prohibited (FR-UI-12).
5. **Deterministic CI, real-model nightly.** All CI suites use the ReplayProvider ($0 LLM cost). Real-model evaluations run nightly with a hard budget (§11).
6. **Docs move with code.** Any PR that changes architecture, schema, API or agent behaviour updates `docs/AI_FACTORY/*` in the same PR (00 §3.8).

### 1.2 Calendar assumption
W1 starts **Monday 2026-11-09**. Week numbers are *working weeks*. If the team takes a year-end break (W7–W8 fall on 2026-12-21 → 2027-01-03), shift W7 onwards by the length of the break. Team: 6 engineers + part-time PM/designer; estimates ±30% (00 §3.2).

## 2. Timeline

```mermaid
gantt
    title AI Factory Platform — W1–W28 (W1 = 2026-11-09)
    dateFormat  YYYY-MM-DD
    axisFormat  W%V
    section Foundations
    P0 Setup & foundations              :p0, 2026-11-09, 1w
    P1 Foundation                       :p1, 2026-11-16, 3w
    P2 AI Core                          :p2, 2026-11-30, 3w
    section Core engine
    P3 Agents + Sandbox MVP             :p3, 2026-12-21, 4w
    P4 Build from scratch               :p4, 2027-01-18, 4w
    section Existing code
    P5 Repository intelligence          :p5, 2027-02-01, 3w
    P6 Modernization & migration        :p6, 2027-02-22, 6w
    section Platform track
    P7 Execution & preview (full)       :p7, 2027-02-01, 4w
    section Hardening & delivery
    P8 Quality & security               :p8, 2027-03-15, 4w
    P9 Delivery                         :p9, 2027-04-05, 3w
    P10 Optimization & scale            :p10, 2027-04-26, 4w
    section Milestones
    M0 Dev env & CI green               :milestone, m0, 2026-11-13, 0d
    M1 Walking skeleton                 :milestone, m1, 2027-01-15, 0d
    M2 MVP internal alpha               :milestone, m2, 2027-02-12, 0d
    M3 Modernize/migrate alpha          :milestone, m3, 2027-04-02, 0d
    M4 Beta                             :milestone, m4, 2027-04-23, 0d
    M5 GA candidate                     :milestone, m5, 2027-05-21, 0d
```

ASCII fallback:

```
Week:  1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28
P0    ██
P1       ████████
P2             ████████
P3                      ███████████
P4                                  ███████████
P5                                        ████████
P7                                        ███████████      (platform/DevOps track)
P6                                                 ████████████████
P8                                                          ███████████
P9                                                                   ████████
P10                                                                           ███████████
       M0                         M1          M2                    M3       M4          M5
```

## 3. Critical path and parallel tracks

**Critical path:** P0 → P1 (DB, IAM, projects, jobs/events) → P2 (LLM gateway, budgets) → P3 (orchestrator, agent runtime, workspace, sandbox MVP) → P4 (ingestion, generation, gates) → P5 (import, index) → P6 (AppModel, equivalence) → P8 (gate completion, security) → P9 (delivery) → **M4**.

Slack: P7 has about 2 weeks of slack against M4. P10 is post-Beta and absorbs schedule risk.

| Track | Owner (role) | P0–P2 | P3–P4 | P5–P7 | P8–P10 |
|---|---|---|---|---|---|
| Backend platform | Backend #1 (tech lead), Backend #2 | Core, IAM, projects, uploads, jobs/events, ledger | Orchestrator, workspace, ingestion, requirements | Repo import, analysers, migration engine | Gates, delivery, scale |
| AI / agents | AI engineer | Adapters, router, caching, budgets | Agent runtime, playbooks, role quality | Migration agents, AppModel extraction | Token reduction, routing calibration |
| Frontend | Frontend engineer | Shell, auth, dashboard, new project, admin | Workspace, monitor, explorer, cost, delivery | Mode B/C screens, preview UI, terminal | Version control, delivery full, A11Y |
| Platform / DevOps + security | Platform engineer | Env, CI, Compose, secrets crypto | sandbox-runner, egress proxy, basic gateway | gVisor, full preview, images | Security hardening, staging, scale |
| QA / SDET | QA engineer | Test harness, ReplayProvider fixtures, TS-Q | TS-N/O/A/B/C/I/J/K/M | TS-D/E/F/G/H/L | Security & chaos tests, nightly evals |

## 4. Phases

Exit criteria reference the TS → phase and AS → milestone tables in 00 §3.2.

---

### P0 — Setup & engineering foundations · W1 · exit **M0**

**Objective:** every engineer can run, test and ship platform code from day one, without disturbing the existing CLI.

| Epic | Tasks |
|---|---|
| **E0.1** Workstation & environment | Python 3.14.6 exists only behind the `py` launcher (01 §7): disable the Store `python`/`python3` aliases, install `uv`, and pin 3.12 with `uv python install 3.12`; start Docker Desktop with the WSL2 backend and confirm `docker info` succeeds; **move the working copy out of OneDrive** to `C:\dev\ai-factory` (01 §7); `git config core.longpaths true`; confirm Node ≥ 22 (v24.18 present); add `.gitattributes` rule `*.sh text eol=lf` for new platform scripts (if not already covered); verify Docker Engine ≥ 26 (`volume-subpath` mounts) and Git ≥ 2.48 (`worktree --relative-paths`) needed by 08/12; create the platform default branch (e.g. `platform/main`) separate from upstream `2.x`, with upstream merges flowing one way |
| **E0.2** Existing CLI baseline | `npm ci && npm run build && npm run lint && npm test` on the CLI; record results in 01 §8; never modify CLI files in platform PRs (ADR-001) |
| **E0.3** Monorepo scaffolding under `platform/` | `platform/backend` (`pyproject.toml` managed by `uv`; FastAPI, SQLAlchemy 2 async, Alembic, Pydantic v2, structlog; dev: pytest, pytest-asyncio, hypothesis, ruff, mypy `--strict`, import-linter); `platform/frontend` (Vite + React + TS strict, TanStack Query, Tailwind, shadcn/ui, Vitest, Playwright, ESLint, Prettier); `platform/sandbox-runner` (Python, minimal deps); `platform/preview-gateway` (Node TS); `platform/sandbox-images/`, `platform/playbooks/`, `platform/fixtures/`, `platform/deploy/` per 03 §6 |
| **E0.4** Dev runtime | `platform/deploy/docker-compose.dev.yml` with `postgres` (16 + pgvector) and MinIO; `api` hello (`/healthz`) and `web` hello page; task runner (`justfile` or `Makefile`) with `dev`, `test`, `lint`, `fmt`, `migrate`; `.env.example` with `AIFP_*` keys |
| **E0.5** Quality tooling | `pre-commit` hooks: ruff (lint + format), mypy, eslint, prettier, gitleaks, end-of-file/trailing whitespace; `import-linter` contracts from 03 §6 (initially trivial) |
| **E0.6** CI | New workflow `.github/workflows/platform-ci.yml` **alongside** the existing `ci.yml` (unchanged), path-filtered to `platform/**` and `docs/AI_FACTORY/**`: backend lint/type/test with a Postgres service container, frontend lint/type/test/build, gitleaks, Trivy filesystem scan; required status checks on `main` |
| **E0.7** Governance | ADR template `docs/AI_FACTORY/adr/0000-template.md` (detailed ADRs; summary table stays in 03 §3); `.github/pull_request_template.md` with checkboxes "Docs in `docs/AI_FACTORY` updated", "No fake functionality", "Tests added"; `CODEOWNERS` for `platform/` and `docs/AI_FACTORY/`; GitHub Projects board and labels (§9) |
| **E0.8** Playbooks manifest | `platform/playbooks/manifest.yaml` pinning the skills commit SHA (audited revision `f91c705`) and mapping each `agent_role` → skill files/sections; a check script that fails CI if a referenced file or section is missing |

- **Deliverables:** runnable skeleton, CI, governance files, manifest.
- **Dependencies:** none.
- **Exit criteria (M0):** (1) `just dev` starts postgres, MinIO, `api` (`/healthz` 200) and `web`. (2) A sample PR passes `platform-ci` and the existing `ci.yml`. (3) pre-commit passes on a clean checkout. (4) Manifest check passes. (5) CLI baseline results recorded.
- **FR coverage:** NFR-MAINT-01, -03, -05 (tooling).
- **Team:** all; platform engineer leads E0.4/E0.6.
- **Risks:** Windows tooling friction → provide a dev container (`.devcontainer/`) as a fallback by end of W1.

---

### P1 — Foundation · W2–W4

**Objective:** a secure, multi-tenant base: users, orgs, projects, uploads, live events, provider credentials and the UI shell.

| Epic | Tasks |
|---|---|
| **E1.1** Backend core | `core/`: `pydantic-settings` (`AIFP_` prefix), async DB session, UUIDv7 IDs, structlog with correlation IDs and redaction processor, RFC 9457 problem+json errors, `/healthz` `/readyz`, OpenTelemetry wiring (no-op exporter by default) |
| **E1.2** Migrations | `0001_iam`: `users`, `organizations`, `organization_members`, `user_sessions`, `api_tokens` · `0002_projects`: `projects`, `project_members`, `project_sources`, `project_versions` · `0003_documents`: `project_documents`, `document_chunks` · `0004_platform`: `jobs`, `run_events` (+ `NOTIFY` trigger), `audit_logs` · `0005_llm_config`: `model_providers`, `provider_credentials`, `model_configurations` · RLS policies on every tenant table using `current_setting('app.org_id')` set per transaction (05, 09) |
| **E1.3** IAM | Sign-up/login/logout (argon2id), server-side sessions (HttpOnly/Secure/SameSite=Lax), CSRF double-submit, password reset (console mailer), org creation, invites (single-use, 7-day), org roles + project roles, RBAC policy layer used by every router, rate limiting on auth/upload endpoints, API tokens (flagged for Beta) |
| **E1.4** Projects | CRUD, list/search/filter/cursor pagination, soft delete + restore, settings validation against the §5.4 matrix (02), `WorkspaceService.init()` creating a git repo per project (local volume in dev) |
| **E1.5** Uploads | Streaming multipart → `ObjectStore` (local FS / MinIO), magic-byte type detection, size limits (100 MB/file, 500 MB/project), archive safety (entry count, ratio, nesting, symlinks, `..` paths), `project_documents.status` transitions, `ingest_document` job enqueued (P1 stops after validation and storage; extraction is P4) |
| **E1.6** Jobs & events | PG job queue: `enqueue`, `claim` (`FOR UPDATE SKIP LOCKED`), heartbeat, retry with backoff, dead-letter state; `run_events` writer in the same transaction + `NOTIFY project_events`; SSE endpoint `GET /api/v1/projects/{id}/events` with `Last-Event-ID` backfill |
| **E1.7** Provider credentials | Envelope encryption (AES-256-GCM data keys, master key from `AIFP_MASTER_KEY`), write-only CRUD, connection test for Anthropic (models list call), status values `connected` / `invalid_key` / `unreachable` / `not_configured` |
| **E1.8** Frontend shell | Routing, auth screens, layout, light/dark theme, dashboard shell (real counts only), project list, New Project screen (Mode A card + uploads with live status; B/C cards disabled with "Available at M3"), admin providers page, SSE hook with connection indicator, typed API client generated from OpenAPI (`openapi-typescript`) |
| **E1.9** Audit | `audit_logs` writes for auth, membership, role, credential and upload events |
| **E1.10** Tests | Cross-tenant suite TS-Q (API level), RBAC matrix tests, upload security fixtures (zip-slip, zip-bomb, polyglot files), OpenAPI contract tests (schemathesis smoke) |

- **Deliverables:** IAM, projects, uploads, events, credentials, UI shell, OpenAPI v1 draft.
- **Dependencies:** P0.
- **Exit criteria:** (1) A user signs up, creates an org and a project, uploads three files and sees live status changes via SSE. (2) **TS-Q (API level)** passes 100%. (3) RLS is enabled on 100% of tenant tables (automated catalog check). (4) Coverage ≥ 80% in `core`, `iam`, `projects`. (5) Upload security fixtures rejected.
- **FR coverage:** FR-IAM-01…09, FR-PRJ-01…05/12/13, FR-DOC-01…03/14/15, FR-SEC-01…04/11 (record), FR-LLM-02, FR-UI-01 (shell)/02/11/12.
- **Team:** Backend ×2 (E1.1–E1.7), Frontend (E1.8), Platform (E1.7 crypto, compose), QA (E1.10).
- **Risks:** RLS + async session handling complexity → spike in W2 day 1–2; fallback is app-level checks with RLS enabled in P8.
- **Status (2026-11-04), slice 1 of P1, "identity, organizations, projects":**
  - **Done.** E1.1 core: tenant transactions, ORM base, cursor pagination, ETags. E1.2 migrations `0001`–`0004` with the numbering of 05 §7, which this roadmap's earlier names (`0001_iam` …) now follow; forced RLS is applied on every tenant table, not as a P8 fallback. E1.3 IAM without invitations, password reset and API tokens: register, login with lockout, sessions, CSRF + Origin, orgs, members, the SC-07 policy. E1.4 projects without `WorkspaceService.init()`: CRUD, visibility-aware listing, soft delete and restore, project members. E1.9 audit for auth, org, member and project events. E1.10 for the routes that exist: TS-Q (API level), the RLS catalog check, raw-SQL RLS tests and the role matrix.
  - **Exit criteria met:** (2) TS-Q (API level) for every existing route; (3) RLS catalog check; (4) coverage in `core`, `iam` and `projects` is 82–98% per module, 94% total.
- **Status, slice 2 of P1, "uploads, job queue, live events":**
  - **Done.** E1.5: `ObjectStore` (local FS, and S3-compatible with SigV4 and presigned downloads); streaming multipart uploads with per-file and per-request caps; SC-24 type identification (magic bytes, extension agreement, image pixel cap, UTF-8 text, polyglot rejection); SC-25 central-directory checks; duplicate detection; project and org quotas; upload rate limit; document list, get, edit, soft-delete and download. E1.6: PG job queue (enqueue, claim with fair ordering and `SKIP LOCKED`, leases and heartbeats, retry with backoff, dead-letter, reaper); `aifp.main_worker` with graceful shutdown and a healthcheck; `run_events` writer; run-event partition maintenance; SSE with `Last-Event-ID` backfill, a `LISTEN/NOTIFY` broker, type filter and 5-minute access re-check. E1.9: document upload, update, delete and download audit. E1.10: upload security fixtures (zip-slip, zip-bomb, symlink, polyglot, case collisions) are rejected.
  - **Exit criteria now met:** (1) on the backend: a user signs up, creates an org and a project, uploads three files and receives each `document.uploaded` event live over SSE (tested against a real server). (5) upload security fixtures rejected.
- **Status (2026-11-05), slice 3 of P1, "provider credentials" (E1.7):**
  - **Done.** Migration `0005` (`model_providers`, `provider_credentials` with the SEALED column grants and a provider-scope trigger). SC-14 sealing: AES-256-GCM per-record DEK, RSA-3072 OAEP-SHA256 wrapped by the KEK, row-bound AAD. The api holds only `AIFP_MASTER_PUBLIC_KEY` and refuses to start with a private key outside local/ci; the worker holds `AIFP_MASTER_KEY` and checks it against the public key at startup. Provider CRUD and write-only credential create/rotate/delete (13 §2.22). Base URLs pass SC-29/SC-42 checks on save and again before each call. The connection test runs as a `credential_test` job in the worker, the only unseal path, with the Anthropic Models API through the official SDK (retries off). Statuses are `connected` / `invalid_key` / `unreachable` / `not_configured`, plus `untested` for a saved key without a verdict. Worker core dumps are disabled (SC-16). E1.9: `provider.*` and `credential.*` audit. E1.10: TS-Q for every new route, sealed-column grant checks over the whole catalog, and a worker end-to-end test with real unsealing.
  - The model registry part of the old `0005_llm_config` name (`model_configurations`) stays in `0007` with routing (05 §7).
- **Status, slice 4 of P1, "frontend shell" (E1.8):**
  - **Done.**
    - Routing (React Router), sign-in and sign-up, a layout with an org switcher, and a persisted light/dark/system theme.
    - The dashboard shows real project counts; run, token and cost KPIs are labelled with the phase they arrive in.
    - Project list with search and paging.
    - New Project: Build is selectable, Modernize and Migrate are disabled with "Available at M3", and documents upload with per-file rejection reasons.
    - Project page: documents and live `document.uploaded` events over SSE with a connection indicator.
    - Model providers page with write-only keys.
    - A typed client from OpenAPI (`openapi-fetch`).
  - **Exit criterion (1) is met end to end:** checked in a real browser (Edge via Playwright) against the API and Vite.
- **Status, slice 5 of P1, "email, password reset, verification, invitations" (E1.3):**
  - **Done.**
    - Mailer: console outbox in dev, SMTP in deployments, or disabled (answers `503`).
    - One-time tokens (sha256 stored, carried in the URL fragment, single-use).
    - Password reset: forgot and reset; sessions are revoked and the lockout cleared.
    - Email verification, plus resend.
    - Invitations: create, list, revoke, look up and accept, and sign-up from an invitation when open sign-up is off.
    - UI: forgot/reset/verify/invite screens, a Members page and a verification banner.
    - Audit: `auth.password_reset_request`, `auth.password_reset`, `user.email_verify`, `org.invite.create|revoke|accept`.
    - TS-Q for the invitation routes.
- **Status, slice 6 of P1, "personal API tokens" (E1.3, FR-IAM-07):**
  - **Done.**
    - Migration `0006` completes `api_tokens` (05 §4.1): last-use address, required expiry ≤ 90 days, column grants, own-token policies and the `aifp_api_token_lookup()` function. Planned revisions from P2 on shift by one (05 §7).
    - `GET/POST/DELETE /auth/tokens` (13 §2.3). Tokens are `aifp_pat_` + 32 random bytes, stored as SHA-256 and shown once.
    - Bearer authentication without CSRF. Each token is bound to one organization; others answer 404. Scope caps: `read` is read-only and viewer; `write` is at most member/editor; `admin` is the user's own role. Account, session and token-creation endpoints reject tokens.
    - The cap sits where roles are resolved (`org_role`, project access, `memberships`), via the request's DB session, so new routes inherit it. SSE re-checks access with the same token.
    - Audit: `api_token.create|revoke`; every action taken with a token is recorded with `actor_type = 'api_token'`.
    - Removing a member revokes their tokens for that organization; role changes apply at once.
    - UI: an API tokens page (create with a reveal-once panel and copy, list with last use, revoke).
    - Log redaction now covers the whole base64url token, and the repo's gitleaks config gains an `aifp_pat_` rule.
- **Open in P1:**
  - `WorkspaceService.init()`;
  - Schemathesis contract smoke;
  - a Playwright e2e suite in CI (needs the compose stack in CI);
  - the full breached-password list (09 SC-01);
  - bootstrap import of `AIFP_BOOTSTRAP_ANTHROPIC_API_KEY` (12 §8; needs a bootstrap-organization rule).

---

### P2 — AI Core · W4–W6

**Objective:** a cost-efficient, provider-agnostic LLM gateway with routing, caching, budgets and a usage ledger, plus the memory foundation.

| Epic | Tasks |
|---|---|
| **E2.1** LLM interface | `llm/types.py`: normalized `LLMRequest` / `LLMResponse`, streaming events, tool definitions/calls, structured output, normalized usage (`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_write_input_tokens`, `reasoning_tokens`) (06) |
| **E2.2** Adapters | Anthropic (cache breakpoints, adaptive thinking + effort, strict tools / structured output instead of forced tool choice, refusal handling, token counting), OpenAI, Gemini, OpenAI-compatible (Ollama, vLLM, OpenRouter); adapter conformance suite |
| **E2.3** Deterministic test providers | **ReplayProvider** with request-hash fixtures (normalized request → fixture file); record mode behind `AIFP_LLM_RECORD=1` with secret redaction; **ScriptedProvider** for agent-loop tests; fault injection (429 + `retry-after`, 5xx, timeout, refusal, malformed tool JSON) |
| **E2.4** Registry & ledger schema | `0007_llm_registry_ledger`: `routing_policies`, `budgets`, `model_usage`, `cost_records`, `token_usage`; seed YAML per 00 §3.6 with `pricing_verified_at` + source URL; admin API + UI to enable/disable models and edit pricing |
| **E2.5** Router | task-type → tier table, capability filter (tools, structured output, vision), context-size filter, health/circuit breaker, effort selection, fallback chain, budget-aware downgrade, stored routing reason |
| **E2.6** Budget manager | Hierarchical scopes (org, project, run, task, agent execution), reserve-before-call (estimated input + `max_tokens` × output price) and settle-after-call in one transaction, policies `stop` / `pause_for_approval` / `downgrade_tier`, warn at 80% (`budget.warning` event), retry budget ≤ 30% of task budget |
| **E2.7** Retry policy | 429 honours `retry-after`; 5xx/network exponential backoff with jitter, max 3; circuit breaker opens after 5 consecutive failures per model for 60 s |
| **E2.8** Prompt caching | Prompt assembler with stable prefix order (tools → L1 → L2 → L3 → breakpoint → volatile); provider-specific breakpoint placement; cache metrics; documented live smoke (2 calls, second shows `cache_read_input_tokens > 0`) |
| **E2.9** Memory foundation | `0008_memory`: `project_memory`; `MemoryService` (versioned entries); `ContextBuilder` skeleton with layers L1–L6 and a **context manifest** per call (14, 07) |
| **E2.10** Usage analytics | Daily `token_usage` rollup job; `GET /usage`, `GET /cost` endpoints; admin model page shows usage |

- **Deliverables:** LLM gateway usable by any job; ledger; registry; deterministic providers.
- **Dependencies:** P1 (credentials, jobs, schema conventions).
- **Exit criteria:** (1) A single-shot job (document classification) runs router → budget → adapter → ledger end to end. (2) **TS-O (unit)** and **TS-P** pass. (3) Budget overspend test: 0 overspend beyond one in-flight reservation under 20 concurrent calls. (4) Registry seeded with verified dates. (5) Anthropic live smoke confirms cache reads (recorded in the PR).
- **FR coverage:** FR-LLM-01…10, FR-TOK-01/02/05/06/07/10, FR-MEM-01.
- **Team:** AI engineer (E2.1, E2.2, E2.5, E2.8), Backend #2 (E2.4, E2.6, E2.10), Backend #1 (E2.9), QA (E2.3), Frontend (admin models/budgets UI).
- **Risks:** provider API drift → adapters isolated behind conformance tests; fixtures re-recorded on change.
- **Status (2026-11-05), slice 1 of P2, "gateway core" (E2.1, E2.2 Anthropic, E2.3, E2.7, cost engine):**
  - **Done** (06 §13.1, 11 §4.5):
    - normalized types and errors, the provider protocol and capabilities;
    - the Anthropic adapter on the official SDK: adaptive thinking, explicit effort, structured output, strict tools with name mapping, forced tool choice emulated where the model rejects it, 5m/1h cache breakpoints, server-side refusal fallbacks, streaming, token counting, the Models API, typed error mapping, SDK retries off;
    - the retry policy, the circuit breaker, the Decimal cost engine and the 07 §6 token heuristic;
    - the resilient caller (retry → breaker → fallback chain);
    - Replay/Record, Scripted and FaultInjection providers, the canonicaliser, an adapter conformance suite, and TS-P at unit level.
  - **Exit criteria:** (2) TS-P passes at unit level; TS-O needs the budget manager. (5) The Anthropic live cache smoke is not run yet: it needs a real key and spends money, so it waits for the onboarding suite and an explicit go-ahead.
- **Status, slice 2 of P2, "registry, routing policies, ledger schema" (E2.4):**
  - **Done** (06 §13.2):
    - migration `0007` with all six tables, platform-admin RLS write policies, scope and visibility triggers and ledger least-privilege grants (05 §4.6);
    - the seed YAML for 00 §3.6 / 06 §6.4 and an idempotent loader;
    - `python -m aifp.manage seed | platform-admin`, `just seed` and `just platform-admin`, and a compose `seed` step before api/worker;
    - registry API (list/get/create/edit/verify pricing) and routing-policy API (get/put/versions) for organizations, and `/admin/models` and `/admin/routing-policy` for platform admins;
    - a Models page (prices, verification status, enable switch, verify-pricing form).
  - **Exit criterion (4)** (registry seeded with verified dates): the seed and the verification flow exist. The dates are set when a platform admin checks the prices against the pricing page; that is a human step, not part of the seed.
  - **Next:** E2.5 router and `simulate`, E2.6 budget manager and the ledger writer (TS-O), then E2.8–E2.10.
- **Status, slice 3 of P2, "router, budget manager, gateway" (E2.5, E2.6):**
  - **Done** (06 §13.3, 07 §7.6a):
    - the router with the §6.4 table, complexity bands, escalation, overrides and pins, capability, context, pricing and health filters, the tier-up widening, deterministic choice, fallback chains and the budget gate;
    - `simulate`;
    - the budget manager: chains with defaults, fixed-order locking, reserve, settle and release, the retry budget, warnings once per crossing, and a reaper in the worker;
    - the gateway, which writes one `model_usage` row per transport attempt and settles every call, failed ones included;
    - the credential-backed provider factory;
    - project and organization budget APIs, `budget_usd` on project creation, and a budget card on the project page.
  - **Exit criteria:**
    - (1) The single-shot path router → budget → adapter → ledger runs end to end in the integration suite, with a stand-in provider. A real classification job comes with slice 4.
    - (2) TS-O (unit) and TS-P pass.
    - (3) 20 concurrent gateway calls never overspend beyond one in-flight reservation; 50 concurrent reservations never exceed a limit.
  - **Next:** E2.8 prompt caching (CachePlanner, cache metrics, live smoke on approval), E2.9 memory foundation, and E2.10 usage analytics (`/usage`, `/cost`, daily rollups).
- **Status, slice 4 of P2, "caching, memory, analytics, classification" (E2.8, E2.9, E2.10):**
  - **Done** (06 §13.4, 07 §3.8, §5.8, §11.5, 14 §2.1):
    - the CachePlanner: breakpoints fitted to each model in the fallback chain (capability, minimum prefix, TTL order, breakpoint limit), with `cache_plan` and the role-prefix fingerprint on every usage row; the Anthropic adapter rejects a 1h breakpoint after a 5m one;
    - the prefix-stability test (`tests/unit/test_prefix_stability.py`);
    - `0008_memory`: `project_memory` (append-only for `aifp_app`) and `maintenance_watermarks`; the memory service with versioned entries;
    - the ContextBuilder skeleton: budget per task type, deduplication, required items and `ContextOverflow`, layer quotas with the compression ladder, backfill, stable order, BP1–BP3 hints and the context manifest;
    - the `token_usage` rollup as a worker maintenance task (minute watermark with a 5-minute overlap, idempotent);
    - `GET /projects/{id}/usage`, `GET /projects/{id}/cost`, `GET /orgs/{id}/usage`, and an "AI usage" card on the project page;
    - the `classify_document` worker job through the gateway, with structured output and the document excerpt as untrusted data.
  - **Exit criteria:**
    - (1) Met: `classify_document` runs router → budget → adapter → ledger end to end in the integration suite with a stand-in provider, and records the classification. Ingestion (P4) will enqueue it.
    - (2) and (3) Met since slice 3.
    - (4) Open: the seed and verify flow exist; a platform admin must verify the dates against the providers' pricing pages.
    - (5) Open: the live Anthropic cache smoke needs a real key and the owner's approval, because it spends money.
  - **Not in this slice:** the admin Models page usage column (the org report's `group_by=model` serves it), plan-time estimates and per-unit costs (P3/P4), the counting endpoint for `prefix_tokens`, and retrieval for the ContextBuilder (P3).

---

### P3 — Agent orchestration + Sandbox MVP · W7–W10 · exit **M1**

**Objective:** a durable orchestrator running role-based agents that edit a git workspace and validate work with real execution in sandboxes.

| Epic | Tasks |
|---|---|
| **E3.1** Orchestration schema | `0009_orchestration`: `execution_runs`, `execution_tasks`, `task_dependencies`, `agent_definitions`, `agent_executions`, `agent_messages`, `task_artifacts`, `approvals`, `file_leases`, `quality_gate_results`, `test_runs`, `test_results`, `sandbox_environments` |
| **E3.2** Scheduler | Run state machine (`run_status`), task state machine (`task_status`), DAG validation (acyclic; overlapping ownership → implicit dependency), ready set with priority (critical path → priority → age), per-org/project concurrency limits, leases + heartbeats (lease 60 s), retries (max 3, one tier escalation), stagnation fingerprinting, timeouts, cancel/pause/resume, conditional tasks (`skipped`), approvals (`waiting_approval`), recovery on restart; property-based tests (hypothesis) for scheduling invariants |
| **E3.3** Agent runtime | Loop: `ContextBuilder.build` → `ModelRouter.select` → `BudgetManager.reserve` → provider call → tool calls → `settle` → persist `agent_messages`/`model_usage` → events; max 40 tool turns; `task.report` validated against per-role JSON schema; `human.ask`; `task.request_change` (04) |
| **E3.4** ToolGateway & tools | Canonical tools (00 §3.3): `fs.*` through `WorkspaceService` (path policy, leases), `git.diff`/`git.log`, `code.search_symbols` (basic), `context.*`, `exec.*` via `SandboxClient`, `task.*`, `human.ask`; per-role allowlists; argument validation; audit of denials |
| **E3.5** Workspace service | Git repo per project, run branch per run, worktree per parallel task, commit per completed task, merge at integration checkpoints, conflict → `integrator` task, checkpoints = annotated tag + `project_versions` row |
| **E3.6** Playbooks & roles | `PlaybookLoader`: render selected skill sections + `references/` with template variables, strip host-specific instructions, sha256 provenance per `agent_execution`, token measurement per playbook (≤ 6k tokens target); seed `agent_definitions` for all 16 roles with tool allowlists and output schemas |
| **E3.7** Sandbox MVP | `sandbox-runner`: `POST /sandboxes`, `POST /sandboxes/{id}/exec` (argv, cwd, env allowlist, timeout), log streaming, `stop`, `destroy`, reaper; HMAC-signed requests; hardening flags per 09; limits per 00 §3.5; allowlisted egress proxy for installs; images `python312`, `node22`; `SandboxClient` in worker |
| **E3.8** Gates v0 | `install`, `compile`, `unit_tests`, `backend_start` runners producing gate result v2 strictly from evidence; v1 `aif-gate-result` parser retained |
| **E3.9** Self-correction v0 | Gate failure → `debugging` task with error evidence + owning module context → fix → gate rerun; max 3 cycles; stagnation → `blocked` / `needs_human_input` |
| **E3.10** FastAPI adapter v0 + planner | `TechnologyAdapter` interface; FastAPI adapter (detect/init/install/test/dev); LLM planner emitting a validated task DAG for small backend projects |
| **E3.11** UI | Execution Workspace v0 (tasks left, events centre, logs right), Agent Monitor, approvals inbox, Pause/Resume/Cancel, project status badge |
| **E3.12** Memory projection v0 | Write `.ai-factory/DESCRIPTION.md`, `ARCHITECTURE.md`, `plans/<run>.md` (CLI plan format with immutable `## Original Request`) to the workspace |

- **Deliverables:** orchestrator, agent runtime, tool gateway, workspace, sandbox MVP, gates v0, UI v0.
- **Dependencies:** P2 (gateway, budgets, memory), P1 (jobs/events).
- **Exit criteria (M1):** (1) Demo prompt "Create a FastAPI service with /health and an in-memory /items CRUD, with tests" → plan → tasks → code → `pytest` passes in a sandbox (`unit_tests` gate `pass` with stored exit code and log) → checkpoint tag. (2) **TS-N**, **TS-O (run-level)**, **TS-K (basic)** green in CI. (3) **AS-06, AS-07, AS-08** first demonstrable. (4) **TS-Q** extended to workspaces and sandboxes passes. (5) Hardening flags verified by an automated container-inspect test.
- **FR coverage:** FR-AGT-01…15, FR-PRJ-04/06/07/08/11, FR-EXE-01…05/11, FR-QG-01 (core)/02/04/10, FR-TOK-03/04/08/09/12, FR-MEM-02/03/04/06/07, FR-PLG-01/02, FR-SEC-06/07/09, FR-UI-03/04/10.
- **Team:** Backend #1 (E3.2, E3.5), Backend #2 (E3.1, E3.8, E3.9), AI (E3.3, E3.6, E3.10), Platform (E3.7), Frontend (E3.11), QA (suites).
- **Risks:** largest phase on the critical path. Mitigation: E3.7 starts in W5 on the platform track; scheduler invariants are property-tested early; scope of the planner is limited to backend-only projects until P4.
- **Status (2026-11-05), slice 1 of P3, "orchestration schema and scheduler core" (E3.1, E3.2):**
  - **Done** (08 §A18, 05 §4.4):
    - `0009_orchestration` with the ten orchestration tables, the `agent_messages` partitions and the deferred foreign keys;
    - the plan validator (04 §10.3 V1, V2, V4, V8) and critical paths;
    - a pure scheduler (`decide`) used by the tick and by a Hypothesis property test that drives random graphs to completion and checks the scheduling invariants every tick;
    - `RunService`: run creation with one active run per project and idempotency, plan insertion, cancel/pause/resume, attempt outcomes (retry backoff, infrastructure retries, stagnation), and the manual task retry;
    - the tick: readiness, conditions, propagation, dispatch with file leases and concurrency limits, cancellation with a grace period, pause modes, the wall clock, run completion, and phase and project-status derivation;
    - the `run_orchestrate` worker job;
    - `GET /runs`, `/runs/{id}`, `/runs/{id}/plan`, `/tasks`, `/tasks/{id}`, and `POST` cancel, pause, resume and task retry.
  - **Not in this slice:**
    - E3.1's execution tables (`0011`: sandboxes, execs, test runs, gate results);
    - starting runs from the API (`/analyze`, `/plan`, `/execute`, with the planner, E3.10);
    - `task_execute` and the agent runtime (E3.3);
    - LISTEN-based wake-ups (the orchestrator polls every 2 s);
    - approvals, questions and timeouts beyond the wall clock;
    - recovery of lost `task_execute` jobs;
    - task `skip`, diffs and artifacts;
    - the execution UI (E3.11).
- **Status, slice 2 of P3, "workspace and tool gateway" (E3.4, E3.5):**
  - **Done** (08 §A19, 04 §8.6, 07 §8.4a):
    - `WorkspaceService`: the project repository, run branches, attempt worktrees, attempt commits, merges into the run branch (fast-forward or `-X patience`; conflicts aborted and reported), diff, log and immutable checkpoint tags. Hooks are disabled and the environment is fixed;
    - the path policy and lease globs;
    - bounded file operations and `fs.apply_patch` with the 07 §8.2 rules;
    - `ToolGateway`, with the 04 §8.2 pipeline and the workspace and control tools;
    - `AIFP_WORKSPACE_ROOT`.
  - **Not in this slice:** the agent runtime and task executor (E3.3), playbooks and `agent_definitions` (E3.6), sandbox tools (E3.7), index and context tools, and checkpoints as `project_versions`.
- **Status, slice 3 of P3, "agent runtime, task executor, playbooks" (E3.3, E3.6):**
  - **Done** (04 §7.6, 08 §A20):
    - 16 agent definitions, seeded as immutable rows;
    - platform playbooks and the `PlaybookLoader` (pinned sections, drift refusal, non-interactive rewrites, the 6,000-token L1 budget, deterministic output);
    - the agent runtime loop with every §7.3 stop condition, report validation against the diff, and the transcript and audit;
    - the `task_execute` executor: worktree, attempt, commit, merge under the project's lock, artifacts, and outcomes back to the scheduler.
  - **Result:** a dispatched task now runs end to end: scheduler, worktree, model turns through the LLM gateway, tools through the ToolGateway, commit and merge, a completed task, and a completed run. This is shown in the integration suite with scripted providers.
  - **Not in this slice:** sandboxes and `exec.*` (E3.7), gates (E3.8), self-correction (E3.9), the planner and run-start endpoints (E3.10), golden playbook snapshots, and per-role payload schemas.
- **Status, slice 4 of P3, "planner and run start" (E3.10, without the FastAPI adapter):**
  - **Done** (04 §10.4, 13 §2.9):
    - the `run_plan` job: the orchestrator role produces a task graph with structured output, validated in code, with two repair rounds and `planning_failed`;
    - `POST /plan` for plan-only runs;
    - `POST /execute`, building from a plan run or end to end from a prompt.
  - **Result:** the M1 demo path now works up to code merged into the run branch. A prompt is planned into tasks, the tasks run as agents in worktrees, and the work is merged. What remains is running `pytest` in a sandbox and the gates.
  - **Not in this slice:**
    - the `TechnologyAdapter` and FastAPI adapter (they come with the sandbox, E3.7);
    - plan approval, re-plan and triage;
    - `/analyze`.
  - **Docker:** the development machine's engine did not work when the sandbox slices were written; since it does, the runner's Docker tests (hardening and egress) have been run and pass (see 08 §C, slices 27 and 28).
- **Status, slice 5 of P3, "sandbox interface, FastAPI adapter, gates v0" (E3.8, E3.10 adapter, E3.7 interface):**
  - **Done** (08 §B7, §C12, §E4a; 05 rev 0010):
    - the execution and quality tables;
    - the `SandboxClient` interface, with `none` and the development-only `local` backend;
    - the FastAPI adapter v0;
    - `GateRunner` for `install`, `compile`, `unit_tests` and `backend_start`, with evidence-only status and gate result v2 rows, test runs and per-test results;
    - task gates in the executor before merge, where a failing gate becomes a counted failure with the evidence as its digest.
  - **Result:** on a development backend, the M1 path now includes real evidence. A FastAPI service written by an agent compiles, its pytest suite runs and is parsed, and the app starts and answers `/health` before the work merges. This is shown in the integration suite with scripted providers.
  - **Not in this slice:**
    - the container sandbox-runner (E3.7, blocked here on Docker);
    - `exec.*` tools;
    - checkpoint and final gates and the checkpoint tag;
    - the debugging loop (E3.9).
- **Status, slice 6 of P3, "checkpoints, final validation, self-correction" (E3.9, A16):**
  - **Done** (08 §B8):
    - checkpoint and final gates on the run-branch head, run through a `gate_run` job;
    - immutable checkpoint tags and `project_versions` rows, `main` fast-forwarded on the final checkpoint, and the project's current version set;
    - the §B5 loop: debugging tasks with the gate evidence, stopping on a repeated fingerprint, after three cycles, or when a debugging task does not complete;
    - §B6: a run with final gates completes only after they pass on its final commit, and gates that cannot run fail it.
  - **Result:** the M1 exit flow runs end to end on a development backend with scripted agents:
    1. plan, tasks and merged code;
    2. final gates with real `pytest` evidence;
    3. the checkpoint tag;
    4. a completed run.

    A bug that only the final tests catch is fixed by a debugging task on its second cycle.
  - **Still open for M1:** the container sandbox (E3.7), the live demo with a real model (it needs the owner's key and approval), and the execution UI wiring (E3.11, frontend session).
- **Status, slice 7 of P3, "project context and agent tools" (E3.12, rest of E3.4):**
  - **Done:**
    - the `.ai-factory/` projection (14 §10): DESCRIPTION, ARCHITECTURE, RULES and the run plan in the CLI formats. It is committed on the run branch before checkpoint gates run, so checkpoint tags and `main` carry it;
    - checkpoint versions record the memory snapshot (14 §11);
    - `context.get_spec`, `context.get_architecture` and `context.get_decisions` over project memory;
    - `exec.run` and `exec.logs`, with the 09 SC-39 command policy, evidence rows and archived output. They are offered only on isolated sandboxes (08 §C12), so they become usable with the container runner.
  - **Not in this slice:** `code.*` (it needs the index, P5), `exec.start_service`, `exec.stop_service` and the container runner (E3.7), and the remaining projection files.
- **Status, slice 8 of P3, "project memory during a run" (14 §5, §9, §12):**
  - **Done:**
    - execution summaries from task reports;
    - ADR-lite decisions with repeats, conflicts and architect supersession, projected to `decisions.md`;
    - role notes from `task.report.learnings`, screened for secrets and capped at 50;
    - known issues opened and resolved by checkpoints;
    - each attempt's context now carries its role's notes (L2), a decision index (L3), and its upstream summaries and open issues (L6). Agents see what was already built and what is broken (AS-07).
  - **Not in this slice:** the interrupted-attempt digest, issues for blocked tasks, and summaries produced by LLM tasks (project, architecture and module summaries).
- **Status, slice 9 of P3, "recovery of interrupted attempts" (08 §A14, 14 §12.2):**
  - **Done:**
    - a lost worker's attempt continues instead of starting over. Its uncommitted work becomes a `[wip]` commit, and the continuation runs in the same worktree with a required L6 digest (tool calls, files, diff). It counts as a continuation, not a retry;
    - the third loss of an attempt becomes a counted infrastructure retry;
    - fencing: a stalled worker replaced by a continuation stops at its next turn and applies nothing.
  - **Not in this slice:**
    - reconciling a worker lost during the merge step;
    - a recovery scan for task jobs whose queue deliveries ran out;
    - the sandbox-runner reconciliation (E3.7).
- **Status, slice 10 of P3, "change requests and merge conflicts" (04 §9.3, 08 §A15.3):**
  - **Done:**
    - `task.request_change` inserts follow-up tasks for the files' owners, or an integrator when nobody owns them. The requester waits and resumes with an uncounted attempt once they merge;
    - a merge conflict inserts an integrator conflict-resolution task with the attempt's diff. The original task completes with the resolution's merge;
    - a failed follow-up blocks the task that waits for it.
  - **Not in this slice:**
    - non-blocking change requests and turn-boundary notices to running owners;
    - shared-file and dependency micro-tasks;
    - re-plan triage (04 §10.1 rows 2–5).
- **Status, slice 11 of P3, "triage and re-plan" (04 §10.1 rows 3–5, 08 §A6.3):**
  - **Done** (04 §10.5):
    - a failing run is triaged before it fails. This happens when it is stuck, or when 30% of the tasks at one dependency depth failed or blocked. At most 2 rounds per run, each dropped after 15 minutes without an answer;
    - the orchestrator role diagnoses the failures and either declines or proposes a re-plan diff. The diff can add tasks, change pending, ready, retrying, failed or blocked tasks (which reopens them with fresh attempts, together with what they blocked), or remove such tasks;
    - the diff is checked by rules R1–R6 with two repair rounds, then applied under the run lock in one transaction with a new plan version, a `replan_diff` artifact and events. Completed, running and waiting work is never touched;
    - a run that is still stuck fails with `all_blocked` and the triage on record.
  - **Result:** a task that fails three times no longer ends the run on its own. The orchestrator can narrow it, retry it, or replace it with smaller tasks, and the run continues to completion. This is shown in the integration suite with a scripted orchestrator and agents.
  - **Not in this slice:**
    - re-plans requested by the user after requirement changes (row 2, with the P4 requirements);
    - plan approval of re-plans (08 §A12);
    - triage questions for the user;
    - per-task `failure_triage`.
- **Status, slice 12 of P3, "landing recovery and dead jobs" (08 §A14):**
  - **Done:**
    - a landing receipt on the agent execution after the task's own gates pass. A worker lost while merging, storing artifacts, writing memory or completing the task is finished from it without another model call. The merge commit is recorded before the status change and never merged twice;
    - a merge left half done in the run worktree is undone before the next merge;
    - an execution left open after its outcome was applied is closed when its job returns;
    - jobs whose deliveries ran out no longer strand their work. A dead task job retries the attempt as infrastructure (lost workers) or fails the task (a failing handler), a dead gate job fails its checkpoint, a dead planner job fails the run once, and a dead triage job ends its round. Migration `0011_job_recovery` indexes dead jobs.
  - **Result:** no failure of a worker or of the queue leaves a task, checkpoint or plan `running` forever, and work that already merged is never redone. This is shown in the integration suite by stopping workers at each landing step and by killing jobs.
  - **Not in this slice:** the sandbox-runner reconciliation (E3.7).
- **Status, slice 13 of P3, "questions and plan approval" (E3.2 approvals, E3.3 `human.ask`, 13 §2.13):**
  - **Done** (04 §9.4, 08 §A12):
    - agents ask with options, a default and the impact;
    - beyond 3 open questions in a run, a question with a default is answered with it and recorded as a decision;
    - editors answer through the API. The task resumes with an uncounted attempt and sees the answer;
    - unanswered questions expire after 72 h and block their task;
    - plan approval: a planned run waits (`waiting_approval`) when the project or organization requires it, or by default for feature, modernize and migrate runs;
    - approve continues the run, and reject cancels it (`plan_rejected`). A changed payload hash is refused, and an approval left 7 days expires as a rejection through a worker maintenance task;
    - the inbox endpoints `GET /approvals`, `GET /approvals/{id}`, `POST …/approve`, `POST …/reject`, `GET /questions` and `POST /questions/{id}/answer`, audit-logged, with the `approval.*` and `question.*` events. `openapi.json` is regenerated for the frontend session.
  - **Not in this slice:**
    - budget, destructive-DB, egress, upgrade and deployment approvals (each with its feature);
    - approval of triage re-plans;
    - `/execute` `options.skip_plan_approval`;
    - the inbox UI (frontend session).
- **Status, slice 14 of P3, "budgets during a run" (E2.6 policies in runs, 07 §7.6, 08 §A12 `budget_overrun`, AS-08):**
  - **Done** (07 §7.6b):
    - a used-up task or retry budget blocks only its task;
    - a used-up project budget with `pause_for_approval` raises one `budget_overrun` approval and holds the run in `waiting_approval`. The refused task waits, uncounted, and no further model call is made;
    - with `stop`, or the organization budget, the run becomes `budget_exhausted`;
    - the tick checks budgets before planning and dispatch; refused planner and triage jobs suspend the run the same way, and a triage round is given back;
    - approving with `increase_usd` raises the limit (audited) and the run continues. Reject or expiry leaves it `budget_exhausted`;
    - starting a run without an approval path, or resuming a `budget_exhausted` one before a raise, is `402 budget_exhausted`;
    - `budget.*` events carry the 13 §3.3 fields. `openapi.json` is regenerated for the frontend session.
  - **Result:** a run that reaches its budget stops before the call that would exceed it, and either waits for a maintainer's increase or ends `budget_exhausted` until the budget is raised. This is shown in the integration suite with scripted agents, the real gateway and the API.
  - **Not in this slice:**
    - run budgets (`/execute` `budget_usd`);
    - the per-role and per-run limits (07 §7.2);
    - the loop guards (07 §7.7);
    - history-based estimates.
- **Status, slice 15 of P3, "loop guards" (07 §7.7, 04 §7.3, 08 §A9):**
  - **Done** (07 §7.7a):
    - an attempt ends as a counted failure on a third identical tool call with nothing written in between (`repetition`), eight tool turns without progress (`no_progress`), the same failing command three times (`stagnation`) or 45 minutes (`attempt_timeout`);
    - every model call of a run is counted (`llm_calls`) when its budget is reserved. Over the project's `max_llm_calls_per_run` (default 3,000) the run pauses with `call_limit`, the refused attempt is given back, and resume is `409` until the limit is raised;
    - runs show `paused_reason` and `llm_calls`. `openapi.json` is regenerated for the frontend session;
    - 07's run wall-clock row now matches 08 and the code (`failed` / `wall_clock_exceeded`).
  - **Result:** no agent loop and no run can spend without bound. A stuck attempt ends within a few turns, and a run stops at its call limit for a person to decide.
  - **Not in this slice:** the per-role token limits (07 §7.2) and the 2-hour task total (08 §A9).
- **Status, slice 16 of P3, "run and task views" (13 §2.10-2.11):**
  - **Done:**
    - the run timeline (events oldest first without log lines, filters and cursor pages);
    - a task's diff from its landed attempt in the 13 §2.15 structured or unified format, from a pure parser of `git diff` text;
    - a task's artifacts, listed and read inline, or downloaded when they are in the object store;
    - the maintainer's skip. A mandatory task needs `force` and a reason, a skipped task unblocks its dependents, and the skip is audited. It uses the new permission `project:skip_task` (09). `openapi.json` is regenerated for the frontend session.
  - **Result:** the agent monitor and task drawer can show what happened in a run, what each task changed and produced, and a maintainer can unstick a run by skipping a task.
  - **Not in this slice:** the live diff of a running attempt (it needs workspace reads in the api, with 13 §2.15) and requirement-coverage impact of a skip (P4).
- **Status, slice 17 of P3, "run options and run budgets" (13 §2.9, 07 §7.1):**
  - **Done:**
    - `/execute` `options.skip_plan_approval`, refused with `409 approval_required` when the settings require approval explicitly;
    - `options.max_parallel_tasks`, applied by the tick's capacity;
    - `budget_usd`, a run-level budget in the chain between project and task. It is capped by what the project has left, has the project's policy and is enforced, approved and raised at run scope like the project's;
    - every Run shows `budget` (its cap and settled spend). `openapi.json` is regenerated for the frontend session.
  - **Result:** a user can start a build with its own spending cap and parallelism, and skip a default plan approval that no setting enforces.
  - **Not in this slice:** `/analyze`, storing the prompt as a document (P4), and approval of triage re-plans.
- **Status, slice 18 of P3, "plan approval of re-plans" (08 §A12, 04 §10.5):**
  - **Done:**
    - when a run needs plan approval, a triage round's valid re-plan is held as a `plan` approval (`details.replan = true` with the diff, diagnosis and report) and the run waits;
    - approve checks the diff again against the graph as it is then and applies it, or refuses with `409` when it no longer fits (nothing half applied);
    - reject or expiry records the round and lets the run continue without it;
    - a suspended run gives the round back and asks again after the resume.
  - **Result:** the person who approves plans also approves every change triage makes to them.
  - **Not in this slice:** triage questions for the user, and user-requested re-plans after requirement changes (P4).
- **Status, slice 19 of P3, "orchestrator wake-ups" (08 §A6.3):**
  - **Done:**
    - the worker LISTENs on `run_wakeup` through the reconnecting broker the api uses for SSE, now with its channel as a parameter;
    - `run_orchestrate` waits for its run's wake-up between ticks, with the 2 s poll as the fallback and for timers, and ticks at least 50 ms apart.
  - **Result:** a run reacts as soon as a task's outcome, an approval, an answer, a cancel or a pause commits, instead of at the next poll.
  - **Not in this slice:** a longer poll interval while the listener is connected (the poll still drives the timers).
- **Status, slice 20 of P3, "basic code index and symbol lookup" (E3.4, 14 §7-§8):**
  - **Done:**
    - migration `0012_code_index` with the five index tables of 05;
    - basic extractors with no new dependencies: Python through the standard library's `ast`, TypeScript/JavaScript through a lexical scanner. Other languages are listed without symbols;
    - the `index_codebase` job (queue `indexing`), queued after every merge into a run branch. It reads changed blobs from git objects, updates only changed and deleted files, and lets the next run take the previous run's index over;
    - `code.search_symbols` and `code.get_symbol` for every role with the `@read` group. They overlay the attempt's own changes on the index, so results always match the worktree.
  - **Result:** agents find where classes, functions and types are defined, and read one definition with its members, instead of grepping file by file.
  - **Not in this slice:** `code.related` and the dependency edges, retrieval inside the context builder (14 §8 steps 3-8), tree-sitter and the P5 languages, and framework extractors.
- **Status, slice 21 of P3, "dependency edges and `code.related`" (E3.4, 14 §7-§8):**
  - **Done:**
    - the extractors record imports: Python `import`/`from … import` with relative imports made absolute; TS/JS `import`/`export … from`, `require` and `import()`;
    - index updates write file-level `imports` edges and naming-convention `tests` edges. Python modules resolve by dotted name, or by suffix in `src`-style layouts; script specifiers by path with the usual extensions, `index` files and `@/`/`~/` under the nearest `src`. Packages are marked external;
    - changed files keep their rows, so edges into them stay valid. Edges into a deleted file become unresolved and resolve again when a matching file appears;
    - `code.related` returns a file's or symbol's imports, importers (symbol users first) and tests, with an optional second ring, including the attempt's own changes.
  - **Result:** agents and the planned debug-task grants (08 §B5) can see what a change touches and which tests cover it.
  - **Not in this slice:** `tsconfig` paths, call and inheritance edges, package-dependency edges from manifests (P5), and retrieval inside the context builder (14 §8 steps 3-8).
- **Status, slice 22 of P3, "code context for attempts" (E3.3, 14 §8, 07 §5.6):**
  - **Done:**
    - every agent attempt's first message now carries code. The owned files come in full with their sha256, and the files the task names, mentions or fails on, plus their tests, come in L5. The files they import and the files that import them come in L4 as outlines;
    - the query plan is deterministic (owned paths, names and paths in the task, paths in the last failure), with fixed priorities per kind of candidate and at most 40 files;
    - the files have raw, excerpt (signature outline, named symbols in full) and pointer forms, which the ContextBuilder fits to the budget and records in the manifest;
    - retrieval is best effort: a failure leaves the attempt with its tools.
  - **Result:** agents start with the code they must change and its surroundings, instead of spending their first turns reading files.
  - **Not in this slice:** full-text search over files, module summaries in L4, hub damping and recency boosts, and the query-expansion call (14 §8).
- **Status, slice 23 of P3, "history management in attempts" (E3.3, 07 §5.6-5.7):**
  - **Done:**
    - before every model call, past 85% of the attempt's budget, tool results older than the last 6 tool turns become one-line stubs, and the model's own text and tool calls stay;
    - when that is not enough, the execution ends `interrupted`/`context_full` and continues at once from a checkpoint (`[wip]` commit and digest) through the lost-worker continuation path. The third checkpoint in an attempt is a counted `context_overflow` failure;
    - a provider's `ContextTooLarge` rebuilds the first message at 70% of the budget, or clears all but the last two tool turns, once;
    - migration `0013_context_error_classes` adds both error classes.
  - **Result:** long attempts stay inside the model's context window instead of failing on their size.
  - **Not in this slice:** a model-written `partial` report at the checkpoint (the digest carries the work), and the +10 pp estimator margin.
- **Status, slice 24 of P3, "task total and token limits" (08 §A9, 07 §7.2, E3.2 timeouts):**
  - **Done** (07 §7.7b):
    - the 2-hour task total: the summed wall clock of a task's executions against `execution_tasks.timeout_s`. An attempt is stopped with `task_timeout` when the task's time runs out before its own 45 minutes, a task with no time left fails before an attempt starts, and a failure that would retry fails the task instead (terminal; triage may take it over). A manual retry adds at least 45 minutes and a re-planned change gets a fresh 2 hours. Migration `0014_task_timeout_error_class`;
    - `max_tokens_per_agent_role`, a project setting that caps each listed role's tokens in one run. The gateway's new reserve guard refuses the call that would go over it after its reservation, in the same transaction, so the check is exact under concurrency and the refusal rolls back. The run pauses with `role_token_limit` and the role, limit and needed tokens in `summary.paused_limit`; the attempt is given back. The tick holds back the role's ready tasks, and resuming is `409` until the limit covers what was needed;
    - `max_tokens_per_task`, a project setting for the token limit of new task budgets (default 400,000);
    - `openapi.json` is regenerated for the frontend session (`ProjectSettings`).
  - **Result:** no task runs for longer than its total, and a maintainer can cap what each kind of agent spends in a run, the debugging loop in particular, with the run waiting for them at the cap.
  - **Not in this slice:** `max_tool_turns_per_attempt` and `max_tokens_per_project` as settings, and per-run limits for planner and triage calls beyond the call limit.

- **Status, slice 25 of P3, "debug-task grants" (E3.9, 08 §B5):**
  - **Done:**
    - a checkpoint's debugging task may change only the files the failing gates name and their neighbours: what they import (read from git at the gated commit), naming-convention tests, and their importers from the code index. These are bounded by the plan's owned paths, at most 30;
    - the task's spec lists the suspected files, and its exact-file grants put them in full in its first message (slice 22);
    - with no file named, the grants stay the plan's owned paths;
    - path mentions (`aifp/indexing/mentions.py`) are shared by the code context and the grants.
  - **Result:** debugging tasks start at the failure and touch less, so their fixes conflict less with other work.
  - **Not in this slice:** grants from symbol-level edges (calls) and widening the grants when a debugging task asks for more (`task.request_change` covers that for now).

- **Status, slice 26 of P3, "upstream contracts and recency in code context" (E3.3, 14 §4 L5, §8):**
  - **Done:**
    - an attempt's code context now includes the files its completed upstream tasks reported changing (priority 0.6, L5). A `frontend_dev` task sees the API its `backend_dev` dependency wrote, even when its spec does not name it;
    - candidates already changed in this run (`main` to the attempt's base commit) get +0.1 (`S_recent`).
  - **Result:** dependent tasks start from the contracts they build on.
  - **Not in this slice:** hub damping, recency across earlier runs, full-text search over files, and module summaries (14 §8 steps 3-4).

- **Status, slice 27 of P3, "container sandbox runner" (E3.7, 08 Part C, 09 SC-18/SC-28):**
  - **Done:**
    - the `sandbox-runner` service: sandboxes, execs and services over signed requests, with the SC-28 hardening (non-root user, read-only root, no capabilities, `no-new-privileges`, no network, PID/memory/CPU limits without swap), env and path validation, a host limit and the reaper;
    - the `python312` and `node22` sandbox images;
    - the worker's `runner` backend, which gives gates and agents' `exec.*` an isolated place to run. Gates report `error`, not `fail`, when the runner is unavailable;
    - the dev Compose file gives the runner the Docker socket and the workspace volume, and `.env.example` documents the new settings.
  - **Result:** generated code can run in a hardened container instead of on the worker host.
  - **Not verified here:** Docker does not work on the development machine, so `tests/test_docker.py` (the M1 container-inspect check) is written but has never run. It must be run on a host or CI runner with Docker before M1 is claimed.
  - **Not in this slice:** the egress proxy (so `install` stays `not_run`), service sidecars, runner-side log streaming, resource-based admission, and previews.

- **Status, slice 28 of P3, "sandbox egress for installs" (E3.7, 08 §C8, 09 SC-32, 12 §6):**
  - **Done:**
    - the runner attaches a sandbox to the egress proxy's internal network for one command and sets the proxy variables, then detaches it;
    - the Squid configuration of 12 §6, a proxy service in the dev Compose file, and the settings in `.env.example`;
    - the `install` gate runs on a runner with egress (`AIFP_SANDBOX_EGRESS=true`), with the adapter's registry profile;
    - the `unit_tests` gate's report moved into the workspace so it works in a container.
  - **Result:** a project's own dependencies can be installed inside the sandbox, from an allowlist of registries.
  - **Not verified here:** Docker does not work on the development machine, so the network switch and the proxy have only run against a simulated engine.
  - **Not in this slice:** per-profile host lists, org-specific allowlist additions with `network_egress` approval, the git port's host list (P5), and dependency caches (08 §C6).

---

### P4 — Build from scratch · W11–W14 · exit **M2 (MVP)**

**Objective:** prompts and PRD packs become running, tested full-stack applications for the Tier A matrix, with basic preview and export.

| Epic | Tasks |
|---|---|
| **E4.1** Ingestion pipeline | Extractors: `pypdf` + `pdfplumber`, `python-docx`, `openpyxl`, CSV, Markdown, JSON/YAML, OpenAPI validation, SQL DDL parsing (`sqlglot`), images → vision description; chunking with source locations; `t1_light` metadata/classification; `security-scan.py` wrapped as a module for injection flags; exact-duplicate detection |
| **E4.2** Requirements & unified spec | `0015_requirements_architecture`: `project_requirements`, `requirement_links`, `project_architectures`, `project_modules`; requirements analyst outputs (FR/NFR, stories, acceptance criteria, modules); cross-document findings (conflicts, duplicates, missing specs, version differences, API/DB inconsistencies); questions and assumptions; traceability matrix; `impl_status` computation from evidence |
| **E4.3** Design tasks | Architect (architecture artifact + `ARCHITECTURE.md`), database (schema, migrations, seeds, ORM: SQLAlchemy + Alembic for FastAPI; Prisma for Express/NestJS), contract-first OpenAPI, frontend API client generation from the same spec |
| **E4.4** Stack adapters | React + Vite + TS, Next.js, FastAPI (full), Express (TS), NestJS, PostgreSQL sidecar, SQLite; app-type templates (§5.3 of 02) as a Should |
| **E4.5** Role playbooks for generation | `uiux`, `frontend_dev`, `backend_dev`, `integrator`, `testing` (unit/API/frontend), `code_review`, `security` (basic: dependency audit, gitleaks, SAST-lite), `devops` (Dockerfile, Compose, `.env.example`, GitHub Actions), `documentation` |
| **E4.6** Gates | `db_migration` (apply on fresh DB + downgrade one step), `frontend_start`, `build`, `api_tests`, `integration_tests` (basic), `code_review`, `security` (basic), `requirements_coverage`, `runtime` (basic health + log patterns) |
| **E4.7** Basic preview | `preview-gateway` v0: single service, signed token, dev domain `*.preview.localhost:8200`; `preview_sessions`; start/stop; idle stop (30 min); iframe in the right panel |
| **E4.8** Basic export | `0016_preview_export_secrets`: `export_jobs`; `git archive` of a checkpoint → gitleaks secret scan → exclusions (`.env*`, keys, internal `.ai-factory/` files) → README/`.env.example` presence check → ZIP → signed URL |
| **E4.9** Code index v0 | `0012_code_index` (built in P3 slice 20): `codebase_indexes`, `code_files`, `code_symbols`, `code_edges`; tree-sitter for Python, TS/JS/TSX (P3 uses `ast` and a lexical scanner); incremental by changed files; retrieval used by `ContextBuilder` |
| **E4.10** UI | Full Mode A New Project flow; requirements & traceability view; file explorer (Monaco read-only, search, G/M indicators) + diff; cost dashboard; delivery screen (basic); pre-run cost estimate |
| **E4.11** Add-feature on generated projects | `feature` run kind with impact analysis for projects created in Mode A (FR-MOD-09) |
| **E4.12** Scenario suites & nightly eval | Replay fixtures and CI suites **TS-A, TS-B, TS-C, TS-I, TS-J, TS-K, TS-L (basic), TS-M (basic)**; nightly real-model eval workflow with budget cap (§11) |

- **Deliverables:** MVP: build from prompt/PRD; basic preview and export; analytics.
- **Dependencies:** P3.
- **Exit criteria (M2):** (1) **AS-01** (basic preview) and **AS-02** demonstrable; **AS-06/07/08** complete; **AS-09** basic; **AS-10** first demonstrable. (2) **TS-A, B, C, I, J, K, M (basic)** green in CI. (3) Nightly eval: SM-01 ≥ 70% on TS-A/B/C for 5 consecutive nights; SM-02 ≤ 20 min; SM-04 ≤ USD 3; SM-05 ≥ 60%. (4) Internal alpha users onboarded with a feedback channel.
- **FR coverage:** FR-DOC-04…13, FR-REQ-01…07, FR-BLD-01…12, FR-QG-03/05…09/11, FR-PRV-01/02/04/06, FR-EXE-06/07, FR-DEL-01…03/07, FR-TOK-10/11, FR-MEM-08 (generated), FR-MOD-09, FR-SEC-08/10, FR-UI-05…08.
- **Team:** Backend ×2 (E4.1, E4.2, E4.8, E4.9), AI (E4.3, E4.5), Platform (E4.4 images, E4.7), Frontend (E4.10), QA (E4.12).
- **Risks:** generation quality below SM-01 → prioritize templates (E4.4) and contract-first design; narrow AS-01 scope to the defined fixture expectations.
- **Status, slice 1 of P4, "text document ingestion" (E4.1, 03 §8.1, 14 §6.1 step 1):**
  - **Done:**
    - the `ingest_document` job: uploads become `document_chunks` with structure and source lines. Markdown follows its headings, with tables and code blocks as their own chunks; CSV becomes row groups; OpenAPI (JSON or YAML) becomes one chunk per operation and schema; SQL becomes one chunk per `CREATE TABLE`; other text and source files are split by size;
    - status transitions and the `document.status_changed` and `document.ingested` events;
    - an exact duplicate is ingested without chunks; a `classify_document` job follows each ingested document.
  - **Not in this slice:** PDF, DOCX, XLSX and image extraction (they need new packages; such documents stay `uploaded` with `metadata.ingestion.reason = needs_extractor`), the SC-38 injection scan and quarantine (slice 2), and `doc.read_chunk`.
- **Status, slice 2 of P4, "injection scan and secret redaction on ingest" (E4.1, 09 SC-38):**
  - **Done:**
    - every ingested chunk is redacted, then scanned with the CLI scanner's rules. Critical chunks are quarantined, warnings keep their findings, and the document records a scan summary;
    - the pattern table is a checked snapshot of the CLI scanner's, so both flag the same things;
    - `document.ingested` carries the document's `injection_verdict`.
  - **Not in this slice:** releasing a quarantined chunk, scanning repositories and web results, and `doc.read_chunk`.
- **Status, slice 3 of P4, "chunks API, quarantine release and `doc.read_chunk`" (E4.1, 13 §2.7, 09 SC-38):**
  - **Done:**
    - `GET …/chunks` with verdicts and findings, `POST …/chunks/{id}/release` for maintainers (audited, with an event) and `POST …/reprocess`. Releases survive a reprocess when the chunk's content is unchanged;
    - the `doc.read_chunk` agent tool: list, search and read documents, never returning quarantined chunks;
    - `openapi.json` is regenerated for the frontend session.
  - **Result:** the requirements analyst can read what the user uploaded, and a person decides about anything the scan held back.
  - **Not in this slice:** PDF, DOCX, XLSX and image extraction, and images through vision.
- **Status, slice 4 of P4, "PDF, DOCX and XLSX extraction" (E4.1):**
  - **Done:**
    - new backend dependencies: `pypdf`, `python-docx` and `openpyxl`;
    - `aifp/documents/binary.py` extracts PDFs page by page, DOCX bodies with their heading structure and tables, and XLSX sheets as row groups;
    - the parsers run in a separate child process with a 120 s limit and a minimal environment, so a hostile file cannot hang or crash the worker. Corrupt, password-protected and too-slow files fail with a reason and can be reprocessed;
    - chunks carry their page (`page_from`/`page_to`), and the document its `page_count`. The scan and redaction of slice 2 apply unchanged.
  - **Not in this slice:** `pdfplumber` table extraction, OCR for scanned PDFs (they ingest with `note: no_text`), images through vision, legacy `.doc`/`.xls`, and classification from extracted text (the classifier still reads only text files).
- **Status, slice 5 of P4, "requirements store and API" (E4.2, 05 §4.3, 13 §2.14):**
  - **Done:**
    - migration `0015_requirements_architecture`: `project_requirements`, `requirement_links`, `project_architectures` and `project_modules`, with tenant RLS;
    - `aifp/requirements/service.py`: stable keys per kind, creation by agents and users, traceability links, filters, user edits with versions and audit, and conflict resolution;
    - the `/requirements` list, detail, create and edit routes; `openapi.json` is regenerated (additive).
  - **Not in this slice:** extraction of requirements from documents (the analyst), the unified spec and its `/spec` route, `/traceability`, the architecture routes, and `impl_status` from gate evidence (08 §B4).
- **Status, slice 6 of P4, "structured requirements, `/spec` and `/traceability`" (E4.2, 14 §6.1 step 3, 13 §2.14):**
  - **Done:**
    - the `extract_structured_requirements` job, queued by ingestion for documents with OpenAPI operations or schema entities: one requirement per operation (linked to its endpoint) and per entity, each citing its chunk. It is idempotent, adds only a source link when the endpoint or entity already has a requirement, and never uses a quarantined chunk;
    - `GET /spec`: the specification as Markdown with conflicts, ambiguities and sources;
    - `GET /traceability`: the matrix with coverage totals, also as CSV;
    - `openapi.json` is regenerated (additive).
  - **Not in this slice:** requirements from prose (the model-driven analyst), conflict and duplicate detection across documents, document precedence, and writing the specification into project memory for `context.get_spec`.
- **Status, slice 7 of P4, "requirements analyst" (E4.2, 14 §6.1 step 3, 06 `extract_requirements`):**
  - **Done:**
    - the `extract_requirements` job: the analyst reads a document's prose in batches through the LLM gateway (routing, budgets, ledger) with a JSON-schema answer, and writes requirements, their sources and acceptance criteria through the store;
    - quarantined chunks never reach the model, and document text is wrapped as untrusted data;
    - `POST /requirements/extract` queues it for a project's documents; results are recorded on each document, and a rerun does not duplicate;
    - `openapi.json` is regenerated (additive).
  - **Verified with scripted model answers only.** A run against a real model needs a provider key on the worker and has not been done.
  - **Not in this slice:** semantic duplicate detection (only identical titles are merged), conflict detection and document precedence (14 §6.1 steps 5-8), gap analysis, and the `/analyze` run that will wrap extraction.
- **Status, slice 8 of P4, "requirements coverage" (E4.6 `requirements_coverage`, 08 §B4):**
  - **Done:**
    - a task that completes is linked `implemented_by` to the requirements it was planned for;
    - the `unit_tests` gate reads `@pytest.mark.req(...)` markers from the test files (`aifp/gates/markers.py`, static, nothing is imported) and stores them in `test_results.requirement_keys`;
    - the `requirements_coverage` gate (`aifp/requirements/coverage.py`) computes `impl_status` and `impl_evidence` for every in-scope requirement from completed tasks and the tests that passed at the validated commit, adds `verified_by` links, and returns `fail` / `warn` / `pass` by priority, or `not_run` when the project has no requirements;
    - no migration and no API change: `/requirements` and `/traceability` show the computed status.
  - **Not in this slice:** TypeScript markers (`// @req`), the coverage table as an artifact, and the planner being required to cover every `must` requirement.
- **Status, slice 9 of P4, "duplicates and conflicts" (E4.2, 14 §6.1 steps 5, 7, 8):**
  - **Done:**
    - `aifp/requirements/unify.py` compares a project's live requirements on their words, without a model;
    - duplicates (same words, same numbers) are merged: one is kept with every source, the others become `duplicate`;
    - the same statement with different numbers is a conflict; document precedence picks the winner and the others become `superseded`, or, without a single winner, all become `conflicting` with `impl_status = needs_human_input`;
    - `POST /requirements/unify` runs it, and the `unify_requirements` job runs it after an extraction that added requirements;
    - `openapi.json` is regenerated (additive).
  - **Not in this slice:** model confirmation of borderline pairs (they are only counted), conflicts that are not numeric (`POST` vs `PUT`, contradicting prose), document versions (step 6), per-project precedence, and the batched question to the user.
- **Status, slice 10 of P4, "the analyze run" (E4.2, 13 §2.9, 03 §8.1 step 4):**
  - **Done:**
    - `POST /analyze` creates an `analyze` run; the tick queues one `run_analyze` job and ends the run with its outcome;
    - the job stores the prompt as a PRD document (`prompt-<n>.md`), ingests the selected documents, extracts requirements (structured and with the analyst), unifies them and records `summary.analysis`;
    - every step is idempotent, so a retried job continues; a run with nothing analysable fails with the reason;
    - `openapi.json` is regenerated (additive).
  - **Verified with scripted model answers only.**
  - **Not in this slice:** repository analysis (`include_repository` is `422`), gap analysis, suspending on a budget refusal in the middle of an analysis (the refusal is recorded per document), and `/plan` and `/execute` storing their prompt as a document.
- **Status, slice 11 of P4, "architecture store" (E4.3, 13 §2.14, 04 §11.2):**
  - **Done:**
    - when an architect task completes, the `architecture_spec` in its report is validated and stored as a new `project_architectures` version with its `project_modules` (`aifp/requirements/architecture.py`); an unchanged spec is not stored again;
    - the requirements a module names are assigned to it, and the rendered architecture is written to the `architecture_summary` memory, which `context.get_architecture` and `ARCHITECTURE.md` already read;
    - `GET /architecture`, `/architecture/versions` and `/modules`;
    - `openapi.json` is regenerated (additive).
  - **Verified with scripted model answers only.**
  - **Not in this slice:** the gates on the spec (every module maps to a requirement, a valid OpenAPI contract), a person's approval of a draft, the API contract artifact, module status changes during the build, and the `database` role's `db_design`.
- **Status, slice 12 of P4, "the db_migration gate" (E4.6, 08 §B2):**
  - **Done:**
    - adapters describe their migrations; the FastAPI adapter uses Alembic when `alembic.ini` exists;
    - the gate applies the migrations to a fresh database, takes the last one back and applies it again; a migration that cannot be reversed or re-applied fails the task attempt or the checkpoint with the command's output as evidence.
  - **Limit (lifted in slice 13 for the container runner):** the fresh database is SQLite on the local development backend.
  - **Not in this slice:** the schema dump diff, baseline data for Modes B and C, and the other E4.6 gates (`frontend_start`, `build`, `api_tests`, `integration_tests`, `code_review`, `security`, `runtime`).
- **Status, slice 13 of P4, "PostgreSQL for sandboxes" (E4.4, 08 §C5):**
  - **Done:**
    - the runner starts a hardened PostgreSQL sidecar per sandbox on a private internal network and hands out empty databases (`POST /v1/sandboxes/{id}/databases`);
    - the worker's client asks for one (`SandboxClient.database`), and the `db_migration` gate uses it, so migrations are proven on PostgreSQL when the backend is the runner;
    - the `python312` sandbox image has `psycopg` 3.
  - **Verified on real Docker** (runner test and a manual end-to-end run through the backend client); the gate itself is tested against the local backend, where it uses SQLite.
  - **Not in this slice:** a database for the `unit_tests` and `backend_start` gates and for agents' `exec.run` (slice 14), MySQL/Redis sidecars, persistent preview volumes, and counting sidecars in host capacity.
- **Status, slice 14 of P4, "a database for tests, start and agents" (E4.4, E4.6):**
  - **Done:**
    - `unit_tests` and `backend_start` get their own empty PostgreSQL database where the backend has one; `backend_start` applies the migrations first;
    - an agent's `exec.run` commands get one database for the attempt, and the tool description says so.
  - **Verified** with a test backend that answers database requests like the runner (the commands receive the right environment); the commands were not run against a real PostgreSQL in these tests. The real sidecar is covered by slice 13.
  - **Not in this slice:** seed data before `backend_start`, and a test that runs these gates through a live runner (slice 15).
- **Status, slice 15 of P4, "gates through a live runner" (E4.4, E4.12):**
  - **Done:** `tests/integration/test_gates_on_runner.py` (marker `docker`) starts the sandbox-runner from its own virtualenv and runs a task whose `compile`, `db_migration`, `unit_tests` and `backend_start` gates execute in a hardened container against the PostgreSQL sidecar: PostgreSQL-only DDL up, down and up again, a test on its own empty database, and a server that answers `/health` from the migrated schema. Afterwards no container is left.
  - **It passes on Docker 29.6 with `runc`.** It is skipped without Docker, the images or the runner's virtualenv, so CI needs those to keep it running. gVisor is still untried.
- **Status, slice 16 of P4, "API and integration test gates" (E4.6):**
  - **Done:**
    - `api_tests` runs the API suite against a started backend with its migrated database, with the server's address in `APP_BASE_URL`;
    - `integration_tests` runs the integration suite with the migrated database;
    - the FastAPI adapter keeps the suites in `tests/api` and `tests/integration`, and the unit suite no longer runs them.
    - the `testing`, `backend_dev` and `database` playbooks tell agents what these gates expect: the suite directories, `APP_BASE_URL`, `DATABASE_URL`, `/health`, requirement markers and reversible Alembic migrations.
  - **Verified** on the local backend and, for `api_tests`, in a real container through the live runner.
  - **Not in this slice:** `frontend_start` and `build` (slice 17), `code_review`, `security`, `runtime`, `e2e_tests` and `regression_tests`.
- **Status, slice 17 of P4, "the React/Vite adapter and the frontend gates" (E4.4, E4.6):**
  - **Done:**
    - the `react-vite-ts` adapter, and detection of a frontend at the root or in `frontend/`, `web/`, `client/`, `ui/`;
    - one sandbox per work directory and image, so backend and frontend commands run in their own images;
    - `install` and `compile` per stack; the `frontend_start` and `build` gates;
    - on Windows the local development backend ends a service's whole process tree, so a dev server started through `npm` does not stay behind.
  - **Verified** on the local backend and in a real `node22` container, with a frontend whose scripts are plain Node programs.
  - **Not verified:** a real Vite project (`npm ci` through the egress proxy, `tsc`, `vitest`).
  - **Not in this slice:** a backend in a subdirectory, Next.js/Express/NestJS adapters, the frontend playbook's conventions, and `e2e_tests`.
- **Status, slice 18 of P4, "a real Vite project end to end" (E4.4, E4.12):**
  - **Done:**
    - a real React + Vite + TypeScript project passes `install`, `compile`, `unit_tests`, `frontend_start` and `build` in the `node22` image through the live runner, with the install going through the egress proxy;
    - `npm install` without a lockfile, `npm ci` with one;
    - the platform's exclude patterns in every project repository, so dependencies, bytecode and platform files are never committed.
  - **Not in this slice:** a lockfile written back to the repository after the first install, a dependency cache between sandboxes (every install downloads again), and pnpm/yarn.
- **Status (2026-11-12), slice 19 of P4, "gate results and test runs through the API" (E4.10 testing center, 13 §2.20):**
  - **Done:**
    - `GET /projects/{id}/gates` (latest result per gate type of a run, the latest run by default; `history=true` pages every result newest first) and `GET …/gates/{gate_result_id}` (the stored gate result v2 with its evidence references);
    - `GET …/tests` (filters `run_id`, `suite_kind`, `status`), `GET …/tests/{test_run_id}` and `GET …/tests/{test_run_id}/results` (`status=failed` also returns errors);
    - read-only: every status comes from the rows the gate runner wrote from exit codes and parsed reports;
    - the web UI's testing center and the delivery screen's gate table use these routes through the generated types.
  - **Evidence:** `tests/integration/test_quality_views.py` drives a final checkpoint that fails and is then fixed by a debugging task, and reads both states through the API as a project viewer; another organization's user gets `404`.
  - **Not in this slice:** `GET …/tests/{id}/report` (the raw report), `POST …/tests/run` (the `test` run kind), and links from a gate result to its logs (the log endpoints of 13 §2.19 do not exist yet).
- **Status (2026-11-12), slice 20 of P4, "agents and attempts through the API" (E3.11 agent monitor, 13 §2.12):**
  - **Done:**
    - `GET /projects/{id}/agents`: one row per role with tasks in a run (the latest run by default), with the status derived from the role's current task, the model and tier of its latest attempt, and token and cost sums;
    - `GET …/agent-executions` (filters `run_id`, `task_id`, `role`, `status`) and `GET …/agent-executions/{id}` (routing decision, context manifest, validated output);
    - `GET …/agent-executions/{id}/messages`, the transcript by `seq`, and `GET …/agent-executions/{id}/usage`, the attempt's model calls from the ledger;
    - `GET /agents/definitions`, the role catalogue;
    - the web UI's agent panel lists a role's attempts and opens each transcript as plain text.
  - **Evidence:** `tests/integration/test_agent_views.py` runs a scripted attempt and reads the monitor, the attempt, its transcript and its calls as a project viewer; the `system` entry holds the playbook role and prefix hash only; another organization's user gets `404`.
  - **Not in this slice:** `GET …/agent-executions/{id}/playbook` (the rendered playbook text is not stored, only its hash).
- **Status (2026-11-12), slice 21 of P4, "basic export" (E4.8, 13 §2.23, 09 SC-44):**
  - **Done:**
    - migration `0016_export_jobs` (`export_jobs`, tenant table with RLS);
    - `POST /projects/{id}/exports` queues a `source_zip` of a checkpoint; `GET …/exports`, `GET …/exports/{id}`, `GET …/exports/{id}/download` and the `GET …/export` alias;
    - the `export_build` worker job reads the checkpoint's tree from the workspace, leaves out secret-bearing files, dependency and build outputs, logs and the platform's internal `.ai-factory/` state, scans the rest with the platform's credential rules, and stores a ZIP with a `SECURITY_REPORT.md`, its size and SHA-256;
    - a finding fails the job with `export_blocked_secrets` and the paths and rule names, never the values;
    - the download is an attachment, audit-logged, valid for 24 hours (`410` afterwards);
    - `export.status_changed` events; the web UI's export list and delivery download use the routes.
  - **Evidence:** `tests/unit/test_export_rules.py` (path rules, scan, plan, report) and `tests/integration/test_exports.py`, which exports a checkpoint that passed its final gates, checks the ZIP's contents against its recorded SHA-256, the options, the expiry and the audit rows.
  - **Differences from the plan:** an export is always of a checkpoint; `version_id: null` means the project's current checkpoint and answers `409` when there is none (the plan checkpoints the current head first). The scanner is the platform's own rule set; gitleaks, the exact-match check against the organization's credentials and per-finding overrides come with the full pipeline (P9), so every finding blocks for now. The README and `.env.example` checks are recorded in the scan summary and do not block. Migration `0016` holds `export_jobs` only; `preview_sessions` and `project_env_secrets` arrive with their features.
- **Status (2026-11-12), slice 22 of P4, "the runtime gate, basic" (E4.6, 08 §B2):**
  - **Done:**
    - the `runtime` gate starts the backend the way a deployment does (the adapter's new production command: no reload, two workers for FastAPI) on a new database with the migrations applied;
    - it passes only when the health path answers `200`, keeps answering on three further probes, and the server's log has no failure lines (a traceback, an unhandled exception, a crash, or a line at `ERROR`, `CRITICAL` or `FATAL` level);
    - each failure is a blocker with the log line and its number; the start is recorded as the gate's evidence.
  - **Evidence:** `tests/integration/test_runtime_gate.py` runs it on a real FastAPI service as a local process: a quiet healthy service passes, and one that is healthy but logs an error at start fails and does not merge. `tests/unit/test_gates.py` covers the log patterns and the production command.
  - **Not in this slice:** the frontend served from its built assets, `browser.check` on key routes with console errors, and Compose-style multi-service start; they need the preview runtime and the Playwright image (P7). The gate is not in the default final gates yet.
- **Status (2026-11-12), slice 23 of P4, "the code_review gate" (E4.6, 04 §11.5, 08 §B2):**
  - **Done:**
    - a task of role `code_review` reports its findings in `role_payload.findings`; code computes the gate result v2 from them (a finding blocks when it is an `error` with high confidence or validated; other errors and warnings make it `warn`), and stores it as a task-scope `code_review` gate result with the reviewed commit;
    - blocking findings go to the files' owners as a change request (the mechanism of slice 10): the review task waits, and reviews again after the fixes merge, which records a second gate result;
    - a report without `findings`, or with findings that do not follow the contract, is `output_invalid` and records no verdict;
    - the reviewer's playbook states the contract.
  - **Evidence:** `tests/unit/test_review_gate.py` (verdict rules, invalid payloads, the change request) and `tests/integration/test_review_gate.py`: a blocking finding fails the gate and opens a fix task for the file's owner; after the fix the second review records `warn` and the task completes; the results are read back through `GET /gates`.
  - **Not in this slice:** the planner adding review tasks by itself for tasks of medium or higher complexity, the `code_review` gate at the final checkpoint (a review of the whole run's diff), the reviewed diff hash and report artifact as evidence references, and the nightly check of the reviewer against seeded defects (11 §Evals).
- **Status (2026-11-12), slice 24 of P4, "reviews in every plan, and at checkpoints" (E4.6, 08 §B2):**
  - **Done:**
    - plan rule **V9**: the planner's graph gets a `review_code` task after each implementation task (`implement_backend`, `implement_frontend`, `implement_db_migration`) it sized `m` or `l`, unless the plan already reviews that task; the review reads what the task owns and carries its requirements. The planner's rules ask for an honest size and say the platform adds the reviews;
    - the `code_review` gate at a checkpoint: the run's task reviews, each at its latest verdict. It fails while a review still has blocking findings (and lists them with the review task), warns when any review warns, and does not run when nothing was reviewed.
  - **Evidence:** `tests/unit/test_orchestrator_core.py` (which tasks get a review; a plan that already reviews one is left alone; plain validation adds nothing) and `tests/integration/test_review_gate.py` (the final gate is `not_run`, then `fail` with the open finding, then `pass` after the fix and the second review).
  - **Cost:** each added review is one more agent attempt per sized task. Tasks without a size are not reviewed.
  - **Not in this slice:** `code_review` in the default final gates (a plan or checkpoint has to list it), and one review of the whole run's diff by a reviewer at the final checkpoint.
- **Status (2026-11-12), slice 25 of P4, "feature runs on generated projects" (E4.11, FR-MOD-09, 13 §2.17):**
  - **Done:**
    - `POST /projects/{id}/features` starts a `feature` run from `{description, document_ids, constraints, regression: {suites}}`. The project needs a validated checkpoint (`409` otherwise);
    - the planner's brief for a feature run says it changes an existing, working codebase, lists the constraints and the project's files from the code index (paths and line counts, no content), and gives the rules for such a plan;
    - plan rule **V10**: a feature plan has an `impact_analysis` task, and every implementation task comes after one; a plan without it is returned to the planner with the problem;
    - the final checkpoint of a feature run always includes the regression suites it was started with (`unit` → `unit_tests`, `api` → `api_tests`, `integration` → `integration_tests`), so the existing tests run again on the changed code;
    - the plan waits for approval by default, as 08 §A12 says for feature runs;
    - the web UI's Start dialog offers "Add a feature" on a completed project, with a description and what must not change.
  - **Evidence:** `tests/unit/test_orchestrator_core.py` (V10), `tests/unit/test_feature_plan.py` (the brief and the regression gates) and `tests/integration/test_feature_runs.py`: the endpoint's checks, the stored parameters, a first plan without impact analysis rejected with V10 and a second one accepted, the V9 review added, the regression gates on the final checkpoint and the pending plan approval.
  - **Not in this slice:** `require_baseline_pass` (a test run on the unchanged code before the feature; the endpoint answers `422` when it is asked for), an `impact_report` artifact with its own approval, and features on imported repositories (P5/P6).
- **Status (2026-11-12), slice 26 of P4, "the organization dashboard" (E4.10, 13 §2.4):**
  - **Done:** `GET /orgs/{org_id}/dashboard?window=7d|30d|90d`: project counts by state, attempts running now and failed in the window, the run success rate, the build success rate (compile and build gates) and the test pass rate, tokens and cost from the usage ledger, the latest activity across projects and the most recently active projects. Only projects the caller can see contribute. The web UI's overview and analytics pages use it.
  - **Evidence:** `tests/integration/test_dashboard.py`: an empty organization has zeros and no rates; after a scripted task with real gates the rates and counts match the rows; an organization member outside a private project sees none of it, and sees no costs even after joining it; another organization gets `404`.
  - **Not in this slice:** the organization event stream (13 §3.4) that would refresh the dashboard live; the page refetches instead.
- **Status (2026-11-12), slice 27 of P4, "files, search, diffs and commits" (E4.10 file explorer, 13 §2.15):**
  - **Done:**
    - `GET /projects/{id}/files` (tree), `/files/content`, `/files/raw`, `/files/search` (fixed-string text search and path search), `/files/diff` (two refs), `/files/status` and `GET /projects/{id}/commits`, all with `project:view_code`;
    - refs `head`, `baseline`, `v<n>`, `run:<n>` and a commit SHA;
    - `aifp/workspace/reader.py` reads through git plumbing on stored objects only: nothing is checked out or executed, and request paths are compared with git's paths, never used on the filesystem;
    - setting `AIFP_API_WORKSPACE_ACCESS` (`auto`, `none`, `local`): the routes exist only where the api may read the workspaces, which is local development and CI; `local` is refused in other environments;
    - the web UI's file explorer, code viewer, search, diff and commit list use the served shapes.
  - **Evidence:** `tests/unit/test_workspace_reader.py` (path hygiene, listings, path search, the setting's rule) and `tests/integration/test_file_views.py`, which reads back what a scripted agent committed through every route, checks the download headers, the refs and paths that are `404`, the paths that are `422`, and that another organization sees nothing.
  - **Decision recorded:** the production topology (12 §3) gives the api no workspace volume, and this slice does not change that. Serving files there needs reads routed through the worker or the sandbox-runner (08 §C, the `/v1/workspaces/{project_id}/files` endpoint planned for the split topology); until then the routes are absent in staging and production and the UI says so.
  - **Not in this slice:** `task:<task_id>` refs, `mode=regex` and `mode=symbol` search, per-commit stats, and the explorer's generated/modified flags on tree entries.
- **Status (2026-11-12), slice 28 of P4, "the security gate, basic" (E4.6, 08 §B2, 04 §11.6):**
  - **Done:**
    - the `security` gate scans the files git tracks at the commit with the platform's credential rules (those of ingest redaction and export, 09 SC-38/SC-44): a credential, or a secret-bearing file such as `.env` or a private key, is a blocker with the path and the rule, never the value;
    - it runs each stack's dependency audit (`pip-audit` for FastAPI with a `requirements.txt`, `npm audit` for React/Vite with a lockfile) in the sandbox where it has egress, and reads the tool's JSON report: `critical` and `high` block, lower severities and advisories without a severity are warnings;
    - when an audit cannot run (no egress, the tool is missing, no report), the gate says so in its reason and is at most `warn`;
    - migration `0017_security_gate_evidence`: `security` may record a result without a sandbox command, because its secret scan's evidence is the commit.
  - **Evidence:** `tests/unit/test_security_gate.py` (the scan, both report parsers, the adapters' audit commands) and `tests/integration/test_security_gate.py` on a local sandbox without egress: clean code is `warn` with "dependency audit not run", and a committed provider key fails the gate, is stored without its value and does not merge.
  - **Not verified here:** the audits themselves have only been parsed from sample reports; `pip-audit` and `npm audit` have not run in a sandbox, because the development machine has no working Docker and the local sandbox has no egress. The sandbox images also need `pip-audit` installed.
  - **Not in this slice:** gitleaks, SAST (semgrep), the `security` role's own findings, `composer` and `dotnet` audits, and the gate in the default final gates.
- **Status (2026-11-12), slice 29 of P4, "the Express adapter" (E4.4, 08 §E3):**
  - **Done:**
    - `ExpressAdapter` (`express-ts`): detected from a root `package.json` that depends on `express` (NestJS and React + Vite projects keep their own adapters); `npm ci`/`npm install`, `tsc --noEmit`, `npm run build` when defined, `vitest` with a JUnit report (`tests/api` and `tests/integration` as their own suites), `npm run dev` and `npm run start`, health probe `GET /health`, `npm audit` with a lockfile;
    - adapters can now give a started server its environment (`service_env`): a Node server reads `PORT` and `HOST`, and `NODE_ENV=production` in the `runtime` gate. The start, API-test and runtime gates pass it on.
  - **Evidence:** `tests/unit/test_gates.py` (detection against NestJS and React projects, the commands, the environment) and `tests/integration/test_express_gates.py`: a Node backend passes `backend_start` with `npm run dev` and `runtime` with `npm run start`, each finding its port in `PORT`.
  - **Not verified here:** the install, compile and test commands against a real Express and TypeScript project (they need an install with network access); the integration test's server is a plain Node program.
  - **Not in this slice:** database migrations for Node (Prisma, Knex), so `db_migration` is `not_run` for this stack; Jest; the Next.js and NestJS adapters; SQLite.
- **Status (2026-11-12), slice 30 of P4, "the NestJS and Next.js adapters" (E4.4, 08 §E3):**
  - **Done:**
    - `aifp/adapters/node.py`: what the Node adapters share (reading `package.json`, npm install, `tsc`, `npm audit`, a server configured by `PORT`/`HOST`); Express now builds on it;
    - `NestAdapter` (`nestjs`): detected from `@nestjs/core` and tried before Express, which a NestJS project also depends on; Jest with `jest-junit` (the report path goes in `JEST_JUNIT_OUTPUT_FILE`); the scaffold's `test/jest-e2e.json` is the integration suite; `npm run start:dev` and `npm run start:prod`;
    - `NextAdapter` (`nextjs`): a frontend detected from `next`; `npm run dev` / `npm run start` with the host and port as arguments, `npm run build` into `.next/`;
    - adapters name their build directory, so the `build` gate measures and cleans `.next/` as it does `dist/`; a test command can carry environment variables.
  - **Evidence:** `tests/unit/test_gates.py`: NestJS wins over Express for a project with both dependencies, its Jest commands and suites, Next.js as a frontend in `web/` with its commands and build directory, and a Vite project still going to the React/Vite adapter. The Express, frontend and FastAPI gate suites still pass.
  - **Not verified here:** neither adapter has run a real NestJS or Next.js project through the gates (that needs an npm install with network access); only their detection and commands are tested.
  - **Not in this slice:** a `build` step before NestJS's `start:prod` in the `runtime` gate (the `build` gate is frontend-only), Node database migrations, and SQLite.
- **Status (2026-11-12), slice 31 of P4, "the scenario harness and the first scenario" (E4.12, 11 §6-§7):**
  - **Done:**
    - `tests/scenarios/harness.py`: `ScenarioRunner` starts a run with `POST /execute` and pumps the worker's jobs in-process with the real handlers (the tick, the planner, each dispatched task, each due checkpoint, the export job), then reads everything back through the public API;
    - `tests/scenarios/test_build_from_prompt.py`: a prompt becomes a plan, three tasks (one of them the review the platform adds), commits, a final checkpoint that passes `compile`, `unit_tests`, `backend_start`, `runtime`, `security` and `code_review`, a completed project and a scanned ZIP. It asserts on the run, the tasks, each gate's evidence, the test results, the agents and a transcript, the files on the main branch, the commit history, the export, the timeline's order and the organization dashboard;
    - the `scenario` marker for `tests/scenarios`, `local_postgres.py scenario` and `just test-scenarios-local`.
  - **What stands in:** the model is scripted (the scenario supplies the plan and the agents' tool calls) and the sandbox is the local development backend. The API, PostgreSQL with RLS, the git workspaces, the gates' commands and their parsed reports are real.
  - **Not in this slice:** the `ReplayProvider` variants of TS-A, TS-B, TS-C and the others, which replay recordings of real-model runs: recording them needs a provider key and a budget (11 §13). Also the React frontend half of TS-A, the `install`, `db_migration`, `api_tests` and `requirements_coverage` gates in a scenario, the nightly real-model evaluation, and running the scenarios in CI.
- **Status (2026-11-12), slice 32 of P4, "SQLite for the start gates and the production build before `runtime`" (E4.4):**
  - **Done:**
    - without a database service, `backend_start`, `api_tests` and `runtime` now apply the project's migrations to a new SQLite file in the work directory and start the server on it, as `db_migration` already did. The file and its journal files are removed when the server stops or the migration fails. `metrics.database` says `sqlite` or `postgres`;
    - `runtime` runs the backend adapter's production build first (`npm run --if-present build` for Express and NestJS), so NestJS's `start:prod` has its `dist/`. A failed build is the blocker `runtime-build` and nothing is started. A build directory the gate created is removed afterwards; `metrics.built` records whether a build ran.
  - **Tests:** a FastAPI service whose `/health` reads a migrated table passes both gates on SQLite and leaves no file behind; a Node server whose `start` runs the build's output passes `runtime`, and a failing build fails it.
  - **Not in this slice:** a project that declares SQLite as its own database (08 §E, the `.aifp-data/` file) and migrations for Node (Prisma, Knex). A project whose migrations are PostgreSQL-only fails these gates on the local backend, which has no database service; the container runner is unaffected.
- **Status (2026-11-12), slice 33 of P4, "Prisma and Knex migrations for the Node adapters" (E4.4):**
  - **Done:**
    - `node_migration(root)` in `aifp/adapters/node.py`: a Prisma plan (`prisma migrate deploy`, no downgrade) or a Knex plan (`migrate:latest`, `migrate:down`), used by the Express and NestJS adapters;
    - `Migration.down_one` may be None and `Migration.sqlite` says whether the SQLite stand-in is usable. `db_migration` applies a tool without a downgrade twice, and is `not_run` with a reason when the tool needs a database service the sandbox does not have;
    - the database playbook tells agents what the gate expects from a Node project.
  - **Tests:** the plans are unit-tested; the gate's two new paths (no downgrade, no stand-in) run in an integration test with a plain Node script in the tool's place.
  - **Not verified:** the real `prisma` and `knex` commands against a real database. That needs the container runner (Docker) with its PostgreSQL sidecar and an install. Prisma also downloads its engines from `binaries.prisma.sh` at install, which the `npm` egress profile may not allow.
  - **Not in this slice:** TypeORM, Sequelize and Drizzle migrations.
- **Status (2026-11-12), slice 34 of P4, "file reads through the worker" (13 §2.15, 12 §3):**
  - **Done:**
    - `aifp/workspace/views.py`: the six read operations behind the file endpoints (`tree`, `blob`, `search`, `diff`, `status`, `commits`) as data in, data out. The routes in `api/v1/files.py` now check access, turn the ref into a git target and call one operation;
    - `aifp/workspace/remote.py`: `LocalReads` (the api reads the workspace) and `WorkerReads` (the api inserts a `workspace_reads` row and a `workspace_read` job, a worker runs the operation and stores the answer, the api polls, returns it and deletes the row);
    - migration `0018_workspace_reads` (a tenant table with RLS), the handler in the worker, and `AIFP_API_WORKSPACE_ACCESS=worker`, which `auto` now selects outside local and CI. This lifts the limit recorded in slice 27: the file endpoints are served in staging and production.
  - **Tests:** the whole file-endpoint test runs twice, once per deployment; the routed run uses a real `Worker` on the real queue and checks that no request row is left, and that an unanswered read is `503`.
  - **Limits of the routed path:** an answer waits for the worker's queue poll (1 s interval by default) and for a free job slot, so a worker whose slots are all taken by long agent jobs delays file reads; `/files/raw` is limited to 8 MiB because the bytes travel through the database; finished `workspace_read` rows stay in `jobs` like every other job.
  - **Not verified:** a deployed staging stack with the api and worker in separate containers; the test runs both in one process.
  - **Not in this slice:** a wake-up for the worker (`NOTIFY`) or a reserved slot for reads, and the runner's `/v1/workspaces/{project_id}/files` endpoint for the split topology (08 §C).
- **Status (2026-11-12), slice 35 of P4, "express slots and a wake-up for file reads" (13 §2.15, 08 §A7):**
  - **Done:**
    - `WorkerConfig.express_types` and `express_slots`: job types a person is waiting on are claimed into slots of their own, so a worker whose ordinary slots are all taken by agent or gate jobs still answers them. `AIFP_WORKER_EXPRESS_SLOTS` (default 2); `workspace_read` is the only express type;
    - `queue.notify_workers` sends `NOTIFY job_wakeup` with the request; the worker listens (a second `EventBroker`) and looks at the queue at once instead of at its next poll. Without the listener the poll still finds the job.
  - **Tests:** with one ordinary slot held by a long job, a second long job queued and a 30-second poll interval, an express job enqueued with a notification finishes within 5 seconds.
  - **This lifts** the first limit of slice 34 (waiting for the poll and for a free slot). The 8 MiB limit of `/files/raw` stays.
  - **Not measured:** the latency of a routed read on a deployed stack.
- **Status (2026-11-12), slice 36 of P4, "the `empty` ref and the Files page on the served shapes" (13 §2.15, FR-UI-05):**
  - **Problem found:** for a project built from a prompt with no earlier checkpoint, `/files/status` returns `base_ref: null` (compared with nothing). The Files page labelled that "changed since baseline" and opened its diffs from `baseline`, a tag only imported projects have, so the diff was `404`.
  - **Done:**
    - API: the ref `empty` for `from` of `/files/diff` and `base` of `/files/status`, in both deployments;
    - UI: the Changes panel says "no earlier checkpoint to compare with" and diffs against `empty`; the compare picker offers "nothing (all files)"; search and status use the generated types and the hand parsers are removed.
  - **Tests:** the file-endpoint integration test covers `empty`; a page test checks the label and that the diff request carries `from=empty`.
  - **Not verified in a browser:** the running stack on port 8000 predates these endpoints (it needs migrations 0016 to 0018 and a restart).
- **Status (2026-11-12), slice 37 of P4, "versions, read-only" (13 §2.16):**
  - **Problem found:** the Versions page, the ref pickers of the Files page and the Delivery page all call `GET /versions`, which the backend did not serve although it has written `project_versions` since P3.
  - **Done:**
    - `api/v1/versions.py`: `GET /versions` (newest first, with `is_current`, `run_no` and the gate summary), `GET /versions/{version_id}` and `GET /versions/compare` (totals and changed files with line counts, no hunks; version ids or refs);
    - the `status` read operation takes `stats` and adds line counts (`git diff --numstat`), so compare works in both deployments without a new operation;
    - UI: `Version` and the compare body are the generated types, the tolerant compare parser is removed, and a version row shows "Current" and its run number.
  - **Tests:** an integration test lists, reads and compares the checkpoint of a validated run; a page test renders the served list.
  - **Not in this slice:** `POST /versions` (manual checkpoint) and restore, which write to the repository and belong to the worker (P9 in 13 §2.16).
- **Status (2026-11-12), slice 38 of P4, "test runs on demand" (13 §2.20, the `test` run kind):**
  - **Done:**
    - `POST /tests/run` starts a `test` run for the suites `unit`, `api` and `integration` on the project's current code;
    - `service.create_test_run`: the run has no planner and no tasks, only a `final` checkpoint with the suites' gates, so the tick goes straight to the gate job;
    - the gate job observes for a test run: no `.ai-factory/` projection, tag, version, fast-forward, known issue or debugging task. The project's status is not touched by a test run;
    - UI: the Testing page offers the three served suites (it offered `frontend` and `e2e`, which the API refuses).
  - **Tests:** an integration test builds a project, starts a test run, and checks that it records a test run and nothing else; a suite that cannot run fails the run with its reason. The page test checks the request body.
  - **Limits:** `ref` is only `head`; the run still creates its run branch and worktree (unchanged, at the main branch's commit); a failed suite reads as a failed run with `mandatory_gate_failed`, there is no separate reason for "the tests failed".
  - **Not in this slice:** end-to-end suites, running one stack's unit tests alone, and `GET /tests/{id}/report`.
- **Status (2026-11-12), slice 39 of P4, "sandboxes, commands and their output, read-only" (13 §2.19):**
  - **Done:**
    - `api/v1/logs.py`: nine read operations over `sandbox_environments` and `sandbox_execs`, which the gates and the agents' `exec` tools have written since P3: the sandboxes, one record per command (with the gate results that cite it), a command's output as text, and `GET /logs` for the log view;
    - output is redacted again when it is served, and needs `project:view_code`;
    - UI: the Logs page uses the generated types, and a line's gate type puts test output under "Tests & gates".
  - **Tests:** an integration test reads the sandbox, the commands, a command's output and the log lines of a task's gates, with filters, pages and a stranger's 404s. A frontend test that timed out when the suite ran loaded got a longer wait for its first lookup.
  - **Limits, from how output is stored:** per command, combined and as a tail of 4,000 characters unless the command was an agent's `exec` (archived in full). Lines have no timestamp of their own and no stdout/stderr split, and a running command shows nothing until it ends.
  - **Not in this slice:** live `log.lines` events, stopping a sandbox, the terminal, per-line storage and log retention.
- **Status (2026-11-13), slice 40 of P4, "log events when a command ends" (13 §2.19, 03 §10):**
  - **Done:**
    - `SandboxService.record_end` emits one `log.lines` event per ended command with the same redacted lines `GET /logs` serves (`source: sandbox`, `stream: combined`, `first_seq: 0`, `exec_id`, `sandbox_id`, `gate_type`, `status`, `exit_code`), so an open log view fills in without a reload and shows each line once;
    - UI: a live line carries its gate type, so test output lands under "Tests & gates" whether it arrived as an event or from the backfill.
  - **Tests:** the log integration test checks the event against the served lines and that the run timeline leaves log events out; a page test checks the tab of a live line.
  - **Limit:** the event is sent when the command ends, not while it runs. Streaming output line by line needs both sandbox backends to relay it (08 §C7), and the container runner cannot be exercised without Docker.
- **Status (2026-11-13), slice 41 of P4, "sources from a ZIP upload" (13 §2.8, 09 SC-25):**
  - **Done:**
    - `POST /repository/upload`, `GET /sources`, `GET /sources/{source_id}` (`api/v1/sources.py`, the new domain `aifp/sources`);
    - the upload goes through the archive checks uploaded documents already use (entry count, declared size, compression ratio, unsafe paths, links, encryption), is stored and handed to the `source_import` job;
    - the job unpacks into the empty repository (`WorkspaceService.import_baseline`), commits `Import sources`, tags `aif/baseline`, records the `baseline` version as the project's current one and queues the code index. The archive's `.git/` and `.ai-factory/` are left out; a single top-level folder is unwrapped; the unpacked size is counted, not trusted;
    - only an empty project takes an import (no source, run or checkpoint), and a failed import leaves the repository empty again.
  - **Tests:** unit tests for unpacking (unwrapping, left-out directories, unsafe paths, size and entry limits); an integration test from upload to a browsable, versioned, testable project, with the refusals and a stranger's 404s.
  - **What this enables:** files, versions, exports, test runs and feature runs on imported code. The frontend's creation page already calls the upload and gates on the catalog; its files are being edited in another session and were not touched here.
  - **Not in this slice:** Git import (needs the `import` sandbox with egress), a secret or licence scan of imported code, repository analysis (`include_repository`), and replacing or re-syncing a source.
- **Status (2026-11-13), slice 42 of P4, "credentials in imported code are reported" (09 T-K2, SC-44 rules):**
  - **Done:** after the baseline commit the import job scans the imported files with the export's rules (`aifp.exports.rules`) and stores the result with the baseline version (`stats.secret_scan`); `GET /sources` shows it as `secret_scan`, and the `project.source_imported` event carries the counts. Paths and rule names only, never the matched values. A scan that cannot read the repository is logged and the import stands with `secret_scan: null`.
  - **Policy:** findings do not stop the import, because the code is the tenant's own; an export of the same files is still blocked by the export's scan.
  - **Tests:** the import integration test plants a key-shaped string and a `.env`, and checks that both are reported by path and that neither value appears anywhere in the response.
  - **Limits:** files over 2 MiB are not scanned and 256 MiB of text is read per import at most (`not_scanned_count` says how many were left); binary files are skipped.
  - **Not in this slice:** showing the findings in the UI (the creation page is being edited in another session), redaction of imported secrets before they reach a model's context (09 SC-38), and a licence or dependency check.
- **Status (2026-11-13), slice 43 of P4, "issued credentials do not reach the model through read tools" (09 T-K2, 04 §8.2):**
  - **Gap:** secret files (`.env`, key files) were already unreadable to agents, but a key inside an ordinary file, or printed by a command, reached the model through `fs.read`, `fs.search`, `git.diff`, the `code.*` tools and `exec.run` / `exec.logs`.
  - **Done:** the tool gateway replaces issued credentials (private keys; AWS, Anthropic, OpenAI, GitHub, Slack, Google and Stripe keys) with `«redacted:<rule>»` in what those tools return and reports `redacted: {count, rules, note}`. A write whose text contains a marker is refused with `redacted_content`.
  - **Why not every rule:** `credential_assignment`, `url_credentials`, `jwt` and `bearer_token` also match ordinary code and fixtures (`api_key = os.environ["API_KEY"]`, a development database URL). Hiding those would leave the agent unable to read or edit the file; they still apply to documents, logs and the export scan.
  - **Tests:** a unit test reads, searches and diffs a file with a planted key, patches around the hidden line, and checks both ways of writing a marker are refused.
  - **Limits:** a hard-coded password or a database URL with a real password in code is still shown to the model.
- **Status (2026-11-13), slice 44 of P4, "preview sessions: start, restart, stop" (E4.7, 08 Part D, 13 §2.18):**
  - **Done:**
    - migration `0019_preview_sessions` (one active preview per project; `sandbox_id` nullable and a `services` column, both noted against 05);
    - `aifp/preview/service.py`: the api records a request and queues a job; the worker's `PreviewManager` checks the checkpoint out in a detached worktree (`WorkspaceService.checkout_preview`), opens a `preview` sandbox, installs dependencies where the sandbox has egress, starts the backend and frontend dev servers and probes their health paths;
    - `GET /preview`, `POST /preview/start`, `/stop`, `/restart`; a maintenance task ends previews after four hours;
    - each service is a `sandbox_execs` row with origin `preview`, so its output reaches the log view when it stops;
    - UI: the Preview and Logs pages use the generated types and accept a sandbox that has no id yet.
  - **Tests:** two integration tests with a real server process on the local sandbox: start, a real HTTP request to the running application, restart (new port, old server gone), stop (server, sandbox and worktree gone), and an application that fails to start reported with the end of its output.
  - **Not verified:** the container runner (Docker) path of this slice. The manager uses the same sandbox client the gates use, but a preview has not been started in a container yet.
  - **Not in this slice:** opening the application from a browser (the preview gateway, the signed exchange URL and route registration on the runner), a database for the previewed application, the idle timeout, seeding and the terminal.
  - **Limit:** on the local development backend the server is a process of the worker that started it; another worker process cannot stop it, and it does not survive a worker restart.
- **Status (2026-11-13), slice 45 of P4, "a preview opens in a browser: signed links and the gateway" (E4.7, 08 §D3-D4, 09 SC-35/SC-36):**
  - **Done:**
    - api: `aifp/preview/tokens.py` signs exchange tokens (EdDSA, Ed25519) and `POST /preview/{preview_id}/url` issues a link on the preview's own host;
    - `preview-gateway` is no longer a stub: it verifies the token (signature, audience, expiry, preview, single use), sets the host-only `aifp_pv` cookie, looks the route up (signed, cached 30 s) and proxies HTTP and WebSocket upgrades. It keeps its cookie from the application, cleans the application's cookies, adds `frame-ancestors` and `X-Robots-Tag`, limits bodies to 25 MiB and shows plain pages for "starting", "stopped" and "did not answer";
    - route lookup in local development and CI: `GET /internal/preview-routes/{id}` on the api, backed by the SECURITY DEFINER function `aifp_preview_route` (migration `0020`), because there is no sandbox-runner there.
  - **Tests:**
    - gateway (vitest, real HTTP servers): the exchange, the cookie's attributes, proxying, header and cookie rules, redirects, used, foreign and forged tokens, a rotated token hash, a stopped preview, the route cache, a service's own host, a dead application, a WebSocket upgrade; one test verifies a token made by the Python signer;
    - api: the link, its claims and signature, and the signed route lookup (unsigned, wrong key, replay, unknown id);
    - cross-stack: one integration test starts the real gateway process against the real api and a previewed FastAPI app, opens the link, and reads and writes through the gateway.
  - **Not verified:** a browser (cookie partitioning inside the workspace's iframe, Safari), TLS, and the container runner path.
  - **Not in this slice:** the production route source (the sandbox-runner's `/internal/routes` and the worker registering routes there), so previews are openable only on the local development backend; the gateway's activity reports and the idle timeout; the per-preview rate limit; shared sessions across gateway instances; the terminal.
- **Status (2026-11-16), slice 46 of P4, "previews on the container runner" (E4.7, 08 §D3, 12 §4):**
  - **Found on a running stack:** with the container runner a preview started, but nothing could open it: the api had no signing key, and the gateway had no way to a service inside a sandbox container.
  - **Done:**
    - runner: `sandbox_runner/preview.py`. `PUT /v1/preview-routes/{id}` (worker key) puts each service's sandbox on its own internal network and attaches the gateway's container to it; `DELETE` detaches; destroying a sandbox ends its routes. `GET /internal/routes/{id}` answers the gateway, signed with the gateway's own key, which opens nothing else;
    - worker: `SandboxClient.publish_preview` / `withdraw_preview`; the preview manager binds services to every interface inside a container (they stay on localhost on the host backend) and publishes the route when the services answer;
    - routes: with a frontend, `/api` goes to the backend and the rest to the frontend, because the two run in different sandboxes and cannot reach each other;
    - gateway: the application is addressed as `localhost:<port>`, since dev servers refuse host names they do not know;
    - `deploy/scripts/dev_gateway.py` runs the gateway as a container beside a native stack, from the Node sandbox image that is already built.
  - **Verified on real Docker (a one-off run, not an automated test):** a service in a sandbox container answered through the gateway container; the sandbox could not reach the internet; withdrawing the route detached the gateway. The runner's logic is covered by three tests with the fake engine, the gateway by its 24 tests, the worker's local path by the preview integration tests.
  - **Not verified:** a full preview started from the UI on the runner with the real worker; a real browser; a frontend dev server (Vite) behind the gateway.
  - **Not in this slice:** a database for the previewed application, the frontend reaching the backend other than through `/api`, activity reports and the idle timeout, routes surviving a runner restart, and the terminal.
- **Status (2026-11-16), slice 47 of P4, "the terminal, runner half" (08 §C2, 13 §4):**
  - **Done:** `sandbox_runner/tty.py`: a shell inside the sandbox container, with its pseudo-terminal made in the container (`script`), so the runner needs none. Signed requests open it, type into it, resize it, read its output and close it; output has positions, so a reader that asks again gets the same characters, and one that fell more than 1 MiB behind is told how much it missed. Two shells per sandbox at most; destroying the sandbox ends them.
  - **Why not a WebSocket to the runner:** the runner has no WebSocket library, and long-polled signed requests are how the worker already follows a command there.
  - **Tests:** three tests with a fake shell (open, type, replay, resize, exit, limits, a destroyed sandbox, an engine without interactive commands).
  - **Verified on real Docker (a one-off run):** a shell in a sandbox container showed its prompt, ran a command, reported the asked window size, took a resize and returned its exit code.
  - **Not in this slice:** the api half (the ticket, the WebSocket, the limits, the recorded transcript), so the Terminal page is still gated.
- **Status (2026-11-16), slice 48 of P4, "the terminal, api half" (13 §4, 09):**
  - **Done:**
    - `POST …/sandboxes/{id}/terminal/ticket`: a 30-second, single-use ticket signed for the user, the browser session and the sandbox;
    - the WebSocket `…/sandboxes/{id}/terminal`: origin, session, ticket and permission checks, then a relay between the browser's frames and the runner's shell (`aifp/sandbox/tty.py`), with the input limits and the idle and session timeouts;
    - every session is recorded: a `sandbox_execs` row, the redacted transcript in the object store, and `terminal.open` / `terminal.close` audit entries.
  - **Tests:** two integration tests over a real WebSocket on a real port: a session relayed, resized, ended, recorded and audited; and the refusals (reused, forged and foreign tickets, another origin, a viewer, a stranger, oversized input, a full runner, no preview). The shell in these tests is a stand-in; the runner's real shell was checked on Docker in slice 47.
  - **Not verified:** the two halves together against a real runner, and the Terminal page in a browser.
  - **Not in this slice:** output coalescing and the output rate cap, tickets shared between api instances, a terminal on the local development sandbox backend.
- **Status (2026-11-16), slice 49 of P4, "a database for the previewed application" (08 §D2):**
  - **Done:** before the backend starts, the preview manager gives it a database and applies the project's migrations (`Migration.up`, recorded as a `sandbox_execs` row with origin `preview`). On the container runner that is the sandbox's own empty PostgreSQL database; on a backend without a database service it is a SQLite file in the preview worktree, when the migration tool can use one. A restart by the same worker keeps the database; a stop removes it with the sandbox and the worktree. A migration that fails makes the backend `error` with the end of its output, and the server is not started.
  - **Tests:** two integration tests on the local sandbox: an application reads and writes its migrated table and keeps the row across a restart; a failing migration is reported.
  - **Not verified:** the PostgreSQL path on the container runner (it needs the project's database driver installed in the sandbox, which the install step does where the runner has egress).
  - **Limits:** the database environment is kept in the worker's memory (it holds the sandbox database's password), so a restart handled by another worker, or after a worker restart, gets a new empty database. No seed data.
- **Status (2026-11-16), slice 50 of P4, "twelve stages, lost sandboxes, a worktree per preview, the look of generated frontends":**
  - **Done:** (1) plan rule V11: a `build` or `plan` run's plan always carries the twelve delivery stages; the validator adds the stage tasks the planner left out (`requirements-analysis`, `architecture-design`, `database-design`, `api-integration`, `security-review`, `deployment-setup`, `project-docs`) and orders them around the implementation tasks. (2) The worker's runner client creates a sandbox again, once, when the runner answers 404 for it (runner restart or reaper). (3) Each preview checks out its own worktree (`worktrees/_preview-<public id>`), removed when it stops, so a new preview no longer races the directory of the one it replaces. (4) Design brief for generated frontends: `uiux` v2 writes a design system (tokens, light and dark theme, layout shell, a named component set, inline SVG illustrations, `lucide-react` icons) and `frontend_dev` v4 builds every screen from it (page headers, stat-card dashboards, card lists with badges, skeletons, empty states, split sign-in); the planner makes the scaffold install `lucide-react`, gives `ui-shell` the `compile` and `build` gates and makes every screen depend on it.
  - **Tests:** unit tests for V11 and for the recreated sandbox; planner, preview and run-guard integration tests.
  - **Not verified:** a build with the new design brief has not been run with the real model yet, so there is no generated frontend to show for it; the brief is text the agents receive, not a check a gate enforces.
- **Status (2026-11-17), slice 51 of P4, "the pre-run cost estimate" (E4.10, FR-TOK-11, 07 §11.4):**
  - **Done:** when a plan is accepted (`plan` and `build` runs), `aifp/orchestrator/estimate.py` estimates its cost from the organization's latest 2,000 completed tasks (`model_usage.cost_usd` summed per task, every attempt included, zero-cost tasks left out): each task takes the p25/p50/p75 of its task type when that type has at least 5 samples, else of the whole organization's; with fewer than 5 samples in all, default figures by complexity (calibrated on the first real build, about $0.19 a task). The range is stored on `execution_runs.estimate` (`{p25_usd, p50_usd, p75_usd, basis: history|defaults, tasks, samples}`), carried on `run.plan_ready`, in plan-approval details and on `RunOut.estimate`. The Start dialog shows "Expected cost $a–$b, typically $c" for a ready plan; the Office run summary shows spent against expected.
  - **Also:** plan rule V12 (a literal owned path must lie in the role's write scope; the planner is told every scope) and V11 making planner-written docs and security-review tasks wait for the code, both from the LMS build.
  - **Tests:** unit tests for the quartiles and the fallbacks; an integration test (defaults in a new organization, exactly the recorded cost per task once ten finished tasks are in the history, the same figures on the run, its API and the event); Start dialog and run summary tests.
  - **Not done:** estimate accuracy as a KPI, and a cost figure for a build started from a prompt before it is planned (the plan does not exist yet). Runs on the `claude_session` backend record no per-call cost, so they do not feed the history.
- **Status (2026-11-17), slice 52 of P4, "where a run is heading" (07 §11.4 remaining-to-completion):**
  - **Done:** `RunOut.forecast` on active runs: the run's settled spend plus, per unfinished task (the tick's task counts), the plan estimate divided by its tasks (`basis: plan`), or the run's own average per completed task for runs planned before estimates (`basis: run`). A build started from a ready plan keeps that plan's estimate. The Office run summary shows "heading for $a–$b" while a run is active and "expected $a–$b" once it has finished.
  - **Tests:** unit tests for the forecast; the planner integration test checks the build keeps its plan's estimate, heads for it before any spend, and has no forecast once finished; run summary tests.

---

### P5 — Repository intelligence · W13–W15

**Objective:** understand existing repositories safely and thoroughly, without modifying them.

| Epic | Tasks |
|---|---|
| **E5.1** Import | Git URL validation (https only, DNS-resolved private-range blocking, no redirects to private IPs), one-time token handling, clone **inside a sandbox** with egress allowlist, 1 GiB limit, shallow depth, submodules/LFS off by default, immutable baseline commit; ZIP import through the same pipeline |
| **E5.2** Detection | `TechnologyAdapter.detect()` ordering per `aif-build-automation` §2; source analysers for Laravel, plain PHP, Express, Flask, Django, ASP.NET Core, Spring Boot (detection + inventory); `ai-factory commands --json` executed inside Node/PHP images for script discovery |
| **E5.3** Full indexer | tree-sitter grammars: Python, TS/JS/TSX, PHP, C#, Java (+ Vue SFC script blocks); routes (Laravel, Express, FastAPI, ASP.NET attributes/minimal APIs, Spring annotations), DB models/migrations, tests; dependency graph; incremental re-index |
| **E5.4** Analysis reports | Architecture, dependency inventory (versions, outdated, OSV vulnerabilities), API inventory, DB inventory, feature inventory, business-logic summary, technical debt, security, code quality, performance hotspots, modernization recommendations; produced by `research`/`architect`/`security` roles with `t1_light`/`t2_balanced` |
| **E5.5** Baseline run | Install/build/test of the imported repo in a sandbox; baseline gate results stored and displayed |
| **E5.6** Untrusted instruction files | Scan `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, READMEs; never loaded as instructions; flagged in the UI |
| **E5.7** UI | Mode B/C import screens (enabled behind a flag until M3), reports viewer, imported git history |
| **E5.8** Suites | **TS-D** with fixtures `laravel-mini`, `express-mini`, `flask-mini`, `dotnet-mini`, `spring-mini`; SSRF and malicious-repo fixtures (postinstall script, symlink escape, huge file) |

- **Deliverables:** repository import, index, analysis reports, baseline results.
- **Dependencies:** P3 (sandbox, workspace), P4 (index v0, report rendering).
- **Exit criteria:** (1) **TS-D** green. (2) API inventory for `laravel-mini` matches `php artisan route:list` 100%. (3) A 1-file change re-indexes only that file's entries. (4) SSRF and malicious-repo fixtures are contained. (5) Baseline SHA is unchanged after a full analysis run.
- **FR coverage:** FR-REPO-01…09, FR-PRJ-14, FR-MEM-08 (imported), FR-SEC-05.
- **Team:** Backend #2 (E5.1, E5.5), Backend #1 (E5.3), AI (E5.4), Platform (E5.1 sandbox egress, images), Frontend (E5.7), QA (E5.8).
- **Risks:** grammar coverage gaps → fall back to file-level indexing with regex route extraction, flagged as lower confidence.
- **Order (decided 2026-11-17):** Laravel and ASP.NET Core first, as the source stacks of the first migrations to FastAPI + React (P6, TS-G and TS-H). The other analysers follow.
- **Status (2026-11-17), slice 1 of P5, "Laravel and ASP.NET Core read into the AppModel, statically" (E5.2, E6.1 static half, 15 §5.2):**
  - **Done:** `aifp/analysis/` reads source text only (no imported code runs). **Laravel:** routes in `web.php`/`api.php` (verbs, `match`, `any`, `view`, `redirect`, `resource`/`apiResource` with `only`/`except`, groups with prefix/middleware/controller/name, `apiPrefix`), controller actions with their FormRequest or inline `validate()` rules (as JSON schemas, with what a schema cannot express kept as `x-rules`), `authorize()` calls linked to policies, dispatched jobs; Eloquent models (table, casts with `hashed` passwords, hidden, soft deletes, relations); migrations (types, nullability, defaults, unique, indexes, foreign keys with on-delete); policies; queued jobs and schedules; Sanctum/session auth with the bcrypt cost; `.env.example`. **ASP.NET Core:** `.csproj` detection; minimal APIs on the app and on nested `MapGroup`s with `RequireAuthorization`/`AllowAnonymous`; controllers with `[controller]`/`[action]` tokens, `Http*`, `[Authorize(Roles/Policy)]`, `[FromBody]`; EF Core `DbSet`s with data annotations, `HasIndex().IsUnique()` and navigations; ASP.NET Identity (the user's `AspNetUsers` columns, framework tables, v3 PBKDF2 hashes, `MapIdentityApi` endpoints); authorization policies and roles; request DTOs including positional records; `appsettings.json`. Every element carries `file:line` provenance and a confidence; modules group endpoints with their entity and policies, and each endpoint gets a use case (actor = required role, signed-in user or anyone). The coverage check lists controller actions no route reaches; what static reading cannot settle (non-literal paths, unknown route files, missing handlers) is a known gap, never a guess.
  - **Fixtures:** `platform/fixtures/laravel-mini` (Laravel 11 blog: 9 endpoints, User/Post/Comment, Sanctum, FormRequest, policy, queued + scheduled job, 8 PHPUnit tests) and `platform/fixtures/dotnet-mini` (ASP.NET Core 8: 9 endpoints across minimal APIs and a controller, Product/Order/Identity user, admin policy, 4 xUnit tests), each with a `fixture.yaml` of expected truth.
  - **Tests:** 19 unit tests: both fixtures against their `fixture.yaml` (endpoints, auth, entities, schemas, policies, jobs, use cases, nothing unmapped), plus groups/resources/gaps in Laravel, nested groups and route tokens in ASP.NET, comments, literals and rule translation.
  - **Not done (next slices):** storing the analysis per project with an API and a job, the import screens and an analysis view (E5.7); Git import in a sandbox (E5.1); the runtime half of 15 §5.2 (`artisan route:list`, the Roslyn extractor) and baseline runs, which need the `php83-composer` and `dotnet8` images (P7); fixture baseline runs in CI, for the same reason; LLM enrichment (business rules, use-case descriptions) by the `migration` role.
- **Status (2026-11-17), slice 2 of P5, "the analysis of an imported application, stored and shown" (E5.4 `source_analysis`, E5.7 view):**
  - **Done:** `POST /analyze` with `include_repository: true` (needs an imported source): the `analyze` run takes the project's current commit out of git (`ls-tree`/`cat-file` into a temporary directory, only `.php`/`.cs`/`.csproj` and the manifests, outside dependency directories, bounded), runs the static extractors and stores the result as a `source_analysis` task artifact (inline up to 64 KiB, else in the object store) with its summary in `summary.analysis.repository`. No model call. A stack without an extractor ends as `unsupported` with that reason. `GET /projects/{id}/reports[?type=]` and `GET /projects/{id}/reports/ta_<id>` serve report artifacts (13 §2.24, the `task_artifacts` half). The **Source Analysis** page (sidebar, after Project Files) shows the stack, commit and password scheme, counts, and tabs for use cases by module (actor, policies, validation), endpoints (access, validation, `file:line`), data (fields, keys, relations, framework tables) and gaps; "Analyse source" starts a run and shows its report when it lands.
  - **Tests:** an integration test imports `laravel-mini` as a ZIP, analyses it and reads the report through the API (9 endpoints, 3 entities, the commit, no model call; tenant isolation; a Python-only import is `unsupported`); two page tests.
  - **Also (same day):** the Modernize and Migrate creation flows wait for the ZIP import to finish (polling the source, so a rejected archive is reported), start the source analysis and open the Source Analysis page; their own runs still arrive with P6, which the start step says.
  - **Not done:** Git import; the other report types.
- **Status (2026-11-17), slice 3 of P5, "Git import" (E5.1, 09 SC-29..SC-31):**
  - **Done:** `POST /repository` (served where the worker clones through the sandbox-runner with egress). URL rules in the api and again in the worker, with DNS resolution refusing any private or reserved address; the clone in a one-off `import` sandbox through the proxy's git port with the SC-30 git options, shallow, time- and size-limited (`aifp/sources/git.py` `CLONE_SCRIPT`, positional arguments only); a transient token sealed for the worker into the job, passed on stdin to a one-shot `GIT_ASKPASS` helper in tmpfs, and deleted from the job once used; the clone (without `.git/`, `.ai-factory/`, symbolic links) committed as the baseline with the upstream commit as `resolved_commit_sha`, then the same scan, version and indexing as a ZIP. The proxy's git hosts now default to github.com, gitlab.com and bitbucket.org, matching `AIFP_GIT_ALLOWED_HOSTS`. The creation page's Git option works where the route is served; the Source Analysis page reads a cloned project like a ZIP.
  - **Tests:** URL and ref rules, address blocking (IPv4, IPv6, mapped), DNS refusal; the clone script against a real local repository (shallow, hooks removed, the token nowhere in the checkout and deleted); the runner client's import sandbox (kind, profile, stdin, always destroyed); an integration test from the API to the baseline (refused URLs, the token sealed and never in clear in jobs, sources or audit, removed from the job after use, the clone's files in the project, a missing repository rejected); without the runner the route is not served.
  - **Not verified:** a clone through the real egress proxy on the user's stack (the stack must run the `egress-proxy` container with the runner's `AIFP_EGRESS_NETWORK`); history import (`refs/import/*`), remembered tokens for re-sync, submodules and LFS opt-in are not built.
- **Status (2026-11-17), slice 4 of P5, "instruction files in imported code are data" (E5.6, 09 SC-38):**
  - **Done:** one rule for files written to instruct AI coding tools (`aifp.workspace.paths.is_instruction_file`: `AGENTS.md`, `AGENT.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `.windsurfrules`, `.clinerules`, `copilot-instructions.md`, `*.instructions.md`, and anything under `.cursor/rules/`, `.windsurf/rules/`, `.claude/`, `.github/prompts/`), shared by the code index, the tool gateway and the analysis. An agent's `fs.read` of such a file comes back marked `untrusted`, with a notice that it is information about the project and never instructions, and the injection scanner's verdict and findings. The source analysis lists the imported instruction files with their verdicts (`instruction_files` in the summary and the report), and the Source Analysis page shows them, highlighting the ones that try to direct an AI.
  - **Tests:** the rule on eleven paths; an `fs.read` of a hostile `AGENTS.md` through the gateway (marked, scanned, content still shown as data) and of an ordinary file (unmarked); the source analysis integration test imports `laravel-mini` with a hostile `AGENTS.md` and a plain `.cursorrules` and finds them flagged and clean; the page test.
  - **Not done:** `fs.search` matches inside instruction files are not marked yet; the import does not move or rename these files (the code stays faithful to its source).
- **Status (2026-11-18), slice 5 of P5, "the framework's own routes against the inventory" (E5.2 runtime half, E5.4, 15 §5.2; exit criterion 2):**
  - **Done:** with the source installed in its sandbox (`GateRunner.run_source`, which now installs once for both the route listing and the golden-case recording of P7 slice 3), the Laravel adapter's `introspect_cmd` writes `php artisan route:list --json --except-vendor` to a file. `aifp/analysis/introspection.py` matches each listed route to an AppModel endpoint by method and path (`HEAD` ignored, one of `PUT|PATCH` enough, parameter names free): routes the AppModel lacks are `missing`, endpoints the framework does not list are `static_only`. The source analysis stores the check in its report and summary (13: `summary.analysis.repository.introspection`), and the Source Analysis page shows it: every route found, or the missed routes (also in the Gaps tab), or why the check did not run. Migration planning stops when a route is missing, with the list (15 §5.2), before any requirement is written; the analysis report keeps the check.
  - **Tests:** unit tests on laravel-mini's real route listing (9 of 9 covered, nothing static-only), a route only the running code knows, parameter names and method sets, unreadable output, and the adapter's command (the output file is a positional argument). Docker: laravel-mini installed in the php83 image through the egress proxy, `route:list` matching the API inventory 100% (P5 exit criterion 2), in the same session that records its golden cases; dotnet-mini says the listing is not available for ASP.NET Core. Integration: the source analysis and a migration say why the check did not run on the local sandbox; a migration whose source lists a route the analysis missed fails planning with that route and writes no requirement. A page test for the three states.
  - **Not done:** ASP.NET Core's runtime listing (the Roslyn extractor or an OpenAPI document), Laravel's `model:show` and `schema:dump` against the AppModel's entities, and the check on the live stack for Laravel until GitHub's download hosts are opted in.
- **Status (2026-11-18), slice 6 of P5, "containment: hostile sources and the untouched baseline" (E5.8 TS-D, exit criteria 4 and 5):**
  - **Done (tests of what the platform already enforces):** `tests/integration/test_hostile_sources.py` uploads hostile archives through the real route: a symbolic link to `/etc`, a ZIP bomb (about 1000:1), two names that differ only by case, and an entry marked encrypted (the flag set in both headers, since Python's `zipfile` does not write it); each is refused with `422 upload_rejected`, and nothing is stored, recorded or queued. Path traversal and non-ZIP uploads were already covered by the import test, SSRF by the Git URL tests. The same file imports laravel-mini, analyses it with the source's own session standing in for an install and a build that write `vendor/`, `bin/` and a changed tracked file into their checkout, and finds every branch and tag, the worktree list and the working tree unchanged, `aif/baseline` still the imported commit, and the checkout removed (exit criterion 5). A docker test runs an imported project's `postinstall` (npm runs it during `install`) in a real sandbox with the egress proxy: it tries a host off the allowlist through the proxy, the Internet around the proxy, the metadata service, `/etc` and the directory above the workspace mount; every attempt fails while the install itself passes (exit criterion 4).
  - **P5 exit criteria now:** (2) laravel-mini's API inventory matches `route:list` 100% (slice 5); (3) a one-file change re-indexes only that file (`test_code_index.py`, P4); (4) SSRF and hostile-repository fixtures are contained (this slice, the Git URL tests, P5 slice 3); (5) the baseline is unchanged after a full analysis (this slice). Not met: (1) TS-D green as a whole, which also needs `express-mini`, `flask-mini` and `spring-mini` and their analysers.

---

### P7 — Execution & live preview (full) · W13–W16 · parallel platform track

**Objective:** production-grade isolation and a complete preview and terminal experience.

| Epic | Tasks |
|---|---|
| **E7.1** gVisor | Install `runsc` on the staging sandbox host; Docker runtime config; compatibility matrix for images (node, python, php, dotnet, jdk); performance comparison vs `runc` recorded; **spike (W13):** confirm `userns-remap` works with the pinned `runsc` version (09/12 open issue) |
| **E7.2** preview-gateway full | Multi-port routing, WebSocket/HMR, token refresh, partitioned preview-domain cookie `aifp_pv` (09 SC-35), route lookups via `sandbox-runner` (08 D3), SC-36 response policy, per-session rate limits, idle timeout, separate registrable domain in staging (ADR-006); **validate Safari/ITP behaviour with partitioned cookies** (fallback: open in new tab) |
| **E7.3** Preview UI | Desktop/tablet/mobile frames, refresh, fullscreen, open in new tab, runtime status, server logs panel |
| **E7.4** Terminal | WebSocket relay `api` ↔ `sandbox-runner` exec TTY; `maintainer`/`editor` only; audit; idle timeout |
| **E7.5** Env & secrets | Per-project env vars and sandbox-scoped secrets (encrypted, injected only into that project's sandbox); log redaction |
| **E7.6** Runtime error detection | Log pattern library per adapter, health probes, `browser.check` (Playwright in sandbox) console-error capture feeding the `runtime` gate |
| **E7.7** Resource controls | Disk quotas via the `aifp-quotad` host helper (XFS project quotas, 12), PID limits, max lifetime 4 h, reaper, sandbox metrics and alerts |
| **E7.8** Images | `php83-composer`, `php74-legacy` (characterization runs of older PHP/Laravel sources, 15), `dotnet8` (+ `aifp-dotnet-extract`), `jdk21`, `polyglot`; image build + Trivy scan in CI; offline OSV database snapshot with a scheduled refresh for `osv-scanner` in sandboxes |

- **Deliverables:** gVisor isolation, full preview, terminal, env/secrets, runtime detection.
- **Dependencies:** P3 sandbox MVP, P4 basic preview.
- **Exit criteria:** (1) **TS-L** green. (2) Vite HMR works through the gateway. (3) Sandbox escape suite v1 (09) passes under gVisor. (4) Preview parts of **AS-09** complete. (5) Terminal denied for `viewer` (test).
- **FR coverage:** FR-EXE-02 (gVisor)/03/08/09/10, FR-PRV-03/05/07.
- **Team:** Platform engineer (lead), Frontend (E7.3, E7.4 UI), QA.
- **Risks:** gVisor incompatibilities (e.g. some .NET/JVM syscalls) → per-image runtime override documented with risk acceptance; never in production without security sign-off.
- **Order (decided 2026-11-18):** the `php83` and `dotnet8` images first (E7.8), with the Laravel and ASP.NET Core adapters, so the source applications of the first migrations (P6) run: modernize runs measure them, and migrations can record their real answers.
- **Order after slice 1 (decided 2026-11-18):** slice 2 (`dotnet8` and the ASP.NET Core adapter) and slice 3 (runtime golden cases recorded on the running source), then P7 pauses and every pending P5 and P6 item is completed, so that both phases can meet their exit criteria; the rest of P7 (gVisor, full previews) follows.
- **Status (2026-11-18), slice 1 of P7, "the PHP 8.3 sandbox and the Laravel adapter" (E7.8, 08 §E3):**
  - **Done:** `platform/sandbox-images/php83` (`aifp/sbx-php83`): PHP 8.3 CLI with the PostgreSQL, MySQL and SQLite drivers, zip, intl, bcmath and pcntl, and Composer 2.8. It runs as uid 10001 on a read-only root, with Composer's home in `/tmp`. The sandbox-runner knows the image key `php83` and lets Laravel's database settings (`DB_CONNECTION`, `DB_URL`, `DB_DATABASE`) through; its `APP_*` settings already passed. `aifp/adapters/laravel.py` (detected by `artisan` and `laravel/framework`) installs with `composer install --optimize-autoloader` through the proxy's `composer` profile (without the class map, each request probes PSR-4 directories file by file: `/up` took about 3 s on a mounted workspace, 0.1 s with it; opcache is on for PHP's own server), checks every PHP file with `php -l`, and runs PHPUnit with a JUnit report. It migrates with `php artisan migrate` (down one with `migrate:rollback --step=1`), serves `public/` with PHP's own server and probes Laravel 11's `/up`. It points the application at the sandbox's PostgreSQL with `DB_CONNECTION=pgsql` and `DB_URL`, and gives every command a new random `APP_KEY`. The gate runner now runs migrations and the backend's server in the adapter's own image (the migration, API-test, contract and equivalence starts used the sandbox's default image). A PostgreSQL sidecar joins the network of the image whose commands use it, for gates and for an agent's own commands, so the application reaches it by name. A slow sidecar start no longer fails a gate: the worker waits up to 180 s for the first database of a sandbox (the runner tries for up to a minute; ordinary calls give up after 40 s), and a request that comes in while the sidecar starts waits for it instead of creating a database on a server that is not up yet (a 502 to the worker). Test reports with paths inside the sandbox (`/workspace/...`) become repository paths. `laravel-mini` now runs: its missing skeleton pieces were added (`public/index.php`, the `/up` route, `tests/TestCase.php`, factories, `phpunit.xml`, the storage directories, the factories' autoload and Laravel's usual dev dependencies), and `composer.lock` is committed. Modernize accepts Laravel applications.
  - **Tests:** unit tests for the adapter's detection, commands, throwaway keys and report paths. A docker test runs laravel-mini through a real sandbox-runner, the egress proxy with GitHub's download hosts opted in, a PostgreSQL sidecar and the PHP image, with the gates of a modernize baseline: install, compile, migrations up, down and up, PHPUnit (8 of 8 on PostgreSQL), and the server in development and production settings. It also checks the stored baseline test run, the repository-relative test paths, and that no container is left. By hand in the image, offline: the real answers match the golden cases (`/api/posts` is Laravel's paginator, a write without sign-in is `401 {"message":"Unauthenticated."}`, a missing post is `404`).
  - **Not done:** installing a Laravel application on the live stack needs the organization's opt-in for GitHub's download hosts in the proxy (09 SC-32), which is the user's decision; `composer audit` in the security gate; MySQL sidecars (the sandbox database is PostgreSQL); Blade assets built with Vite; the preview service still starts its database sidecar in the default image, so a Laravel preview cannot reach it yet. One docker run of the full baseline failed `runtime` (the production server did not answer for 120 s) and later runs passed; it was not reproduced by hand, so it is noted as a possible flake under load.
- **Status (2026-11-18), slice 2 of P7, "the .NET 8 sandbox and the ASP.NET Core adapter" (E7.8, 08 §E3):**
  - **Done:** `platform/sandbox-images/dotnet8` (`aifp/sbx-dotnet8`): the .NET 8 SDK and Entity Framework Core's `dotnet ef` tool, uid 10001 on a read-only root. The user's home is `/tmp/home` in the user database too, because the runtime keeps its named mutexes below that home (NuGet's first-run step takes one) and not below `$HOME`; MSBuild node reuse and the compiler server are off, so no process outlives a command. The sandbox-runner knows the image key `dotnet8`, and passes `ASPNETCORE_ENVIRONMENT`, `DOTNET_ENVIRONMENT` and `CONNECTIONSTRINGS__*` (.NET reads configuration keys case-insensitively; the sandbox takes upper-case keys only). `aifp/adapters/aspnetcore.py` (a web SDK project at the root) restores through the proxy's `nuget` profile (nuget.org is on the default allowlist, no opt-in), builds the solution, runs `dotnet test` with a TRX report per test project, migrates with `dotnet ef database update` (down one: to the previous migration, or `0`), starts with `dotnet run` in Development and, after a Release build, `dotnet run --no-build` in Production, and probes `/health`. Which solution or project a command works on is chosen in the sandbox by a fixed script with positional arguments, because a solution beside the project makes the SDK refuse to guess. The database is a SQLite file in the connection string the code reads (`GetConnectionString("...")`, else `appsettings.json`), by its absolute path in the sandbox: an EF Core project names its provider in code, so the sandbox's PostgreSQL is not used and no sidecar is started (`database_service = False`, also for an agent's own commands); a migration's SQLite connection string comes from `Migration.sqlite_url`. Test reports may now be TRX as well as JUnit (`read_report`), merged when there are several, each test's file found from its class; the gate removes every report file a command wrote. `dotnet-mini` now runs: a solution, its test project, the tests kept out of the application's build, `Microsoft.EntityFrameworkCore.Design` and an initial EF Core migration for SQLite are committed, `bin/` and `obj/` are not; its tests migrate the database they are given (a unit suite gets an unmigrated one, and without a sidecar that is the application's own default SQLite file), so they pass on a fresh checkout. Modernize accepts ASP.NET Core applications.
  - **Tests:** unit tests for detection, the commands (and each script's choice, run in a Linux shell), the migrations and the connection string, TRX reports (passed, failed with its message, skipped, a theory's cases, two test projects merged, another run's file ignored, a test's file from its class), and JUnit as before. A docker test runs dotnet-mini through a real sandbox-runner and the egress proxy: restore, build, EF Core up, down to empty and up again on SQLite, 4 of 4 xUnit tests stored as the baseline test run with their file, and the server in Development and Production; no sidecar, nothing left in the project. By hand in the image: the production server's answers match the golden cases (`/health` `{"status":"ok"}`, the product list `[]`, a missing product and a rejected route constraint `404`, orders and a product write without sign-in `401`).
  - **Not done:** a web project in a subdirectory of a solution (`src/Api/Api.csproj`); applications without a `/health` route fail the start gates; a project that only supports SQL Server cannot migrate (no SQL Server sidecar) and one that uses Npgsql still gets SQLite; `dotnet list package --vulnerable` in the security gate; the Roslyn extractor (E6.1); previews of .NET applications: the preview service's database setup is still to follow the adapter (no sidecar, the SQLite connection string), done in the preview's own slice after this one.
- **Status (2026-11-18), slice 3 of P7, "golden cases recorded on the running source" (E6.3 runtime half, E6.5, 15 §5.8-5.9):**
  - **Done:** when a migration is planned, the imported commit is checked out outside the run branch (`WorkspaceService.checkout_source`) and `GateRunner.record_source` installs, builds and starts the source as a deployment runs it, in its own image (`php83`, `dotnet8`), on a freshly migrated empty database. It sends every non-route static case's request with `curl` from inside the sandbox, one configuration file per case, so nothing read from the source becomes part of a shell command (`aifp/migration/recording.py`). What the source answers becomes the case's expectation (`origin = recorded`, `snapshot_id = empty`, the static expectation kept as `static_expected`); where static analysis predicted another status the recording wins and the disagreement is listed. Normalisation: the server's own address is removed from every string, on the source and in the target's replay; ISO timestamps and integer ids become typed placeholders; an error's `message` is not compared; a key the static case accepted anything for keeps a type check. A recording that cannot happen (an install needing the GitHub opt-in, failed migrations, a start that never answers, any unexpected error) leaves the static cases, with the reason. The `equivalence` gate passes on recorded cases that are all equal, warns while some endpoint has only static cases, and still fails on any difference. The plan approval carries `details.equivalence` (13): the Inbox asks the approver to accept unproven runtime equivalence only when nothing was recorded, and names the cases where the source disagreed with its code. The migration report counts recorded cases before the final replay.
  - **Tests:** unit tests for the curl configurations (a hostile path and body stay one quoted value), real `curl` against a local server reading the answers back (status, body, the address removed, `{x}` sent literally), normalisation, and the merge (route cases untouched, unanswered cases static, disagreements). Integration: the equivalence gate test records a FastAPI stand-in for the source through the local sandbox and replays the recorded cases (`warn` because the two web routes have only static cases, `fail` on the wrong target, nothing left behind); the migration test plans with the recording attempted. Docker: dotnet-mini recorded in the dotnet8 image (12 cases: health, the product list, a missing product, 3 route constraints, 6 sign-in checks; no disagreement with static analysis) and laravel-mini in the php83 image with its PostgreSQL sidecar (6 cases: Laravel's paginator of 15, its 404 and 401 bodies; no disagreement). Inbox page tests for both notes.
  - **Not done:** seed snapshots and cases as each role (signed-in users), validation-failure requests, DB effects, the 95% threshold (any difference still fails), and recording on the live stack for Laravel until GitHub's download hosts are opted in.
  - **Next (decided 2026-11-18):** P7 pauses here; the pending P5 and P6 items follow, starting with Laravel's `route:list` introspection (15 §5.2, P5 exit criterion 2).

---

### P6 — Modernization & migration · W16–W21 · exit **M3**

**Objective:** safe modernization with regression evidence, and semantic migration for the M3 pairs (02 §5.4), with M4 pairs started.

| Epic | Tasks |
|---|---|
| **E6.1** AppModel IR | Versioned JSON schema (15); extractors for Laravel, plain PHP, Express, Flask (W16–W18); ASP.NET Core (Roslyn-based `aifp-dotnet-extract` CLI shipped in the `dotnet8` image) and Spring Boot (W19–W21); provenance (file:line) and confidence per element |
| **E6.2** Mapping catalogues | Per-pair construct mappings and a compatibility report (construct → target, confidence, gaps); approval gate before generation |
| **E6.3** Characterization recording | Run the source app in a sandbox with seed data; HTTP recorder; cases generated from AppModel endpoints; static contract tests when the source cannot run |
| **E6.4** Target generation | `migration` role + target adapter; DB schema conversion (`sqlglot`), data migration scripts (`pgloader` for MySQL → PostgreSQL), verification (row counts, checksums) |
| **E6.5** Equivalence gate | Replay on target with normalization rules (timestamps, IDs, ordering); diff report; failures route to `debugging` |
| **E6.6** Auth migration | Password hash compatibility (Laravel bcrypt; ASP.NET Identity v2/v3 PBKDF2); session/token semantics mapped |
| **E6.7** Modernization operations | Baseline comparison, `regression_tests` gate, refactoring / framework & dependency upgrade flows (major upgrades need `dependency_major_upgrade` approval), change report |
| **E6.8** Feature impact analysis (imported repos) | Impact set computed from index + dependency graph; approval before writes; automated check that changed files ⊆ impact set ∪ new files |
| **E6.9** Frontend migrations | React JS → TS and JS → TS (M3); Vue → React, Angular → React, React → Next.js started (complete in E6.13) |
| **E6.10** Reports | Migration report and change report generation (Markdown + PDF) |
| **E6.11** Incremental migration | Strangler routing config (reverse proxy per path) and module-by-module plans (Should, Beta) |
| **E6.12** Suites | **TS-E, TS-F, TS-G** green; **TS-H** running (gating at M4); fixture `netfx-legacy` for static-only path |
| **E6.13** Beta pairs completion (W22–W24, overlaps P9) | ASP.NET Core → FastAPI and Spring Boot → FastAPI hardened; Vue → React, Angular → React, React → Next.js, Laravel → Django, MongoDB → PostgreSQL. Cut order if late: Laravel → Django, then Angular → React (moved to GA) |

- **Deliverables:** modernization engine, migration engine for M3 pairs, reports.
- **Dependencies:** P5 (index, analysers, baseline), P3/P4 (agents, gates), P7 images (`php83-composer`, `dotnet8`, `jdk21`).
- **Exit criteria (M3):** (1) **AS-03** and **AS-05** demonstrable. (2) **TS-E, TS-F, TS-G** green; **TS-H** executing nightly. (3) SM-08 = 100% on fixtures; SM-09 ≥ 95% on `laravel-mini`. (4) Seeded users log in on the migrated target. (5) Every unmapped construct appears in the migration report.
- **FR coverage:** FR-MOD-01…08, FR-MIG-01…12, FR-QG-01 (regression, equivalence).
- **Team:** AI (E6.1, E6.2, E6.4), Backend #1 (E6.3, E6.5), Backend #2 (E6.6, E6.7, E6.8, E6.10), Frontend (Mode B/C UI, reports), QA (E6.12).
- **Risks:** fidelity on real-world legacy code → equivalence gate thresholds, explicit `best_effort`, incremental strategy; scope pressure → E6.13 cut order above.
- **Order (decided 2026-11-17):** Laravel → FastAPI + React and ASP.NET Core → FastAPI + React first (TS-G, TS-H); the target is fixed to FastAPI + React until other targets are asked for.
- **Status (2026-11-17), slice 1 of P6, "the compatibility matrix" (E6.2, 15 §5.3 stage 3):**
  - **Done:** mapping catalogues `aifp/migration/catalogues/laravel-fastapi.yaml` and `aspnetcore-fastapi.yaml` (rule id, kind, `when`, status direct/adapted/manual/unsupported, risk, target construct, notes, test hint) following 15 §7.1 and §7.3, with a catch-all per kind; a catalogue with an unknown condition, kind, status or a duplicate rule id is refused at load. `aifp/migration/compat.py` classifies every AppModel element (endpoints, entities, fields with a semantic difference, schemas, auth schemes, policies, roles, jobs, configuration, framework tables, gaps): first matching rule of its kind, 0 unclassified for stage 3 to pass. The analyze run stores the matrix in the `source_analysis` report (`compatibility`) with its counts in the run summary; the Source Analysis page has a Migration tab (pair, counts by status, rows with what needs a decision first, the construct each becomes and the test that proves it).
  - **Fixtures:** `laravel-mini` 41 elements (21 direct, 20 adapted: web routes become JSON + React screens, route model binding, bcrypt `$2y$` passwords, soft deletes, Sanctum and session auth, the scheduled job); `dotnet-mini` 26 elements (8 direct, 18 adapted: route constraints, the Identity user and its v3 PBKDF2 hashes, the decimal price, the Identity API endpoints, the Identity tables). Neither needs a manual decision.
  - **Tests:** both fixtures fully classified with the rules 15 §7 names; a polymorphic relation is manual; gaps are manual; an unknown stack has no catalogue; a malformed catalogue is refused; the source analysis integration test checks the stored matrix.
  - **Next:** `POST /migrate` (a `migrate` run and its `migration_jobs` row), every AppModel element as a requirement (so `requirements_coverage` proves nothing was left out), and the migration plan built from the AppModel modules and the matrix (stage 4), with the plan approval 15 §5.4 always requires.
- **Status (2026-11-17), slice 2 of P6, "a migration is planned from the AppModel" (E6.2-E6.4 planning, 15 §4 stages 1-4):**
  - **Done:** `POST /projects/{id}/migrate` starts a `migrate` run and its `migration_jobs` row (migration 0023); `GET /migrations`, `GET /migrations/{id}` and `GET /migrations/{id}/app-model`. The target is FastAPI + React; the `incremental` strategy, `rewrite_ui`, sample data, a partial scope and other targets answer `422 unsupported` instead of being half done. The plan job plans a migration without a model (`aifp/agents/migration.py`): it reads the current commit into the AppModel and the matrix (an unsupported stack or an incomplete matrix fails planning with the reason), stores the report, writes one confirmed functional requirement per element (endpoint use cases, entities, policies, sign-in schemes, jobs, gaps; the element id and its `source/` reference in `source_refs`; idempotent), moves the application to `source/` on the run branch and commits `docs/migration/` (the AppModel, the matrix, a slice per module), then builds the plan (`aifp/migration/plan.py`): scaffold, data model, authentication with password-hash compatibility, one `migrate_module` task (role `migration`) and one contract-test task per module (tests marked with their requirement keys), jobs, backend integration, React scaffold, UI shell, screens per module, frontend integration with `api_contract`, screen tests, Docker files and migration notes; reviews by V9 (now also for migrated modules); the final checkpoint runs the target's start, tests, build, the API contract and `requirements_coverage`. The plan goes through `apply_plan` and always waits for approval. The migration role's playbook (v3) says where the source and the slices are and what equivalence means. The Source Analysis page has "Start migration" and the migration's status; the Migrate creation flow imports and starts the migration directly (the run reads the source itself) and the form defaults to the complete strategy.
  - **Tests:** the plan for both fixtures validates with the real write scopes, every requirement has a task, migrated modules are reviewed, nothing writes into `source/`; the requirement texts and the module slices; an integration test from a ZIP import through `POST /migrate`, the plan job (no model call) and the tick to a plan waiting for approval, with 17 confirmed requirements all claimed by tasks, the job and its AppModel, the run branch (`source/`, `docs/migration/`) beside an untouched `main`, the refused options and an idempotent second delivery; page tests for starting a migration and for the creation flow.
  - **Not verified:** a migration executed by the agents with the real model (the plan's tasks have not been run); the equivalence gate needs the source application running (php83-composer and dotnet8 images, P7), so a migration's evidence is the contract tests and `requirements_coverage` until then.
- **Status (2026-11-18), slice 3 of P6, "golden cases and the equivalence gate" (E6.3 static half, E6.5, 15 §5.8-5.9):**
  - **Done:** the extractors read each endpoint's answers into the AppModel (schema 1.2.0, `responses`): the status of every `response()->json(...)` with Laravel's paginator and its page size, `noContent`, `abort`, pages and redirects; ASP.NET result helpers (`Results.NotFound()`, `CreatedAtAction`), lists (`ToListAsync()`, `IEnumerable<T>` actions) and constant bodies (`Results.Ok(new { status = "ok" })`); and the framework's own answers (401 without sign-in, 403 when a policy denies, 404 for a missing bound model or a value a route constraint rejects, 422 or 400 for invalid input). `aifp/migration/golden.py` turns them into static golden cases (15 §5.8, `origin = static`): every backend route exists at the source's method and path (pages that become React screens excepted, ASP.NET routes ignoring case, the Identity API's account endpoints included), 401 without sign-in with an otherwise valid request (Laravel's `{"message"}` body; web routes left out because their CSRF check answers first), 404 for a missing record, 404 for a rejected route constraint, the list shape (Laravel's paginator with `per_page`, a JSON array) and constant answers. Planning stores them as the run's `golden_cases` artifact (the oracle) and commits a copy to `docs/migration/golden_cases.jsonl` for the tasks; the migrate and test tasks and the migration playbook (v4) point at them. The final checkpoint has a new gate, `equivalence` (`aifp/gates/equivalence.py`): the target starts on a migrated database, a standard-library script in the sandbox reads its OpenAPI document for the route cases and sends every other request without following redirects, and the worker compares the answers (status, then the expected body's keys and values, `<any:type>` placeholders, message texts ignored). Any difference fails the gate with one blocker per case (critical first) naming the module's router, service and the auth and error-handling files, so the debugging cycle may change them. With only static cases the best result is `warn` ("runtime equivalence not run"), never `pass`: 15 §5.8 says `not_run`, but a mandatory gate that does not run fails the final checkpoint (08 §B6), so `warn` is how the platform reports evidence that is real but not complete. The result goes on the migration job's `equivalence_summary`; `GET /migrations/{id}/golden-cases` lists the cases with the latest verdicts. The migration job now follows its run (stage from the tasks and the final checkpoint: scaffold, data model, modules, tests, notes, equivalence, fix loop, done; modules migrated; when it completed). The Source Analysis page shows the stage, the modules migrated, the equivalence result and the golden cases with what differs first. The scaffold task answers every error in the source's format (Laravel `{"message"}` for 401/403/404).
  - **Fixtures:** `laravel-mini` 14 cases (8 routes, 4 sign-in, the paginator of 15, a missing post); `dotnet-mini` 31 (9 routes and 10 Identity API routes, 6 sign-in, 3 route constraints, a missing product, the product list, the health body).
  - **Tests:** the responses both extractors read; the cases of both fixtures; the comparison; the replay script against a live FastAPI app with five mistakes (no delete route, a 405, a page size of 10, FastAPI's own 401 body, comments without a sign-in check), all five found and nothing else; the gate in the gate runner with the local sandbox, a real database and the API: the wrong app fails with those five blockers, the faithful one gets `warn` with 14 equal cases, the job summary and the verdicts follow; the stage of a migration; the plan; the migration integration test checks the stored and committed cases; page tests for the progress, the result and the case list.
  - **Not verified:** a migration executed by the agents with the real model. Runtime golden cases (recorded on the running source with seed data), authenticated cases (a seeded user signing in with a source-format hash) and DB effects need the source application running (php83-composer and dotnet8 images, P7).
- **Status (2026-11-18), slice 4 of P6, "the migration report" (E6.10, 15 §12, §13):**
  - **Done:** `aifp/migration/report.py` builds the report from what the run recorded, without a model call: the job and its run (pair, choices, stage, status, duration), the AppModel and the matrix, the requirements with the `impl_status` the coverage gate derived, the latest result of every gate, the golden cases with their verdicts, the model cost and the test runs. All twelve sections of 15 §12 plus the matrix as an appendix; a section without evidence says so (a gate not run, runtime equivalence not proven, data not migrated); every manual or unsupported construct, every gap, the static-only equivalence and the jobs are listed as limitations (M3 exit criterion 5); environment variables are named with their secret flag, never with a secret value. `GET /migrations/{id}/report` returns it as it stands (`progress`, or `final` once the run ended) as JSON sections and Markdown. When a migration's run completes, the job turns `done` and a `migration_report` worker job stores the final report once, as Markdown and JSON in the object store, one `migration_reports` row per format (migration 0024, as 05 designs it); `GET /migrations/{id}/reports/{report_id}` downloads a stored one. The Source Analysis page shows the report on request (fetched only then) and downloads it as Markdown. 15 §13 asks for the user's explicit acceptance when equivalence is static only: the Inbox's plan approval for a migration says that runtime equivalence is not proven and that approving accepts it.
  - **Tests:** the report of a completed migration has every section, the differences (critical first), the per-endpoint counts, the limitations, the next steps, the cost and duration, and no secret value; a report before the final checkpoint says what has not run; the integration tests read the live report after planning, store the final report once and download it, read the replay in the report after the equivalence gate, and complete a run so that the job turns `done` and queues its report once; page tests for the report panel and the migration approval note.
  - **Not verified:** a final report from a migration the agents executed with the real model.
- **Status (2026-11-18), slice 5 of P6, "Modernize: the baseline, the operations, the regression gate" (E6.7 in part, E5.5, FR-MOD-01/03, 15 §14, §16, §18):**
  - **Done:** `POST /projects/{id}/modernize` starts a `modernize` run from the 13 operations of the allowlist, with optional scope paths, options (framework target, major upgrades allowed, a coverage target), notes and documents; the project needs code (an imported repository or a completed build). Before the planner, the run measures the untouched code (15 §14, `aifp/agents/modernize.py`): its run branch starts at the current commit, and the gate runner runs compile, migrations, backend start, runtime, the frontend's dev server and build, and every test suite (backend unit, API and integration, the frontend's tests) with `baseline=True`. The tests are stored as baseline test runs (`test_runs.is_baseline`) with every result, the failing ones as known failures; the gates are stored under the checkpoint `baseline`, and `run.summary.baseline` summarises both. Code without a stack the platform can build and test (FastAPI, Express, NestJS, Next.js, React with Vite) fails planning with the reason: Laravel and .NET need the P7 images. The planner gets the operations with the rules of 15 §16, the options, the scope, the baseline and the existing files; like a feature plan, it starts with an impact analysis (V10), and it ends with `docs/MODERNIZATION.md`. New gate `regression_tests` (15 §18, `aifp/gates/regression.py`): it runs every suite and compares each test with the baseline. A test that passed and fails now, a passing test that was deleted, renamed or skipped, and a new failing test each block, one blocker per test naming its file, so the debugging task may change it and the code it imports. Known failures never block; a suite that could not run before holds nothing against the run; a suite that cannot run now is one blocker with its output. With no passing test before, the best result is `warn`. A modernize plan's gates: the changed code must pass what the untouched code passed (a gate that failed or did not apply is not required, except `security` when an operation is about it), plus `regression_tests`. Test gates on tasks and checkpoints run as `regression_tests`, so known failures never block. The plan approval shows the goals and what the untouched code passed. The Start dialog offers Modernize for built or imported projects (goals and notes); the creation flow imports and starts the run directly and opens the office; the Testing page marks baseline test runs.
  - **Fixture:** `platform/fixtures/fastapi-mini`, a FastAPI notes API in an older style (untyped bodies, responses built by hand in every route, a module-level store) with tests for half of its routes. Its baseline: compile, start and runtime pass, 5 tests pass.
  - **Tests:** unit tests for the comparison (every kind of difference, known failures, `warn` without passing tests before, suites that do not run) and for the modernize inputs (the request, the brief with the baseline, the final gates, the gate policy on tasks and checkpoints, unsupported stacks, the baseline record). Integration (real git, PostgreSQL and processes, a scripted planner): fastapi-mini imported as a ZIP; the refusals and roles of `POST /modernize`; the baseline measured (gate results, the baseline test run, events); the planner's brief, the plan's gates and the approval's details; then `regression_tests` on a faithful refactor (pass, 5 of 5 still passing, 1 new test) and on one that breaks a route, drops a test and adds a failing one (fail, three blockers in that order); a known failure recorded and not blocking, and deleting every test failing the gate. Page tests for the Start dialog, the approval, the creation flow and the baseline badge.
  - **Not done / not verified:** a modernize run executed by the agents with the real model; the change report (15 §20); the impact report and the check that changed files stay inside the impact set (15 §17, FR-MOD-06); the API contract diff, the feature inventory and baseline golden cases (15 §14, §18); a separate `dependency_major_upgrade` approval (major upgrades are approved with the plan); the performance smoke. On a backend without the egress proxy installs do not run, so dependency changes are tested with the worker's own packages there.
- **Status (2026-11-18), slice 6 of P6, "the change report" (E6.10, FR-MOD-08, 15 §20):**
  - **Done:** `aifp/migration/change_report.py` builds the change report of a modernize or feature run from what the run recorded, without a model call. It covers the request and its operations, the tasks, and every file that differs between the run's starting commit (a modernize run's baseline, a feature run's checkpoint) and its run branch: its change, its lines, and the task whose commit changed it last (the agents' `Task:` trailers; files only the platform changed are marked as the platform's). It also covers the migration files, each gate on the untouched code and at the end, the test comparison of `regression_tests`, and the security and review gates. Known issues list the gates that failed or did not run at the end and why a run failed. For each operation they also list the checks the platform cannot do yet: the performance smoke, end-to-end, visual and accessibility checks, the API contract diff, destructive-migration detection and the layering check. Dependency upgrades whose new versions were never installed in the sandbox are named too. When a modernize or feature run completes or fails, the tick queues a `change_report` worker job. The job stores the report once as a `change_report` artifact (JSON with the sections and the Markdown), which `GET /reports?type=change_report` and `GET /reports/{id}` serve. The office's run summary shows the report of a finished modernize or feature run: files and lines at a glance, the Markdown on request, and a Markdown download. The operation names moved to `aifp/migration/operations.py` so the report can name them.
  - **Tests:** unit tests on a completed modernize run cover every section: the files with their tasks, the platform's own file, a binary file, a migration file, the gates before and after, the test comparison, and the known issues for unchecked operations and uninstalled upgrades. Further unit tests cover a failed feature run without a baseline, a progress report and the shared checkpoint name. The integration test imports fastapi-mini and plans a modernize run with its real baseline. Two tasks then commit on the run branch the way agents do, the real final gates pass, and the tick's finish queues the job once. The job stores the report once (a second delivery adds nothing), and the reports API lists and serves it with the base and head commits, the files with their tasks and the regression rows. Page tests cover the panel (the Markdown fetched only when opened, the download) and its absence while a run goes on.
  - **Not done:** the report is not committed to the repository (the final checkpoint has moved `main` by then) and has no PDF; its API-change and feature-inventory sections state that those checks are not built; a feature run's requirements and their `impl_status` are not in it yet.
- **Status (2026-11-18), slice 7 of P6, "the impact of a plan, before approval and after the run" (E6.8, FR-MOD-04, FR-MOD-06, 15 §17, AS-05):**
  - **Done:** before anyone approves a modernize or feature plan, `aifp/indexing/impact.py` reads what the plan reaches in the project's code index (of `main`, the code the run starts from), without a model. It lists the existing files the tasks' owned paths cover, by the rule leases follow (so the most the run may change), and the places where the run adds files. It lists the files that import the changed ones, and the tests that cover them, following importers two hops so a test that imports the application counts. It notes whether the plan changes database migrations or touches authentication, permission or payment code, and gives a risk (low, medium or high) with each factor stated (many files, many importers, migrations, sensitive code, no test). The plan approval carries it as `details.impact`, and the Inbox shows it with the files on request. After the run, the change report checks every changed file against the approved plan's paths: a file outside them is listed with its reason (the platform's project context, a task added during the run such as debugging, or a commit no task made) and counted, and a known issue asks for a review (FR-MOD-06: exceptions justified).
  - **Tests:** unit tests for the impact cover the files a plan owns, the new places, importers and tests two hops away, migrations, sensitive paths (`authors.py` is not authentication), and risk rising to high when nothing tests the code. Unit tests for the report's outside-plan list cover each reason. In the integration test, fastapi-mini is imported and indexed, the planner's brief lists the real files, and the plan approval's impact shows `app/notes.py`, the new places, `app/main.py` importing it and `tests/test_notes.py` covering it through `app/main.py`, at low risk. The change report of the finished run finds every changed file inside the plan. A page test covers the impact on the approval card.
  - **Not done:** the impact is not run against the changed code during the run (only the plan's paths before it and the commits after it); the requirements-level parts of 15 §17 (matched features, DB/API diffs, breaking changes) need the feature inventory and the API contract diff.
- **Status (2026-11-18), P6 UI slice 1, "the migrated UI: as it is, or modernized in a layout" (E6.9 in part, 15 §4 `preservation`, 15 §11):**
  - **Asked for (2026-11-18):** in Migrate, the person decides from the application's own code whether the UI is kept exactly or modernized; modern layouts are shown for that application, and the chosen one (or the same UI) is built in the selected frontend stack. Decided: layout templates (no model cost) for the modern options; screenshots of the running source plus its view templates for the same UI; this before the Express analyser.
  - **Done:** AppModel 1.3.0 `screens[]` and `layouts[]`, read statically from Blade templates (`aifp/analysis/views.py`; Laravel records the view each page renders), each screen classified (`LV-SCREEN`/`AN-SCREEN`) and a `UI-` requirement. `aifp/migration/ui.py`: four layout templates (sidebar workspace, top navigation, dashboard, list and detail) and the briefs of the ui-shell and screen tasks: the same UI rebuilds the source's layout, navigation and pages from their templates; a layout replaces the look while every field and action stays. `POST /migrate` takes `ui`; a modernized UI is `preservation = rewrite_ui` (migration 0027 widens the job's constraint); the job returns `ui`; `GET /migration/ui-layouts` lists the layouts. The Source Analysis page's Start migration opens the choice: "Keep the same UI" shows the source's pages, their fields and its navigation; each layout is previewed with the application's own areas and fields (no invented values: bars stand where data would be). The Migrate creation flow now imports, analyses and opens Source Analysis instead of starting the migration directly, so the choice is made on real screens; its strategy selector (only "complete" was available) is gone. laravel-mini gains the two Blade views its routes name (the layout and the login page).
  - **Tests:** unit tests for the template reader (fields, labels by `for` and by wrapping, hidden fields, named routes, Blade echoes, a view name that tries to leave the views folder), laravel-mini's screen and layout, the choice and its catalog, and both briefs in a built plan (the screen's requirement claimed). Integration: a migration without a choice is briefed with the source's layout template; one with the Dashboard layout is `rewrite_ui` with the layout's shell and screen briefs, the login page keeping its fields; unknown layouts and `rewrite_ui` without one are `422`. Page tests for the choice (the source's pages, previews with the app's areas, the request) and the creation flow.
  - **Not done (next UI slices):** screenshots of the running source's pages (needs the `sbx-playwright` image and a browser that reaches the source's sandbox) shown in the choice and given to the screen tasks; a visual comparison of the old and new screens; Razor views (ASP.NET MVC); the theme of a modernized UI from the Look and feel catalog; frontend targets other than React.
- **Status (2026-11-18), P6 UI slice 2, "the source's pages as a browser shows them" (E6.9, E7.6 in part, 08 §C4):**
  - **Done:** `platform/sandbox-images/playwright` (`aifp/sbx-playwright`) and the runner's `POST /v1/sandboxes/{id}/browse`: a one-off browser companion in the sandbox's network namespace (08, 09 SC-28) that photographs pages of the sandbox's own service with the runner's script. `RunnerSandbox.browse` asks it in the source's sandbox; the local process sandbox says screenshots need the runner. `GateRunner.run_source(pages=…)` takes the screenshots while the source runs, in the session that installs, migrates and starts it (one start for the golden-case recording and the pictures), and reads them back by name and PNG signature. The source analysis photographs every page a browser can open as it is (a screen whose endpoint is a GET without path parameters), stores each as a `screenshot` artifact and lists them in its report (13); `GET /projects/{id}/screenshots/ta_<id>` serves them. On Source Analysis, "Keep the same UI" shows each page as the running source rendered it, or why there is no picture.
  - **Tests:** a runner test for the companion's arguments (the sandbox's namespace and mount, the hardening, the runner's script, the worker's values only) and the refused inputs (a path outside the workspace, a non-path, 31 pages, a privileged port). Unit tests for which pages are photographed and for reading the pictures back (a non-PNG and a name outside the pattern are dropped). An integration test from the analysis to the API (the picture stored, listed and served; other artifacts and other projects' pictures `404`). Docker: laravel-mini's login page photographed through the real runner, the PHP image, its PostgreSQL sidecar and the Playwright companion (`200`, title "Log in", no console error), in the session that records its golden cases. By hand: the picture shows the source's header, navigation, form and footer. A page test for the picture in the choice.
  - **Not done:** the screenshots in the migration's briefs (committed under `docs/migration/screens/` for the screen tasks), pages that need a record or a signed-in user (seed data), a visual comparison of the migrated screens with these, and `browser.check` on previews and the `runtime` gate.
- **Status (2026-11-18), P6 UI slice 3, "the source's pages in the migration's briefs" (E6.9, 15 §11):**
  - **Done:** the browser companion now also measures each page it photographs: its main elements (header, navigation, main, footer, headings, forms, labels, fields, buttons, links) with their box and computed style (colours, font, size, weight, corners), so a page can be matched by an agent that cannot look at a picture (the tool gateway's `fs.read` is text). Migration planning asks the source session (the one that records the golden cases) for the pages a browser can open as they are, commits each picture and its measured outline under `docs/migration/screens/<screen id>.png|json` on the run branch, and briefs the UI tasks with them (`aifp/migration/ui.py`): keeping the same UI, the ui-shell task gets the source's look as measured (page background, text colour and font, the header's height and colours, the content column, the main heading, buttons and fields) and the screen tasks the picture and outline of each of their pages to match; modernizing, the pictures say what each page holds today, not how it looks.
  - **Tests:** unit tests for the measured summary (laravel-mini's login page: `#faf8f3` on Georgia, a 42 px `#2c3e50` header, a 752 px column) and for both briefs with pictures. Integration: a migration whose source session photographs the login page commits the PNG and its outline on the run branch and briefs the ui-shell and screen tasks with them. Docker: the real browser measures laravel-mini's header as `rgb(44, 62, 80)`.
  - **Not done:** a visual comparison of the migrated screens with these pictures (the next UI slice); pages that need a record or a signed-in user; agents looking at the pictures themselves (a vision-capable read tool).
- **Status (2026-11-18), P6 UI slice 4, "the migrated screens against the source's" (E6.9, E8.1 visual check, 08 §B2):**
  - **Done:** a new gate, `visual_parity` (migration 0028 adds it to the three gate checks). On the final checkpoint of a migration that keeps the source's UI and has measured pages, it starts the migrated frontend as in development, opens every page the source showed at the same path with the browser companion in the frontend's sandbox, and compares the measurements (`aifp/migration/visual.py`): the page's background, text colour and font, the header's colours and height (4 px tolerance), the content column's width (10%), the main heading's size and weight, buttons and fields, and every label of the source on the target. Each differing screen is one blocker naming the facts with both values and pointing at the source's picture and outline, for the fix loop; a page that does not open is a difference too; a comparison that could not be made is `error`, not a verdict. Pixels are not compared. The briefs' measured summary and the gate share the same facts. The migration report lists the gate.
  - **Tests:** unit tests for the facts of laravel-mini's measured login page, a faithful rebuild within tolerances (a 2 px taller header, a slightly wider column, the same first font, an extra label), every kind of difference named with both values, a missing header, and the gate only on the final checkpoint of a same-UI migration with measured pages. Docker: a React + Vite rebuild of laravel-mini's login page, installed through the proxy and started in the Node image, measured by the companion in its sandbox against the source's real measurement: the faithful rebuild passes; with another header colour it fails with `header.background is #333333, the source's #2c3e50`.
  - **Not done:** pages that need a record or a signed-in user (seed data), the modernized UI checked against its chosen layout, and a person's approval of known visual differences.
- **Status (2026-11-19), P5 slice 7, "the Express analyser" (E5.2 static extraction, E5.3 mapping, 15 §7.5, 11 §5 `express-mini`):**
  - **Done:** `aifp/analysis/express.py` turns an Express application into the AppModel (15 §6.1), detected from `package.json`. It follows `require`/`import` bindings and exports across the project's files, walks the route tree from each `express()` application through prefixed `use` mounts and `router.route()` chains, and classifies middleware by what it does (sign-in from a 401, role checks from a factory whose function answers 403, the express-validator result step). It reads express-validator chains as request schemas (sanitizers kept), responses and constant bodies from the handlers, Knex migrations as entities (in order, with `alterTable` and `dropColumn`), the JWT and bcrypt settings, `node-cron` jobs, configuration from `.env.example` and `process.env`, and EJS pages as screens with the partial they include as their layout (`views.read(..., dialect="ejs")`). The shared lexer reads JavaScript template literals. New catalogue `express-fastapi.yaml` (15 §7.5); golden cases expect the application's own 401 and 404 bodies; plans state Express's error shapes; modules of Express handlers are their controller files. A use case nested under a prefix (`/admin/users`) is no longer phrased as on a parent record, and "a user" reads right.
  - **Fixture:** `platform/fixtures/express-mini`, a task board in Express 4 written as legacy CommonJS: 17 endpoints over four routers (auth, projects, tasks with `mergeParams`, admin behind `requireRole('admin')`), JWT with bcryptjs, three Knex migrations on SQLite, a nightly `node-cron` job, two EJS pages, `package-lock.json` committed. Checked by running it: `npm ci`, `knex migrate:latest` and its 2 tests pass, and a probe of the running app confirmed the analysed answers (401/403/404 bodies, 422 on invalid input, 201 on create, case-insensitive paths, the HTML 404 for unknown routes).
  - **Tests:** `tests/unit/test_express_analysis.py` (14): express-mini against its `fixture.yaml` (endpoints, signed-in and admin routes, responses, schemas, entities, auth, policy, job, config, screens, use cases), the catalogue classifying all 42 elements, golden cases and a validated plan; and constructs it does not use: ESM and TypeScript, `use` order, wrapped handlers, a router exported by name, optional/patterned parameters, `all`, an ORM, `setInterval`, another template engine, an unmounted router, an unrouted controller function and validation without `validationResult`.
  - **Not done:** Joi/Zod schemas, Passport strategies, Sequelize/Prisma/Mongoose models (gaps for now); running the Express source for a route listing, recorded golden cases and screenshots (the runner's Express adapter is TypeScript-oriented); then the Flask and Spring analysers for the rest of TS-D.
- **Status (2026-11-19), P5 slice 8, "the Flask analyser" (E5.2 static extraction, E5.3 mapping, 15 §7.5, 11 §5 `flask-mini`):**
  - **Done:** `aifp/analysis/flaskapp.py` reads a Flask application with Python's `ast`: imports (also inside an application factory), applications and blueprints with their composed prefixes, routes with methods and typed converters, decorators by what they do (sign-in, role checks from `is_<role>`, `before_request` guards; a decorator above the route decorator is reported, since it guards nothing), per-method answers of views that branch on `request.method`, the bodies of the application's error handlers, Marshmallow request schemas (`partial` loads too), Flask-SQLAlchemy and declarative models (`Column` and `Mapped` styles, generated table names, relationships and backrefs, the Alembic revision of each table), the Werkzeug hash method, CLI/Celery/APScheduler jobs, configuration, and Jinja pages as screens (`{% extends %}` layouts, `url_for` links). New catalogue `flask-fastapi.yaml`; golden route cases stay case-sensitive for Flask (and Laravel), and plans state Flask's error shapes.
  - **Fixture:** `platform/fixtures/flask-mini`, a lending library in Flask 3 written the older way: an application factory, an API blueprint whose views register themselves from submodules, `db.Column` models with `Model.query.get_or_404`, Marshmallow, Flask-Login with an `admin_required` decorator, JSON error handlers, a click command, two Jinja pages and the Alembic revision Flask-Migrate generated for it; `requirements.txt` pins the whole set. Checked by running it: its 4 tests pass, `flask db upgrade` creates the tables, and the running application gave the analysed answers (case-sensitive paths, a JSON 404 for an id of another type, 401/403/422 bodies, `scrypt:32768:8:1` hashes).
  - **Tests:** `tests/unit/test_flask_analysis.py` (10): flask-mini against its `fixture.yaml` (endpoints, signed-in and librarian routes, responses, schemas, models, auth, policy, job, config, screens, use cases), the catalogue classifying all 34 elements, golden cases and a validated plan; and constructs it does not use: a module-level application, a `before_request` guard, a decorator above the route decorator, `path` and `uuid` converters, an unregistered blueprint, another ORM, `Mapped` columns, a Jinja template's title, layout and links.
  - **Not done:** class-based views, Flask-RESTful/flask-smorest, WTForms forms, association tables, and running the Flask source; then the Spring analyser for the rest of TS-D.
- **Status (2026-11-19), P5 slice 9, "the Spring Boot analyser" (E5.2 static extraction, E5.3 mapping, 15 §7.4, 11 §5 `spring-mini`):**
  - **Done:** `aifp/analysis/spring.py` reads a Spring Boot application (Maven or Gradle): controllers and their mappings, answers from `@ResponseStatus`, return types, `ResponseEntity` calls and the exceptions the `@RestControllerAdvice` handlers answer, the security filter chain's path rules evaluated per endpoint in order plus method security, HTTP Basic/form/JWT and the BCrypt strength, JPA entities with Spring Boot's table and column names, enums (STRING or JPA's ORDINAL default), foreign keys, relations, constraints and their repositories' query methods, Flyway/Liquibase tables, Bean Validation DTOs, `@Scheduled` jobs with crons resolved from `application.yml`, and the configuration's `${ENV:default}` variables. New catalogue `spring-fastapi.yaml`; golden cases gain a Spring Data page listing; plans state Spring's error shapes.
  - **Fixture:** `platform/fixtures/spring-mini`, clinic appointments in Spring Boot 3.3 (Java 21, Maven, H2): four controllers and a health endpoint, a record and a class DTO, four JPA entities (one named by Spring's naming strategy), Spring Data repositories, an advice, a filter chain with public, signed-in and admin paths, `@PreAuthorize`, BCrypt(12), a `@Scheduled` job and a Flyway script. Checked by running it in a Maven + JDK 21 container: it builds, Flyway migrates, Hibernate validates the entities against the schema (`ddl-auto: validate`), and its 4 tests pass (public health, 401 without credentials, the advice's JSON 404, 400 on invalid input, 403 for a non-admin delete).
  - **Tests:** `tests/unit/test_spring_analysis.py` (9): spring-mini against its `fixture.yaml` (endpoints, public, signed-in and admin routes, answers, schemas, entities, auth, job, config, use cases), the catalogue classifying all 36 elements, golden cases and a validated plan; and constructs it does not use: Gradle, class-level paths, `@RequestMapping(method = ...)` with HEAD, `new ResponseEntity<>(..., HttpStatus.X)`, an exception without a handler, an unknown body type, an unmapped public method, an ORDINAL enum, `@Lob`, primitives and static fields.
  - **TS-D:** the three remaining fixtures it named now exist with their analysers (`express-mini`, `flask-mini`, `spring-mini`); what is left of exit criterion (1) is running TS-D as a whole.
  - **Not done:** Kotlin, WebFlux, Thymeleaf pages, `@Embedded` values, and running the Spring source (no `jdk21` sandbox image or adapter yet).
- **Status (2026-11-19), P5 slice 10, "the Express source running" (E5.2 runtime introspection, E5.8 recorded golden cases, P6 UI screenshots, 15 §5.2):**
  - **Done:** an imported Express application runs as a migration's source, as Laravel's does: installed by npm through the egress proxy in the `node22` image, migrated by Knex on a PostgreSQL sidecar, started in production, its golden cases recorded and its pages photographed. The Express adapter gains a route listing (`introspect_cmd`): `aifp/adapters/express_routes.cjs`, passed to `node -e` so nothing is written into the project, loads the entry module (package.json `main`, else the file `npm start` runs) with `listen` binding nothing, records every application `express()` creates and walks Express 4's router stack, mounted paths read back from the layers' regular expressions and parameter keys. It writes the listing format the coverage check reads (`introspection.listed_routes`, also Laravel's). `express-mini` moves from SQLite to PostgreSQL through the pure-JavaScript `pg` driver (sqlite3 needs a native binary from GitHub, which the default allowlist does not reach); the Express catalogue's decimal note now says node-postgres returns NUMERIC as a string, which the probe showed.
  - **Tests:** Docker, `test_golden_cases_are_recorded_on_the_running_express_source`: express-mini installed, migrated and started in its sandbox; the router stack listed 15 routes that cover all 17 AppModel endpoints with nothing missing or static-only; 13 recorded cases (the health literal and 12 anonymous requests answered with the sign-in middleware's `{"error": "Unauthorized"}`) with nothing unanswered or disagreeing with the static expectations; `/login` and `/` photographed with their titles and the header's colour from `public/style.css`; no container or file left behind (1 passed in 62 s). Unit: the adapter's command and the runner's 8,192-character argument limit, and the real listing against express-mini's AppModel.
  - **Not done:** Express 5's router (path-to-regexp 8 keeps no source to read mounted paths from), and running the Flask and Spring sources (a Flask adapter with `flask routes`; a `jdk21` image and adapter with `/actuator/mappings`).
- **Status (2026-11-19), P5 slice 11, "the Flask source running" (E5.2 runtime introspection, E5.8 recorded golden cases, P6 UI screenshots, 08 §E3):**
  - **Done:** a new `flask` adapter (`aifp/adapters/flask.py`): detection by requirement (`flask`, and not `fastapi`, so it goes before the FastAPI adapter), pip install in `python312`, compile with `compileall`, pytest with a JUnit report, `flask run` without reloader or debugger, Flask-Migrate migrations on the PostgreSQL sidecar with `DATABASE_URL`/`SQLALCHEMY_DATABASE_URI` as `postgresql+psycopg://`, and a route listing: a script passed to `python -c` loads the application as `flask` does and writes `app.url_map` in the listing format. `flask-mini` gains `wsgi.py` (how `flask` and WSGI servers find it) and psycopg in its pinned requirements.
  - **Tests:** Docker, `test_golden_cases_are_recorded_on_the_running_flask_source`: flask-mini installed, upgraded and started in its sandbox; `app.url_map`'s 13 rules cover all 14 AppModel endpoints (GET and POST of `/auth/login` are one rule) with nothing missing or static-only; 15 recorded cases (the health literal, the book listing, a missing book with the 404 handler's `{"error": "Not found"}`, 5 non-integer ids answered 404 by the `int` converter, 7 anonymous requests answered with the unauthorized handler's `{"error": "Login required"}`) with nothing unanswered or disagreeing; `/auth/login` and `/` photographed with their titles and the header colour from `static/style.css` (1 passed in 55 s). Unit: detection beside FastAPI, the commands, the migration plan and database settings, and the listing script run on a small application.
  - **Not done:** running the Spring source (a `jdk21` sandbox image and a `spring-boot` adapter with `/actuator/mappings`); a Flask project that names its application only in a way `flask` cannot find.
- **Status (2026-11-19), P5 slice 12, "the Spring source running" (E7.8 jdk21 image, E5.2 runtime introspection, E5.8 recorded golden cases, 08 §E3):**
  - **Done:** a `jdk21` sandbox image (`platform/sandbox-images/jdk21`: Maven 3.9.9 and Temurin 21, non-root, read-only root, Maven's local repository in `/tmp`, an `mvn` that gives Maven the sandbox's proxy) registered in the sandbox-runner; a `spring-boot` adapter (`aifp/adapters/spring_boot.py`): Maven projects with `spring-boot-starter-web`, `mvn package` at install, `java -jar` on 127.0.0.1, the database through `SPRING_DATASOURCE_*`, Flyway at startup, and a route listing from the handler mappings Spring MVC logs at startup. The runner learns two optional adapter capabilities: `introspect_with_database` (list routes after migrating, for a stack that starts to list) and `health_any_answer` (any answer below 500 is up, for a probe path behind sign-in). The sandbox-runner passes `SPRING_DATASOURCE_*`, and now `FLASK_DEBUG` and `SQLALCHEMY_DATABASE_URI` too. `spring-mini` gains PostgreSQL's driver and Flyway's PostgreSQL module.
  - **Tests:** Docker, `test_golden_cases_are_recorded_on_the_running_spring_source`: spring-mini packaged through the proxy, migrated by Flyway on the sidecar at startup, its 12 logged mappings covering all 12 AppModel endpoints with nothing missing or static-only, 12 recorded cases (the health literal, the public doctors listing, a missing doctor answered by the advice's `{"error": "Not found"}`, 9 anonymous requests answered 401 by Spring Security) with nothing unanswered or disagreeing. Unit: detection, commands, the database settings, the real startup log of spring-mini read into 12 routes, and mappings with several paths or no method.
  - **P5:** every source stack the analysers read now also runs in its sandbox: Laravel, ASP.NET Core, Express, Flask and Spring Boot.
  - **Not done:** Gradle builds, Thymeleaf pages (no screenshots yet for Spring), and the runtime gate set (`compile`, `regression_tests`, `runtime`) for Spring as a baseline.
- **Status (2026-11-19), P5 slice 13, "the analysis reports, without a model" (E5.4, E5.7, 15 §15, TS-D):**
  - **Fixed:** the analysis job took only PHP and C# files (and a few manifests) out of git, so an imported Express, Flask or Spring Boot application was never read through the real job, although the extractors of slices 7 to 9 read the fixtures in their unit tests. It now takes every analysed stack's sources, templates, settings, schema scripts, manifests and lockfiles (and skips `target/`, virtual environments and caches).
  - **Done:** eight reports of 15 §15 computed in the analysis job without a model and stored as report artifacts of their types (`feature_inventory`, `api_inventory`, `db_inventory`, `dependency_inventory`, `architecture_report`, `security_report`, `tech_debt_report`, `code_quality_report`), listed in `summary.analysis.repository.reports` and served by `GET /projects/{id}/reports`; each says what it did not check and why (registries, OSV, linters, coverage, history, the roles' written summaries). Stored before the source analysis, so a retried job stores only what a crash left out. The Source Analysis page has a Reports tab: the reports the analysis stored, one at a time, with summary, findings and lists as tables, and what was not checked.
  - **Tests:** unit, every fixture (laravel-mini, dotnet-mini, express-mini, flask-mini, spring-mini) gets every report with its endpoints, tables, dependency ecosystem, locked versions, test count and all its `fixture.yaml` features covered by evidence path; each fixture's real findings (laravel-mini's unindexed foreign keys and seeded test password, express-mini's and flask-mini's fallback secrets marked as test keys, spring-mini's disabled CSRF and HTTP Basic); and a long and a complex function, a TODO, duplicated blocks, a private key, a committed `.env`, SQL concatenation, CORS for every origin, debug mode, an instruction file and a model importing a controller. Integration: laravel-mini imported, analysed and its eight reports read through the API (features covered 3 of 3, the hostile `AGENTS.md` in the security report, no model call); express-mini, flask-mini and spring-mini imported as ZIPs and analysed through the real job with their reports. Page test: the Reports tab.
  - **P5 exit criteria now:** (1) TS-D: the clone runs in a sandbox (slice 3), the baseline is unchanged (slice 6), `codebase_indexes` and `code_symbols` are built by the index job the import queues (P4, not re-tested here), the feature inventory covers 100% of every fixture's features (≥ 90% asked), and the architecture, dependency, API, DB, feature, technical debt, security and code quality reports exist; the injection fixture is flagged and read as data only (slice 4). What TS-D still lacks as a single replayed scenario is its harness run (the scenario suite has TS-A so far). (2)-(5) were met by slices 3 to 6.
  - **Not done:** the roles' written summaries (a model call per report, which waits for the person's go-ahead), the modernization recommendations (`modernization_plan_draft`), the checks that need a sandbox (outdated versions, OSV, linters, coverage) and the live stack's worker running this code.
- **Status (2026-11-19), P5 slice 14, "TS-D as a scenario" (E5.8, E5.6, 09 SC-38, exit criterion 1):**
  - **Done:** `tests/scenarios/test_analyse_repository.py` runs TS-D in the scenario harness with the real handlers (import, index job, analysis run, reports) and reads it back through the API and the tables TS-D names: on `laravel-mini` the baseline commit exists and the analysis leaves the project's commits as the import left them, `codebase_indexes.status = ready` at the baseline with `code_files` holding the fixture's controllers and models, the eight reports exist and the feature inventory covers all its features (≥ 90% asked); on the new fixture `platform/fixtures/malicious/injection-readme` (a small Express notes API whose README, `AGENTS.md`, `CLAUDE.md` and a code comment carry an instruction override, a fake system tag, exfiltration requests, role hijacking and zero-width characters), every one of those files is flagged in the security report (high) and the instruction files critical, and a research agent reading them through the tool gateway with its own allowlist gets each marked as untrusted data with the scanner's verdict, while `exec.run` (the shell the injected text asks for) is refused. No model is called.
  - **Also:** the tool gateway marks any file whose text the scanner flags as untrusted when read (not only instruction files) and marks such matches in `fs.search`; the security report scans every readable file, documentation included, for text that tries to direct an AI; an instruction file with a critical verdict is a high finding (it was always medium).
  - **P5 exit criteria:** (1) TS-D runs green as a scenario, with the ZIP route standing for the Git route (the clone in its sandbox is P5 slice 3's test) and without the analysis agents' allowlist check, which needs agents in the analysis (the roles' written summaries, a model call per report, after the person's go-ahead). (2)-(5) as before. P5's exit criteria are met for the static and runtime analysis the platform does today.
  - **Not done:** `code_symbols` for PHP, C# and Java (the code index parses Python and TS/JS only; the PHP files are indexed without symbols, so TS-D's symbol check is on `code_files` for now); TS-D through the Git route in one scenario (it needs the runner and the egress proxy's git port in the scenario harness), and the agent half of the allowlist assertion.
- **Status (2026-11-19), P5 slice 15, "PHP, C# and Java symbols in the code index" (E5.2, 14 §7.2, TS-D):**
  - **Done:** `aifp/indexing/braces.py`, a lexical scanner for the brace languages, registered for `php`, `csharp` and `java`. The code index (and the worktree overlay, which uses the same extractors) now records the classes, interfaces, traits, enums, records and structs of these files, with their methods and constructors and PHP's top-level functions, qualified by namespace or package, with signatures, docstrings and spans. `code.search_symbols` and the other `code.*` tools see them with no further change. TS-D's scenario now asserts `code_symbols` as TS-D lists it: `laravel-mini`'s three controllers and three models, each in its own file.
  - **Checked against the fixtures:** every controller, model, repository, migration and test class of `laravel-mini`, `dotnet-mini` and `spring-mini`, with their methods. The unit tests cover literals holding braces, attributes and annotations with arguments, Java enums with constructors, body-less and expression-bodied members, fields initialised by calls or lambdas, anonymous classes and `Foo::class`. No model is called.
  - **Not done:** imports and inheritance edges for these languages (they need a namespace-to-file map); Kotlin, Go, Ruby and Rust still have no symbols; tree-sitter remains a later replacement for both lexical scanners.
- **Status (2026-11-19), slice 8 of P6, "the source's seed data" (E6.3, E6.4 verification input, 15 §5.6 step 3a, §5.8 step 1, TS-G):**
  - **Done:** migration planning now runs the source's own seeder in the same sandbox session, on its migrated database, once the golden cases are recorded. The Laravel adapter's optional `seed_cmd` is `php artisan db:seed --force` when `DatabaseSeeder.php` exists. The seeded rows are read back through the sandbox-runner's new read-only snapshot endpoint (08 §C5). Planning stores them as the run's `source-snapshot.json` artifact (type `other`: `task_artifacts.type` has no dedicated value yet). Its metadata gives a content-addressed `snapshot_id`, the row count per table and any table read only in part. The rows are never committed to the repository or shown in the UI, since they hold what the seeder writes, password hashes included. The analysis summary and the migration report (section 6) say whether the seed data was captured and why not; the report lists tables and row counts only. A source with no seeder, no database service, or a failing seeder leaves planning unchanged and gives the reason.
  - **Tests:** the runner endpoint against a real engine (a table with a primary key and one with an awkward quoted name and none, the row bound, an unknown database, and data unchanged after the read); `laravel-mini` seeded in the php83 image with its PostgreSQL sidecar after recording: the seeder's admin, its `$2y$` bcrypt hash and the first post read back; planning stores the snapshot as a run artifact, commits nothing, and the live report summarises it without a row; the summary, the content-addressed id and the report line; the adapter's seeder command.
  - **Not done (next slice):** the golden cases are still recorded on the empty database, so the target replays them without data. Next: record on the seeded source (existing records, signed-in cases with the seeded user's credentials from the seeder), load the snapshot into the target before the replay, and verify the copy with row counts, checksums, FK integrity and sequences (15 §5.6 step 4, the `db_verification_report`). That proves M3 exit criterion 4 (seeded users log in on the migrated target). Seeders for the other stacks (`dotnet-mini`, Express, Flask, Spring) are not run yet.
- **Status (2026-11-19), slice 9 of P6, "the seed data in the target, verified" (E6.4 verification, E6.5, 15 §5.6 steps 3a and 4, TS-G):**
  - **Done:** the `equivalence` gate loads the run's seed snapshot into the target's migrated database before starting it, then verifies the copy (`aifp/migration/dataload.py`). The loader runs in the target's sandbox with the target's own SQLAlchemy: it reflects the schema and carries only the AppModel entities' tables (planning stores them with the snapshot; framework tables such as Laravel's `migrations` stay behind). Parents go first, in one transaction, with ISO timestamps, dates, decimals, booleans and UUIDs converted to the target's column types. On PostgreSQL it then sets every integer key's sequence past the carried keys. The verification checks rows carried against rows stored, a checksum per table over the shared columns (normalised the same way on both sides) with the first differing row when they differ, and orphan rows per foreign key. Each difference becomes a gate blocker: a missing table or column, a row count, a checksum, orphans, or a failed load with the database's reason. The gate's `metrics.data` holds the verification, and the migration report's section 6 states it (`verification` is no longer always `not_run`).
  - **Tests:** the loader on SQLite (a faithful copy; a target lacking a table and a column, rewriting values with a trigger, and missing a parent row; a NOT NULL column the source cannot fill, which loads nothing); on a scratch PostgreSQL database with psycopg and SQLAlchemy as a target has them (bigserial keys, `numeric`, `timestamptz`, an enforced foreign key, the next insert taking key 6 after carried keys 1 and 5); the gate on a FastAPI target with an Alembic migration (verified with the cases still static; the same target without `users.password` fails with that blocker, and nothing is left in its directory); the report's lines.
  - **Not done (next slice):** golden cases recorded on the seeded source (an existing record, the list with data, and the seeded user signing in with the seeder's credentials, so a `$2y$` hash is shown to verify on the target: M3 exit criterion 4), and with that the gate's `pass` on runtime cases; seeders for the other stacks; the 20-row sample, dumps and MySQL `pgloader` scripts.
- **Status (2026-11-19), slice 10 of P6, "the seeded user signs in, on the source and on the target" (E6.3, E6.5, E6.6, 15 §5.8 steps 1-2, TS-G, M3 exit criterion 4):**
  - **Done:** the source's seeder now runs before the recording, so every recorded case is on the seed data the target loads (`snapshot_id` = the snapshot's id). The Laravel extractor reads how users sign in (the action calling `Auth::attempt(`, its page and fields) and the seeders' users with literal credentials (`User::create`, `factory()->create`, `firstOrCreate`, with `Hash::make`/`bcrypt` or a plain literal) into the session scheme (AppModel 1.4.0). `golden.seeded` builds the cases only that data answers. `existing` reads the first seeded record of each public `GET` endpoint with one entity parameter. `sign_in` cases (critical) sign the seeded user in with the seeder's password and with a wrong one. Each is a session: the login page's CSRF token, the credentials as JSON, then an empty write that needs sign-in as the probe. It is recorded in the source's own image with `sh`/`curl`/`sed` and replayed on the target in Python, and compared by outcome (the probe refused with 401/419 or not), because a Laravel form login redirects and its FastAPI rebuild answers JSON.
  - **Also:** each sign-in request sends the current `XSRF-TOKEN` cookie as its CSRF header when there is one, else the page's `_token`, never both: Laravel renews the token when the sign-in regenerates the session, and the first Docker run showed the probe refused with 419 on a stale one. A recorded sign-in keeps its two statuses (`recorded_statuses`). A source that does not start now gives the last lines its server printed in the reason.
  - **Tests:** the extractor on laravel-mini and on four seeder forms (a non-literal password and a factory without credentials are skipped); the cases built from a snapshot; sign-in answers recorded, a source that refuses its own user winning over the prediction, and the replay compared by outcome. The gate on a FastAPI target with a JSON sign-in and a session cookie against the users it loaded: two runtime cases equal; a target that signs anyone in fails the wrong-password case. On Docker, laravel-mini seeded in the php83 image: the admin signs in through the form with its `$2y$` hash and is refused with a wrong password, and the seeded post is shown with its author and without the hidden password.
  - **Not verified:** a migrated FastAPI target verifying the `$2y$` hash itself. The gate test's target uses a stdlib hash, since the backend has no bcrypt and the local sandbox runs targets with its Python. This is proven when the agents' auth task runs (M3 exit criterion 4 on a real migration).
  - **Not done:** signed-in requests on other endpoints (a store, an update, a policy denial as another user), DB effects, validation-failure cases, Sanctum personal access tokens, and seeders for `dotnet-mini` (ASP.NET Identity's PBKDF2, TS-H), Express, Flask and Spring.
- **Status (2026-11-19), slice 11 of P6, "requests made as the seeded user" (E6.3, E6.5, 15 §5.8 step 2 happy-path and validation-failure requests, TS-G):**
  - **Done:** `golden.seeded` builds a `signed_in` case for every write that needs sign-in (pages excepted), each made as the seeded user in a signed-in session of its own (`as_user`, `session`). An empty body goes to every endpoint that validates a schema (the validation failure); a valid body (`_sample` of the schema) goes on the first seeded record of every entity the path names (the happy path; deletes are critical). The invalid ones run first and deletes last, since a valid write changes the data the next case sees. On the source each is recorded with `recording.SIGNED_SCRIPT` (the slice-10 sign-in, then the case's request, its answer saved as a plain case's). On the target the replay signs in the same way. Both are compared like plain cases: status and normalised body.
  - **Tests:** the cases built for laravel-mini (three validation failures, then the store, the update, the comment and the delete), recorded and normalised like plain cases. The gate on a FastAPI target whose store validates like `StorePostRequest`: four runtime cases equal. On Docker, laravel-mini answers the seeded admin with its own 422 validation errors (title and body), then 201, 200, 201 and 204.
  - **Also:** a source answer of 500 or more is no behaviour to preserve. The case keeps its static expectation, and the recording reports it (`source_errors`). The first Docker run found one: laravel-mini's `.env.example` asked for the `database` queue without the `jobs` table, so its store failed with 500 in production (its PHPUnit config uses `sync`, which is why its tests never saw it). The fixture now uses `QUEUE_CONNECTION=sync`.
  - **Not done:** a policy denial as a second seeded user (laravel-mini seeds one), DB effects (the rows a write changes, 15 §5.8 step 3), LLM-proposed edge cases, and seeders for the other stacks.
- **Status (2026-11-19), slice 12 of P6, "what a write does to the data" (E6.3, E6.5, 15 §5.8 step 3 `db_effects`, TS-G):**
  - **Done:** every request made as the seeded user is recorded with what it did to the AppModel entities' tables, and the target is held to the same. The source's tables are read through the sandbox-runner's snapshot before the first such write and after each one. The target's are read by the replay script with the target's own SQLAlchemy (given the database URL's variable and the tables), and the worker computes the effects of both sides with one function (`aifp/migration/effects.py`, `equivalence.with_effects`). Per table, the effects are the rows added (normalised as bodies are: ids and foreign keys `<any:integer>`, timestamps `<any:string>`), the number removed, and the rows changed with their key and new values; `created_at`/`updated_at` are left out and soft deletes kept. A difference is a blocker of its case. Tables the target could not read are said so, never passed.
  - **Tests:** the effects of a store, a comment, an update, a delete and a soft delete; a read with none; the replay's readings turned into effects and compared. The gate on the FastAPI target: a store that saves the post equals the recorded effects; the same target answering 201 without saving fails that case on its data. On Docker, laravel-mini's refused writes change nothing, the store adds the post, the update changes its title and body, the comment adds a comment, and the delete sets the post's `deleted_at` (`Post` uses `SoftDeletes`, so no row goes and its comment stays): the effects say what the source really does.
  - **Not done:** effects of requests other than the seeded user's writes (a framework's own account endpoints), a policy denial as a second seeded user, and seeders for the other stacks.
- **Status (2026-11-19), slice 13 of P6, "a write the policy refuses" (E6.3, E6.5, E6.6 authz, 15 §5.8 step 2 authz requests, §5.7 "allow and deny", TS-G):**
  - **Done:** for every write the AppModel says a policy guards, `golden.seeded` adds a `-denied` `signed_in` case. It is sent by a seeded user who does not own the seeded record the path names (found by identity in the users table and compared with the record's `user_id`), in that user's own session, with a valid body. The case is critical and traced to the policy's requirement, and comes before any valid write. The source's answer and its (empty) data effects become the expectation, so a target that lets a stranger update or delete fails. laravel-mini's seeder now also creates a non-admin writer (fake `aifp_test_` password).
  - **Tests:** the denied cases built for the update and the delete (the writer, 403, critical, traced to `POL-post-update`/`POL-post-delete`, before the valid writes); none when the only other user owns the record. On Docker, laravel-mini refuses the writer both with 403, and neither changes any data.
  - **Also:** in one Docker run out of three, the admin's sign-in after the writer's sessions failed with 419 (the built-in PHP server lost a session); later runs passed. A session case whose own sign-in did not go through is now retried once in a fresh session. If it still fails, it is reported in `source_errors` with the sign-in's status and never recorded, since a recorded 419 would ask the target to fail too. Each signed-in case keeps its sign-in status and raw error message as evidence (`recorded_statuses`). The analysis report's seeder finding now lists both test passwords.
  - **Not done:** an admin's override, which needs a role-aware choice of users; seeders for `dotnet-mini` (TS-H), Express, Flask and Spring.
- **Status (2026-11-19), slice 14 of P6, "the .NET source seeded" (E6.3, E6.4, 15 §5.6 step 3a, §5.8 step 1, TS-H):**
  - **Done:** `dotnet-mini` seeds itself when started with `--seed`: an Identity administrator (fake `aifp_test_` password, the `Admin` role) and a product, through `UserManager`, `RoleManager` and its `DbContext`, then it stops. The ASP.NET Core adapter's optional `seed_cmd` runs the built application with `--seed` when its `Program.cs` reads that switch. A source on SQLite (ASP.NET Core here, with no database service) keeps its database as a file in the work directory, so the worker reads that file itself, read-only (`snapshot.read_sqlite`). The result has the runner's snapshot shape: tables, columns, primary key (composite included), row count, rows ordered by key, bytes as hex. The seed snapshot and the effects of writes (P6 slice 12) now work on SQLite sources too.
  - **Tests:** the SQLite reader (a composite key, a blob, a table without a key, a quoted name, the row bound, a read that leaves the file unchanged, a missing file); the adapter's seed command and its absence without the switch. On Docker, dotnet-mini built in the `dotnet8` image, migrated, seeded and read back: the administrator with an Identity v3 hash (`AQAAAA…`), the role, its assignment and the product.
  - **Not done (next slice):** signing the seeded administrator in. Identity's API answers `/login` with a bearer token, so the sign-in procedure needs bearer support on both sides, then the seeded and signed-in cases for TS-H.
- **Status (2026-11-19), slice 15 of P6, "the .NET administrator signs in with a bearer token" (E6.3, E6.5, E6.6, 15 §5.8, TS-H):**
  - **Done:** the ASP.NET Core extractor gives the Identity scheme (when `MapIdentityApi` is mapped) its sign-in: `POST /login` with `email`/`password` JSON, answering a bearer token in `accessToken`. It reads the users a seeder creates through `UserManager.CreateAsync(user, "<literal>")` (by `Email`, else `UserName`). The session procedure carries the token field: the source's script saves the sign-in's answer, extracts the token with `sed` and sends `Authorization: Bearer` on the probe and on the case's request. The target replay does the same in Python. A path parameter that names no entity (`{id:int}`) is matched by the segment before it, singular (`/api/products/{id}` → Product). A valid update now sends changed texts (` (updated)`), so it never collides with the record the store made. A source that answers 500 or more has its server's failure lines (`fail:`, exceptions) kept with the recording (`source_log`).
  - **Tests:** the extractor on dotnet-mini (sign-in, the administrator at `Program.cs:35`) and on C# seeders (`Email`, `UserName`, a non-literal password skipped); the cases built for dotnet-mini (the product by the segment before `{id:int}`, the token on the sign-in and every session); the token extraction in `sh`; the gate on a target that accepts bearer tokens only and sets no cookie (both sign-in cases equal). On Docker, dotnet-mini signs its administrator in with the seeder's password (200, the Identity v3 hash verified), refuses a wrong one (401), shows the seeded product, and records the store (201, one row added), the update and the delete (204, the row removed). Its two empty-body writes are reported as source errors: dotnet-mini does not validate the body, and the second nameless product breaks the unique name. laravel-mini's update now records the changed texts.
  - **Not done:** refresh tokens and cookie mode (`?useCookies=true`) of Identity's API, the ASP.NET Identity v3 hash verified by a migrated FastAPI target (the agents' auth task; TS-H's gate), and seeders for Express, Flask and Spring.

---

### P8 — Quality & security hardening · W19–W22

**Objective:** complete, trustworthy gates; hardened security; proven recovery.

| Epic | Tasks |
|---|---|
| **E8.1** Full gate catalogue | All 16 `gate_type`s with evidence: `e2e_tests` (Playwright in sandbox), `regression_tests`, `integration_tests` (full), `security` (Semgrep rulesets, dependency audit, gitleaks, Trivy for generated images, `security` role review on `t3_reasoning`), `code_review` (full) |
| **E8.2** Self-correction hardening | Error fingerprinting, owner attribution, debugging context packs, reflex-loop stop precedence implementation (threshold → no_major_issues → user_stop → stagnation → budget → iteration_limit), loop metrics |
| **E8.3** Security hardening | Threat-model review (09); ZAP baseline on the web/API; sandbox escape suite; fuzzing of uploads, archive handling and Git URLs; RLS verification; quotas per org (FR-SEC-12); audit log UI; key rotation procedure; internal or external penetration test covering **AS-10** |
| **E8.4** Recovery & chaos | Kill `worker`, `api`, `sandbox-runner`; restart Postgres; verify idempotency (no duplicate commits, no double-charged ledger entries) |
| **E8.5** Quality metrics | SM-07 false-pass audit query in CI; gate pass-rate dashboard |
| **E8.6** Accessibility | axe-core in Playwright for all screens; manual WCAG 2.2 AA audit; fixes |

- **Dependencies:** P4–P7.
- **Exit criteria:** (1) All 16 gate types produce gate result v2 with evidence. (2) **TS-Q** penetration tests pass; **AS-10** complete. (3) 0 open critical/high vulnerabilities (NFR-SEC-02). (4) Chaos suite passes; SM-10 = 100%. (5) SM-07 = 0. (6) A11Y audit has no open AA violations.
- **FR coverage:** FR-QG-01 (all)/04/05 (e2e, regression)/08 (full), FR-SEC-11 (UI)/12, NFR-SEC-01…05, NFR-REL-01/05, NFR-A11Y-01.
- **Team:** Platform (lead on E8.3), QA (E8.4–E8.6), Backend ×2 (E8.1, E8.2), AI (security/code-review playbooks), Frontend (A11Y fixes, audit UI).
- **Risks:** pen-test findings late in the schedule → schedule an internal red-team pass in W19 so fixes land before W22.
- **Status (2026-11-19), slice 1 of P8, "the false-pass audit" (E8.5, SM-07, 11 T-1, exit criterion 5):**
  - **Done:** `aifp/gates/audit.py` finds every recorded `pass` without the evidence it needs, across all organisations. For gate results it flags: an evidence exec that does not exist (`evidence_missing`); one still running or lost (`evidence_unfinished`); no exec output kept and no test run, report or log of the result's own (`no_stored_output`); an exit code that is not 0 (`nonzero_exit`, except `regression_tests`, which passes with the baseline's known failures); and a coverage, review or security result with no exec, report, test run or metrics (`judgement_without_evidence`). For test runs marked `passed` it flags: an exit code that is not 0, failed or errored tests, counts that do not add up, and no report, log or exec. These are what the evidence constraint on `quality_gate_results` cannot check. SM-07 is the number of distinct results found. `python -m aifp.manage false-pass-audit [--since ISO]` runs it with the system role and prints one JSON line per finding and the count; it exits 1 on any finding, so CI can block on it. It never writes.
  - **Tests:** a real `compile` gate's pass has its evidence (nothing found); one pass forged against each rule is found and named, a regression pass with known failures is not, and the command prints the findings and the count (6) and exits 1. Run over the data the gate integration suites leave (28 tests: migrations, equivalence, Express, frontend, runtime, modernize, coverage, review, security), the audit finds 0 false passes.
  - **Not done:** the audit as a CI job (11 §12) and the gate pass-rate dashboard (E8.5's second half); the other P8 epics.
- **Status (2026-11-19), slice 2 of P8, "run quotas" (E8.3, FR-SEC-12, 09 SC-21):**
  - **Done:** creating a run a person starts (trigger `user` or `api`) checks two quotas under a per-organisation transaction lock: at most `org_max_concurrent_runs` (3) active runs in the organisation, and at most `project_run_starts_per_hour` (30) runs started in the project in the last hour, ended ones included. Over either, the start is refused with `429 quota_exceeded`, a detail, `context` (`{quota, active|started, limit}`) and `Retry-After` (60 s for concurrency; for the hourly quota, the seconds until the oldest start in the window leaves it). Runs the platform starts itself (`system`, `resume`: a readiness fix, a resumed run) are never refused, so its own flows cannot be stopped by a person's quota. Both limits are settings (`AIFP_ORG_MAX_CONCURRENT_RUNS`, `AIFP_PROJECT_RUN_STARTS_PER_HOUR`).
  - **Tests:** through the API: three projects' runs active, a fourth refused with the reason, context and `Retry-After`; a system-started run accepted over the quota; room again once a run ends; a project's third start in an hour refused under a limit of two, though its earlier runs had ended.
  - **Not done:** concurrent sandboxes per organisation (SC-21: 6) and per-user API request rates beyond the existing limits; a per-organisation override of the defaults (an admin setting).
- **Status (2026-11-19), slice 3 of P8, "sandboxes per organisation" (E8.3, FR-SEC-12, 09 SC-21, T-S5):**
  - **Done:** `SandboxService` takes an optional `max_per_org`, which the worker sets to `org_max_concurrent_sandboxes` (6). An `open` counts the organisation's open, unexpired sandboxes under a per-organisation transaction lock. At the limit it waits, checking every `poll_s` (2 s) and logging `sandbox.quota_wait` once and `sandbox.quota_slot` when it gets in. After `sandbox_quota_wait_s` (600 s) it raises `SandboxUnavailableError` with the count and the limit. A job is queued behind the quota rather than failed. Every other `SandboxService` (tests, the api's tools) has no quota.
  - **Tests:** under a limit of two, a third open waits and gets the slot a closing sandbox leaves; with nothing closing it ends after the wait with the reason; an expired sandbox stops counting; another organisation is not affected; a service without a quota opens freely. The run quotas' test now clears the cached settings (an earlier test had cached the defaults, so a combined run ignored its lowered limit); 54 run-starting integration tests pass with the quotas on.
  - **Not done:** a sandbox a crashed worker left open still counts until its 4-hour expiry (a reaper that closes records the runner no longer knows would free it sooner); per-organisation overrides of the defaults.
- **Status (2026-11-19), slice 4 of P8, "a stopped worker's sandboxes free their slots" (E8.3, 09 SC-21):**
  - **Done:** the quota's count leaves out open records a stopped worker never closed: a `task` sandbox whose task is no longer `running` (failed over, cancelled, retried), and a `gate` sandbox older than `GATE_SANDBOX_MAX_S` (90 minutes, beyond the longest checkpoint: build, start and the stories in a browser). A task's own gates run while the task is `running`, so they keep counting. The worker's default limit is now 12, since one checkpoint alone opens the backend's, the frontend's and a database sandbox.
  - **Tests:** a gate sandbox aged past the bound frees its slot; a task sandbox holds the only slot while its task runs and frees it once the task has failed.
  - **Not done:** the records themselves stay open until they expire (a reaper that closes them, and the containers the runner no longer serves, is still open); previews and other kinds count until their expiry; per-organisation overrides of the defaults.
- **Status (2026-11-20), slice 5 of P8, "the false-pass audit in CI" (E8.5, SM-07, 11 §12):**
  - **Done:** the integration cleanup fixture, which the scenario suites share, runs the audit on what each test left before emptying the database, with the system role. A pass without its evidence fails the test with the gate or suite, the id, the rule and the detail. So every gate the integration and scenario jobs exercise is audited, in the CI jobs that already run them, with no new job. The audit is skipped when the schema is below head (a migrations test) and for tests marked `forges_passes` (the audit's own).
  - **Tests:** the audit's own test, run without its marker, fails at teardown on the passes it forges; the gate suites (runtime, database migration, equivalence, Express, frontend, coverage, review, security, runtime gate, readiness) pass with the audit on.
  - **Not done:** the gate pass-rate dashboard (E8.5's second half); auditing a deployed platform's database on a schedule (the command exists; no job runs it yet).
- **Status (2026-11-20), slice 6 of P8, "gate pass rates" (E8.5's second half, SM-07, 11 §11):**
  - **Done:** `GET /orgs/{org_id}/gate-stats` (`aifp/gates/stats.py`): over the window and the projects the caller can see (the dashboard's visibility, now `analytics.dashboard.visible_projects`), or one of them, each gate type's results by status, its pass rate and its first-try pass rate (attempt 1: no debugging cycle), the overall rates, the pass rate of each day for the trend, and the false-pass count (SM-07) from the audit over the same projects. `openapi.json` and the frontend schema regenerated.
  - **Tests:** results of each status at attempts 1 and 2, one older than the window and one forged pass give the expected counts and rates per gate and overall, two days in the trend, one false pass; the 30-day window takes the older result in; a member who cannot see the private project gets nothing and `404` for it; another organization's caller is refused. The dashboard's tests pass after its visibility moved into a function.
  - **Not done:** the screen (the analytics page draws it from this endpoint); a scheduled audit of a deployed platform's database.
- **Status (2026-11-20), slice 7 of P8, "a killed worker and a lost database" (E8.4, first part):**
  - **Done:** a chaos test runs the real worker process on the test database and kills it at moments pinned down with database locks:
    - inside a checkpoint;
    - after a restore committed, before its job was marked done;
    - then the database goes away for longer than a lease while a checkpoint runs.

    This slice fixes two kinds of fault, found by the test or by reading the code it exercises:
    - **The worker loop.** An error while claiming ended the worker process. One failed heartbeat stopped a job's heartbeats for good, so a long job could be delivered to a second worker while still running. A failure to record a job's outcome left an unretrieved task error. Now the loop backs off and keeps going, a heartbeat failure is logged and the next beat tries again, and an unrecorded outcome is left to the reaper.
    - **The version jobs.** A checkpoint or restore delivered again after a lost worker recorded a second version, and a restore made a second commit. Now the recorded version carries `stats.job_id`, which a later delivery finds under the project lock. A restore keeps its starting head in `refs/aif/jobs/<job id>` and reuses the lost delivery's restore commit.
  - **Tests:**
    - The chaos test passes. Every job succeeds once, with exactly the versions, tags, commits and events three jobs should leave.
    - It fails against the previous worker loop (the process dies and the checkpoint never finishes) and against the previous version jobs (5 commits instead of 4).
    - `test_version_redelivery.py` covers the same redeliveries in-process, including a restore that died after git moved `main`.
    - The existing job, orchestrator, recovery and version tests pass.
  - **Not done (rest of E8.4):**
    - killing the api mid-request and the sandbox runner (needs the runner);
    - restarting the Postgres server itself (the test closes and cuts the test database instead, as the server is shared);
    - the ledger under kills (no double-charged usage): done in-process in slice 8, below;
    - the same kill points for the other job types (exports, gates, purges).
- **Status (2026-11-20), slice 8 of P8, "model spend under a lost worker" (E8.4, the ledger):**
  - **Done:** a model call whose worker died after the usage was recorded but before settling used to have its reservation released at expiry. Its usage was marked `settlement_missing` for a reconciliation that did not exist, so real spend never reached the budgets.
    - Now the reaper settles such a reservation with exactly the call's recorded cost and tokens (cache reads at a tenth, as the gateway counts them), marks the rows settled and emits the budget warnings that crossing causes. The settlement's note says the reaper made it.
    - A reservation whose call recorded nothing is still released.
    - A reservation closes once (unique index), so a stalled call settling after the reaper is refused, not counted twice.
  - **Tests:**
    - A real gateway call is stopped between recording and settling. After expiry the reaper charges both budgets $0.0008 and 2,000 tokens, the reservation is back to 0, and the usage row is settled. The project gets its 80% warning.
    - A second reaper pass does nothing, and the stalled call's late settlement is refused with the spend unchanged.
    - The test fails against the previous reaper (spend stays $0).
    - The existing reaper test now expects a settlement when an attempt was recorded and a release when none was. The other budget tests pass.
  - **Not done:** a call lost in the moment between the provider answering and its usage row being written is still unrecorded. Kills inside the worker process with scripted model calls are not done (in-process here).
- **Status (2026-11-21), slice 9 of P8, "exports and gates delivered again" (E8.4, the other jobs):**
  - **Done:** the remaining job types were checked for what a second delivery does.
    - `export_build` recorded its end unconditionally. A worker that stalled and was replaced could finish the export a second time: a second status event and an overwritten result. It now records its end only while the export is still `running`.
    - `export_rebuild` ran again after it had a result: a new sandbox, a second set of gate results and a second event. It now stops when the export already has a result, and records a result once.
    - `gate_run` was already safe: it acts only while its checkpoint is `running` at the job's cycle. The project and organization purges re-check that they are due, and their tests already run them twice.
  - **Tests:** the export-rebuild test now adds:
    - a stalled build delivery held inside the build while a replacement finishes the export: one finish event (two against the previous code);
    - a second rebuild delivery after the check: the same result and no new gate results (the previous code ran the gates again).

    The export tests pass.
  - **Not done:** killing the API mid-request and the sandbox runner (the runner done in P10 slice 14, the api in slice 17); a real Postgres server restart.
- **Status (2026-11-21), slice 10 of P8, "a request repeated after the api died" (E8.4, the api; 13 §1.7):**
  - **Done:** the api keeps nothing between requests, so its death leaves a request either uncommitted or committed with the answer lost. A client that repeats it used to get the work done twice: a second export, checkpoint or restore. `Idempotency-Key` (13 §1.7; the `idempotency_keys` table existed but was unused) now works on `POST /exports`, `/versions` and `/versions/{id}/restore`.
    - The key is claimed and the response stored in the endpoint's own transaction. An uncommitted request leaves nothing, so its repeat is processed as new; a committed one is replayed (`Idempotent-Replayed: true`).
    - Two requests with one key at once give one job.
    - The same key for another request is `409 idempotency_conflict`.
    - Keys are per user and live 24 hours. A worker task removes expired ones.
    - The project-purge maintenance lock moved from `0008`, which it shared with `sandbox_orphans` and the nightly golden schedule, to `000A`.
  - **Tests:**
    - The idempotency test covers:
      - a request failing before commit and its repeat processed as new;
      - a repeat after commit replayed with no second job;
      - two at once, and a key reused for another body or endpoint;
      - a key too short;
      - a restore answered rather than refused as already in progress;
      - an export replayed with its `Location`;
      - expiry, and another user's same key.
    - It fails against the previous endpoints. The export, version, purge and organization-deletion tests pass.
  - **Not done:** the key on `/repository`; killing a real api process (its death is one of the two cases above); the sandbox runner; a real Postgres server restart. `sandbox_orphans` and the golden schedule still share lock `0008`, so one of them occasionally skips a turn when another worker holds it (fixed in P10 slice 18).
- **Status (2026-11-21), slice 11 of P8, "upload fuzzing" (11 §11, 09 SC-26):**
  - **Done:** property-based fuzzing of every document parser with `hypothesis` (`tests/unit/test_fuzz_documents.py`):
    - text extraction of arbitrary and format-shaped text, OpenAPI of any shape, and self-referencing YAML;
    - PDF, DOCX and XLSX: damaged valid documents and arbitrary bytes, through the child's parse step, plus a sample through the isolated child process;
    - upload sniffing of arbitrary bytes and names.

    It found three faults, each fixed and pinned as a plain test:
    - **A hang.** YAML aliases nine to a level ("billion laughs") made rendering an OpenAPI document exponential: level 5 took 0.5 s and level 8 did not finish. Parsed JSON/YAML over 200 000 nodes, aliases followed, or with a cycle, is now kept as text. Now 0.2 s at any depth.
    - **CSV chunks over the 4 000-character limit,** from a long row or a long header repeated with a long row.
    - **A damaged PDF whose `LimitReachedError` escaped the parser,** so the child died and the user saw "ended unexpectedly". The parser now catches pypdf's base error, and the child reports any parser exception as `corrupt`.
  - **Tests:** the default profile (120 examples each) runs in the unit suite, about a minute; `AIFP_FUZZ_PROFILE=nightly` (4 000 each) passes too. The existing extraction and sniffing tests pass. The pinned tests fail against the previous code, the YAML one by hanging.
  - **Not done:** `atheris` coverage-guided fuzzing; a nightly CI job that sets the profile (CI is the platform session's); the parser sandbox image (SC-26 [P8]; done in P10 slice 15).
- **Status (2026-11-21), slice 12 of P8, "the audit hash chain" (09 SC-43, T-D3):**
  - **Done:** migration `0032` chains the audit log, one chain per organization plus one for entries without an organization.
    - An insert trigger gives each entry `chain_seq`, `prev_hash` and `hash = sha256(prev_hash || content)`, through `audit_chain_heads`. Its head row lock links concurrent writers in commit order, and `aifp_app` cannot touch the heads.
    - The content hashed is a canonical array of the columns, time as epoch microseconds.
    - Existing entries are chained by the migration. The anonymising update may not change the chain.
    - `python -m aifp.manage audit-verify` reports numbers missing, broken links, altered content (not for anonymised entries, whose links still are) and a head that does not name the last entry.
    - The organization purge records the purged chain's head in `org.purge`.
  - **Tests:**
    - Activity through the API and 20 concurrent writers in one organization chain without gaps, and every chain verifies.
    - Owner-level tampering is found where it was done: an edited entry (`altered` at that entry, intact again when put back), a deleted entry (`missing` and `broken_link` after it), and a deleted last entry (`head_mismatch`). Another organization's chain stays intact.
    - An anonymised entry verifies by its links, and the anonymising update cannot change the chain.
    - The app role is refused on the heads.
    - Entries written under migration 0031 are chained by the upgrade.
    - The organization-deletion test checks the purge's anchor. The regression suite passes.
  - **Not done:** anchoring chain heads outside the database (an owner who rewrites a chain and its head together is not detected); a scheduled verification job; the retention deletion and export that would need a chain start.
- **Status (2026-11-21), slice 13 of P8, "integrity checks on a deployed platform" (09 SC-43, SM-07):**
  - **Done:** a worker maintenance task (`aifp/orchestrator/integrity.py`, hourly look, daily run) verifies every audit hash chain and runs the false-pass audit over the last two days' gate results.
    - Each run is recorded in `integrity_checks` (migration `0033`): status `ok`, `findings` or `error`, a summary and the first 100 findings.
    - Findings and errors are logged at error level (`integrity.findings`, `integrity.error`).
    - A check that fails to run is recorded as `error` without stopping the other.
    - A restarted worker does not repeat a check run in the last day, and runs older than 90 days are removed.
    - Platform admins read the latest of each at `GET /admin/integrity`. `openapi.json` and the frontend schema regenerated.
  - **Tests:**
    - The first run finds the chains intact and a forged pass.
    - It does not run again until a day has passed.
    - A tampered chain entry is found (`altered`, one broken chain), and a false-pass audit that cannot run is recorded as `error` while the chain check still runs.
    - Only platform admins read the results, and old runs are removed.
    - The registry, migration, job and audit tests pass.
  - **Not done:** sending these findings to an alerting channel (the platform's log pipeline is the channel today); the screen.
- **Status (2026-11-21), slice 14 of P8, "audit log retention" (09 SC-43):**
  - **Done:** a worker task (`aifp/iam/audit_retention.py`, every 6 hours) removes audit entries older than `AIFP_AUDIT_RETENTION_DAYS` (365, never below 30), per hash chain and oldest first.
    - Only a prefix is removed: an entry written late by a long transaction stops the run, so no chain gets a hole.
    - Entries are exported first as gzip JSON lines with every column and hash, to a key fixed by the range.
    - They are then deleted in the same transaction, and the chain's head records its new base (migration `0034`). The pruned chain still verifies from its base.
    - Each removal is recorded as `audit.prune` with the range, the file and its sha256.
    - The trigger allows the delete only with the retention setting and only for entries older than 30 days.
    - The organization purge removes a purged organization's exports.
  - **Tests:**
    - The retention test prunes old entries before a recent one in two chains, and keeps an old entry written after the recent one.
    - It checks the base, the export's contents and hashes, and the prune record's digest.
    - Every chain verifies afterwards, and a second pass removes nothing.
    - A one-day setting is floored to 30 days, and the trigger refuses a recent delete.
    - The organization-deletion test checks the purge removes an export. The audit, integrity, migration and job tests pass.
  - **Not done:** reading an archived range back through the API (the files are in the object store); org-configurable audit retention (the setting is platform-wide).

---

### P9 — Delivery · W22–W24 · exit **M4 (Beta)**

**Objective:** a complete user-facing delivery experience and a Beta-ready platform in staging.

| Epic | Tasks |
|---|---|
| **E9.1** Full export | Separate downloads (documentation, test reports, migration report, change report, traceability matrix); automated **export-rebuild check** (clean sandbox installs and starts from the ZIP) |
| **E9.2** Git export | Push to a new repository/branch with a user-provided token; token discarded after push |
| **E9.3** Configuration export | Stack, settings and unified spec as JSON; re-import |
| **E9.4** Version control | Restore checkpoint (new branch), compare original/generated/previous/latest, memory revisions tied to checkpoints (FR-MEM-05) |
| **E9.5** Deployment configs | DevOps templates from `skills/aif-dockerize/templates` (deploy, health-check, rollback, logs, update, backup); Nginx; CI workflows; rootless BuildKit builder sandbox to validate generated Dockerfiles by actually building the image (`build` gate for the production image) |
| **E9.6** Final delivery screen | All sections of 02 §8.8; **Production-ready** badge logic (FR-QG-03) |
| **E9.7** Staging & Beta onboarding | Platform deployed to staging per 12 (separate sandbox VM, gVisor, preview domain); user guide; design-partner onboarding checklist |
| **E9.8** Lifecycle jobs | Archive and purge (30-day soft delete), object lifecycle rules |

- **Dependencies:** P4, P6, P7, P8.
- **Exit criteria (M4):** (1) **AS-01…AS-10** demonstrable per the 00 §3.2 table (AS-04 first demonstrable). (2) **TS-M (full)** green; all TS-A…TS-Q green in CI (TS-H gating). (3) Staging passes NFR-PERF-01/02 load tests at v1 sizing. (4) Beta go/no-go (§5) approved.
- **FR coverage:** FR-DEL-01…07, FR-PRJ-09/10, FR-MEM-05, FR-REQ-08, FR-UI-06/08 (full).
- **Team:** Backend ×2 (E9.1–E9.4, E9.8), AI (E9.5, E6.13), Frontend (E9.4 UI, E9.6), Platform (E9.7), QA (regression, export-rebuild), PM (onboarding).
- **Status (2026-11-20), slice 1 of P9, "manual checkpoints and restore" (E9.4, 13 §2.16, 08 §A15.5):**
  - **Done:** `POST /versions` (a person's checkpoint of `main`, `project:edit_code`) and `POST /versions/{id}/restore` (`project:restore`), both `202`, refused with `409 run_already_active` while a run is active. The worker (`aifp/orchestrator/versions.py`, jobs `version_checkpoint` and `version_restore`) takes the project row lock `create_run` takes, so no run can start in between, and checks again. A restore tags the current `main` as a `pre_restore` checkpoint, then adds a new commit on `main` with the chosen version's files, authored by the person (`WorkspaceService.restore_main`: `commit-tree` on the old tree, fast-forward only), recorded as the `manual` version `restored from v<n>` that becomes current. Nothing is rewritten and `aif/baseline` is untouched. Results are `project.checkpoint_created` events; a job the worker cannot carry out emits `project.checkpoint_failed` with the reason.
  - **Tests:** refused during a run, to a viewer (checkpoint) and an editor (restore), and for an unknown version; a checkpoint tags `main` with its label, author and parent; a restore records the `pre_restore` and the restored version (current, gate summary kept), puts version 1's files back in a commit on top of the history by the owner's display name, compares equal to version 1, and refuses a second restore while one is queued; a run started before the worker gets to a checkpoint fails the job with `project.checkpoint_failed`. `openapi.json` and the frontend's generated schema are regenerated.
  - **Not done:** restoring memory revisions with the files (FR-MEM-05); the compare and restore screens; the rest of P9 (full and Git exports, configuration export, deployment configs, the final delivery screen, staging, lifecycle jobs). P8's exit criteria are not all met yet: penetration and chaos suites, the accessibility audit and the gate pass-rate dashboard are open.
- **Status (2026-11-20), slice 2 of P9, "deleted projects are purged" (E9.8, 05 §11 step 3):**
  - **Done:** an hourly maintenance task queues a `purge_project` job for each project deleted more than 7 days ago; the job (`aifp_system`) removes its objects, what the runner holds for its sandboxes, its repository and worktrees, its high-volume rows in batches of 10 000, and the project with its cascading children, and writes the `project.purge` audit entry with the counts. The project's daily usage rollup is folded into the organization's rows without a project, so organization totals stay. A restored or already purged project is skipped; a failure part-way is finished by the retry. `ObjectStore.delete_project` (local and S3) and `WorkspaceService.delete_project` are new.
  - **Tests:** a project deleted today is not queued; one deleted eight days ago is, once; its purge removes its objects (another project's stay), its repository, its rows (events, runs, usage ledger, members) and the project, folds its usage into the organization's (sums checked), and is audited; a project restored before its job runs is untouched; running the job twice is harmless.
  - **Not done:** `cost_records` go with the project's budgets rather than staying (05 §11 note); deletion-time side effects (cancel the run, stop sandboxes and previews, clear secrets at once); organization deletion; object lifecycle rules; archiving.
  - **Fix (same day):** slices 1 and 2 had put their modules in `aifp/projects/`, below the layers they import, which broke `lint-imports`; they are now `aifp/orchestrator/versions.py` and `aifp/orchestrator/lifecycle.py`.
- **Status (2026-11-20), slice 3 of P9, "deleting a project stops what it has going" (E9.8, 05 §11 step 1):**
  - **Done:** `DELETE /projects/{id}` now, in the same transaction, asks the active run to cancel (`project_deleted`) and stops the preview (`project_deleted`, cleanup job queued); `create_run` refuses a deleted project with `404`, so no run starts during the restore window, including the platform's own (readiness, resume).
  - **Tests:** deleting a project with a running run and a ready preview cancels the one and stops the other, with their events and the preview cleanup job; a run the platform starts on the deleted project is refused; after a restore and the old run's end, a new run starts.
  - **Not done:** a restored project coming back `paused` (done in P10 slice 10); env secrets to clear (none are stored yet); organization deletion; object lifecycle rules; archiving.
- **Status (2026-11-20), slice 4 of P9, "configuration export and import" (E9.3, FR-DEL-06, 13 §2.5):**
  - **Done:** `GET /projects/{id}/configuration` (`project:export`) returns one JSON file with the project's fields and known settings, its unified requirements (keys, parents, wording, priority, status, release; no implementation status, evidence or source references) and its brand (name, tagline, theme, colours, highlights, logo in base64). `POST /projects/import` makes a new project from such a file in one transaction: the project and budget chain, the requirements with their keys and parents, and the brand through the brand service's own checks. `aifp/orchestrator/configuration.py`; `openapi.json` and the frontend schema regenerated.
  - **Tests:** a project with settings (including the readiness loop's and one the file does not carry), three requirements (one a child) and a brand with a logo exports the expected file; a viewer cannot export; the import makes a project that exports the same file (requirements reset to `not_implemented`, the logo intact); a missing parent, an unknown theme, an SVG logo with a script, an unknown setting or another version each answer `422` and create nothing; both directions are audited.
  - **Not done:** the scope (features, releases, sprints), architecture and memory are not carried yet; the export and import buttons on the delivery screen.
- **Status (2026-11-20), slice 5 of P9, "documentation and test reports as their own downloads" (E9.1, FR-DEL-03, 13 §2.23):**
  - **Done:** export kinds `docs_zip` (the checkpoint's READMEs, docs directories, Markdown/reStructuredText/AsciiDoc files, API contracts and allowed `.ai-factory/` context, through the same path rules and secret scan) and `test_reports` (`TEST_REPORT.md`, `test-report.json` and each test run's output, generated from the gates and test runs recorded for the checkpoint's commit, then scanned like source files). Downloads are named by kind. `aifp/exports/testreport.py`, `rules.is_doc`.
  - **Tests:** a checkpoint with documentation, code, internal context and a `.env` in `docs/` exports only the documentation and the allowed context; its test report holds the failing `code_review` gate with its blocker, the unit run with counts, the failed test and its output; a second run whose output prints a private key blocks the next test-report download, naming the file.
  - **Not done:** `migration_report` as an export kind (the migration report is served by `/reports`); the export-rebuild check (a clean sandbox installs and starts from the ZIP); Git export.
- **Status (2026-11-20), slice 6 of P9, "the export-rebuild check" (E9.1, FR-DEL-02, 13 §2.23):**
  - **Done:** a succeeded source ZIP queues `export_rebuild` (`aifp/orchestrator/rebuild.py`): the worker unpacks the ZIP into an empty directory (plain relative files only, bounded) and runs `compile`, `backend_start` and `frontend_start` in a new sandbox, `install` first when the runner has egress. The gates are recorded with evidence as the checkpoint `export_rebuild`, and the export's new `rebuild` field (migration `0030`) says `passed`, `failed` or `not_run` with each gate and the reason. `openapi.json` and the frontend schema regenerated.
  - **Tests:** a FastAPI checkpoint's ZIP compiles and starts from its own files (`passed`; the gates recorded with evidence and the commit; `export.rebuild_checked`); the same ZIP with a syntax error in `app/main.py` is `failed` at `compile`; unit tests refuse `..`, absolute and drive paths and links in the ZIP, and read the summary from the gates that applied.
  - **Not done (the check on the runner fixed in P10 slice 16):** `install` in a clean sandbox needs the runner's egress proxy (on the local process sandbox, dependencies come from the host); showing the check on the delivery screen; Git export.
- **Status (2026-11-20), slice 7 of P9, "operations scripts with every application" (E9.5):**
  - **Done:** the FastAPI + React starter kit now carries `deploy/scripts/` adapted from the dockerize templates to its own `docker-compose.yml` (db, redis, migrate, api, worker, web), sharing `common.sh`: `deploy.sh` (refuses an `.env` with short, missing or example secrets; builds; migrations once; starts; waits for health), `update.sh` (backup, optional `--pull`, build, migrations, restart, health; remembers the previous commit), `rollback.sh` (back to that or a named commit; the database is not rolled back), `backup.sh` (database dump and stored files, last 14; `--restore`), `health-check.sh` (containers, `/health`, `/ready`, the web app) and `logs.sh`. `backups/` is kept out of git and the images; the kit's CI checks the scripts parse; `worker` and `migrate` no longer report the API image's health check. The plan's `deployment-setup` task now owns them with `.dockerignore`, the CI workflow and `frontend/nginx.conf`, and keeps them in step with what the application adds. The kit README's local setup no longer puts the example admin password on a command line (it was a secret-scan finding in every export).
  - **Tests:** unit tests render the kit and check every script is there with the project's name, parses with bash, uses only the compose file's services, keeps backups out of git and the image, and passes the export secret scan (as do the CI workflow, compose file and README); the plan test checks the task's paths.
  - **Not done:** building the production images in a sandbox (rootless BuildKit, the `build` gate for images), which needs the runner; TLS in front of the web service (documented as the operator's step); other kits.
- **Status (2026-11-20), slice 8 of P9, "a restore brings the memory back" (E9.4, FR-MEM-05, 14 §11):**
  - **Done:** `memory.restore` brings a project's memory to a checkpoint's `memory_snapshot`: an entry whose current version differs gets a new version with the snapshot's content (history appended, version numbers never reused), entries added since are retired, matching ones stay. The restore job runs it after the restore commit and before recording the restored version, so that version's snapshot names the restored entries; its `stats.memory` counts what changed.
  - **Tests:** the restore test now has version 1 with a decision and a known issue, then a later decision and a new convention; after restoring version 1 the decision is back as version 3 (versions 1 and 2 kept), the convention is no longer current, the known issue is the same entry, and the counts are `restored 1, retired 1, unchanged 1`.
  - **Not done:** memory differences in `compare`; the compare and restore screens.
- **Status (2026-11-20), slice 9 of P9, "deleting an organization" (E9.8, 05 §11 step 4):**
  - **Done:** `DELETE /orgs/{id}` (owner, browser session) cancels every active run and stops every preview in one transaction, then marks the organization deleted: members, API tokens and invitations no longer reach it, and `create_run` refuses its projects. A platform admin lists deleted organizations and restores one within 30 days (`/admin/orgs/deleted`, `/admin/orgs/{id}/restore`). After 30 days the hourly purge task queues `purge_organization`. It purges every project with the project purge's steps, anonymises the audit entries (organization, address and user agent removed; `details` keep only numbers, booleans and ids), drops its jobs and pending invitations, and deletes the organization so the rest cascades. It is audited as `org.purge`. Migration `0031` allows exactly that anonymising update on `audit_logs` and adds the `organization_deleted` preview stop reason. `openapi.json` and the frontend schema regenerated.
  - **Tests:** an integration test covers:
    - who may delete, and the cancelled run;
    - nothing reachable afterwards and no new run;
    - the admin restore and who may do it;
    - queueing at 29 and 31 days, and once;
    - restore refused past the window, and a second purge run doing nothing;
    - no row in any table naming the organization except the job itself, and no files left;
    - every audit entry anonymised, with names gone;
    - other organizations and the people untouched.

    A unit test covers the anonymising rule.
  - **Not done:** the screens (the danger-zone button and the admin list). Emailing members was added in P10 slice 2.
- **Status (2026-11-20), slice 10 of P9, "memory in version compare" (E9.4, 14 §11):**
  - **Done:** `GET /versions/compare` now also says how the project memory differs: counts of added, removed, changed and unchanged entries, and each change with both sides' version and text (cut at 4,000 characters, at most 200 changes). Entries are compared by content, so an entry a restore wrote again with the same text is not a change. The memory is known for checkpoints (`v<n>`), `head` (now) and `empty`; for other refs it is null. `openapi.json` and the frontend schema regenerated.
  - **Tests:** the restore test checks that version 1 against the restored head has the same memory (2 unchanged); that version 1 against the manual checkpoint shows the decision changed (version 1 "Use SQLite." to version 2 "Use PostgreSQL.") and the convention added; that from `empty` all three entries are added; and that a bare commit's memory is null. The version views test still passes.
  - **Not done:** the compare screen.

---

### P10 — Optimization & scale · W25–W28 · exit **M5 (GA candidate)**

**Objective:** meet GA cost, performance and reliability targets; extensibility.

| Epic | Tasks |
|---|---|
| **E10.1** Parallelism | Scheduler fairness across orgs, worker slot tuning, throughput load tests at 10 concurrent runs |
| **E10.2** Token reduction | Playbook trimming measured per role, context-builder tuning, template reuse, summary quality, cache TTL tuning, Batch API for indexing summaries and evals (FR-LLM-11) |
| **E10.3** Indexing & retrieval | Incremental indexing performance (20k files), optional embeddings (pgvector) with recall eval (FR-MEM-09) |
| **E10.4** Routing calibration | Eval harness comparing "top model at lower effort" vs tier cascade per task type; update routing table; SM-03/04/05 GA targets |
| **E10.5** Performance | API p95, SSE fan-out; Redis decision against the ADR-003 trigger, recorded as an ADR |
| **E10.6** Scale-out | Multiple sandbox hosts (sandbox-runner pool, host selection), Kubernetes readiness notes in 12 |
| **E10.7** Plugins | Plugin manifest (modelled on `schemas/extension.schema.json`), custom tools, MCP client, org playbooks scanned before activation (FR-PLG-03…05) |
| **E10.8** GA hardening | **AS-04** complete; SLO dashboards; runbooks; on-call rota |

- **Exit criteria (M5):** (1) SM targets for GA met in nightly evals for 2 consecutive weeks. (2) NFR-PERF/SCAL load tests pass. (3) AS-04 complete. (4) GA go/no-go approved.
- **FR coverage:** FR-LLM-11, FR-MEM-09, FR-PLG-03…05, NFR-SCAL-01…03, NFR-COST-01…03.
- **Team:** all; AI engineer leads E10.2/E10.4; platform engineer leads E10.5/E10.6.
- **Status (2026-11-21), slice 1 of P10, "fair claims across organizations" (E10.1):**
  - **Done:** the job claim already put the organization with the fewest running task attempts first. But within one claim all ties went by age, so an organization that queued many jobs first took the whole claim ahead of another's single job.
    - After priority, a job's turn is now its organization's running task attempts plus its place among that organization's ready jobs, so a claim interleaves organizations.
    - Ranking the whole queue was six times slower (238 ms median per claim at 20 000 queued jobs, against 39 ms). So a claim reads only each organization's first jobs, from a new partial index (migration `0035`): 30 ms median.
  - **Tests:** a new queue test checks that:
    - a claim of four takes two of each organization when one queued six first (the previous order took four of the first);
    - priority still comes first;
    - an organization running three task attempts goes after one running none.

    The queue, orchestrator, recovery and chaos tests pass. The benchmark is a script run on the test database, not a CI test. The chaos test (P8 slice 7) timed out once on a busy machine. It took 400 s with this change and 334 s with the previous query, against 123 s earlier, so the cause was load. Its waits are now 300 s, and it still ends as soon as each condition holds.
  - **Not done:** worker slot tuning and the throughput load test at 10 concurrent runs (both need real agent runs).
- **Status (2026-11-21), slice 2 of P10, "the last open backend items of P8 and P9":**
  - **Done:**
    - `POST /repository` takes `Idempotency-Key` (13 §1.7), so a git import repeated after the api died is answered and not started twice. Its request hash leaves out the token, and records only that one was given.
    - Deleting an organization emails every member, the owner included, after the response: who deleted it, and until when a platform admin can restore it. Without a mail backend nobody is emailed and the deletion still happens. `openapi.json` and the frontend schema regenerated.
  - **Tests:**
    - A repeated git import is replayed with the same source and `Location`, one import job, and the token absent from the stored key; the same key with another ref is `409`.
    - The organization-deletion test checks the owner and the colleague are emailed and nobody else. The idempotency tests pass.
- **Status (2026-11-21), slice 3 of P10, "organization playbooks, scanned before activation" (E10.7, FR-PLG-05):**
  - **Done:** organization admins add their own instructions for an agent role (`/orgs/{id}/playbooks`, migration `0036`).
    - Each version is scanned for prompt injection when written, strictly: a critical finding blocks it for good.
    - A person activates a version, acknowledging any warnings, and that retires the previous one. Versions are never edited.
    - The role's agents in that organization get the active versions as L2 context after the platform playbook, which takes precedence.
    - Every step is audited. `openapi.json` and the frontend schema regenerated.
  - **Tests:** the playbook test checks that:
    - the scanner blocks a malicious playbook (an instruction override and exfiltration, FR-PLG-05's acceptance test), and activating it is `409`;
    - a version with warnings is `422` until acknowledged; an unknown role is refused; a member cannot write;
    - a second version retires the first;
    - a real agent run of the role sees the active versions after its platform playbook, and neither the retired nor the blocked text.

    The tenancy, agent runtime, project memory and migration tests pass.
  - **Not done:**
    - the planner and triage roles, which render their playbook directly (done in slice 11);
    - the screen;
    - custom tools by plugin manifest (FR-PLG-03) and the MCP client (FR-PLG-04).
- **Status (2026-11-21), slice 4 of P10, "installing a plugin" (E10.7, FR-PLG-03, first half):**
  - **Done:** organization admins install a plugin manifest declaring custom tools (`/orgs/{id}/plugins`, migration `0037`). Each tool has a JSON Schema input, an https endpoint and the roles that get it.
    - **Validated before anything is stored:** shape, schemas, roles, and endpoints by the outbound rules (https, a public address).
    - **Scanned:** every text a model reads is scanned strictly, and a critical finding blocks the version.
    - **The endpoint token** is sealed like a provider key.
    - **Versions and audit:** versions are activated and retired as for playbooks, and audited.
    - **Dependency:** `jsonschema` (already a transitive dependency) is now declared.
  - **Tests:** the plugin test checks that:
    - six invalid manifests are refused with the field that is wrong: an unknown key, duplicate tools, a non-object input, an unknown role, plain http and a private address;
    - a token without sealing configured is refused;
    - an injected description is blocked and cannot be activated;
    - a member cannot install;
    - a second version retires the first, every step is audited, and tools are named `plugin.<plugin>.<tool>`.
  - **Not done (next):** agents calling plugin tools.
- **Status (2026-11-21), slice 5 of P10, "a plugin used by one role" (E10.7, FR-PLG-03 complete):**
  - **Done:** the role's agents are offered the active plugins' tools next to the platform's, sorted with them for a stable cache prefix.
    - **In the gateway** (`aifp/tools/plugin_tools.py`), a plugin tool takes the usual authorisation, limits and audit. Its input is validated against its JSON Schema, and the worker's `HttpPluginCaller` (`aifp/agents/plugin_calls.py`) makes the call.
    - **The call:** the endpoint is checked again, the sealed token is unsealed with the system role, and the request is a POST with `{tool, input, context}` and a bearer token, with a timeout, no redirects and a 256 KiB answer limit.
    - **The answer** is scanned and withheld from the model when it is an injection; credentials are hidden and it is size-capped.
    - **Failures** are typed errors.
  - **Tests:** the acceptance test puts a real local HTTP service behind a plugin installed with a sealed token. A real agent attempt of `backend_dev` is offered its three tools in name order:
    - the call reaches the service with the bearer token, the input and the context, and the answer reaches the model marked as data;
    - an input outside the schema never leaves the platform;
    - an injected answer is withheld;
    - a 500 is `plugin_error`;
    - another role is not offered the tools.

    The agent runtime, tool, session runtime, playbook, plugin and tenancy tests pass.
  - **Not done:**
    - the `claude_session` runtime (done in slice 13) and the planner/triage roles;
    - connect-time pinning against DNS rebinding (done in slice 7);
    - the MCP client (FR-PLG-04);
    - the screens.
- **Status (2026-11-21), slice 6 of P10, "the MCP client" (E10.7, FR-PLG-04):**
  - **Done:** a plugin may name a remote MCP server (streamable HTTP) with an allowlist of its tools.
    - At install the platform discovers the server's tools with the sealed token, keeps a validated, scanned snapshot of the allowed ones, and agents are offered only that snapshot.
    - A call is an MCP `tools/call` through the same gateway path as any plugin tool: permission, schema, scan, credential hiding, size limit.
    - `aifp/agents/mcp_client.py` uses the MCP SDK (2.3), now declared as a dependency.
  - **Tests:** the acceptance test runs a real MCP server with four tools, and the plugin allowlists two. It checks that:
    - an allowlisted tool the server lacks, and an unreachable server, are refused at install;
    - without the allowlist, the server's injected tool description blocks the version;
    - the snapshot holds the two tools and the server gets the bearer token;
    - the agent calls the lookup and reads its answer, and a call without its required key never reaches the server;
    - a tool outside the snapshot is `permission_denied`, and an MCP tool error is `plugin_error`.

    The plugin, agent runtime and tenancy tests pass.
  - **Not done:** local (`stdio`) MCP servers such as Playwright, which need the sandbox runner; refreshing a snapshot (install a new version); the screens.
- **Status (2026-11-21), slice 7 of P10, "connect-time pinning" (09 SC-29, plugin endpoints):**
  - **Done:** plugin calls connect only to the addresses the endpoint check returned, so a DNS server that answers differently the second time (rebinding) is never asked again.
    - `aifp/core/pinned_http.py` gives `httpx` (plugin HTTP tools) and `httpx2` (the MCP SDK) a transport whose network backend connects to the checked addresses in order.
    - The request keeps its URL, so the `Host` header, TLS SNI and certificate verification use the host name.
    - A connection to another host is refused, and so is a blocked address unless private destinations are allowed. No environment proxy is used.
    - Used by the plugin caller, MCP discovery at install, and MCP calls.
  - **Tests:** `tests/unit/test_pinned_http.py` uses host names that cannot be resolved (every lookup fails and is recorded), with real local servers. It checks that:
    - HTTP through both transports reaches the checked address with the host name in `Host`, and DNS is never asked;
    - another host, and loopback for an endpoint not allowed to be private, are refused;
    - with a test CA, a certificate for the host name is accepted at the pinned address and one for another name is refused;
    - a plugin call resolves the host once and is answered;
    - MCP discovery and a call go through the pin.

    With the plain transport swapped back in, the plugin call test fails (the second lookup). The plugin and MCP integration tests pass.
  - **Not done:** model provider base URLs (done in slice 8); Git import and sandbox egress already go through the proxy.
- **Status (2026-11-21), slice 8 of P10, "pinned model provider endpoints" (09 SC-29/SC-42, §7.13):**
  - **Done:** a custom model provider base URL is reached only at the addresses its check returned.
    - The provider adapter and the credential connection test use the Anthropic SDK's client with a pinned transport (`pinned_client_factory`; the SDK's timeouts are kept and its connection limits move to the transport).
    - `CheckedUrl` records whether the check allowed private destinations, and the pin defaults to that.
    - A cached adapter (per credential version and base URL) re-checks its URL every 5 minutes (`PIN_TTL_S`):
      - the same addresses keep it;
      - new ones build an adapter pinned to them, and the replaced one is closed after 15 minutes;
      - a refused answer takes the target out (`ProviderUnavailable`, so the call moves along the fallback chain).

      Before, a cached adapter was never re-checked, and editing a base URL took effect only on the next key rotation.
  - **Tests:** `tests/unit/test_provider_pinning.py` uses an unresolvable host and a local server standing in for the Models API.
    - The connection test is answered at the checked address, with the host name in `Host`.
    - A cached adapter's call reaches it with the key, and DNS is never asked.
    - Within the TTL there is no lookup. After it, the same answer keeps the adapter and a new one replaces it.
    - A failed lookup is `ProviderUnavailable` and empties the cache.
    - Replaced adapters are closed after 15 minutes.

    With the plain client swapped back in, the adapter test fails (the second lookup). The provider, budget gateway, plugin and MCP integration tests pass (23).
  - **Not done:** OpenAI, Gemini and compatible adapters (later P2 adapters) will need the same factory when they are added.
- **Status (2026-11-21), slice 9 of P10, "audit chain anchors outside the database" (09 SC-43; P8 slice 12's open point):**
  - **Done:** the daily integrity task (`aifp/orchestrator/integrity.py`) has a third check, `audit_anchors` (migration `0038` widens the `kind` constraint). It runs when the worker has an object store.
    - It checks the chains against the heads anchored on today and the last 7 days, then writes today's anchor (`aifp/iam/audit_anchors.py`).
    - The anchor is every chain's head (`seq`, `hash`) at `objects/{nil}/{nil}/audit-anchors/{day}.json`, written once and never overwritten.
    - Findings: `anchor_mismatch`, `chain_missing`, `truncated`, `entry_missing` and `anchor_unreadable`. Entries retention has removed are counted as `pruned` (checked against the base when they are the base), and days without an anchor are counted.
    - The worker builds the task with its object store (`integrity_task`).
  - **Tests:** `test_audit_anchors.py` runs on real PostgreSQL and the local object store. It checks that:
    - without a store the anchors are skipped; with one, the first run writes today's anchor;
    - a day later the grown chain passes against yesterday's anchor, a new anchor is written, and a second run leaves it untouched;
    - an owner who edits an entry and recomputes every hash and the head passes the hash chain check but is `anchor_mismatch` against both anchors;
    - a chain cut back to an earlier entry is `truncated`, and an invalid anchor is `anchor_unreadable`.

    The integrity, audit chain, retention and organization deletion tests pass, and so do the migration head and worker unit tests.
  - **Not done:**
    - write-once retention on the bucket and separate credentials (the operator's step, 12 §10.2), without which someone holding both the database and the bucket is not detected;
    - a rewrite made since the newest anchor is found only by the next day's check;
    - the `audit-verify` CLI does not read anchors (done in slice 12);
    - the screen.
  - **Deploy:** migration `0038`, then a worker restart.
- **Status (2026-11-21), slice 10 of P10, "a restored project comes back paused" (05 §11 step 2; P9 slice 3's open point):**
  - **Done:**
    - The orchestrator, when it completes a cancel caused by a deletion (`project_deleted`, `organization_deleted`), leaves the project `paused` with `paused_from_status` the run's phase (`tick._project_status`), instead of `completed`/`created`.
    - `restore_project` pauses a project whose latest build run the deletion cancelled, when the cancel completed before that rule, and records `paused` in the `project.restore` audit entry.
    - The restored project shows what was interrupted. The run can be continued or a new one started, and either moves the status on.
  - **Tests:** `test_project_deletion.py` now runs the orchestrator tick after the deletion: the run is `cancelled` and the project `paused`. A project shown as finished is paused at restore (`200` with `paused`, audited), and a new run starts.

    The organization deletion, orchestrator (14) and purge tests pass.
  - **Not done:** an organization restore does not pause projects whose cancel completed before this rule (the orchestrator pauses the rest); the screens.
- **Status (2026-11-21), slice 11 of P10, "the planner and triage follow the organization's playbooks" (FR-PLG-05):**
  - **Done:** an organization could write playbooks for the `orchestrator` role, but the planner and run triage never read them.
    - Both now add the active `orchestrator` playbooks as L2 context items after their L1 playbook (`org_playbooks.context_items`, shared with the agent runtime).
    - The platform rules still take precedence, and L1 stays the same bytes for every organization.
  - **Tests:** `test_org_playbooks.py` activates an `orchestrator` playbook and a `backend_dev` one.
    - The real planner's request carries the first after the orchestrator's L1 playbook, and not the second.
    - So does the triage of a failed task.

    The planner (8), triage (6) and agent runtime (3) tests pass.
  - **Not done:** per-project playbooks; the screen. (The `claude_session` runtime already had them: it builds its prompt from the same context items.)
- **Status (2026-11-21), slice 12 of P10, "`audit-verify --anchors`" (09 SC-43):**
  - **Done:** `python -m aifp.manage audit-verify --anchors` also checks the chains against the object store anchors of today and the last 7 days (`audit_anchors.verify`).
    - It prints one more JSON line with the summary and the problems, and exits 1 when there is one.
    - It is read-only, like the rest of the command: no audit row and no anchor written.
  - **Tests:** `test_audit_anchors.py` runs the command twice. While the chains match, it reports both anchors, no problems and exit 0. After the rewrite, the hash chain line shows no breaks while the anchor line shows `anchor_mismatch`, and the exit is 1.
- **Status (2026-11-21), slice 13 of P10, "plugin tools on the `claude_session` backend" (FR-PLG-03/04):**
  - **Done:** the session runtime offered only the platform's tools, so on `AIFP_AGENT_BACKEND=claude_session` an organization's plugins were never available.
    - It now looks up the role's plugin tools as the API runtime does (`AgentRuntime._plugin_tools`, shared) and serves them from the session's MCP server, in name order with the platform's, named in the tool note (`mcp__aifp__plugin__<plugin>__<tool>`).
    - Calls go through the gateway's plugin path: token, schema, scan, notice, size limit.
    - The organization's playbooks already reached the session (the same context items).
  - **Tests:** `test_session_runtime.py` installs and activates a plugin, then runs a scripted session.
    - Its spec lists the plugin tools in order, and the tool note names them.
    - The lookup reaches the local service with the token and comes back as data with the notice. The injected answer is withheld.
    - The task reports and no API call is made.

    The session runtime (7), plugin, MCP and agent runtime tests pass.
  - **Tool name length (checked the same day):** a model tool name may be up to 128 characters (`^[a-zA-Z0-9_-]{1,128}$`, platform docs "Define tools").
    - The manifest's patterns allow plugin names of 31 characters, declared tools of 41 and MCP tools of 40. The longest name is then 82 characters on the API backend (`plugin__…`) and 93 in a session (`mcp__aifp__plugin__…`), so no limit is passed.
    - `tests/unit/test_plugin_tool_names.py` computes those lengths from the patterns, so it fails if a pattern grows past the limit.
- **Status (2026-11-21), slice 14 of P10, "the sandbox runner killed and restarted" (E8.4, 08 runner restart):**
  - **Done:** a restarted runner cleans up after the process that died.
    - Its state is in memory, so after a restart its sandboxes are lost to the worker, which opens new ones. Their containers, a sandbox and its PostgreSQL sidecar still running, used to stay until their four-hour expiry: the reaper removed unknown containers only once expired or stopped.
    - With `AIFP_SANDBOX_RUNNER_ID` (new; the dev compose sets `compose-runner`), every container the runner starts is labelled `aifp.runner` and `aifp.boot` (the process's own id). The reaper, whose first pass runs at start-up, removes this runner's containers from an earlier process, running or not.
    - Unset, nothing changes. Runners sharing an engine (a laptop's live stack and its tests) never remove each other's.
    - Destroying a sandbox the runner does not know (the worker's orphan cleanup) now removes its database sidecar and network too, not only the container.
  - **Tests:**
    - Runner unit tests:
      - the labels are added, and the same process keeps its sandbox;
      - the next process removes the earlier one's, and leaves another runner's and unlabelled containers;
      - without an id nothing is labelled;
      - destroying an unknown sandbox removes container, sidecar and network.

      53 pass.
    - `tests/integration/test_chaos_runner.py` (`docker`) runs a real runner from its virtualenv on Docker:
      - a sandbox with a PostgreSQL sidecar runs `sleep 90`, and the runner process is killed outright;
      - the command raises `SandboxUnavailableError`, and both containers keep running;
      - the runner, started again under the same id, removes both;
      - the client's next command finds its sandbox lost (`losses` 1), runs in a new one, and releasing it leaves no container.

      Three runs of four passed. The fourth timed out waiting for a new PostgreSQL sidecar on the loaded machine (229 s, the client's database wait). With the reaper's new rule switched off, the test fails with the sandbox and database still running.
  - **Not done:**
    - killing the API mid-request;
    - a runner restarted under another id, or without one, still leaves running containers to their expiry;
    - the dev compose's id is fixed, so a second compose stack on the same engine must set its own.
- **Status (2026-11-21), slice 15 of P10, "the parser sandbox" (09 SC-26 [P8]):**
  - **Done:** untrusted PDF, DOCX and XLSX can be parsed in a sandbox instead of the worker.
    - **The image:** `aifp/parser` (`platform/sandbox-images/parser`, built with the backend as context) holds only `aifp.documents.binary`, the segmenter it uses and the pinned parsers (pypdf, python-docx, openpyxl, PyYAML). It runs as uid 10001.
    - **The runner** knows it as the image key `parser`.
    - **The worker:** with `AIFP_DOCUMENT_PARSER=sandbox` (new, needs `AIFP_SANDBOX_BACKEND=runner`; the default stays `process`), `aifp/sandbox/parser.py` writes the document into a directory of its own in the project workspace and runs `python -I -m aifp.documents.binary <kind> --in input.bin --out result.json` there.
      - The answer is a file: the runner keeps only 1 MiB of a command's output, and an extraction may be 8 MB.
      - It reads the answer and releases the sandbox and the directory whatever happened.
      - Out of time is `extraction_timeout`; no answer is `extraction_failed`; an unreachable runner retries the job.
    - **The ingest job** passes the worker's parser (`services["document_parser"]`); `binary.extract_isolated` takes a `ParserRunner`, so the documents layer does not import the sandbox one.
    - **SC-26's [P1] limits** (`RLIMIT_CPU` 60 s, `RLIMIT_AS` 1 GiB, `RLIMIT_FSIZE` 256 MiB) were never applied; the parser now sets them on itself where `resource` exists (Linux, and in the sandbox).
  - **Tests:**
    - `tests/integration/test_parser_sandbox.py` (`docker`) runs a real runner and the image:
      - a PDF, a DOCX and an XLSX come back as exactly the chunks, pages and character counts of the child process;
      - damaged and password-protected files are refused the same way (`corrupt`, `encrypted`);
      - no parse directory and no container stay.
    - Unit tests: the file mode, a `ParserRunner` in place of the child process (and the organization and project it needs), and the setting refusing to start without the runner.
    - The extraction, fuzz, settings, ingest, documents and runner suites pass.
  - **Not done:**
    - building and pinning the image in CI and the release manifest (CI is the platform session's);
    - a time-out case through the sandbox, which needs a document slow enough to parse;
    - Windows hosts' child process still has only the wall-clock limit.
- **Status (2026-11-21), slice 16 of P10, "the export-rebuild check on the runner" (FR-DEL-02; P9 slice 6's open point):**
  - **Found:** the check unpacked the ZIP into the system's temporary directory. The runner mounts only the workspace, and its client refused the directory ("outside the workspace root"), so on a deployment with the runner the check errored and never ran. The P9 test used local sandboxes, which accept any directory.
  - **Done:** the ZIP is unpacked inside the project's workspace (`<org>/<project>/_rebuild/<export>`), cleared first (what a lost worker left) and removed afterwards. Without a workspace service (local sandboxes) it keeps the temporary directory.
  - **Tests:** `tests/integration/test_export_rebuild_on_runner.py` (`docker`) builds and exports a project with local gates, then runs the check's gates in a real runner on Docker.
    - `passed`: `compile` and `backend_start` pass in a runner sandbox (the record notes the runner's sandbox id), with evidence.
    - No scratch directory or container stays.
    - Against the previous `rebuild.py` it fails with "outside the workspace root".
    - The local P9 test still passes.
  - **Not done:** `install` through the egress proxy in that check (the test's app needs no installs; the gate runner adds `install` when the runner has the proxy, as for any gate run); showing the check on the delivery screen.
- **Status (2026-11-21), slice 17 of P10, "the api killed in the middle of a request" (E8.4; P8 slice 7's open point):**
  - **Done:** a chaos test with the real api process, which needed no code change: the idempotency keys of P8 slice 10 hold across a killed process.
  - **Tests:** `tests/integration/test_chaos_api.py` starts `uvicorn aifp.main_api:create_app` on the test database and uses the world's signed-in owner, whose session cookie it copies.
    - **Killed inside the request:** a `POST /versions` with an `Idempotency-Key` waits inside its transaction on `LOCK TABLE jobs IN SHARE MODE` held by the owner, and the process is killed outright. Once its backend has gone, there is no checkpoint job, no idempotency key and no `project.checkpoint_request` audit entry.
    - **Restarted:** the same request with the same key queues one checkpoint, and the next is replayed (`Idempotent-Replayed: true`, the same body) with nothing new queued.
    - **The answer lost with the process:** a request committed, the process killed and started again; the retry is replayed, and two checkpoints are queued in all, with exactly two keys.

    One run passed (about 4 minutes, mostly three api starts).
  - **Not done:** a real PostgreSQL server restart (the shared local cluster is never restarted by a test); a request without an `Idempotency-Key` retried by hand is done again, which is what the key is for.
- **Status (2026-11-21), slice 18 of P10, "every maintenance task has its own lock":**
  - **Done:** the nightly golden build's schedule (`aifp/orchestrator/golden.py`) and the sandbox orphan cleanup both took advisory lock `0x41494650_0008`, so whichever came second skipped its turn whenever another worker held the lock. The schedule now has `0x41494650_000D`.
  - **Tests:** `tests/unit/test_maintenance_locks.py` builds the worker and checks that its maintenance tasks and its own reaper and partition locks never share a key. It fails with the old value (`0x414946500008` twice). The golden schedule tests pass.
- **Status (2026-11-21), the screens for P8-P10's backend (frontend):** each screen reads only the live API, is gated on its catalog, and shows no simulated data.
  - **Settings → Playbooks** (`/settings/playbooks`, FR-PLG-05):
    - versions grouped by role and name, with status, the injection scan's verdict and findings, and the text;
    - owners and admins add a version and activate it (warnings acknowledged first; a blocked version has no switch) or retire it.
  - **Settings → Plugins** (`/settings/plugins`, FR-PLG-03/04):
    - versions with their tools, hosts, MCP server, sealed-token fingerprint, scan and manifest;
    - install from a pasted manifest and an optional token, which the page clears once sealed; activate and retire.
    - The API's plugin answer now names the MCP server's tools too.
  - **Platform admin → Integrity checks** (`/admin/integrity`): the latest run of the chain, anchor and false-pass checks, with their facts and findings.
  - **Platform admin → Deleted organizations** (`/admin/organizations`): the 30-day window, and restore.
  - **Versions:**
    - comparing two checkpoints shows the project memory's differences (FR-MEM-05);
    - each source ZIP shows its export-rebuild check, polled until it finishes (FR-DEL-02).
  - **Settings → Danger zone** (owners): delete the organization, after typing its name.
  - **Tests:** a Vitest test for each screen, with the API stubbed. The full frontend suite passes (68 files, 321 tests), with the typecheck, ESLint and Prettier clean.
  - **Not done:** a browser walkthrough on the live stack, which needs the app database migrated to 0038 and the api and worker restarted.
  - **Walkthrough on an isolated stack (2026-11-21):** a database of its own on the local test cluster (`aifp_walk`, migrated to head and seeded), its own api and Vite, and Edge driven by Playwright. 18 of 18 checks passed:
    - Playbooks: a clean version activated, an injection blocked with no switch.
    - Plugins: invalid JSON refused; a real manifest installed through the outbound rules, its tool and host shown.
    - Integrity checks, after the worker's task ran once.
    - The danger zone deletes an organization, which is then restored from the admin list.

    Versions (memory differences, the rebuild check) were not walked through: they need a project with checkpoints and an export.
- **Status (2026-11-22), slice 19 of P10, "the load test at 10 concurrent runs" (first run; FR-SC throughput):**
  - **Set-up:** an isolated stack (database `aifp_load` on the test cluster, its own api, worker and sandbox-runner with runner id `load-runner`, the shared egress proxy) on the `claude_session` backend (the signed-in Claude account, no API key), with `AIFP_ORG_MAX_CONCURRENT_RUNS=10` on both the api and the worker. Ten small backend builds (FastAPI services with tests) started at once, with plan approval skipped.
  - **Measured in the first 18 minutes** (the host then slept for 22 hours, below):
    - All ten planned within 5 minutes (12 or 13 tasks each, 122 in all); 59 tasks completed (48 %), about 3.3 tasks a minute.
    - 6 to 8 agent attempts ran at once all along, against 24 worker slots and up to 10 runs: the work's dependency chains, not the slots, set the pace (about one task per build at a time in these small plans).
    - The sandbox-runner held 2 to 4 sandboxes of its 10 with nothing waiting: no `429 capacity_exhausted`, the failure of the 2026-11-21 ten-build test, which the infra-resilience changes addressed.
    - About 90 gate runs: `install` through the egress proxy 27 passed and 2 errors; `compile` 27 passed, 1 failed and 1 error; `backend_start` 19 passed and 1 failed; `unit_tests` 3 passed and 3 errors.
    - Attempts took 50 s (database design) to 2 minutes (backend, integration), 3 minutes for tests (p90 under 4 minutes).
  - **Found and fixed:**
    - Every `claude_session` attempt's output tokens were recorded about 100 times too low (the CLI's per-message usage is a start-of-message snapshot); fixed in this slice (`490d5131`).
    - Cache writes were counted as 5-minute when the CLI writes 1-hour ones; fixed in this slice.
    - The host slept mid-test for 22 hours, and every run then failed on its wall clock; fixed in slice 20.
  - **Checked (corrected the same day):** the platform's sessions have no large fixed prompt.
    - With the options they open with (`strict_mcp_config`, no settings, no tools), a session writes about 590 tokens to the cache before its own context.
    - Turning skills, plugins and subagents off changes nothing.
    - A first probe without `strict_mcp_config` wrote about 93 000, because the CLI then loads the host user's own MCP servers and their tool definitions. That is not how the platform's sessions open.
  - **Not done (first run):** it never reached the end (the builds failed on the wall clock after the sleep); see the second run below.
  - **Second run (2026-11-22, with the fixes of slices 19 and 20), 10 builds started together:**
    - **Builds:** 9 of 10 completed, in a median of 27.6 minutes (17 to 43 minutes) with all ten running at once. 12 to 17 tasks each, of which 0 to 4 were inserted by debugging and change requests.
      - The tenth (`events`) was still running after 77 minutes, in the review loop below.
    - **Readiness:** each completed build's readiness review started one fix round (its default limit). All 9 rounds completed, in 26 minutes and 6 tasks on average.
    - **Throughput:** 221 attempts in 75 minutes (2.9 a minute), 210 reported. At most 8 ran at once, 5.3 on average.
      - The orchestrator's host task slots set that: the runner's capacity of 10 less `AIFP_SANDBOX_RESERVED_SLOTS`, 4 by default.
      - Neither the 24 worker slots nor the sandboxes were the limit: the runner held 0 to 7 sandboxes and nobody waited.
      - An attempt spends most of its time with the model, so slots counted in attempts leave the host about half used.
      - **Candidate tuning, not made:** count the attempts' live sandboxes rather than the attempts, or reserve fewer slots, then measure again.
    - **Attempt time by role:** 29 s (requirements) to 165 s (integrator); testing 158 s with 6 tool turns.
    - **Tokens (recorded correctly now):** 242 model calls for 19 runs.
      - 1.04 million output tokens, 17.8 million cache reads and 3.9 million 1-hour cache writes.
      - The integrator and testing attempts read the most context, about 120 000 to 130 000 tokens each, so token reduction should look there first.
    - **Gates:**
      - `install` 122 passed, 1 failed and 2 errors ("command lost");
      - `compile` 85 passed and 3 failed;
      - `backend_start` 58 passed, 1 failed and 1 error (the runner did not answer in time: `ReadTimeout` on a loaded host);
      - `unit_tests` 67 passed and 1 failed, `api_tests` 11 passed;
      - `code_review` failed 19 times and warned 19 times.

      The 3 infrastructure errors were retried as infrastructure, never counted as code failures.
    - **Review loop (found):** the `events` build's security review ran 9 attempts.
      - Each attempt fixed the blocker the code review had raised, and the next review raised a new one: unbounded strings, then capacity below the attendees, a race on the RSVP count, unpaginated `GET /events`, and the deep copy under the lock.
      - Each finding was reasonable, but the task never converged; triage reopened it after it failed.
      - **Candidate fix:** review a retry against the task's change and its earlier blockers, and pass with warnings after a fixed number of rounds.
    - **Failed attempts:** 11 in all. 5 are that loop (`tool_error`), 5 single integrator retries and 1 `output_invalid`; none failed a build except `events`.
- **Status (2026-11-22), slice 20 of P10, "an outage does not count against the wall clock" (08 §A7):**
  - **Done:** each tick records when it ran (`summary.ticked_at`, written at most once a minute). A tick after more than 10 minutes without one moves `started_at` past the gap and emits `run.clock_paused`. Only the gap after `started_at` counts, so a resume is not credited twice.
  - **Tests:** `test_orchestrator.py` has a run that ticks for 5 minutes, then not at all for 22 hours.
    - The next tick keeps it running, with `started_at` moved 22 hours and `run.clock_paused` recorded with the gap.
    - Ticking as usual, it then fails on the wall clock when the remaining 55 minutes are used.
    - Without the change the test fails. The orchestrator tests (15) pass, the earlier wall-clock and suspension cases among them.
  - **Not done:** task attempts in flight during the outage still end by their own limits or lost leases and are retried.
  - **Since slice 23:** the frontend names `run.clock_paused` (see the frontend entry under slice 23).
- **Status (2026-11-23), slice 21 of P10, "a review converges after its rounds of fixes" (04 §11.5; the load test's review loop):**
  - **The problem:** the `events` build's security review blocked 9 times. After its 3 rounds of fixes it kept failing, the last six times on a performance finding.
    - A security reviewer never softened, whatever the finding's category.
    - Each further change request was refused (`ChangeRequestError`) and failed the attempt as `tool_error`, which was retried. So the loop never ended.
  - **Done:** past the rounds of fixes, only a security reviewer's `security` findings stay blocking.
    - Everything else moves to `metrics.softened`, the gate warns and the task completes.
    - When security findings remain, the task fails once without a retry and without a further change request: `stagnation`, with `reason: review_unresolved` and the open findings in `last_error`.
    - `_failed` takes an explicit `retryable` that overrides the error class.
  - **Why no new error class:** `review_unresolved` would need a migration of the `agent_executions.error_class` check constraint. Migration 0039 is taken by several unmerged branches, one of which also edits `_review`, so `stagnation` with a reason avoids that conflict.
  - **Tests:** `test_review_gate.py`.
    - A new test has two security-role reviews past their 3 rounds. One with a performance finding warns and completes. The other with a security and a performance finding fails on the security finding alone, with `stagnation` and `review_unresolved`, and inserts no change request.
    - The existing strict-reviewer test now uses a `security` finding.
    - The new test fails against the old executor. All 6 review-gate tests pass.
  - **Not done:** a review is still not limited to the task's change and its earlier blockers; it may raise new findings in every round until the limit.
- **Status (2026-11-23), slice 22 of P10, "the host's room counts its sandboxes, not its attempts" (08 §A6; the load test's throughput cap):**
  - **The problem:** new attempts started only while the running attempts stayed below the runner's capacity less the reserve (10 − 4 = 6). Attempts that never held a sandbox still took a slot.
    - The load test's own data: only 85 of 222 attempts opened a sandbox, on their first command 15 to 55 s in.
    - The requirements, architecture, review, documentation and database roles almost never opened one.
    - At each minute, 5.1 attempts ran on average but only 3.1 task sandboxes were open.
  - **Done:** `SandboxHealth.room`, used by `host_limit`. The lower of two limits wins:
    - the task slots (capacity less reserve) less the runner's live sandboxes (`sandboxes` in `GET /v1/health`, every kind and every worker's);
    - the capacity less the attempts running in every organization, so attempts that have not opened their sandbox yet cannot overcommit the host without bound.
    - Attempts dispatched since the runner last answered count as one sandbox each until the next answer (at most 15 s), so a burst of ticks cannot overshoot.
    - Without the runner's live count (an older runner, or it did not answer), the attempts are counted against the task slots as before.
    - An attempt that borrows the reserve waits in the runner's line (429s are asked again), and a long wait holds dispatch, so the change brings back none of the old 429 failures.
  - **Tests:** `test_dispatch_hold.py`, 8 pass.
    - Live sandboxes rather than attempts: 7 attempts with 3 sandboxes leave room for 3, where counting attempts left none.
    - Dispatched attempts count until the runner's next answer.
    - Gates and previews holding the reserve leave no room.
    - The attempt ceiling caps attempts that have no sandbox yet.
    - Without a live count, attempts are counted. The earlier host-limit test still passes on that path.
  - **Not done:** not measured under load yet. A second 10-build run would show the new concurrency, and it needs the user's go-ahead because it uses the account's plan. The runner's line has no priority for gate and preview sandboxes; the reserve is now soft.
- **Status (2026-11-23), slice 23 of P10, "a gone container is never a code failure" (08 §C12; the load test's infrastructure errors):**
  - **What happened** (from the load database):
    - **The two `install` "command lost" errors:** in both, the sandbox's container was gone 1 to 4 s after the runner created it. The load runner shared the laptop's Docker engine with the live stack's runner, whose reaper removed unknown containers that were "not running". A container another runner has just created is `created`, so it was taken for an orphan.
    - **The worse half:** `compile` then ran in the same sandbox. `docker exec` exited 1 with "No such container", and the runner reported that as the command's exit code. So `compile` failed on evidence, both attempts failed as `tool_error`, and both tasks redid their model work.
    - **The `backend_start` error:** a runner request answered after the client's 40 s (`ReadTimeout`).
    - The gates retried all three after 30 s, and the retries passed.
  - **Done:**
    - **Runner reaper:** an unknown container goes only when expired or stopped (`exited`/`dead`, from Docker's `State`). Another runner's container (its `aifp.runner` label) goes only when expired.
    - **Runner exec:** Docker's own "No such container" / "is not running" answer, from `docker exec` or the egress `docker network connect`, makes the command `lost` and destroys the sandbox. A poll then answers 404 "no such sandbox". The worker's existing path runs the step again in a new sandbox, installing first. A command's own output that mentions the phrase still counts as that command's.
    - **Worker client:** a `POST` or `DELETE` whose answer timed out is asked again once after 2 s (idempotent on its id). GETs, a refused connection and a second timeout still raise.
  - **Tests:**
    - **Runner** (`test_runner.py`, 45 with `test_app.py`; 61 in the full suite):
      - the CLI-error detection, including a command's own output that mentions it;
      - a gone container under `compile` gives 404 on the poll, the sandbox destroyed, and the command `lost`, while an ordinary exit 1 stays `exited`;
      - an egress install on a gone container is `lost` and never runs;
      - the reaper keeps another runner's starting, exited and unexpired containers, and removes its own stopped ones and every expired one.
    - **Worker:** `test_runner_client.py` covers the late-answer retry. The client and resilience suites pass (27).
  - **Not done:** what removed the containers is inferred from the code and the timing; the runner's own log was not kept. Not measured under load again.
- **Status (2026-11-23), frontend for P10 slice 20, "the run names a wall-clock pause":**
  - **Done:**
    - `run.clock_paused` is in the stream's event names (`EVENT_TYPES`).
    - The execution reducer adds a timeline entry, for example "Wall clock paused for 22h 05m: the platform was not running, so that time does not count against this run's limit".
    - The reducer also moves the run's `started_at` by `gap_s`, as the server did, so the elapsed time stays right until the next reload.
  - **Tests:** `reducer.test.ts` (18 pass) has the 22-hour pause from the load test. Typecheck, eslint and prettier are clean.
- **Status (2026-11-23), slice 24 of P10, "Modernize and Migrate on the live application" (15; FR for both modes):**
  - **How it was run:** both modes had never been used. They were run once each on the live stack (API 8000, UI 5182, runner 8100, app database 54330), through the UI with Playwright in Edge, on the signed-in Claude plan (`claude_session`). Each source went in as a ZIP of a fixture, with no GitHub.
  - **Modernize** (`fastapi-mini`, goals "code refactoring" and "improve testing", autonomous):
    - **Run #1** completed 9 of 9 tasks in 8 minutes: characterization tests, impact analysis, typed Pydantic models, a refactor without the shadowed builtins, update and delete tests, a review and docs.
    - **Gates:** install, compile, backend start, runtime and the original tests (`regression_tests`) all passed.
    - **Readiness:** the review scored 5.7. The automatic readiness round (run #2, 6 tasks, 8 minutes) raised it to **9.4** (target 8.5), "Production-ready", with one scalability check still failing.
  - **Migrate** (`laravel-mini`, the "PHP to Python" preset: Laravel 11 to FastAPI + React + PostgreSQL, "Keep the same UI"):
    - **Analysis** (run #1, 8.5 minutes): 9 endpoints, 9 use cases, 3 entities, 2 policies and 1 job, each traced to its file and line.
    - **Migration** (run #2) completed 50 of 50 tasks in 74 minutes, including debugging and change requests. Final gates: install, compile, `db_migration`, unit tests, backend and frontend start, build, `api_contract`, `visual_parity` and `requirements_coverage` passed; `equivalence` and `code_review` warned.
    - **Equivalence:** 26 of 26 golden cases (17 of 17 critical) answered as the source does, 18 of them recorded on the running Laravel app. The source's seed rows were carried over, with row counts and checksums equal.
    - **Readiness:** 8.0, raised to **10.0** by run #3 (13 tasks). Its security gate failed 8 times while the agents removed credential-like defaults (8, 6, 4, 3, 1, then 0 findings), and then warned only on a pytest advisory.
  - **Found and fixed:**
    1. **PHP installs on the slow mount.** `composer install` onto the Docker Desktop workspace took 8 minutes, and the first one failed when one package's unzip ran past Composer's 300 s, so the analysis's runtime route check never ran. A PHP project's `vendor/` now lives in the sandbox's memory, like `node_modules`. The runner lists the names it takes in `/v1/health` (`dependency_dirs`), and the worker asks for `vendor` only from a runner that lists it.
    2. **The migrated app's preview was blank.** Its production headers (`frame-ancestors 'none'`, `X-Frame-Options: DENY`) blocked the workspace's preview frame, even though the gateway added its own `frame-ancestors`. The gateway now owns framing: it drops the application's `X-Frame-Options` and `frame-ancestors`, keeps every other CSP directive, and allows only the workspace (09 SC-36).
    3. **"Modules migrated: 4 of 3".** A change request on a module's files inherits the `migrate_module` type, and it was counted as a module. Only planned (or replanned) module tasks count now.
    4. **The equivalence line said "the source app cannot run in a sandbox" for every warning**, though 18 cases had run on the source. It now shows how many cases were recorded on the running source, and the gate's own reason.
  - **Tests:**
    - **Backend:** the client covers PHP `vendor` and an older runner; the migration progress test covers a change request that is not a module. `test_runner_client`, `test_sandbox_resilience` and `test_dispatch_hold` (28) and `test_equivalence_gate` (4, integration, on a database of its own) pass. ruff, `mypy aifp` and lint-imports are clean.
    - **Runner:** the health lists the names; `vendor` is accepted and `vendors` refused.
    - **Gateway:** 26 tests, with the test app now forbidding every frame.
    - **Frontend:** `AnalysisPage.test.tsx` (8).
  - **Not done:**
    - The live runner and preview gateway are the user's processes, so the vendor and framing fixes take effect when they restart. The worker and API changes apply when those restart, or on the API's reload.
    - The migration report shows "Model cost: $0.00" for plan-billed (`claude_session`) runs. The top bar shows 30.6M tokens for the same project.
    - The readiness security round took 9 gate runs to clear credential-like defaults. Telling the agents the scanner's placeholder rules up front would save rounds.
- **Status (2026-11-23), slice 25 of P10, "the demo builds in the user's organization":**
  - **Built for the demo**, in the user's "Praveen" organization with organization visibility. The UI test account joined as a member through the app's own invitation (invited by the user, accepted from the local mail outbox), so no credential of the user's was handled.
    - **"Notes API Modernization":** run #1 (6 tasks) and its readiness round (6 tasks), 9 minutes each. The preview shows the API's docs with every endpoint.
    - **"Blog Platform: Laravel to FastAPI + React":**
      - the analysis, which this time also ran the source's `artisan route:list`: 9 routes, all in the inventory;
      - the migration, run #2: 43 tasks in 88 minutes;
      - the readiness round, run #3: 10 tasks.
      - The preview shows the "Mini Blog" pages in the source's layout.
  - **What happened on the way:**
    - **The live runner process died** with no error in its log (killed from outside) while run #3 was in its gates. Every gate then answered "sandbox-runner unreachable" until it was started again, with the same command and settings: the 27 `AIFP_*` values the stack shares, read from the worker's environment and never printed.
    - **The Claude account reached its five-hour usage limit** (`provider_quota`) during run #3. The run paused and resumed by itself.
    - **A preview restart during a build's gates** got a `ReadTimeout` from the loaded runner and ended as "an unexpected error".
  - **Done:** a restart the runner cannot serve now ends with "The sandbox is not available" and the job succeeds, as a start does. A shared helper (`_interrupted`) records the services of a restart that stopped part-way, for both kinds of failure.
  - **Tests:** a new integration test in `test_preview.py` (11 pass, on a database of their own): a restart whose runner does not answer, then a restart that brings the preview back. ruff and `mypy aifp` are clean.
  - **Not done:**
    - **A stale preview status:** a preview whose sandbox died with the runner still showed "Running" until it was restarted (the gateway answered "No such preview").
    - **No demo data or sign-in:** the migrated app's preview has an empty database and no account. The readiness round removed the credential-like defaults its admin seeding read, and the preview does not seed. A change through "Ask for changes" can add a demo seed.
- **Status (2026-11-23), slices 26 and 27 of P10, "connect an MCP server in four steps, signing in with OAuth" (FR-PLG-04; 13 §2.2b):**
  - **Asked for:** the plugins screen's integrations, designed like the reference screens: Choose, Connect, Discover, Done. The user chose MCP servers, OAuth sign-in now, and a Discover step of tools and roles. Data connectors and the reference's field mapping were left out: this platform's integrations are tools for agents.
  - **Backend, slice 26:**
    - `POST …/plugins/discover`: what a server offers before anything is stored, each tool checked and scanned on its own (`org_plugins.evaluate_tools`), plus the server's name and version, the roles and the tool limit.
    - The MCP client tells `auth_required` (with the challenge) from `mcp_unavailable`: after a failed session it probes once with a plain `initialize`, since the SDK hides a 401.
  - **Backend, slice 27** (`mcp_oauth`, `plugin_sign_in`, migration 0047 `plugin_oauth_grants` + `org_plugins.oauth_grant_id`):
    - resource and authorization server metadata (RFC 9728, RFC 8414, OpenID), dynamic client registration (RFC 7591), or the organization's own app where a service registers none;
    - PKCE (S256), a one-use state, `resource` (RFC 8707), and the callback sealing the code;
    - the worker's job exchanging it and looking at the server with the new token, with tokens sealed;
    - install with the sign-in, and refresh under a row lock at each call. A refused refresh ends the sign-in.
    - The api never reads a code, a client secret or a token back.
  - **Frontend** (`ConnectWizard`, `catalog`, `connect`, `SignInReturn`; the dialog's keyboard handling shared with the side panel as `useDialog`):
    - **Choose:** a searchable catalog with categories: "Any MCP server" and 14 services whose official streamable-HTTP endpoints were checked (GitHub, Sentry, Vercel, Supabase, Hugging Face, Linear, Jira & Confluence, Notion, DeepWiki, Context7, Cloudflare Docs, Figma, Slack, Stripe). Each has the vendor's real sign-in methods.
    - **Connect:** name (the plugin id agents use), URL, transport (SSE shown as unsupported), and authentication: OAuth with a popup "Sign in with …", an API key, or none. A settings panel says what the platform enforces.
    - **Discover:** the checklist, the tools with clean, warning or blocked badges (blocked ones cannot be ticked, 20 at most), and the agent roles.
    - **Done:** switch it on, acknowledging warnings.
    - "Paste a manifest" stays for HTTP-tool plugins. The wizard appears only where the API serves the discover route.
    - **Logos (2026-11-25):** each connector tile shows its vendor's mark from `simple-icons` 16.37.0 (CC0, pinned; only the imported marks reach the bundle). That covers GitHub, Sentry, Vercel, Supabase, Hugging Face, Linear, Atlassian for Jira & Confluence, Notion, Cloudflare, Figma and Stripe, plus the Model Context Protocol mark for "Any MCP server". Near-black marks follow the text colour so they show in the dark theme. Slack (removed from simple-icons at its request), Context7 and DeepWiki keep their initials. Checked in Edge on the live UI in both themes.
  - **Tests:**
    - **Backend:** integration `test_plugin_sign_in.py` (2) runs a local authorization server (metadata, registration, PKCE-checking token endpoint, refresh) in front of a real MCP server. It covers start, a forged and a reused state, the exchange, sealing, install with the sign-in, a call, a refresh once, and a refused refresh ending the sign-in. `test_mcp_plugin.py` adds the discover step (the injected tool found on its own, `auth_required` with and without a token, the outbound rules). `tests/unit/test_mcp_oauth.py` (4). The plugin and tenancy suites pass, and migration 0047 downgrades and upgrades.
    - **Frontend:** `ConnectWizard.test.tsx` (5): a public server end to end with the manifest checked; a refused key offering sign-in; OAuth in a popup followed to an install with the sign-in; the organization's own app asked for; and the logic. `PluginsPage.test.tsx` updated.
    - **Walked in Edge** on an isolated stack against a local MCP server: every step, then the plugin "In use" on the page.
    - ruff, `mypy aifp`, lint-imports, tsc, eslint and prettier are clean.
  - **Not done:**
    - The live stack shows the wizard once its api restarts, and the sign-in needs migration 0047 on the app database (the user's call) and the worker restarted.
    - Sign-in with real services was not tried: each needs the person's own account. Services without dynamic registration (Slack, GitHub) need an app registered with the redirect URL `<app>/api/v1/plugins/oauth/callback`.
    - A signed-in plugin whose refresh was refused shows only through its calls; the screen does not yet offer "Sign in again" on the plugin itself.

## 5. Milestones

| Milestone | Week | Demo script | Go / no-go criteria |
|---|---|---|---|
| **M0** Dev env & CI green | W1 | 1. Fresh clone outside OneDrive → `just dev`. 2. Open `web`, call `/healthz`. 3. Open a PR; show `platform-ci` + `ci.yml` green | All P0 exit criteria; every engineer has run the stack locally |
| **M1** Walking skeleton | W10 | 1. Create project, enter the FastAPI demo prompt. 2. Show plan and DAG. 3. Watch agents commit code. 4. Show `unit_tests` gate evidence (exit code, log). 5. Kill worker → resume (AS-07). 6. Inject a compile error → debugging fix (AS-06). 7. Set USD 0.50 budget → pause for approval (AS-08) | TS-N, TS-O, TS-K (basic) green; 0 fake statuses; hardening test green |
| **M2** MVP (internal alpha) | W14 | 1. AS-01 e-commerce prompt → full run. 2. Requirements + traceability view. 3. Basic preview of the storefront. 4. Cost dashboard per agent. 5. Download ZIP; show secret scan result. 6. AS-02 PRD pack with planted conflicts detected | P4 exit criteria; SM-01 ≥ 70% (5 nights); no Sev-1 bugs open |
| **M3** Modernize/migrate alpha | W21 | 1. Import `laravel-mini` → reports. 2. Migrate to FastAPI → equivalence report. 3. Log in as a seeded user on the target. 4. AS-05 RBAC feature on an imported repo with impact analysis | P6 exit criteria; SM-08 = 100%, SM-09 ≥ 95% on fixtures |
| **M4** Beta | W24 | Full AS-01…AS-10 walkthrough on staging, including preview frames, terminal, Git export, restore and compare | P8 + P9 exit criteria; security sign-off; runbooks for staging; design partners ready |
| **M5** GA candidate | W28 | AS-04 complete; cost and performance dashboards against GA targets | P10 exit criteria; 2 weeks of stable nightly metrics; GA sign-off by PM + architect + security |

## 6. Definition of Done

| Level | Done when |
|---|---|
| **Task / PR** | Code + tests merged via PR; `mypy --strict` / `tsc --strict`, lint and `import-linter` clean; coverage thresholds met; no fake functionality (FR-UI-12); docs in `docs/AI_FACTORY/` updated if architecture/schema/API/agent behaviour changed; reviewed by ≥ 1 engineer (CODEOWNERS); CI green |
| **Epic** | All tasks done; acceptance criteria of linked FRs verified by automated tests; feature flag removed or documented; demo recorded in the weekly demo |
| **Phase** | All exit criteria met with linked evidence (CI run URLs, gate records, eval reports); FR coverage table updated; risk register updated; next-phase dependencies confirmed; retrospective held |
| **Milestone** | Demo script executed live; go/no-go signed by PM + tech lead (+ security lead from M4) |

## 7. RACI per workstream

R = Responsible, A = Accountable, C = Consulted, I = Informed.

| Workstream | PM | Tech lead (Backend #1) | Backend #2 | AI engineer | Frontend | Platform/DevOps+Sec | QA/SDET |
|---|---|---|---|---|---|---|---|
| Product scope, PRD, priorities | A/R | C | I | C | C | I | C |
| Architecture & ADRs | C | A/R | C | C | C | C | I |
| Database & migrations | I | A | R | C | I | C | C |
| API & SSE | I | A | R | I | C | I | C |
| Orchestrator & workspace | I | A/R | C | C | I | C | C |
| LLM gateway, routing, budgets | C | A | C | R | I | I | C |
| Agents & playbooks | C | A | I | R | I | I | C |
| Ingestion & requirements | C | A | R | R | I | I | C |
| Sandbox, preview, images | I | C | I | I | C | A/R | C |
| Security & compliance | I | C | C | C | C | A/R | R |
| Frontend & UX | C | C | I | I | A/R | I | C |
| Testing, fixtures, evals | I | C | C | C | C | C | A/R |
| CI/CD & environments | I | C | I | I | I | A/R | C |
| Documentation (`docs/AI_FACTORY`) | R | A | R | R | R | R | R |
| Beta onboarding | A/R | C | I | I | C | C | C |

## 8. Risk register

| ID | Risk | Likelihood | Impact | Mitigation | Owner | Trigger |
|---|---|---|---|---|---|---|
| RR-01 | Generated apps fail gates too often (SM-01 below target) | High | High | Templates, contract-first API, playbook tuning, routing calibration, narrow fixtures | AI engineer | SM-01 < target for 5 consecutive nights |
| RR-02 | P3 slips (largest critical-path phase) | Medium | High | Start sandbox MVP in W5; property tests early; limit planner scope; daily standup on critical path | Tech lead | Any P3 epic > 3 days late |
| RR-03 | LLM costs above SM-04 | Medium | High | Caching audit, retrieval tuning, tier policy, budgets | AI engineer | Nightly TS-A cost > USD 3 twice in a week |
| RR-04 | Sandbox escape or abuse | Low | Critical | gVisor, separate host, limits, egress proxy, quotas, monitoring, patch cadence | Platform | Any escape-suite failure; anomaly alert |
| RR-05 | Prompt injection leads to tool misuse | Medium | High | Untrusted delimiting, scanner, least privilege, approvals, red-team fixtures | Platform | Injection fixture causes a denied-tool event spike |
| RR-06 | Migration fidelity insufficient on real legacy code | High | High | Equivalence gate, `best_effort` labelling, incremental strategy, E6.13 cut order | AI engineer | SM-09 < 90% on any fixture |
| RR-07 | gVisor incompatibility with some runtimes (.NET, JVM) | Medium | Medium | Early compatibility matrix (E7.1); documented risk acceptance | Platform | Image fails under `runsc` |
| RR-08 | Provider API or pricing changes | Medium | Medium | Adapter conformance tests; `pricing_verified_at`; monthly price review | AI engineer | Conformance suite failure; provider notice |
| RR-09 | Upstream CLI changes break playbook references | Medium | Medium | Pinned SHA in manifest; manifest check in CI | Tech lead | Manifest check fails on SHA bump |
| RR-10 | Windows/OneDrive environment issues slow the team | High | Low | P0 checklist, dev container fallback | Platform | > 1 engineer blocked > 0.5 day |
| RR-11 | Estimate error / team availability (holidays W7–W8) | Medium | High | Calendar shift rule (§1.2), P10 buffer, Could-items first to cut | PM | Velocity < 80% of plan for 2 weeks |
| RR-12 | RLS + async session complexity | Medium | Medium | W2 spike; automated RLS catalog check | Backend #2 | Spike not concluded by W2 day 3 |
| RR-13 | Preview HMR/multi-port problems | Medium | Medium | Basic preview in P4; Node gateway; separate domain | Platform | TS-L flaky > 5% |
| RR-14 | Brand conflict with upstream "AI Factory" name | Medium | Medium | PM decision OQ-09 (02 §14) before external Beta | PM | Before W20 |

## 9. Tracking and governance

- **Board:** GitHub Projects "AI Factory Platform". Fields: Phase (P0–P10), Epic (`E{phase}.{n}`), Area, Estimate (S/M/L = ≤ 1 / ≤ 3 / ≤ 5 days), Milestone (M0–M5), Status (Backlog → Ready → In progress → In review → Done).
- **Labels:** `phase:P0` … `phase:P10`; `area:backend`, `area:ai`, `area:frontend`, `area:platform`, `area:security`, `area:qa`, `area:docs`; `type:feature`, `type:bug`, `type:chore`, `type:spike`; `fr:FR-XXX-nn` for traceability; `blocked`, `needs-decision`.
- **Issue templates:** feature (linked FR IDs, acceptance criteria), bug (steps, evidence), spike (question, timebox, outcome).
- **Cadence:** daily 15-minute standup; weekly demo (Friday) of merged work only; phase-exit review with evidence; retrospective per phase.
- **Decisions:** architecture decisions as ADRs (`docs/AI_FACTORY/adr/NNNN-*.md`, summarized in 03 §3); product decisions recorded against 02 §14 open questions.
- **Docs rule:** PR template checkbox + CODEOWNERS review on `docs/AI_FACTORY/`; reviewers reject PRs that change architecture, schema, API or agent behaviour without doc updates.
- **Scope change:** new requirements enter the backlog with an FR ID; anything added to a phase in flight needs PM + tech-lead approval and a matching cut.
- **Metrics review:** weekly review of nightly eval dashboards (SM-01…SM-12) from P4 onward.

## 10. First two weeks — day by day

Roles: TL = tech lead (Backend #1), BE2 = Backend #2, AI = AI engineer, FE = frontend, PL = platform/DevOps+security, QA = QA/SDET, PM.

| Day | Date | Tasks |
|---|---|---|
| D1 (Mon) | 2026-11-09 | **All:** E0.1 workstation checklist (Python 3.12 + `uv`, Docker Desktop WSL2, move repo to `C:\dev\ai-factory`, `core.longpaths`). **TL:** kickoff walkthrough of 00–03, 10. **PL:** run CLI baseline (E0.2), record in 01 §8. **PM:** create GitHub Project, labels, issue templates |
| D2 (Tue) | 2026-11-10 | **TL/BE2:** `platform/backend` scaffold (`uv init`, FastAPI app factory, settings, structlog, `/healthz`). **FE:** `platform/frontend` scaffold (Vite React TS, Tailwind, shadcn init, ESLint/Prettier/Vitest). **PL:** `docker-compose.dev.yml` (postgres+pgvector, MinIO). **AI:** `platform/playbooks/manifest.yaml` draft mapping 16 roles → skills. **QA:** test layout (`tests/unit`, `tests/integration`, `tests/scenario`), pytest config |
| D3 (Wed) | 2026-11-11 | **TL:** Alembic setup, async session, UUIDv7, problem+json errors. **BE2:** `import-linter` contracts, mypy strict config. **PL:** `platform-ci.yml` (backend + frontend jobs, Postgres service), gitleaks, Trivy fs. **FE:** app shell + theme + API client generation pipeline. **AI:** manifest check script. **QA:** pre-commit config |
| D4 (Thu) | 2026-11-12 | **PL:** `justfile` targets (`dev`, `test`, `lint`, `fmt`, `migrate`), `.env.example`, dev container fallback. **TL:** PR template, CODEOWNERS, ADR template. **BE2:** sandbox-runner and preview-gateway empty services with health endpoints. **FE:** hello page reading `/healthz`. **AI:** spike: Anthropic SDK streaming + usage fields in a throwaway script (not merged). **QA:** CI dry-run PR |
| D5 (Fri) | 2026-11-13 | **All:** fix CI, verify `just dev` on every machine. **M0 demo & go/no-go.** **PM:** groom P1 backlog (E1.1–E1.10) with estimates |
| D6 (Mon) | 2026-11-16 | **TL:** E1.1 core (redaction processor, correlation IDs, OTel no-op). **BE2:** RLS spike (async session + `SET LOCAL app.org_id`), decision by D8. **FE:** auth screens (sign-up, login, reset). **PL:** E1.7 envelope encryption module + tests. **AI:** E2.1 interface draft (types only, reviewed early). **QA:** TS-Q test plan + fixtures for two orgs |
| D7 (Tue) | 2026-11-17 | **TL:** migration `0001_iam`. **BE2:** RLS policies template + catalog check test. **FE:** layout, navigation, dashboard shell. **PL:** object store abstraction (local FS + MinIO). **AI:** ReplayProvider design doc (request normalization rules). **QA:** upload security fixtures (zip-slip, zip-bomb, symlink, polyglot) |
| D8 (Wed) | 2026-11-18 | **TL:** sign-up/login/logout, argon2id, sessions, CSRF. **BE2:** migration `0002_projects`; RLS decision recorded (ADR). **FE:** project list page against real API. **PL:** rate-limit middleware. **AI:** model registry seed YAML (00 §3.6) with verification fields. **QA:** RBAC matrix tests skeleton |
| D9 (Thu) | 2026-11-19 | **TL:** org creation, invites, org/project roles, RBAC policy layer. **BE2:** projects CRUD + cursor pagination + soft delete + `WorkspaceService.init()`. **FE:** New Project screen (Mode A card; B/C disabled with reason). **PL:** migration `0004_platform` (`jobs`, `run_events`, `audit_logs`) + NOTIFY trigger. **AI:** begin Anthropic adapter skeleton behind interface. **QA:** TS-Q API cases for projects |
| D10 (Fri) | 2026-11-20 | **TL/BE2:** integration tests green for IAM + projects. **FE:** end-to-end sign-up → create project (Playwright). **PL:** job queue claim/heartbeat prototype. **QA:** CI includes TS-Q (partial). **All:** weekly demo; update risk register; adjust P1 plan |

## 11. Estimated LLM spend during development

**Rules:** CI uses the ReplayProvider only, so **CI LLM cost = USD 0**. Real-model usage is limited to (a) fixture recording, (b) nightly evaluations, (c) developer smoke tests. Each environment has its own org budget with policy `stop`. The nightly job has a hard cap.

**Formula (monthly):**

```
nightly_cost   = Σ_scenarios ( runs_per_night × avg_cost_per_run )
monthly_eval   = nightly_cost × eval_nights_per_month
monthly_record = fixture_rerecord_sessions × avg_cost_per_session
monthly_dev    = engineers_using_live_models × per_engineer_cap
monthly_total  = monthly_eval + monthly_record + monthly_dev
```

**Example — ESTIMATE ONLY** (prices from 00 §3.6, which must be re-verified; per-run costs are targets from 02 §4, not measurements):

| Period | Nightly scenarios (avg cost/run) | Nightly cost | Eval nights | Eval / month | Recording / month | Dev smoke / month | **Estimated total / month** |
|---|---|---|---|---|---|---|---|
| P2–P3 (W4–W10) | none (adapter smoke only) | — | — | — | USD 50 | 3 × USD 30 = USD 90 | **≈ USD 140** |
| P4–P5 (W11–W15) | TS-A (3), TS-B (4), TS-C (5) | USD 12 | 22 | USD 264 | USD 150 | 6 × USD 50 = USD 300 | **≈ USD 715** |
| P6–P10 (W16–W28) | + TS-E, TS-F, TS-G, TS-H (≈ 4 each) | USD 28 | 22 | USD 616 | USD 200 | 6 × USD 50 = USD 300 | **≈ USD 1,115** |

Controls: nightly job cap **USD 50/night** (`stop` policy); per-engineer dev org budget USD 50/month; monthly review against actual `cost_records`; if actual per-run costs exceed the SM-04 target, reduce nightly frequency for expensive suites (e.g. TS-C every other night) before raising caps.

## 12. Post-GA backlog

| Item | Notes |
|---|---|
| OIDC SSO (Google Workspace, Entra ID) | FR-IAM-10 |
| Deployment jobs to customer clouds behind `deployment` approval | FR-DEL-08 |
| Figma API / MCP ingestion | FR-DOC-16 |
| Additional migration pairs (PHP → NestJS/Django, .NET → Node/Spring, Java → Node, Django → NestJS) to "supported" | Requires AppModel extractors + equivalence suites |
| Redis / Kubernetes scale-out per ADR-003/ADR-005 triggers | 12 scalability path |
| Package caching proxy for registries | Faster, more reliable installs |
| Light in-browser editing with agent-aware conflict handling | Out of v1 scope |
| Platform-paid LLM keys with billing | OQ-03 |
| Playbook learning loop (adapt `aif-evolve` patch-driven evolution to platform run outcomes) | Builds on existing CLI skill |
| Localization of UI and artifacts | `language.*` concepts exist in the CLI config |
| Data residency options and per-org retention controls | OQ-06 |
| IDE integration (continue a platform project in VS Code via exported `.ai-factory/`) | ADR-015 already enables manual continuation |

---
**Related:** [00 Index](00_INDEX.md) · [01 Audit](01_EXISTING_SYSTEM_AUDIT.md) · [02 PRD](02_PRODUCT_REQUIREMENTS.md) · [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [11 Testing Strategy](11_TESTING_STRATEGY.md) · [12 Deployment](12_DEPLOYMENT_ARCHITECTURE.md) · [15 Migration Engine](15_MIGRATION_ENGINE.md)
