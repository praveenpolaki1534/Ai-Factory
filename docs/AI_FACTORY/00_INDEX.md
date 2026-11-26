# AI Factory Platform — Documentation Index

> **"From Any Requirement to a Production-Ready Application."**
> **Status:** Development baseline v1.0 · **Last updated:** 2026-11-03 · **Applies to:** `platform/` (new) in the `ai-factory` repository

This folder is the complete product and engineering specification for turning the existing `ai-factory` CLI repository into the **AI Factory Platform**: a hosted, multi-agent software factory. It builds applications from prompts and documents, modernizes repositories, and migrates technology stacks. Every result runs in a sandbox and is checked before delivery.

The documents describe **what will be built and how**, grounded in an audit of what exists today. Nothing here claims functionality exists unless [01](01_EXISTING_SYSTEM_AUDIT.md) says so.

---

## 1. Reading order

| # | Document | Read it if you are… | Purpose |
|---|---|---|---|
| 00 | **Index** (this file) | everyone | Map, shared conventions, glossary |
| 01 | [Existing System Audit](01_EXISTING_SYSTEM_AUDIT.md) | everyone | What the repo contains today, what is reusable, gaps, risks |
| 02 | [Product Requirements (PRD)](02_PRODUCT_REQUIREMENTS.md) | product, design, all engineers | Vision, personas, scope, functional & non-functional requirements, acceptance |
| 03 | [System Architecture](03_SYSTEM_ARCHITECTURE.md) | all engineers | **Canonical** services, ADRs, domain vocabulary, flows, reuse map |
| 04 | [Agent Architecture](04_AGENT_ARCHITECTURE.md) | AI/agent engineers | 16 agent roles, playbooks, runtime loop, tools, communication |
| 05 | [Database Design](05_DATABASE_DESIGN.md) | backend engineers | Full PostgreSQL schema, indexes, tenancy, RLS, migrations |
| 06 | [AI Model Strategy](06_AI_MODEL_STRATEGY.md) | AI engineers, admins | Provider adapters, model registry, tiered routing, fallbacks, pricing |
| 07 | [Token Optimization](07_TOKEN_OPTIMIZATION.md) | AI engineers | Prompt caching, context building, budgets, patch editing, analytics |
| 08 | [Execution Engine](08_EXECUTION_ENGINE.md) | backend & platform engineers | Orchestrator, scheduling, retries, approvals, sandboxes, preview, stack adapters, gates |
| 09 | [Security Architecture](09_SECURITY_ARCHITECTURE.md) | everyone (mandatory) | Threat model, controls, sandbox hardening, secrets, RBAC, audit |
| 10 | [Implementation Roadmap](10_IMPLEMENTATION_ROADMAP.md) | PM, leads, everyone | Phases 0–10, epics, dependencies, exit criteria, timeline |
| 11 | [Testing Strategy](11_TESTING_STRATEGY.md) | QA, all engineers | Test pyramid, deterministic LLM replay, scenario suites, evals |
| 12 | [Deployment Architecture](12_DEPLOYMENT_ARCHITECTURE.md) | DevOps | Environments, Compose topology, config, observability, scaling, CI/CD |
| 13 | [API Specification](13_API_SPECIFICATION.md) | backend & frontend engineers | REST `/api/v1`, SSE events, WebSocket terminal, errors, pagination |
| 14 | [Project Context Management](14_PROJECT_CONTEXT_MANAGEMENT.md) | AI & backend engineers | Memory layers, `.ai-factory/` projection, code index, retrieval, resumability |
| 15 | [Migration Engine](15_MIGRATION_ENGINE.md) | AI & backend engineers | Application Model IR, stack mappings, equivalence testing, reports |
| 16 | [Frontend Parallel Development Plan](16_FRONTEND_PARALLEL_DEVELOPMENT.md) | frontend engineers, backend engineers shipping endpoints | Building the UI alongside the backend per phase: contract-first rules, capability gating, lanes, per-phase UI plan, contract drift log |
| 17 | [Extend Existing Application](17_EXTEND_EXISTING_APPLICATION.md) | product, AI & backend engineers, frontend engineers | Mode D: add features inside an imported application. Gap analysis, decisions, the baseline and extend rules, knowledge base, project-management integrations, phases E1–E5 |
| 18 | [Intelligent Transformation](18_INTELLIGENT_TRANSFORMATION.md) | product, AI & backend engineers, frontend engineers | Migrate, extended: reverse engineering, R&D, strategies, opportunities, roadmap, PRD and prototype in a reviewed dossier before the migration. Gap analysis, decisions, phases T0–T8 (proposed) |

## 2. One-paragraph architecture

A React SPA talks to a **FastAPI `api`** (REST + SSE). Long work runs in **`worker`** processes. They host a **deterministic orchestrator** (a task DAG persisted in PostgreSQL), a **multi-agent runtime** (16 specialized roles driven by playbooks derived from the existing `aif-*` skills), and an **LLM gateway** (provider adapters, tiered routing, prompt caching, budgets, a usage ledger). Code never runs in the control plane. It runs in **Docker/gVisor sandboxes** managed by **`sandbox-runner`**, and previews are served through **`preview-gateway`** on a separate domain. Each project workspace is a **git repository**, which gives checkpoints, diffs and rollback for free. **PostgreSQL (+pgvector)** is the only stateful service in v1. Generated projects carry a CLI-compatible **`.ai-factory/`** folder, so they can be continued in Claude Code or Codex.

## 3. Shared conventions (normative for all documents)

### 3.1 Requirement and scenario identifiers

| Prefix | Area | Prefix | Area |
|---|---|---|---|
| `FR-IAM-nn` | Auth, organizations, RBAC | `FR-LLM-nn` | Model registry & routing |
| `FR-PRJ-nn` | Projects, lifecycle, versions | `FR-TOK-nn` | Token optimization, budgets, cost analytics |
| `FR-DOC-nn` | Document ingestion & intelligence | `FR-MEM-nn` | Project memory & context |
| `FR-REQ-nn` | Requirements & traceability | `FR-EXE-nn` | Sandboxed execution |
| `FR-BLD-nn` | Mode A — build from scratch | `FR-PRV-nn` | Live preview |
| `FR-REPO-nn` | Repository import & intelligence | `FR-QG-nn` | Quality gates, testing, self-correction |
| `FR-MOD-nn` | Mode B — modernization & new features | `FR-SEC-nn` | Security features |
| `FR-MIG-nn` | Mode C — stack migration | `FR-UI-nn` | User interface |
| `FR-AGT-nn` | Agents & orchestration | `FR-DEL-nn` | Delivery, export, reports |
| `FR-PLG-nn` | Tools & plugins | `NFR-{PERF,SEC,REL,COST,SCAL,OBS,A11Y,MAINT}-nn` | Non-functional |
| `FR-EXT-nn` | Mode D — extend an existing application ([17](17_EXTEND_EXISTING_APPLICATION.md)) | `FR-TRN-nn` | Intelligent transformation ([18](18_INTELLIGENT_TRANSFORMATION.md)) |

- **Acceptance scenarios** (master prompt §25): `AS-01` … `AS-10`.
- **End-to-end test scenarios** (master prompt §21): `TS-A` … `TS-Q`.
- **ADRs:** `ADR-001` … `ADR-015`, defined in [03 §3](03_SYSTEM_ARCHITECTURE.md#3-architecture-decision-records-summary). New ADRs are appended there.

### 3.2 Phases, milestones and timeline

Phases follow the master prompt (1–10) plus a Phase 0 for setup. Order is dependency-aware. Two deliberate changes:
1. A **Sandbox MVP** (exec + logs + limits, no preview UI) is pulled from Phase 7 into **Phase 3**, because testing and debugging agents cannot work without real execution.
2. **Phase 7 runs in parallel** with Phases 5–6 on the platform/DevOps track, because it depends only on the Phase 3 sandbox MVP.

Team assumption: 6 engineers (2 backend/Python, 1 AI/agent, 1 frontend, 1 platform/DevOps+security, 1 QA/SDET) plus a part-time PM/designer, with AI-assisted development. Estimates are ±30%.

| Phase | Name | Weeks | Milestone at exit |
|---|---|---|---|
| P0 | Setup & engineering foundations | W1 | **M0** Dev environment & CI green |
| P1 | Foundation (auth, projects, uploads, workspace UI shell, provider config) | W2–W4 | — |
| P2 | AI Core (registry, router, budgets, caching, memory, adapters) | W4–W6 | — |
| P3 | Agent orchestration + **Sandbox MVP** | W7–W10 | **M1** Walking skeleton: prompt → tiny FastAPI app → test passes in sandbox |
| P4 | Build from scratch (prompt/PRD → full-stack app) | W11–W14 | **M2** MVP (internal alpha) |
| P5 | Repository intelligence | W13–W15 | — |
| P7 | Execution & live preview (full) — *parallel track* | W13–W16 | — |
| P6 | Modernization & migration | W16–W21 | **M3** Modernize/migrate alpha |
| P8 | Quality & security hardening | W19–W22 | — |
| P9 | Delivery (export, reports, versions, deploy configs) | W22–W24 | **M4** Beta (all AS-01…AS-10 demonstrable) |
| P10 | Optimization & scale | W25–W28 | **M5** GA candidate |

**Scope pulled forward for the MVP demo:** a *basic* preview (single service, no device frames) and a *basic* ZIP export (git archive + secret scan) ship in P4. P7 and P9 harden and complete them.

**Acceptance scenarios → milestone where each must be demonstrable**

| Scenario | First demonstrable | Complete |
|---|---|---|
| AS-01 e-commerce from prompt (React + FastAPI + PostgreSQL; payments against Stripe test mode / `stripe-mock`) | M2 (basic preview) | M4 |
| AS-02 PRD + 5 reference documents | M2 | M4 |
| AS-03 Laravel repository → analysis → FastAPI migration | M3 | M4 |
| AS-04 .NET (ASP.NET Core) → target stack | M4 | M5 |
| AS-05 Existing repository + new feature + regression | M3 | M4 |
| AS-06 Build failure → debugging agent fix → revalidation | M1 | M2 |
| AS-07 Interrupted project resumes from last checkpoint | M1 | M2 |
| AS-08 Budget reached → stop / request approval per policy | M1 | M2 |
| AS-09 Preview, inspect, download, export complete app | M2 (basic) | M4 |
| AS-10 Two concurrent projects fully isolated | M2 | M4 (after P8 security tests) |

**Test scenarios → phase in which they become required CI suites**

| TS | Phase | TS | Phase | TS | Phase |
|---|---|---|---|---|---|
| TS-A React+FastAPI from prompt | P4 | TS-G PHP → FastAPI | P6 | TS-M ZIP export | P4 basic, P9 full |
| TS-B Build from PRD | P4 | TS-H .NET → FastAPI | P6 (gating at M4) | TS-N Resume interrupted run | P3 |
| TS-C Multiple reference docs | P4 | TS-I DB migrations generated + executed | P4 | TS-O Model/token budgets | P2 unit, P3 run-level |
| TS-D Clone + analyze Git repo | P5 | TS-J Frontend tests generated + executed | P4 | TS-P Provider failure handling | P2 |
| TS-E Modernize existing app | P6 | TS-K Backend tests generated + executed | P3 basic, P4 | TS-Q Cross-project access prevention | P1 API, P3 workspaces/sandboxes, P8 pen-test |
| TS-F Add feature to existing app | P6 | TS-L Preview runs generated app | P7 (basic P4) | | |

### 3.3 Agent tool names (canonical)

Tools are namespaced. Roles receive allowlisted subsets (see 04, 09):
`fs.read`, `fs.list`, `fs.search`, `fs.write_new`, `fs.apply_patch`, `fs.move`, `fs.delete`, `git.diff`, `git.log`, `code.search_symbols`, `code.get_symbol`, `code.related`, `context.get_spec`, `context.get_architecture`, `context.get_decisions`, `exec.run`, `exec.start_service`, `exec.stop_service`, `exec.logs`, `http.request` (sandboxed app only), `db.query` (sandbox DB, read-only unless granted), `browser.check` (Playwright in sandbox), `web.research` (research role only, allowlisted domains), `doc.read_chunk`, `task.report`, `task.request_change`, `human.ask`.

### 3.4 Quality gate result v2 (canonical)

This extends the existing CLI `aif-gate-result` v1 ([docs/quality-gates.md](../quality-gates.md)). v1 payloads remain parseable.

```json
{
  "schema_version": 2,
  "gate_type": "unit_tests",
  "status": "fail",
  "blocking": true,
  "blockers": [
    { "id": "unit-1", "severity": "error", "file": "backend/app/orders.py", "line": 42,
      "summary": "test_create_order fails: 422 != 201", "evidence_ref": "log:run_9f2/exec_17#L120-L141" }
  ],
  "affected_files": ["backend/app/orders.py"],
  "evidence": { "command": ["pytest", "-q", "--junitxml=/tmp/r.xml"], "exit_code": 1,
                "duration_ms": 8423, "log_ref": "log:run_9f2/exec_17", "report_ref": "artifact:art_51c" },
  "metrics": { "tests_total": 48, "tests_failed": 1, "coverage_line_pct": 71.4 },
  "suggested_next": { "role": "debugging", "reason": "Single failing unit test with a clear assertion." }
}
```

`status` is computed **only** from evidence (exit codes, parsed reports). An LLM may write the `summary` text, never the `status`.

### 3.5 Default operational limits (admin-configurable)

| Setting | Default |
|---|---|
| Sandbox resources | 2 vCPU, 4 GiB RAM, 10 GiB disk quota, 512 PIDs |
| Command timeout | 15 min (install/build 20 min) |
| Sandbox max lifetime / preview idle timeout | 4 h / 30 min |
| Sandbox network | `none`; allowlisted egress proxy (package registries only) during install steps |
| Max attempts per task | 3 (first retry same tier, then one escalation to the next tier) |
| Max debug cycles per failing gate | 3 |
| Stagnation | Same error fingerprint on 2 consecutive attempts → stop retrying, mark `blocked` / `needs_human_input` |
| Max tool turns per agent attempt / attempt timeout | 40 / 45 min |
| Run max wall-clock | 8 h |
| Concurrency | 1 active run per project; 3 active runs and 10 live sandboxes per org; 4 parallel tasks per project, 8 per org |
| Upload & import limits | 50 MiB per document; ZIP 200 MiB compressed / 2 GiB uncompressed / 50k entries / 100:1 ratio; Git clone ≤ 1 GiB, ≤ 100k files (normative: 09 SC-24…SC-30) |
| Project AI budget | USD 25, policy `pause_for_approval`, warn at 80% |
| Per-task token cap (input + output, all attempts) | 400k tokens |
| Retry budget | ≤ 30% of the task budget |

### 3.6 Default model tiers (seed, verify before enabling)

| Tier | Seed model (Anthropic) | List price per MTok (in / out) | Use |
|---|---|---|---|
| `t1_light` | `claude-haiku-5-5` | $0.10 / $0.50 (prompts ≤ 100K tokens; $0.50 / $2.50 beyond) | Classification, metadata, summaries, file triage |
| `t2_balanced` | `claude-sonnet-5-5` | $2.00 / $10.00 | Most implementation, tests, docs, standard debugging |
| `t3_reasoning` | `claude-opus-5-5` | $4.00 / $20.00 | Architecture, hard migration, cross-service debugging, security review |
| *(optional, off by default)* | `claude-fable-5-1` | $10.00 / $50.00 | Exceptional cases only, admin opt-in |

Prices are Anthropic first-party list prices as published in the Claude API reference cached 2026-10-06. They must be **re-verified** against the provider's pricing page when seeding (`pricing_verified_at` is required). OpenAI, Gemini and OpenAI-compatible models are supported. Their prices are entered and verified by an admin; a model with unverified pricing is excluded from budget-enforced routing. Self-hosted (Ollama) models are recorded with `pricing_kind = self_hosted`, never "free". Details: [06](06_AI_MODEL_STRATEGY.md).

### 3.7 Platform ports (development)

`web` 5173 · `api` 8000 · `sandbox-runner` 8100 (internal only) · `preview-gateway` 8200 (`*.preview.localhost:8200`) · `postgres` 5432 · MinIO 9000/9001.

### 3.8 Document conventions

- Header block: Status · Owner · Last updated. Footer: Related links.
- Use the canonical enums from [03 §7.2](03_SYSTEM_ARCHITECTURE.md#72-canonical-enums) verbatim in code, DB and API.
- Tag features with their phase (`[P4]`) and release (`MVP` = M2, `Beta` = M4, `GA` = M5, `Later`).
- Keep these documents current: **any PR that changes architecture, schema, API or agent behaviour updates the relevant document in the same PR** (enforced by PR template checkbox).

## 4. Glossary

| Term | Meaning |
|---|---|
| **Run** (`execution_run`) | One orchestrated execution for a project (analyze, build, feature, migrate, …). |
| **Task** (`execution_task`) | A node in a run's DAG, owned by one agent role, with declared file ownership and gates. |
| **Agent execution** | One attempt of one role on one task; contains LLM calls and tool calls. |
| **Playbook** | The rendered instructions for a role, built from `aif-*` skills plus platform playbooks. |
| **Gate** | A deterministic check with evidence (command exit code, parsed report) producing a gate result v2. |
| **Checkpoint** | A git tag in the project workspace plus a `project_versions` row; restorable. |
| **Baseline** | The immutable first commit of imported user sources; never modified. |
| **Sandbox** | An isolated container (gVisor in production) where project code is installed, built, tested and run. |
| **Preview** | A proxied URL to a process running in a sandbox, viewable in the workspace. |
| **Application Model (AppModel)** | The technology-neutral intermediate representation of an application used by the migration engine. |
| **Unified spec** | The merged, de-duplicated, conflict-annotated requirement set produced from all project inputs. |
| **Lease** | A time-bound exclusive write claim on a set of workspace paths, held by a running task. |

---
**Start here:** [01 Audit](01_EXISTING_SYSTEM_AUDIT.md) → [02 PRD](02_PRODUCT_REQUIREMENTS.md) → [03 Architecture](03_SYSTEM_ARCHITECTURE.md) → [10 Roadmap](10_IMPLEMENTATION_ROADMAP.md)
