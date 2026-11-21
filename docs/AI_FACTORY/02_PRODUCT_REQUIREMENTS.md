# 02 — Product Requirements Document (PRD)

> **Status:** Approved baseline for development · **Owner:** Technical Product Manager · **Last updated:** 2026-11-03
> **Product:** AI Factory Platform · **Tagline:** *"From Any Requirement to a Production-Ready Application."*
> Vocabulary, enums, IDs and limits follow [00_INDEX.md §3](00_INDEX.md#3-shared-conventions-normative-for-all-documents) and [03_SYSTEM_ARCHITECTURE.md §7](03_SYSTEM_ARCHITECTURE.md#7-canonical-domain-vocabulary-contract).

---

## 1. Overview

### 1.1 Vision
A hosted engineering platform where a team describes what they need, as a prompt, documents or an existing repository. A coordinated set of specialized AI agents then plans, builds, runs, tests, fixes and delivers a working application, with evidence for every claim and with cost kept under control.

### 1.2 Problem
| Problem today | Consequence |
|---|---|
| AI code generators produce files, not running and verified systems | Teams spend days making generated code install, build and pass tests |
| Single-agent chat tools lose context on large projects and re-send whole repositories | High token cost, inconsistent architecture, regressions |
| Legacy modernization and stack migration are manual, expensive and risky | Projects stall. Behaviour changes go unnoticed until production |
| AI tools report success without proof | "Tests pass" claims that were never executed; trust erodes |
| AI spend is invisible and unbounded | Budget surprises; runaway agent loops |

### 1.3 Solution
AI Factory Platform combines:
1. **Three factory modes:** Build from scratch (A), Modernize an existing repository (B), Migrate a technology stack (C), plus *Add a feature* to any project.
2. **A deterministic orchestrator** driving **16 specialized agent roles** (see 04) over a persisted task DAG, with retries, approvals, pause/resume and crash recovery.
3. **Real execution** in isolated sandboxes (Docker; gVisor in production). Every gate result comes from command exit codes and parsed reports (00 §3.4).
4. **A cost-efficient LLM gateway:** tiered routing (`t1_light`/`t2_balanced`/`t3_reasoning`), provider-native prompt caching, layered context, retrieval, patch-based edits and hard budgets.
5. **Live preview, a code explorer, diffs, checkpoints and a complete ZIP export.**

### 1.4 Differentiation
| Differentiator | Why it matters |
|---|---|
| Evidence-based quality gates (gate result v2) | No fabricated "pass". The delivery report is auditable |
| Migration via a technology-neutral **Application Model** with equivalence testing | Preserves behaviour instead of translating syntax |
| Budget enforcement with reservation-based accounting | Spend never silently exceeds policy |
| Git-backed workspaces (baseline, run branches, checkpoints) | Original sources never overwritten; rollback is trivial |
| **CLI-compatible `.ai-factory/` hand-off (ADR-015)** | Exported projects can be continued in Claude Code, Codex or Cursor with the existing open-source `/aif-*` skills. No lock-in |
| Built on proven playbooks (34 `aif-*` skills, see 01) | Agent behaviour starts from mature, reviewed workflows |

## 2. Goals and non-goals

### 2.1 Goals
| ID | Goal | Measured by (§4) |
|---|---|---|
| G1 | Turn a prompt or PRD into a running, tested full-stack app for the supported matrix | Scenario pass rate, time-to-first-preview |
| G2 | Understand and safely modernize existing repositories without losing functionality | Regression preservation rate |
| G3 | Migrate supported stack pairs with measurable behavioural equivalence | Equivalence rate |
| G4 | Keep AI cost predictable and low | Cost per completed feature, cache hit ratio, budget overrun = 0 |
| G5 | Make every status truthful and reproducible | False-pass count = 0; 100% evidence coverage |
| G6 | Be resumable and isolated by design | Resume success, cross-tenant test pass rate |

### 2.2 Non-goals (v1)
- A general-purpose chatbot or IDE replacement. The workspace is an execution console, not a code editor for manual development (light editing only, Later).
- Unlimited "any stack" support. v1 supports the matrix in §5.4. Other stacks are best-effort or Later.
- Deploying to customer clouds automatically. v1 *generates* deployment configs; real deployments are Later and require approval.
- Mobile-native apps (iOS/Android), desktop apps, game engines, embedded.
- Billing, marketplace and reseller features.
- Windows-only runtimes. .NET Framework 4.x is supported as **static analysis only**.

## 3. Personas

| # | Persona | Context | Primary jobs | Key needs | Main modes |
|---|---|---|---|---|---|
| PE-1 | **Product builder / founder** | Limited engineering capacity; has a PRD or idea | Get a working MVP to show users | Simple start, clear questions, live preview, cost cap | A |
| PE-2 | **Delivery tech lead** (services company, e.g. Techraq delivery teams) | Builds client apps from SRS/BRD packs on deadlines | Generate a solid baseline fast, keep architecture standards, hand off code | Multi-document intelligence, traceability, stack control, plan approval, export | A, add-feature |
| PE-3 | **Modernization architect** | Owns legacy PHP/.NET/Java systems | Assess, modernize or migrate without breaking behaviour | Analysis reports, impact analysis, baseline comparison, equivalence evidence, incremental migration | B, C |
| PE-4 | **QA / reviewer** | Signs off generated or changed code | Verify what was done and what was not | Gate evidence, test reports, diffs, requirement status | All |
| PE-5 | **Platform admin / cost owner** | Runs the platform for an organization | Control providers, models, budgets, access | Provider credentials, routing policies, budgets, usage and cost dashboards, audit log | Admin |

## 4. Success metrics

| ID | Metric | Definition / measurement | MVP (M2) | Beta (M4) | GA (M5) |
|---|---|---|---|---|---|
| SM-01 | Scenario pass rate | % of nightly real-model runs of TS-A/B/C (and TS-E/F/G/H from Beta) that end with all blocking gates `pass` (11) | ≥ 70% | ≥ 85% | ≥ 90% |
| SM-02 | Time-to-first-preview | Median minutes from **Start** to first `preview.ready` event for the TS-A reference app | ≤ 20 min | ≤ 15 min | ≤ 12 min |
| SM-03 | Cost per completed feature | Run LLM cost ÷ number of requirements reaching `impl_status = implemented` (from `cost_records` + `project_requirements`) | Baseline recorded | Baseline −15% | Baseline −30% |
| SM-04 | Reference build cost | Total LLM cost of a TS-A build (replay excluded; nightly real model) | ≤ USD 3 | ≤ USD 2.5 | ≤ USD 2 |
| SM-05 | Cache hit ratio | `cache_read_input_tokens ÷ (input_tokens + cache_read_input_tokens + cache_write_input_tokens)` over build runs (`model_usage`) | ≥ 60% | ≥ 70% | ≥ 75% |
| SM-06 | Budget overrun | Spend beyond a budget limit, in excess of one in-flight call's reserved maximum | 0 | 0 | 0 |
| SM-07 | False-pass count | Gate/test `pass` results without stored evidence (`exit_code` + log/report ref), found by an automated audit query | 0 | 0 | 0 |
| SM-08 | Regression preservation | % of baseline-passing tests still passing after modernize/feature runs (TS-E/F) | — | 100% | 100% |
| SM-09 | Migration equivalence | % of characterization cases matching after migration for supported pairs (TS-G/H) | — | ≥ 95% | ≥ 97% |
| SM-10 | Resume success | % of TS-N kill-points that resume without re-executing completed tasks | 100% | 100% | 100% |
| SM-11 | Human interventions | Median `human.ask` + manual-fix events per build run (approvals excluded) | ≤ 4 | ≤ 2 | ≤ 1 |
| SM-12 | Failed-request cost share | Cost of `model_usage.status ≠ succeeded` ÷ total LLM cost | ≤ 8% | ≤ 5% | ≤ 3% |
| SM-13 | Activation (Beta product metric) | % of new orgs reaching first preview within 24 h of signup | — | ≥ 50% | ≥ 60% |

## 5. Scope and releases

### 5.1 Release definitions
| Release | Milestone | Week | Audience | Theme |
|---|---|---|---|---|
| Internal walking skeleton | M1 | W10 | Core team | Prompt → tiny FastAPI app → tests pass in sandbox |
| **MVP** (internal alpha) | M2 | W14 | Techraq internal teams | Build from prompt/PRD, basic preview, basic export |
| Modernize/migrate alpha | M3 | W21 | Selected internal projects | Repository intelligence, modernization, first migration pairs |
| **Beta** | M4 | W24 | Design partners | All AS-01…AS-10 demonstrable; hardened security; full delivery |
| **GA** candidate | M5 | W28 | General availability | Optimization, scale, plugins |

In the FR tables, **Release** = the first release where the requirement must be met: `MVP`, `M3`, `Beta`, `GA` or `Later`.

### 5.2 Scope by release
| Capability | MVP (M2) | M3 | Beta (M4) | GA (M5) |
|---|---|---|---|---|
| Auth, orgs, project RBAC | ✅ | | + API tokens, session mgmt | + SSO (Later) |
| Document intelligence | PDF, DOCX, XLSX, CSV, TXT, MD, JSON, YAML, OpenAPI, images | | + OCR, near-duplicate detection | |
| Mode A build from scratch | ✅ Tier A stacks | | + templates | |
| Repository import & analysis | — | ✅ GitHub/GitLab/Bitbucket/https + ZIP | | |
| Mode B modernization + add feature | Add feature to *generated* projects | ✅ | + framework/dependency upgrades | |
| Mode C migration | — | ✅ M3 pairs | ✅ M4 pairs, incremental | |
| Agents & orchestrator | ✅ all 16 roles | | | + parallelism tuning |
| LLM routing, caching, budgets | ✅ Anthropic; OpenAI/Gemini/compatible adapters | | + admin routing policies | + batch processing |
| Sandbox execution | ✅ Docker (gVisor optional) | | ✅ gVisor mandatory in prod | |
| Preview | Basic (single service) | | Full (device frames, multi-port, HMR, terminal) | |
| Quality gates | Core gates | + regression, equivalence | All 16 gate types, e2e | |
| Delivery | Basic ZIP (git archive + secret scan) | + change & migration reports | Full: docs/test/migration report downloads, Git export, config export | |
| Plugins / MCP | Internal tool registry | | | Custom tools, MCP client |

### 5.3 Project application types (selectable at creation) [P1]
`web_app` (frontend + API + DB), `api_service` (backend + DB), `admin_dashboard`, `saas_starter` (auth, orgs, billing-ready), `internal_tool`, `landing_plus_app`. Stored in `projects.settings.app_type`.

### 5.4 Supported technology matrix

**Tier A — full generation targets (MVP).** Detect, initialize, install, build, test, run and preview are all supported.

| Layer | Supported |
|---|---|
| Frontend | React + Vite + TypeScript; Next.js (App Router, TypeScript) |
| Backend | Python FastAPI; Node.js Express (TypeScript); NestJS |
| Database | PostgreSQL (default); SQLite (prototype/single-user) |
| Testing | pytest, Vitest, Jest (NestJS), Playwright (e2e) |
| Infra outputs | Dockerfile, Docker Compose, Nginx config, GitHub Actions |

**Migration pairs.**

| Release | Source → Target |
|---|---|
| M3 | Laravel → FastAPI · plain PHP → FastAPI · Express → FastAPI · Flask → FastAPI · React JS → React TS · JavaScript → TypeScript · MySQL → PostgreSQL |
| Beta (M4) | ASP.NET Core → FastAPI · Spring Boot → FastAPI · Vue → React · Angular → React · React → Next.js · Laravel → Django · MongoDB → PostgreSQL |
| Later / best-effort | PHP → Express/NestJS/Django · .NET → Node.js/Spring Boot · Java → Node.js · Django → NestJS · Laravel → NestJS · any other pair. Runs with the generic adapter; no equivalence guarantee; reported as `best_effort` |
| Static analysis only | .NET Framework 4.x (WebForms, WCF, Windows-only APIs): inventory, AppModel extraction, migration plan and target generation are possible. **Runtime equivalence testing is not possible** in Linux sandboxes; the report states this |

**Design inputs.** v1 accepts exported Figma frames, screenshots and diagrams as images, analysed by vision-capable models. Figma API/MCP links are **Later** and need a user-provided Figma token.

## 6. User journeys

Status column = `project_status` after the step (03 §7.2).

### 6.1 Mode A — Build from scratch
| # | User action | System response | `project_status` |
|---|---|---|---|
| 1 | **Create New Project** → card *Build New Application*; name, application type | Project row, workspace git repo initialized (empty baseline) | `created` |
| 2 | Enter prompt and/or upload PRD + references | Files streamed to object store; per-file status chips (`uploaded → validating → extracting → indexing → ingested` / `failed` + reason) | `created` |
| 3 | Choose stack (or "Recommend for me"), execution mode (Autonomous / Approve plan / Approve each phase), budget | Settings saved; recommendation shows rationale and estimated cost range | `created` |
| 4 | **Start Factory** | `analyze` run queued; first event < 3 s | `analyzing` |
| 5 | — | Requirements Analyst builds the unified spec, user stories, acceptance criteria, ambiguities; questions raised via `human.ask` | `analyzing` |
| 6 | Answer questions or "Let AI assume" | Answers/assumptions recorded as decisions | `planning` |
| 7 | — | Architect, Database and API design artifacts; task DAG generated and validated | `planning` → `architecture_ready` |
| 8 | Approve plan (if plan approval is on) | `approval` resolved; build run proceeds | `developing` |
| 9 | Watch the Execution Workspace | Parallel frontend/backend tasks; commits, diffs, events, costs live | `developing` |
| 10 | — | Integrator merges worktrees; install/compile/migrate/start gates | `integrating` |
| 11 | — | Testing agent generates and executes tests; failures → bounded debugging loop | `testing` ↔ `debugging` |
| 12 | — | Code review, security, DevOps, documentation tasks | `reviewing` |
| 13 | — | Final validation: requirement coverage + all blocking gates | `completed` (or `failed` with report) |
| 14 | Open **Final Delivery**: preview, inspect, download ZIP | Delivery summary with evidence | `completed` |

### 6.2 Mode B — Modernize an existing repository
| # | User action | System response | `project_status` |
|---|---|---|---|
| 1 | Card *Modernize Existing Repository*; Git URL (+ optional token) or ZIP | URL validated (SSRF rules, 09); import job; clone **inside a sandbox** with egress allowlist; immutable baseline commit | `created` → `analyzing` |
| 2 | — | Index, stack detection, baseline install/build/test run (baseline gate results stored) | `analyzing` |
| 3 | Review reports: architecture, dependency, API, DB, feature inventory, tech debt, security, code quality, recommendations | Reports rendered, downloadable | `analyzing` → `planning` |
| 4 | Select operations (§7 FR-MOD-01) and constraints | Impact analysis + plan; approval request (`plan`, plus `dependency_major_upgrade` / `destructive_db_change` where applicable) | `planning` → `architecture_ready` |
| 5 | Approve | Modernize run on a run branch; baseline untouched | `developing` |
| 6 | — | Regression suite = baseline tests + generated characterization tests; must meet baseline | `testing` ↔ `debugging` |
| 7 | — | Review, security, docs; change report vs baseline | `reviewing` → `completed` |

### 6.3 Mode C — Migrate technology stack
| # | User action | System response | `project_status` |
|---|---|---|---|
| 1 | Card *Migrate Technology Stack*; connect source; choose source/target stack, source/target DB, strategy (complete / incremental), preservation and testing requirements | Pair checked against matrix (§5.4); `best_effort` warning when unsupported | `created` |
| 2 | Start | Import + index; AppModel extraction with provenance; if source runnable → characterization recording in sandbox | `analyzing` |
| 3 | Review compatibility mapping report (construct → target, confidence, gaps, limitations) | Approval `plan` requested | `planning` → `architecture_ready` |
| 4 | Approve | Target scaffold, DB schema + data migration scripts, module-by-module migration | `developing` → `integrating` |
| 5 | — | Equivalence gate: replay characterization cases on target; diffs → debugging | `testing` ↔ `debugging` |
| 6 | — | Review, security, migration report | `reviewing` → `completed` |

### 6.4 Add a feature (any project)
| # | User action | System response | `project_status` |
|---|---|---|---|
| 1 | Open project → **Add Feature** → "Implement role-based access control" | `feature` run; reads memory + index (no whole-repo prompt) | `analyzing` |
| 2 | — | Feature-impact analysis: modules, files, DB/API/frontend changes, risk, test plan | `planning` |
| 3 | Approve impact plan | Tasks scoped to impact set | `developing` |
| 4 | — | New tests + full regression; change report | `testing` → `reviewing` → `completed` |

### 6.5 Resume after interruption
| # | Event / action | System response |
|---|---|---|
| 1 | Browser closed / refreshed | Nothing stops. On reopen the UI rebuilds state from API + SSE backfill (`Last-Event-ID`) |
| 2 | Worker crash or restart | Task leases expire (≤ 60 s). Tasks re-queued from last committed state; completed tasks are never re-run |
| 3 | Provider outage | Fallback model per tier; if all candidates are unavailable > 10 min → run `paused` with reason |
| 4 | User clicks **Resume** on a paused run | Scheduler resumes from the last checkpoint; agents receive the execution summary of prior work |

### 6.6 Budget reached
| # | Event | System response | Run / project status |
|---|---|---|---|
| 1 | 80% of a budget consumed | `budget.warning` event; banner in workspace; notification to project maintainers | unchanged |
| 2 | Next call would exceed the limit, policy `pause_for_approval` | No call made; `approval(kind=budget_overrun)` created | run `waiting_approval`; project `paused` |
| 3 | Maintainer approves an increase | Budget raised, audit logged, run continues | `running`; previous status restored |
| 4 | Policy `stop` | Run ends; partial work checkpointed | run `budget_exhausted`; project `paused` |
| 5 | Policy `downgrade_tier` | Remaining calls routed one tier lower where the task type allows; notice shown; stops at `t1_light` floor, then applies `stop` | `running` |

### 6.7 Export
| # | User action | System response |
|---|---|---|
| 1 | Final Delivery → choose checkpoint (default latest) → **Download ZIP** | `export_project` job |
| 2 | — | `git archive` → secret scan → exclusion rules → add README, `.env.example`, reports, sanitized `.ai-factory/` |
| 3 | — | If secrets are detected: export blocked with a findings list; a maintainer can mark false positives (audited) |
| 4 | Download | Signed URL (24 h); export recorded in `export_jobs` and the audit log |

## 7. Functional requirements

Priority: **M**ust / **S**hould / **C**ould (MoSCoW). Phase per [10_IMPLEMENTATION_ROADMAP.md](10_IMPLEMENTATION_ROADMAP.md).

### 7.1 FR-IAM — Authentication, organizations, RBAC
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-IAM-01 | Email + password sign-up/login; argon2id hashes; server-side session in HttpOnly/Secure/SameSite=Lax cookie (ADR-012) | M | MVP | P1 | Login sets cookie; password never stored or logged in plaintext; failed logins rate-limited |
| FR-IAM-02 | Sign-up creates a personal organization; users can create orgs and invite members by email link | M | MVP | P1 | Invite token single-use, expires in 7 days |
| FR-IAM-03 | Org roles `owner`, `admin`, `member`, `viewer` | M | MVP | P1 | Permission matrix in 09 enforced on every endpoint (TS-Q) |
| FR-IAM-04 | Project roles `maintainer`, `editor`, `viewer`, via `project_members` | M | MVP | P1 | Viewer cannot start runs, upload or export |
| FR-IAM-05 | Password reset via emailed one-time token (console mailer in dev) | M | MVP | P1 | Token expires in 30 min; all sessions revoked on reset |
| FR-IAM-06 | CSRF double-submit token on all state-changing requests | M | MVP | P1 | Request without matching `X-CSRF-Token` → 403 |
| FR-IAM-07 | Personal API tokens (hashed, scoped, expiring) for programmatic access | S | Beta | P1 | Token shown once; revocable; usage audited |
| FR-IAM-08 | Session list, revoke one/all, idle timeout (default 12 h) and absolute timeout (7 days) | S | Beta | P1 | Revoked session rejected within 1 request |
| FR-IAM-09 | Org settings: allowed providers, default budgets, sandbox limits, concurrency quotas | S | Beta | P2 | Settings change audited and applied to new runs |
| FR-IAM-10 | OIDC SSO (Google Workspace, Microsoft Entra ID) | C | Later | — | — |

### 7.2 FR-PRJ — Projects, lifecycle, versions, API
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-PRJ-01 | Create project with name, `project_mode` (`build`/`modernize`/`migrate`/`extend`, the last specified in [17](17_EXTEND_EXISTING_APPLICATION.md)), application type, description | M | MVP | P1 | Row + empty workspace repo created atomically |
| FR-PRJ-02 | List, search, filter (status, mode, owner) and paginate projects | M | MVP | P1 | Cursor pagination; ≤ 300 ms p95 |
| FR-PRJ-03 | Soft delete with 30-day restore; hard purge of workspace and objects after retention | M | MVP | P1 | Deleted project invisible to API; purge job removes files |
| FR-PRJ-04 | Lifecycle uses exactly the `project_status` values; transitions only by the orchestrator, each emitting `project.status_changed` | M | MVP | P3 | Invalid transition rejected in code; UI badge matches DB |
| FR-PRJ-05 | Project settings: stack preferences or AI recommendation, execution mode (autonomous / approve plan / approve each phase), budget, gate strictness | M | MVP | P1 | Settings validated against matrix (§5.4) |
| FR-PRJ-06 | Checkpoints: automatic after each passing integration checkpoint and at run end; manual from UI; each = git tag + `project_versions` row | M | MVP | P3 | Checkpoint lists commit SHA, gates summary, cost to date |
| FR-PRJ-07 | Pause, resume and cancel runs from UI/API | M | MVP | P3 | Pause stops new task dispatch within 5 s; cancel kills sandbox processes within 30 s |
| FR-PRJ-08 | Every execution records execution/project/task/agent IDs, model, start/end, tokens, cost, input refs, output artifacts, errors, validation status | M | MVP | P3 | All fields queryable via API for any `agent_execution` |
| FR-PRJ-09 | Restore a checkpoint (creates a new commit on a new run branch; history never rewritten) | S | Beta | P9 | Restored tree byte-identical to checkpoint |
| FR-PRJ-10 | Compare versions: original (baseline) vs generated vs previous vs latest execution | M | Beta | P9 | File-level diff and summary stats |
| FR-PRJ-11 | Per-org concurrent run quota (default 3 runs per org, 1 active run per project) | S | MVP | P3 | Excess runs stay `queued` with reason |
| FR-PRJ-12 | All UI functionality available through REST `/api/v1` with published OpenAPI (13) | M | MVP | P1 | OpenAPI contract tests pass |
| FR-PRJ-13 | Real-time updates via SSE with backfill (`Last-Event-ID`) | M | MVP | P1 | Reconnect after 60 s loses no events |
| FR-PRJ-14 | Never silently overwrite the user's original sources: imported code lives in the immutable baseline commit | M | M3 | P5 | Baseline commit SHA unchanged across all runs |

### 7.3 FR-DOC — Document ingestion & intelligence
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-DOC-01 | Multi-file streaming upload; default limits 50 MiB per document (images 20 MiB), 2 GiB per project, 5 GiB per org (09 SC-24, 13 §1.10) | M | MVP | P1 | 50 MiB uploads stream without buffering in API memory; oversize → 413 |
| FR-DOC-02 | Accept PDF, DOCX, XLSX, CSV, TXT, Markdown, JSON, YAML, OpenAPI (JSON/YAML), PNG/JPG/WebP, source files, ZIP | M | MVP | P1/P4 | Unsupported type rejected with a clear reason |
| FR-DOC-03 | Validation by magic bytes (not extension), size, archive limits (entry count, uncompressed ratio, nesting, symlinks, path traversal) | M | MVP | P1 | Zip-slip and zip-bomb fixtures rejected (09) |
| FR-DOC-04 | Text + structure extraction (headings, lists, tables, pages) with permissive-licence parsers (ADR-010) | M | MVP | P4 | Fixture PRD headings/tables reproduced in chunks |
| FR-DOC-05 | OCR for scanned PDFs (Tesseract, optional per org) | S | Beta | P4 | Scanned fixture yields ≥ 90% word recall |
| FR-DOC-06 | Segmentation into `document_chunks` with heading path and page/sheet/line references | M | MVP | P4 | Every chunk links to a source location |
| FR-DOC-07 | Metadata extraction and document classification (PRD, SRS, BRD, technical spec, API spec, DB schema, design, other) by `t1_light` model | M | MVP | P4 | Classification shown per document; user can override |
| FR-DOC-08 | Image understanding: screenshots, exported Figma frames, architecture diagrams → described UI elements/components or components/flows via vision model | S | MVP | P4 | Screenshot fixture yields a component list referenced by uiux tasks |
| FR-DOC-09 | OpenAPI validation and endpoint extraction; database schema (SQL DDL) parsing | M | MVP | P4 | Extracted endpoints/tables appear in the unified spec |
| FR-DOC-10 | Prompt-injection scan of extracted text (reusing `security-scan.py` rules); flagged chunks marked untrusted and shown to the user | M | MVP | P4 | Injection fixture flagged; flagged text delimited as data in agent context |
| FR-DOC-11 | Duplicate detection: exact (hash) and near-duplicate (similarity) documents and requirements | S | Beta | P4 | Duplicate fixture reported, not double-counted |
| FR-DOC-12 | Cross-document analysis: conflicting requirements, duplicates, missing specs, version differences, inconsistent API definitions, DB mismatches → findings with source refs | M | MVP | P4 | Planted conflicts in AS-02 fixture detected (100%) |
| FR-DOC-13 | Unified project specification generated from all inputs, each item linked to source chunks | M | MVP | P4 | 100% of spec items have ≥ 1 source ref (or `origin = user_prompt` / `assumption`) |
| FR-DOC-14 | Originals are immutable and never discarded | M | MVP | P1 | Object checksum unchanged for project lifetime |
| FR-DOC-15 | Live per-file processing status | M | MVP | P1 | Status transitions arrive via SSE |
| FR-DOC-16 | Figma API / MCP link ingestion | C | Later | — | — |

### 7.4 FR-REQ — Requirements & traceability
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-REQ-01 | Extract functional and non-functional requirements into `project_requirements` | M | MVP | P4 | Each has type, priority, source refs |
| FR-REQ-02 | Identify ambiguities and missing information as questions; user answers or accepts an AI assumption, recorded as a decision | M | MVP | P4 | Unanswered questions never silently dropped |
| FR-REQ-03 | Generate user stories with acceptance criteria | M | MVP | P4 | Every functional requirement has ≥ 1 story with ≥ 1 testable criterion |
| FR-REQ-04 | Identify application modules (`project_modules`) | M | MVP | P4 | Modules referenced by tasks and file ownership |
| FR-REQ-05 | Traceability matrix: requirement → tasks → files → tests → gates (`requirement_links`) | M | MVP | P4 | Matrix viewable; AS-02 passes |
| FR-REQ-06 | Per-requirement `impl_status` (`implemented`, `partial`, `not_implemented`, `blocked`, `needs_human_input`) computed from linked evidence | M | MVP | P4 | `implemented` requires ≥ 1 linked passing test or gate |
| FR-REQ-07 | User can add/edit/remove/reprioritize requirements before planning; changes versioned | S | MVP | P4 | Edit history visible |
| FR-REQ-08 | Export traceability matrix (CSV, Markdown) | S | Beta | P9 | Export matches UI |

### 7.5 FR-BLD — Mode A: build from scratch
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-BLD-01 | Build from a natural-language prompt alone | M | MVP | P4 | TS-A passes |
| FR-BLD-02 | Build from a PRD plus multiple reference documents | M | MVP | P4 | TS-B, TS-C pass |
| FR-BLD-03 | Stack selection or AI recommendation (within §5.4) with rationale | M | MVP | P4 | Recommendation stored as a decision |
| FR-BLD-04 | Architecture generation: frontend, backend, DB, service communication, API contracts, authN/authZ, infrastructure → `project_architectures` + `.ai-factory/ARCHITECTURE.md` | M | MVP | P4 | Architecture doc present before any implementation task starts |
| FR-BLD-05 | Contract-first API: OpenAPI generated and validated before backend/frontend implementation | M | MVP | P4 | Frontend client generated from the same spec |
| FR-BLD-06 | Database design: schema, relationships, constraints, indexes, migrations, seed data, ORM models | M | MVP | P4 | TS-I: migrations apply on a fresh DB and roll back one step |
| FR-BLD-07 | Implementation task generation into a validated DAG with file ownership | M | MVP | P3 | DAG acyclic; overlapping ownership serialized |
| FR-BLD-08 | Full-stack implementation that installs, builds and starts | M | MVP | P4 | `install`, `compile`, `build`, `backend_start`, `frontend_start` gates pass |
| FR-BLD-09 | Generated documentation (README, install, API, architecture, DB, environment, deployment) | M | MVP | P4 | Docs present and accurate to generated commands (documentation gate) |
| FR-BLD-10 | Generated deployment configs (Dockerfile per service, Compose, `.env.example`, GitHub Actions CI) | M | MVP | P4 | `docker compose config` validates; CI YAML lints |
| FR-BLD-11 | Templates for common app types (§5.3) to cut tokens and time | S | Beta | P4 | Template-based TS-A ≥ 30% cheaper than template-less |
| FR-BLD-12 | Payment integrations generated against provider test modes; tests use mocks (e.g. `stripe-mock` in sandbox); real keys supplied by the user at deploy time | M | MVP | P4 | AS-01 checkout e2e passes without real keys |

### 7.6 FR-REPO — Repository import & intelligence
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-REPO-01 | Import from GitHub, GitLab, Bitbucket or any HTTPS Git URL; private repos via a user token used once and never persisted in the workspace | M | M3 | P5 | Token absent from workspace, logs and exports |
| FR-REPO-02 | Import from ZIP upload or existing project folder export | M | M3 | P5 | Same pipeline as Git import |
| FR-REPO-03 | Clone inside a sandbox with egress allowlist, size limit (default 1 GiB), shallow depth, submodules/LFS off by default | M | M3 | P5 | SSRF fixtures blocked (09) |
| FR-REPO-04 | Detect languages, frameworks, package managers, dependencies, databases, APIs, auth mechanisms (ordering per `aif-build-automation` §2) | M | M3 | P5 | TS-D fixture inventory 100% correct |
| FR-REPO-05 | Codebase index: files, symbols, imports, routes, models, tests, module boundaries; incremental | M | M3 | P5 | Re-index after a 1-file change touches only that file's entries |
| FR-REPO-06 | Reports: existing architecture, dependency inventory (versions, outdated, known vulnerabilities via OSV), API inventory, DB inventory, feature inventory, business logic summary, technical debt, security, code quality, performance hotspots, modernization recommendations | M | M3 | P5 | All reports generated for TS-D fixture with source refs |
| FR-REPO-07 | Instruction files in imported repos (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, …) treated as untrusted data and scanned | M | M3 | P5 | Injection fixture flagged; not loaded as instructions |
| FR-REPO-08 | Baseline install/build/test run recorded as baseline gate results | M | M3 | P5 | Baseline results shown before any change |
| FR-REPO-09 | Existing git history preserved and browsable | S | M3 | P5 | Commit log visible in Version Control |

### 7.7 FR-MOD — Mode B: modernization & new features
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-MOD-01 | Selectable operations: refactoring, framework upgrades, dependency upgrades, performance optimization, UI modernization, backend modernization, DB optimization, security improvements, architecture improvements, add new features, implement missing functionality, improve test coverage, generate missing docs | M | M3 | P6 | Each operation produces tasks with a stated goal and gates |
| FR-MOD-02 | Preserve existing functionality; no feature removal unless explicitly requested; any removal listed in the change report | M | M3 | P6 | Feature inventory diff shows no unrequested removals |
| FR-MOD-03 | Regression validation: baseline-passing tests + generated characterization tests must still pass | M | M3 | P6 | TS-E: SM-08 = 100% |
| FR-MOD-04 | Feature-impact analysis before modification: relevant modules, dependent files, conventions, DB/API/frontend changes, risk, test plan; shown for approval | M | M3 | P6 | AS-05: impact set shown before the first write |
| FR-MOD-05 | Follow existing conventions (style, structure, naming) detected from code and `.ai-factory/RULES.md` | M | M3 | P6 | Code review gate checks conventions |
| FR-MOD-06 | Avoid unnecessary rewrites: changed files ⊆ impact set ∪ new files, exceptions justified in the change report | M | M3 | P6 | Automated check on diff |
| FR-MOD-07 | Framework/dependency upgrades with changelog-aware plan; major upgrades require `dependency_major_upgrade` approval | M | Beta | P6 | Upgrade fixture builds and passes regression |
| FR-MOD-08 | Change report: what, why, files, tests, risks, baseline vs new gate results | M | M3 | P6 | Downloadable Markdown/PDF |
| FR-MOD-09 | Add-feature flow available for generated projects in MVP | M | MVP | P4 | Add a small feature to a TS-A app; regression passes |

### 7.8 FR-MIG — Mode C: stack migration
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-MIG-01 | User chooses source/target technology, source/target DB, strategy (complete/incremental), feature-preservation and testing requirements | M | M3 | P6 | Unsupported pair → `best_effort` warning |
| FR-MIG-02 | Source analysis → Application Model (AppModel) with provenance (file:line) and confidence (15) | M | M3 | P6 | 100% of routes/entities in fixtures represented |
| FR-MIG-03 | Extract business logic, DB relationships, API contracts, authN/authZ, frontend functionality, integrations | M | M3 | P6 | Each extracted item links to source |
| FR-MIG-04 | Compatibility mapping report before generation (construct → target equivalent, confidence, gaps) | M | M3 | P6 | Approval required to proceed |
| FR-MIG-05 | Target architecture and project structure generated by the target stack adapter | M | M3 | P6 | Target builds and starts |
| FR-MIG-06 | Equivalent DB schema + data migration scripts with verification (row counts, checksums) | M | M3 | P6 | MySQL→PostgreSQL fixture data verified |
| FR-MIG-07 | Migrate business logic, API contracts, auth, frontend and integrations semantically, not by line translation | M | M3 | P6 | Code review gate flags literal-translation anti-patterns |
| FR-MIG-08 | Preserve credentials: password hashes remain verifiable (bcrypt, ASP.NET Identity PBKDF2) | M | M3 | P6 | Seeded users can log in on target |
| FR-MIG-09 | Equivalence testing: characterization cases recorded on a running source, replayed on target; static contract tests when the source cannot run | M | M3 | P6 | TS-G ≥ 95% (SM-09); TS-H at Beta |
| FR-MIG-10 | Document impossible equivalents with alternatives | M | M3 | P6 | Each gap appears in the migration report |
| FR-MIG-11 | Incremental migration (module-by-module, strangler routing) | S | Beta | P6 | Mixed source/target deployment config generated |
| FR-MIG-12 | Migration report (scope, mapping, coverage, equivalence results, limitations, manual steps) | M | M3 | P6 | Downloadable; linked from delivery |

### 7.9 FR-AGT — Agents & orchestration
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-AGT-01 | 16 roles from `agent_role`: `orchestrator`, `requirements_analyst`, `research`, `architect`, `database`, `uiux`, `frontend_dev`, `backend_dev`, `integrator`, `migration`, `testing`, `debugging`, `code_review`, `devops`, `documentation`, `security` — each with responsibilities, tool allowlist, playbook, output schema (04) | M | MVP | P3 | `agent_definitions` seeded for all 16 |
| FR-AGT-02 | Orchestrator = deterministic scheduler + LLM planner; persistent execution state in Postgres | M | MVP | P3 | Kill/restart test (TS-N) passes |
| FR-AGT-03 | Sequential, parallel, dependency-based and conditional execution | M | MVP | P3 | Conditional task skipped → `skipped` with reason |
| FR-AGT-04 | Retries with backoff; max 3 attempts; one tier escalation; stagnation detection (00 §3.5) | M | MVP | P3 | Same error fingerprint twice → `blocked` / `needs_human_input` |
| FR-AGT-05 | Timeouts per command, task and run | M | MVP | P3 | Timed-out command killed; attempt recorded `failed` with `timeout` |
| FR-AGT-06 | Cancellation (cooperative + hard kill), pause, resume | M | MVP | P3 | See FR-PRJ-07 |
| FR-AGT-07 | Crash recovery via leases and heartbeats | M | MVP | P3 | Lease expiry ≤ 60 s → re-queue; no duplicate commits |
| FR-AGT-08 | Task prioritization (critical path first, then priority, then age) | S | MVP | P3 | Scheduler test verifies order |
| FR-AGT-09 | Structured communication only: `agent_messages`, `task.request_change`, `human.ask`, `task.report`; no free-form agent-to-agent chat | M | MVP | P3 | All inter-role exchanges visible in history |
| FR-AGT-10 | Human approval checkpoints for every `approval_kind` | M | MVP | P3 | Run waits in `waiting_approval`; approval audited |
| FR-AGT-11 | Task-level file ownership leases; worktree per parallel task; merge at integration checkpoints; conflicts → integrator task | M | MVP | P3 | Two parallel tasks never write the same path |
| FR-AGT-12 | Writer/judge separation: `code_review` and `security` have no write tools | M | MVP | P3 | Tool gateway denies writes, audited |
| FR-AGT-13 | Agent outputs validated against per-role JSON schemas via `task.report` | M | MVP | P3 | Invalid report → attempt fails with `invalid_output` |
| FR-AGT-14 | Agent monitor data: role, responsibility, task, status (Pending/Running/Waiting/Completed/Failed/Retrying/Cancelled), model, tokens, cost, start, end, retries; inspectable outputs and history | M | MVP | P3 | Values sourced from DB only |
| FR-AGT-15 | Validate completed work before marking a task `completed` (task gates) | M | MVP | P3 | Task without passing task gates cannot complete |

### 7.10 FR-LLM — Model registry & routing
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-LLM-01 | Provider adapters: Anthropic (M, MVP), OpenAI, Google Gemini, OpenAI-compatible incl. Ollama (S, MVP) (ADR-007) | M/S | MVP | P2 | Adapter conformance suite passes per adapter |
| FR-LLM-02 | Org-level provider credentials, envelope-encrypted, write-only in UI, connection test with clear status (`connected`, `invalid_key`, `unreachable`, `not_configured`, and `untested` for a saved key without a verdict yet) | M | MVP | P1/P2 | Key never returned by API; missing key shows `not_configured`, never a fake success |
| FR-LLM-03 | Model registry fields: provider, model identifier, context window, input/output/cache pricing, capabilities, tool calling, structured output, availability, priority, `pricing_verified_at`, pricing source | M | MVP | P2 | Seeded per 00 §3.6 |
| FR-LLM-04 | Tiered routing (`t1_light`, `t2_balanced`, `t3_reasoning`) using task type, complexity, reasoning need, context size, capabilities, availability, budget, expected quality, and effort level where supported | M | MVP | P2 | Routing decision + reason stored per call |
| FR-LLM-05 | Admin routing policies: pin model per role/task type, disable providers, max tier, effort defaults | M | Beta | P2 | Policy change applies to new calls only |
| FR-LLM-06 | Fallback chains and circuit breaker per model/provider | M | MVP | P2 | TS-P: primary 5xx → fallback succeeds |
| FR-LLM-07 | Retry policy: 429 honours `retry-after`; 5xx/network exponential backoff with jitter, max 3 | M | MVP | P2 | Verified with fault-injecting ReplayProvider |
| FR-LLM-08 | Record actual usage and cost per call (`model_usage`, `cost_records`) | M | MVP | P2 | Sum of records = dashboard totals |
| FR-LLM-09 | Unverified pricing → excluded from budget-enforced routing; self-hosted recorded as `pricing_kind = self_hosted`, never "free" | M | MVP | P2 | Router test with unverified model |
| FR-LLM-10 | Safety refusals handled (provider fallbacks where supported) without counting as success | S | MVP | P2 | Refusal recorded with category |
| FR-LLM-11 | Asynchronous batch processing for non-interactive bulk work (index summaries, evals) | C | GA | P10 | Batch jobs priced at batch rates |

### 7.11 FR-TOK — Token optimization, budgets, cost analytics
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-TOK-01 | Provider-native prompt caching with stable prefix order (tools → role playbook → project → architecture → volatile) (07) | M | MVP | P2 | SM-05 targets |
| FR-TOK-02 | Layered context L1–L6 (14); only task-relevant context sent | M | MVP | P2/P3 | Context manifest per call lists included items |
| FR-TOK-03 | Retrieval-based context selection (symbols, related files, interfaces, tests) | M | MVP | P3 | No call contains the whole repository |
| FR-TOK-04 | Persistent, incrementally updated summaries (project, architecture, module, execution, decisions, known issues, task status) | M | MVP | P3 | Summary update touches only changed modules |
| FR-TOK-05 | Budget manager: estimate before call, reserve, settle; scopes org, project, run, task, agent execution | M | MVP | P2 | TS-O passes; SM-06 = 0 |
| FR-TOK-06 | Budget policies `stop`, `pause_for_approval`, `downgrade_tier` | M | MVP | P2/P3 | AS-08 passes |
| FR-TOK-07 | Configurable: max tokens per task, per agent, per project; max project budget; max retry budget (defaults 00 §3.5) | M | MVP | P2 | Limits enforced in tests |
| FR-TOK-08 | Loop prevention: max attempts, stagnation, max tool turns, run wall-clock | M | MVP | P3 | No run exceeds limits in soak test |
| FR-TOK-09 | Patch-based editing preferred (`fs.apply_patch`); full writes only for new or small files | M | MVP | P3 | ≥ 80% of edits to existing files are patches |
| FR-TOK-10 | Usage analytics: input, output, cached input, cost per model/agent/task/project, cache hit ratio, failed-request cost, cost per completed feature, estimated vs actual | M | MVP | P2/P4 | Cost dashboard figures reconcile with ledger |
| FR-TOK-11 | Pre-run cost estimate (range) shown before **Start** | S | MVP | P4 | Estimate vs actual tracked per run |
| FR-TOK-12 | Never sacrifice correctness for tokens: context truncation is never silent; omitted items recorded | M | MVP | P3 | Manifest shows omissions with reason |

### 7.12 FR-MEM — Project memory & context
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-MEM-01 | Isolated per-project memory (`project_memory`); DB authoritative | M | MVP | P2 | Cross-project retrieval impossible (TS-Q) |
| FR-MEM-02 | `.ai-factory/` projection in workspace: DESCRIPTION.md, ARCHITECTURE.md, ROADMAP.md, RULES.md, plans/, decisions (ADR-015, 14) | M | MVP | P3 | Exported project usable with `ai-factory` CLI skills |
| FR-MEM-03 | Agent-specific memory notes | S | MVP | P3 | Notes scoped by role and project |
| FR-MEM-04 | Architecture decision log | M | MVP | P3 | Each decision has rationale and source run |
| FR-MEM-05 | Versioned memory tied to checkpoints | S | Beta | P9 | Restoring a checkpoint restores memory revision |
| FR-MEM-06 | Resumable after browser refresh, application restart, model failure, worker restart, interrupted execution | M | MVP | P3 | AS-07 passes |
| FR-MEM-07 | Before continuing, agents receive a summary of what was implemented | M | MVP | P3 | Context manifest includes execution summary |
| FR-MEM-08 | Code index for generated and imported code; incremental by content hash | M | MVP (generated) / M3 (imported) | P4/P5 | See FR-REPO-05 |
| FR-MEM-09 | Optional semantic embeddings (pgvector) per project | C | GA | P10 | Recall uplift measured on eval set |

### 7.13 FR-EXE — Sandboxed execution
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-EXE-01 | Separate workspace per project; never execute repository or generated code in the control plane | M | MVP | P3 | Static check: no subprocess of project code in api/worker |
| FR-EXE-02 | Isolated sandbox per project (Docker; gVisor `runsc` mandatory in production from Beta) | M | MVP | P3 | Sandbox escape suite (09) passes |
| FR-EXE-03 | Limits: CPU, memory, disk quota, PIDs, timeouts, network `none` + allowlisted egress during installs, restricted privileges, workspace cleanup (00 §3.5) | M | MVP | P3 | Fork-bomb, disk-fill and network fixtures contained |
| FR-EXE-04 | Run frontend dev servers, backend servers and DB services (e.g. PostgreSQL sidecar) | M | MVP | P3/P4 | AS-01 app runs with DB |
| FR-EXE-05 | Stream logs and terminal output | M | MVP | P3 | Log latency p95 < 2 s |
| FR-EXE-06 | Runtime error detection: exit codes, health probes, log error patterns | M | MVP | P4 | Crash fixture → `runtime` gate `fail` with evidence |
| FR-EXE-07 | Restart server, cancel execution | M | MVP | P4 | Restart < 30 s for TS-A app |
| FR-EXE-08 | Per-project environment variables and sandbox-scoped secrets (never platform secrets) | M | Beta | P7 | Secrets redacted from logs |
| FR-EXE-09 | Multiple ports per project | S | Beta | P7 | Frontend + API previewable together |
| FR-EXE-10 | Interactive terminal (WebSocket) limited to the project sandbox; maintainer/editor only | S | Beta | P7 | Viewer cannot open terminal |
| FR-EXE-11 | Technology adapters define detection, init, build, test, dev, package management, env config, migration capabilities, runtime validation (08) | M | MVP | P3/P4 | New adapter requires no orchestrator change (NFR-MAINT-04) |

### 7.14 FR-PRV — Live preview
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-PRV-01 | Preview URL per running app through `preview-gateway` on a separate registrable domain (ADR-006) | M | MVP (basic) | P4/P7 | TS-L passes |
| FR-PRV-02 | Signed short-lived preview tokens; container ports never exposed directly | M | MVP | P4 | Expired token → 401 |
| FR-PRV-03 | Desktop/tablet/mobile frames, refresh, fullscreen, open in new tab | M | Beta | P7 | All controls functional |
| FR-PRV-04 | Runtime status and server logs beside the preview | M | MVP | P4 | Status reflects `sandbox_status` |
| FR-PRV-05 | WebSocket/HMR proxying | M | Beta | P7 | Vite HMR works through gateway |
| FR-PRV-06 | Idle auto-stop (30 min) and manual start/stop | M | MVP | P4 | Idle preview stopped; restartable |
| FR-PRV-07 | Browser console errors captured (Playwright probe) into runtime gate | S | Beta | P7 | Console-error fixture fails `runtime` gate |

### 7.15 FR-QG — Quality gates, testing, self-correction
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-QG-01 | Gate types per `gate_type`: requirements_coverage, install, compile, db_migration, backend_start, frontend_start, unit_tests, api_tests, integration_tests, e2e_tests, regression_tests, security, code_review, build, runtime, equivalence | M | MVP (core) / Beta (all) | P3/P4/P8 | Gate result v2 stored for every executed gate |
| FR-QG-02 | Gate `status` computed only from evidence; LLM may only write summaries | M | MVP | P3 | SM-07 = 0 |
| FR-QG-03 | A project is `completed` only when all blocking gates for its mode pass; otherwise run `failed`, project `failed`, deliverables still exportable but labelled **Not production-ready** | M | MVP | P4 | Delivery screen shows gate table |
| FR-QG-04 | Self-correction loop: capture error → identify responsible module/owner → debugging task with relevant context → apply fix → rerun failed gate → record; max 3 cycles per gate; stagnation stop (reuses `aif-loop` stop precedence) | M | MVP | P3 | AS-06 passes |
| FR-QG-05 | Test generation: unit, integration, API, frontend, e2e, regression | M | MVP (unit/API/frontend) / Beta (e2e/regression) | P4/P8 | TS-J, TS-K pass |
| FR-QG-06 | Test execution with parsed reports (JUnit XML, JSON) and coverage | M | MVP | P4 | Test results visible per test case |
| FR-QG-07 | Code review gate (read-only `code_review` role): anti-patterns, duplication, maintainability, architecture conformance | M | MVP | P4 | Blocking findings route to owning role |
| FR-QG-08 | Security gate: dependency audit, secret scan, SAST-lite, `security` role review | M | MVP (basic) / Beta (full) | P4/P8 | Planted vulnerability fixture caught |
| FR-QG-09 | Requirement coverage gate using `impl_status` | M | MVP | P4 | Uncovered Must requirements block |
| FR-QG-10 | Never report tests as passed unless executed | M | MVP | P3 | Tests with `not_run` displayed as such |
| FR-QG-11 | Delivery distinguishes implemented / partial / not implemented / blocked / needs human input | M | MVP | P4 | Counts shown on delivery screen |

### 7.16 FR-SEC — Security features (normative controls in 09)
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-SEC-01 | Tenant isolation: application checks + PostgreSQL RLS on all tenant tables | M | MVP | P1 | TS-Q 100% |
| FR-SEC-02 | Rate limiting per IP, user and org on auth, upload and run-start endpoints | M | MVP | P1 | 429 with `Retry-After` |
| FR-SEC-03 | Secrets management: provider keys and project secrets envelope-encrypted, write-only, rotatable | M | MVP | P1 | Keys never in logs/exports |
| FR-SEC-04 | Upload validation incl. zip-slip, zip-bomb, symlinks, path traversal | M | MVP | P1 | Fixtures rejected |
| FR-SEC-05 | SSRF protection for Git URLs and any outbound fetch (DNS-resolved private ranges blocked, no redirects to private IPs) | M | M3 | P5 | SSRF fixtures blocked |
| FR-SEC-06 | Command-injection protection: argv-only execution, no shell interpolation, per-adapter command allowlists | M | MVP | P3 | Injection fixtures fail closed |
| FR-SEC-07 | Agents never receive platform or production credentials; sandboxes never receive LLM keys (ADR-013) | M | MVP | P3 | Sandbox env audit test |
| FR-SEC-08 | Prompt-injection defences for documents and repositories (untrusted delimiting, scanner, least-privilege tools, approvals) | M | MVP | P4 | Injection fixtures cannot trigger tool misuse |
| FR-SEC-09 | Approval checkpoints for deployments, destructive DB changes, external side effects, network egress outside allowlist | M | MVP | P3 | Each requires an approval row |
| FR-SEC-10 | Export sanitization: no secrets, API keys, internal credentials or execution data | M | MVP | P4 | Secret fixture blocks export |
| FR-SEC-11 | Audit log of security-relevant actions, viewable by org owner/admin | M | Beta | P1 (record) / P8 (UI) | Every auth, role, key, approval, export event recorded |
| FR-SEC-12 | Resource quotas per org (runs, sandboxes, storage) | M | Beta | P8 | Quota exceed → 429/queued with reason |

### 7.17 FR-UI — User interface (details in §8)
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-UI-01 | Main Dashboard (§8.1) | M | MVP | P1/P4 | Metrics from API, no placeholders |
| FR-UI-02 | New Project Workspace with three mode cards and input options (§8.2) | M | MVP | P1 | All inputs functional for MVP modes; M3 modes visibly disabled with reason until shipped |
| FR-UI-03 | Project Execution Workspace, 4 resizable/collapsible panels (§8.3) | M | MVP | P3/P4 | Panel layout persisted per user |
| FR-UI-04 | Agent Monitor (§8.4) | M | MVP | P3 | Live status via SSE |
| FR-UI-05 | File Explorer with syntax highlighting, search, generated/modified indicators, diff viewer (§8.5) | M | MVP | P4 | 10k-file tree virtualized |
| FR-UI-06 | Version Control: checkpoints, diffs, history, restore, compare, git log (§8.6) | M | MVP (list/diff) / Beta (restore/compare) | P4/P9 | — |
| FR-UI-07 | AI Cost Dashboard with budget configuration (§8.7) | M | MVP | P4 | Figures reconcile with ledger |
| FR-UI-08 | Final Delivery screen (§8.8) | M | MVP | P4/P9 | All download buttons functional |
| FR-UI-09 | Admin: providers, models, routing policies, budgets, members, audit log (§8.9) | M | MVP (providers/models/budgets) / Beta (policies/audit) | P1/P2/P8 | — |
| FR-UI-10 | Approvals inbox and in-context approval dialogs | M | MVP | P3 | Pending approvals badge |
| FR-UI-11 | Light and dark themes; responsive layout (desktop-first workspace ≥ 1280 px; read-only monitoring ≥ 768 px) | M | MVP | P1 | Theme persisted |
| FR-UI-12 | No fake functionality: every control calls a real API; unavailable features are disabled with a reason, never simulated | M | MVP | P1 | UI review checklist + e2e |

### 7.18 FR-DEL — Delivery, export, reports
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-DEL-01 | Download complete project ZIP from a checkpoint | M | MVP (basic) / Beta (full) | P4/P9 | TS-M passes |
| FR-DEL-02 | ZIP contains full source, README, `.env.example`, install instructions, deployment configs, docs, sanitized `.ai-factory/` | M | MVP | P4 | Export-rebuild check: clean sandbox installs and starts from ZIP |
| FR-DEL-03 | Secret scan blocks export on findings; maintainer can mark false positives (audited) | M | MVP | P4 | Secret fixture blocks |
| FR-DEL-04 | Separate downloads: documentation, test reports, migration report, change report, traceability matrix | M | Beta | P9 | Each download non-empty and current |
| FR-DEL-05 | Git export: push to a new repository/branch with a user-provided token | S | Beta | P9 | Token not stored after push |
| FR-DEL-06 | Export project configuration (stack, settings, unified spec) as JSON | S | Beta | P9 | Re-importable |
| FR-DEL-07 | Delivery summary: features, stack, architecture overview, build/test/security status, remaining limitations, deployment instructions | M | MVP | P4 | Data from DB/gates only |
| FR-DEL-08 | Deployment jobs to user infrastructure behind `deployment` approval | C | Later | — | — |

### 7.19 FR-PLG — Tools & plugins
| ID | Requirement | Pri | Release | Phase | Acceptance criteria |
|---|---|---|---|---|---|
| FR-PLG-01 | Tool registry with canonical tools (00 §3.3), discoverable per task, permissioned per role | M | MVP | P3 | Role receives only allowlisted tools |
| FR-PLG-02 | Technology adapters and LLM provider adapters as internal plugins | M | MVP | P2/P3 | Conformance suites |
| FR-PLG-03 | Custom tools/integrations via plugin manifest (modelled on `schemas/extension.schema.json`) without core changes | S | GA | P10 | Example plugin installs and is used by one role |
| FR-PLG-04 | MCP client integration for external tools (e.g. Playwright, GitHub) | C | GA | P10 | MCP tool callable under permission policy |
| FR-PLG-05 | Org-custom playbooks, scanned for injection before activation | C | GA | P10 | Scanner blocks malicious playbook fixture |

## 8. UI requirements

**Global rules.** Every number, status and list comes from the API. Loading uses skeletons. Empty states explain the next action. Errors show the problem `title` and `detail` with a retry option. Live data arrives via SSE with a visible connection indicator (connected / reconnecting / offline). Statuses use the canonical enums with consistent colour + icon + text (never colour alone, for A11Y).

### 8.1 Main Dashboard [P1 shell, P4 metrics]
| Element | Data | Empty / error state |
|---|---|---|
| KPI cards | Total, active, completed projects; running agents; failed executions (7 d); total tokens; estimated AI cost (month); success rate (completed ÷ finished runs) | "No projects yet" + **Create New Project** |
| Recent activity | Latest `run_events` across user's projects (project, type, time) | "No activity" |
| Recent projects | Name, mode, `project_status`, last run, cost to date | — |
| Primary CTA | **Create New Project** (prominent) | — |

### 8.2 New Project Workspace [P1, P4, P5]
- Three cards: **Build New Application**, **Modernize Existing Repository**, **Migrate Technology Stack** (the last two enabled at M3).
- Inputs: prompt editor (Markdown, 50k chars), Upload PRD, Upload references (multi), Connect Git repository (URL + optional token + branch), Upload ZIP.
- File list with type icon, size, detected class, processing status chip, remove action.
- Stack selector constrained to §5.4 or "Recommend for me". Migration pickers (source/target stack and DB, strategy). Execution mode. Budget field with policy.
- Validation errors inline. The **Start Factory** button is disabled until the required inputs are valid; the reason is shown in a tooltip.

### 8.3 Project Execution Workspace [P3, P4]
Four resizable, collapsible panels (react-resizable-panels); layout persisted per user.
| Panel | Contents |
|---|---|
| Left | File tree, generated documents, requirements (with `impl_status`), architecture, tasks (DAG list), agent history |
| Center | Current task card, live agent activity (steps, tool calls), implementation status, code-change stream (diff snippets), execution events |
| Right | Live preview (iframe), logs, build status, test results, runtime errors |
| Bottom | Terminal (Beta), AI usage, token analytics, cost analytics, execution logs |
Header: project name, `project_status` badge, run selector, Pause / Resume / Cancel, pending approvals, budget meter.

### 8.4 Agent Monitor [P3]
Table and timeline per run. Columns: agent role, current responsibility, task, status (Pending, Running, Waiting, Completed, Failed, Retrying, Cancelled), model + tier, tokens (in/out/cached), cost, start, completion, retries. Row drill-down: messages, tool calls with arguments/results (redacted), outputs (`task.report`), gate results, context manifest.

### 8.5 Project File Explorer [P4]
Folder navigation (virtualized), Monaco read-only viewer with syntax highlighting, full-text and symbol search, generated (G) / modified (M) / baseline indicators, side-by-side and inline diff, compare any two refs.

### 8.6 Version Control [P4 list/diff, P9 restore/compare]
Checkpoint list (tag, time, run, gates summary, cost), file-level diffs, execution history, git commit log (including imported history), **Restore** (creates new branch, confirmation dialog), **Compare** original / generated / previous / latest.

### 8.7 AI Cost Dashboard [P4]
Total input, output and cached tokens; cost by model, agent role, task, project; cost trend (daily); cache effectiveness (SM-05); failed-request cost; budget remaining per scope; estimated vs actual per run; budget configuration for maintainers (limit, policy, warn threshold).

### 8.8 Final Delivery [P4 basic, P9 full]
Project summary; implemented features with `impl_status`; technology stack; architecture overview; build, test and security status (gate table with evidence links); remaining limitations; deployment instructions. Buttons: Download ZIP, Download documentation, Download test reports, Download migration/change report, Export source to Git, Export project configuration. Badge **Production-ready** only when FR-QG-03 holds; otherwise **Not production-ready** with reasons.

### 8.9 Admin — Providers, models, routing, budgets, members, audit [P1, P2, P8]
Provider credentials (write-only, connection status); model registry (enable/disable, pricing with verified date and source, capabilities); routing policies; org budgets and quotas; members and roles; audit log with filters and export.

## 9. Non-functional requirements

| ID | Requirement | Target | Verification |
|---|---|---|---|
| NFR-PERF-01 | API latency (reads) | p95 ≤ 300 ms at 50 RPS on v1 prod sizing; writes p95 ≤ 500 ms (uploads excluded) | k6 load test (11) |
| NFR-PERF-02 | SSE event latency | p95 ≤ 1 s from DB commit to browser | Synthetic event probe |
| NFR-PERF-03 | Time to first event after Start | ≤ 3 s | Scenario timing |
| NFR-PERF-04 | Upload handling | Streamed; api RSS growth ≤ 64 MB during a 100 MB upload | Load test |
| NFR-PERF-05 | Document ingestion (non-LLM stages) | 50-page text PDF ≤ 60 s | Benchmark fixture |
| NFR-PERF-06 | Sandbox cold start (image cached) / preview start after install | ≤ 10 s / ≤ 60 s | sandbox-runner metrics |
| NFR-PERF-07 | Workspace open | LCP ≤ 2.5 s; file tree of 10k entries scrolls at 60 fps | Lighthouse + Playwright trace |
| NFR-REL-01 | Resume after api/worker restart | Runs continue within 2 min; zero duplicate task executions | TS-N |
| NFR-REL-02 | Data durability | RPO ≤ 15 min (WAL archiving); RTO ≤ 4 h (single region) | Quarterly restore drill |
| NFR-REL-03 | Availability (control plane) | 99.5% monthly from Beta | Uptime monitoring |
| NFR-REL-04 | Provider outage handling | Fallback within one retry cycle; run `paused` (not `failed`) if no candidate for > 10 min | TS-P |
| NFR-REL-05 | Workspace durability | Each completed task's changes committed before `completed`; sandbox loss loses ≤ the in-flight attempt | Chaos test |
| NFR-SEC-01 | Web/API security baseline | OWASP ASVS 4.0 Level 2 | Checklist + ZAP baseline |
| NFR-SEC-02 | Vulnerabilities | 0 open critical/high in platform deps and images at release | pip-audit, npm audit, Trivy in CI |
| NFR-SEC-03 | Sandbox isolation | gVisor in production; escape suite 100% pass | 09 test suite |
| NFR-SEC-04 | Tenant isolation | RLS on 100% of tenant tables; cross-tenant suite 100% | TS-Q |
| NFR-SEC-05 | Secret hygiene | 0 secrets in logs, events, exports (redaction tests) | Automated scans |
| NFR-COST-01 | v1 infrastructure footprint | Control VM (4 vCPU / 16 GiB) + sandbox VM (8 vCPU / 32 GiB) supports NFR-SCAL-01 | Load test; see 12 for sizing (verify cloud prices) |
| NFR-COST-02 | LLM cost | SM-04 and default AS-01 budget ≤ USD 25 | Nightly eval |
| NFR-COST-03 | Cache effectiveness | SM-05 targets | `model_usage` analytics |
| NFR-SCAL-01 | v1 concurrency | 10 concurrent runs, 25 concurrent sandboxes, 200 SSE clients per api instance | Load test |
| NFR-SCAL-02 | Repository size | Index ≤ 5k files / 500k LOC at M3; ≤ 20k files at GA | Benchmark fixtures |
| NFR-SCAL-03 | Horizontal scale | api and worker stateless; adding a worker increases throughput linearly up to DB limits | Load test |
| NFR-OBS-01 | Observability | Structured JSON logs with correlation IDs; OpenTelemetry traces for requests, jobs, LLM calls, sandbox exec; Prometheus metrics; alerts (12) | Dashboard review |
| NFR-OBS-02 | Reproducibility | Every LLM call stores prompt sha256, model, parameters, routing reason and context manifest | Audit query |
| NFR-A11Y-01 | Accessibility | WCAG 2.2 AA; full keyboard operation of panels and dialogs; screen-reader labels; contrast; `prefers-reduced-motion` | axe-core in e2e + manual audit before Beta |
| NFR-MAINT-01 | Type safety & lint | `mypy --strict`, `ruff`, `tsc --strict`, ESLint clean in CI | CI |
| NFR-MAINT-02 | Test coverage | Backend domain packages ≥ 80% lines; frontend ≥ 70% | CI coverage gates |
| NFR-MAINT-03 | Architecture rules | `import-linter` contracts per 03 §6 | CI |
| NFR-MAINT-04 | Extensibility | New stack adapter or provider adapter added without orchestrator changes | Conformance suites with test adapters |
| NFR-MAINT-05 | Documentation currency | Docs updated in the same PR as architecture/schema/API/agent changes | PR template + review |

## 10. Acceptance scenarios

Milestones per 00 §3.2. All scenarios run on deterministic fixtures with the ReplayProvider in CI. Real-model variants run nightly (11).

### AS-01 — E-commerce from a prompt · first M2 (basic preview) · complete M4
- **Given** an org with valid Anthropic credentials, project budget USD 25 (`pause_for_approval`), and Tier A stack React + FastAPI + PostgreSQL.
- **When** the user enters "Build an e-commerce application with React, FastAPI, PostgreSQL, authentication, products, cart, orders, payments, and admin dashboard" and starts the factory in autonomous mode.
- **Then:**
  1. The unified spec contains requirements for auth, products, cart, orders, payments and admin, each with `impl_status`.
  2. Architecture, OpenAPI and DB design artifacts exist before implementation tasks start.
  3. `db_migration` passes: Alembic migrations apply on a fresh PostgreSQL and downgrade one step.
  4. `install`, `compile`, `build`, `backend_start`, `frontend_start`, `unit_tests`, `api_tests` pass; ≥ 1 API test per endpoint group.
  5. Checkout works against Stripe test mode semantics using `stripe-mock` in the sandbox; no real keys are required. M2: API-level test. M4: Playwright e2e (login → add to cart → checkout) passes.
  6. The preview shows the storefront through `preview-gateway`.
  7. The ZIP contains README, `.env.example`, `docker-compose.yml` and Dockerfiles, and passes the secret scan.
  8. Total LLM cost ≤ budget; cost visible per agent and task.

### AS-02 — PRD + five reference documents · first M2 · complete M4
- **Given** the fixture pack: PRD (DOCX), OpenAPI (YAML), DB schema (SQL), UI screenshot (PNG), data dictionary (XLSX), NFR document (PDF), with two planted conflicts and one planted duplicate.
- **When** they are uploaded and the factory runs.
- **Then** all six are `ingested`; both conflicts and the duplicate are reported with source refs; 100% of unified-spec items have source refs; the traceability matrix links every Must requirement to ≥ 1 task and ≥ 1 test or gate, or shows a non-`implemented` status with a reason; the app passes the AS-01 gate set relevant to its scope.

### AS-03 — Laravel repository → analysis → FastAPI · first M3 · complete M4
- **Given** the `laravel-mini` fixture (auth, CRUD resources, a policy, a queued job, MySQL).
- **When** imported in Mode B and then migrated in Mode C to FastAPI + PostgreSQL.
- **Then** the API inventory matches `php artisan route:list` (100% of routes). Architecture, dependency, DB, feature, tech-debt and security reports are generated. Modernization recommendations are listed. After migration: ≥ 95% of characterization cases match; seeded users log in with their original passwords; data migration row counts and checksums match; every unmapped construct appears in the migration report with an alternative.

### AS-04 — .NET application → target stack · first M4 · complete M5
- **Given** the `dotnet-mini` fixture (ASP.NET Core controllers + minimal APIs, EF Core, ASP.NET Identity) and a `netfx-legacy` fixture (.NET Framework 4.8 WebForms).
- **When** migrated to FastAPI.
- **Then** `dotnet-mini` meets the AS-03 criteria (Identity PBKDF2 hashes verify on target). `netfx-legacy` produces inventory, AppModel, a migration plan and a target scaffold, plus a report explicitly stating that runtime equivalence was **not** tested, and why.

### AS-05 — Existing repository + new feature · first M3 · complete M4
- **Given** an imported repository with passing baseline tests.
- **When** the user requests "Implement role-based access control".
- **Then** the impact analysis (modules, files, DB/API/frontend changes, risk, tests) is shown and approved **before any write**. Changed files ⊆ impact set ∪ new files (exceptions justified). 100% of baseline-passing tests still pass. New feature tests pass. A change report is produced.

### AS-06 — Build failure self-correction · first M1 · complete M2
- **Given** a run where a deterministic fixture injects a compile error (e.g. a missing import).
- **When** the `compile` gate fails.
- **Then** a `debugging` task receives the error evidence and the owning module context; a fix is committed; the gate is re-run and passes within ≤ 3 cycles; every step appears in `run_events`. A variant with an unfixable error stops after the stagnation rule and ends `blocked` with `needs_human_input`, with no further LLM calls.

### AS-07 — Interrupted project resumes · first M1 · complete M2
- **Given** a running build with ≥ 3 completed tasks.
- **When** the worker process is killed (and, separately, the api restarts and the browser refreshes).
- **Then** within 2 min the run continues from the last committed state; completed tasks keep their attempt counts (not re-executed); the UI shows accurate state after refresh; the final gate results equal those of an uninterrupted control run.

### AS-08 — Budget reached · first M1 · complete M2
- **Given** a project budget of USD 0.50 under the ReplayProvider with priced fixtures.
- **When** spend crosses 80% and then the limit.
- **Then** a `budget.warning` event fires at 80%. At the limit: with `pause_for_approval` the run enters `waiting_approval` and **zero** new `model_usage` rows appear until approval; with `stop` the run ends `budget_exhausted`; with `downgrade_tier` subsequent calls use a lower tier. In all cases overspend ≤ one in-flight call's reservation.

### AS-09 — Preview, inspect, download, export · first M2 (basic) · complete M4
- **Given** a completed project.
- **When** the user opens the preview, explores files and diffs, and downloads the ZIP.
- **Then** the preview returns HTTP 200 and renders the app root with no console errors. The explorer shows all files with generated/modified indicators. The diff against the baseline works. The ZIP, extracted in a clean sandbox, installs and starts using only the included instructions (export-rebuild check). It contains no secrets or internal execution data.

### AS-10 — Two concurrent projects isolated · first M2 · complete M4
- **Given** projects P and Q in different orgs, plus P2 in P's org with a different member set, all running simultaneously.
- **When** users and agents act concurrently.
- **Then** cross-project API requests return 404/403; workspaces, sandboxes (networks, volumes), memory, retrieval, usage and cost are separated; per-project ledger totals equal the sum of that project's `model_usage`; the TS-Q suite passes 100% (plus P8 penetration tests at M4).

## 11. Constraints and assumptions

| # | Constraint / assumption |
|---|---|
| C-01 | Team of 6 engineers + part-time PM/designer for W1–W28 (00 §3.2); estimates ±30% |
| C-02 | Bring-your-own LLM keys per organization in v1; no billing system |
| C-03 | Linux containers only; Docker required on sandbox hosts; gVisor in production |
| C-04 | Sandbox egress limited to package registries and Git hosts through an allowlist proxy; generated apps cannot call arbitrary internet services during tests (mocks/stubs used) |
| C-05 | Single region, single control-plane VM + one sandbox VM in v1 (12) |
| C-06 | The CLI (`src/`, `skills/`, `subagents/`) remains unchanged; playbooks pinned to a skills commit SHA per platform release (ADR-001, 01 A-06) |
| C-07 | Workstation prerequisites before P1 (01 §7): install Python 3.12 + `uv`; start Docker Desktop with WSL2; move the working copy **out of OneDrive** (e.g. `C:\dev\ai-factory`); Node ≥ 22 (v24 present) |
| C-08 | English UI and artifacts in v1 (artifact language configurable Later) |
| C-09 | Supported browsers: latest two versions of Chrome, Edge, Firefox, Safari |
| A-01 | Users have rights to the repositories and documents they upload |
| A-02 | Provider list prices in 00 §3.6 are re-verified at seeding; routing must tolerate price changes |
| A-03 | Generated code quality depends on model capability. Gates, not prompts, guarantee delivery quality |

## 12. External dependencies

| Dependency | Used for | Risk | Mitigation |
|---|---|---|---|
| Anthropic API | Primary models (tiers per 00 §3.6), prompt caching, token counting | Outage, rate limits, price changes | Fallback chains, budgets, other adapters |
| OpenAI / Google Gemini / OpenAI-compatible (Ollama, vLLM, OpenRouter, Together, Groq) | Alternative and fallback models | Differing usage/caching semantics | Adapter conformance suite (06) |
| npm, PyPI, Packagist, NuGet, Maven Central | Dependency installs in sandboxes | Outages, malicious packages | Allowlist proxy, caching proxy (Later), lockfiles, audits |
| GitHub, GitLab, Bitbucket | Repository import / Git export | Auth, rate limits | User tokens, retries |
| OSV.dev | Vulnerability data for dependency reports | Availability | Cache results; mark report stale |
| Docker Engine, gVisor | Sandboxing | Escape vulnerabilities | Patch cadence, separate host |
| `stripe-mock` (and similar provider mocks) | Offline payment tests | Mock drift | Pin versions |
| SMTP provider | Invites, password resets | Deliverability | Console mailer in dev |
| Object storage (S3/R2/MinIO) | Uploads, exports, logs | Cost, availability | Lifecycle rules |

## 13. Risks

| ID | Risk | L | I | Mitigation |
|---|---|---|---|---|
| R-01 | Generated apps fail gates often (model variance) | H | H | Templates, contract-first APIs, bounded debug loop, nightly evals, playbook tuning |
| R-02 | LLM cost exceeds targets | M | H | Caching, retrieval, tier routing, budgets, SM-03/04 tracking |
| R-03 | Sandbox escape or abuse (crypto-mining, DoS) | L | Critical | gVisor, separate host, limits, egress proxy, quotas, monitoring |
| R-04 | Prompt injection via uploaded documents/repos | M | H | Untrusted delimiting, scanner, least-privilege tools, approvals |
| R-05 | Migration fidelity below target for real-world legacy code | H | H | Pairs scoped per release, equivalence gate, explicit limitations, incremental migration |
| R-06 | Scope creep from "any stack" expectations | H | M | Published matrix (§5.4), `best_effort` labelling |
| R-07 | Upstream CLI changes break playbook assumptions | M | M | Pinned skills SHA, playbook loader tests |
| R-08 | Preview complexity (HMR, multi-port, auth cookies) delays Beta | M | M | Basic preview in P4; separate domain; P7 parallel track |
| R-09 | Team capacity / estimate error | M | H | Vertical slice first; milestone go/no-go; cut Could items |
| R-10 | Workstation and OneDrive issues slow onboarding | H | L | P0 checklist; dev containers |
| R-11 | Name conflict with the upstream open-source "AI Factory" brand | M | M | Product-owner decision OQ-09 before external launch |
| R-12 | Licence issues in generated dependencies | L | M | Dependency licence listing in delivery report; flag copyleft |

## 14. Open questions (product-owner decisions)

| # | Question | Recommended default |
|---|---|---|
| OQ-01 | Hosting model for v1: internal multi-tenant for Techraq teams, or external SaaS? | Internal multi-tenant through Beta; external SaaS decision at M4 |
| OQ-02 | Primary LLM provider for MVP | Anthropic (tiers per 00 §3.6); other adapters enabled per org |
| OQ-03 | Who pays for LLM usage | BYO key per organization; platform-paid keys Later with billing |
| OQ-04 | Default execution mode | "Approve plan" for build and migrate; "Autonomous" for add-feature on generated projects |
| OQ-05 | Default project budget | USD 25 with `pause_for_approval` (00 §3.5) |
| OQ-06 | Data handling: may customer code and documents be sent to all configured providers? | Org-level provider allowlist; default = Anthropic only; providers' standard retention unless the org configures otherwise |
| OQ-07 | Ownership/licensing statement for generated code | Generated code is owned by the project owner; delivery report lists dependency licences |
| OQ-08 | Payment providers beyond Stripe | Stripe only in v1 |
| OQ-09 | External product name ("AI Factory" is also the upstream open-source CLI's name) | Use "AI Factory Platform" internally; confirm trademark/brand before public launch |
| OQ-10 | Contribute platform code upstream? | No; keep `platform/` private; optionally upstream generic fixes to skills |
| OQ-11 | When to add SSO | After Beta, driven by design-partner demand |
| OQ-12 | Product telemetry (usage analytics of the platform itself) | Opt-out per org; no customer code in telemetry |
| OQ-13 | Retention of workspaces after project deletion | 30 days soft delete, then purge |
| OQ-14 | Which migration pairs matter most to Techraq customers (may reorder M3/M4 pairs) | Keep §5.4 order unless sales input changes it before W12 |

## 15. Out of scope (v1)

Real-time collaborative editing; manual IDE-style editing (beyond read-only viewer, Later); mobile-native/desktop targets; automatic production deployments to customer clouds (configs only; `deployment_jobs` Later behind approval); marketplace and billing; multi-region; Kubernetes deployment of the platform (path documented in 12); Windows-only runtime execution; Figma API integration (Later); fine-tuning or hosting models; on-device/offline operation without any LLM provider.

---
**Related:** [00 Index](00_INDEX.md) · [01 Audit](01_EXISTING_SYSTEM_AUDIT.md) · [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [06 Models](06_AI_MODEL_STRATEGY.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [10 Roadmap](10_IMPLEMENTATION_ROADMAP.md) · [11 Testing](11_TESTING_STRATEGY.md) · [15 Migration](15_MIGRATION_ENGINE.md)
