# 04 — Agent Architecture

> **Status:** Approved baseline for Phase 3 · **Owner:** AI/Agent Lead · **Last updated:** 2026-11-03
> **Depends on:** [03 System Architecture](03_SYSTEM_ARCHITECTURE.md) (canonical names) · [00 Index §3](00_INDEX.md#3-shared-conventions-normative-for-all-documents) (tools, gate result v2, limits, tiers)
> **Out of scope here:** model selection and provider details ([06](06_AI_MODEL_STRATEGY.md)), prompt caching and budgets ([07](07_TOKEN_OPTIMIZATION.md)), memory layers and retrieval ([14](14_PROJECT_CONTEXT_MANAGEMENT.md)), scheduling, gates and sandboxes ([08](08_EXECUTION_ENGINE.md)), security controls and RBAC ([09](09_SECURITY_ARCHITECTURE.md)), DB columns ([05](05_DATABASE_DESIGN.md)).

---

## 1. Purpose

This document defines **who does the work** inside a run. It covers the 16 agent roles, how their instructions (playbooks) are built from the existing `aif-*` skills, the runtime loop that drives one agent attempt, the tool gateway that constrains what an agent can touch, how agents exchange information, how the planner turns a specification into a task graph, and the output contracts that let code (not prose) decide what happens next.

## 2. Design principles

| # | Principle | Consequence |
|---|---|---|
| P1 | **The orchestrator is code, plus one LLM planning step.** It is not a giant agent. | Scheduling, retries, leases, budgets, gates and approvals live in `aifp.orchestrator` (08). The `orchestrator` role is used only to *produce and revise the task graph* and to triage blocked runs. |
| P2 | **Specialised roles with narrow contracts.** | Each role has one playbook, a tool allowlist, an output schema and must-pass gates. A role never decides its own success. |
| P3 | **Writer / judge separation.** This pattern comes from the CLI's `review-validator`, `loop-evaluator`/`loop-critic` and read-only sidecars. | Writer roles (`*_dev`, `database`, `uiux`, `integrator`, `migration`, `testing`, `debugging`, `devops`, `documentation`) cannot run the judging gates `code_review` or `security`. Judge roles (`code_review`, `security`) are read-only. |
| P4 | **Structured outputs only.** | Every attempt ends with a schema-validated `task.report` (or a structured-output response for tool-less roles). The orchestrator never parses free text. |
| P5 | **Least-privilege tools.** | Effective tools = role allowlist ∩ task grants ∩ mode policy. File writes require a lease covering the path (08 §A7). |
| P6 | **Evidence over claims.** | A report's `self_checks` must reference real `exec` records. Gate status is computed from evidence (00 §3.4), never from the agent's narrative. |
| P7 | **Shared state, not chat.** | Agents do not talk to each other. They read and write workspace files, `task_artifacts` and project memory, and send structured `request_change` / `human_question` messages through the orchestrator. |
| P8 | **Bounded everything.** | Max 40 tool turns per attempt, 3 attempts per task, 3 debug cycles per failing gate, stagnation detection, token caps (00 §3.5). |
| P9 | **Provider-neutral roles.** | A role declares a *tier*, an *effort* and *capabilities*. The router (06) maps them to a concrete `model_configurations` row. |

## 3. Runtime topology

```
                    ┌───────────────────────── worker process ─────────────────────────────┐
 job task_execute ─▶│ AgentRuntime(role, task, attempt)                                     │
                    │   ├─ PlaybookLoader ──▶ rendered L1 instructions (cached bytes)       │
                    │   ├─ ContextBuilder (14/07) ──▶ L2–L6 blocks + context manifest       │
                    │   ├─ ModelRouter (06) ──▶ model_configuration + effort                │
                    │   ├─ BudgetManager (07) ──▶ reserve / settle ──▶ model_usage, cost_records │
                    │   ├─ LLMProvider adapter (06) ──HTTPS──▶ provider                      │
                    │   └─ ToolGateway ──┬─▶ WorkspaceService (files, git, leases)           │
                    │                    ├─▶ IndexService / MemoryService (code.*, context.*)│
                    │                    ├─▶ SandboxClient ──HMAC──▶ sandbox-runner (exec.*, http.*, db.*, browser.*) │
                    │                    ├─▶ ResearchService (web.research, allowlisted)     │
                    │                    └─▶ Orchestrator inbox (task.report, task.request_change, human.ask) │
                    └───────────────────────────────────────────────────────────────────────┘
```

## 4. Role registry

### 4.1 Summary

`kind`: **planner** produces task graphs · **analyst** produces specifications/reports and writes no code · **writer** modifies the workspace · **judge** is read-only and produces gate findings.

| Role (`agent_role`) | Kind | Default tier · effort | Escalation (attempt 3) | Required capabilities | Primary outputs |
|---|---|---|---|---|---|
| `orchestrator` | planner | `t3_reasoning` · high | same tier · xhigh | structured_output | Task graph, re-plan diff, blocked-run triage |
| `requirements_analyst` | analyst | `t2_balanced` · medium | `t3_reasoning` · high | structured_output, long_context | Unified spec, user stories, acceptance criteria, ambiguity list, traceability skeleton |
| `research` | analyst | `t2_balanced` · medium | `t3_reasoning` · medium | tool_use | Research notes with sources, stack recommendation, compatibility findings |
| `architect` | analyst (+ docs writer) | `t3_reasoning` · high | same tier · xhigh | structured_output | Architecture spec, module map, API contracts, ADRs |
| `database` | writer | `t2_balanced` · high | `t3_reasoning` · high | tool_use | Schema design, ORM models, migrations, seeds, indexes |
| `uiux` | writer | `t2_balanced` · medium | `t3_reasoning` · medium | tool_use, vision | Design tokens, layout system, shared UI components, page skeletons |
| `frontend_dev` | writer | `t2_balanced` · medium | `t3_reasoning` · high | tool_use | Pages, state, API client integration, forms, frontend tests it owns |
| `backend_dev` | writer | `t2_balanced` · medium | `t3_reasoning` · high | tool_use | Endpoints, services, validation, auth, jobs, backend tests it owns |
| `integrator` | writer | `t2_balanced` · medium | `t3_reasoning` · high | tool_use | Shared-file edits, wiring, dependency changes, merge-conflict resolution |
| `migration` | writer | `t3_reasoning` · high | same tier · xhigh | tool_use, long_context | AppModel extraction, converted modules, mapping notes (see 15) |
| `testing` | writer (tests only) | `t2_balanced` · medium | `t3_reasoning` · medium | tool_use | Test plans, unit/API/integration/e2e/regression tests, test reports |
| `debugging` | writer (patches only) | `t2_balanced` · high | `t3_reasoning` · high | tool_use | Root-cause analysis, minimal fix, pre/post regression evidence |
| `code_review` | judge | `t2_balanced` · high | `t3_reasoning` · high | tool_use | Findings → `code_review` gate result v2 |
| `devops` | writer | `t2_balanced` · low | `t2_balanced` · medium | tool_use | Dockerfile(s), compose, CI workflow, env templates, deploy scripts |
| `documentation` | writer (docs only) | `t2_balanced` · low | `t2_balanced` · medium | tool_use | README, install/env/API/architecture/DB docs, migration report prose |
| `security` | judge | `t3_reasoning` · high | same tier · xhigh | tool_use | Findings → `security` gate result v2 (combined with scanner evidence) |

`t1_light` is not a default for any role. It serves **utility calls** made by platform code on a role's behalf: document classification, file triage, summaries, commit-message drafts, gate summary prose. Those calls are attributed to the calling `agent_execution` (or to `orchestrator` when system-initiated) with a `purpose` tag (06/07).

### 4.2 Tool allowlist matrix

Tool groups (00 §3.3):
- **R** read: `fs.read`, `fs.list`, `fs.search`, `git.diff`, `git.log`, `code.search_symbols`, `code.get_symbol`, `code.related`, `context.get_spec`, `context.get_architecture`, `context.get_decisions`, `doc.read_chunk`
- **W** write: `fs.write_new`, `fs.apply_patch`, `fs.move`, `fs.delete`
- **X** exec: `exec.run`, `exec.start_service`, `exec.stop_service`, `exec.logs`
- **P** probe: `http.request`, `db.query` (`browser.check` is granted by name, to `testing`,
  `debugging` and `uiux` only)
- **E** external: `web.research`
- **C** control: `task.report`, `task.request_change`, `human.ask`

| Role | R | W | X | P | E | C | Notes |
|---|---|---|---|---|---|---|---|
| `orchestrator` | ✓ (no `git.*`) | — | — | — | — | `task.report`, `human.ask` | Planner never touches files |
| `requirements_analyst` | ✓ | — | — | — | — | all | `doc.read_chunk` is its main tool |
| `research` | ✓ | — | — | — | `web.research` | `task.report`, `human.ask` | Only role with web access; allowlisted domains (09) |
| `architect` | ✓ | `fs.write_new`, `fs.apply_patch` on `docs/architecture/**`, `docs/adr/**` | — | — | — | all | Structured architecture goes in the report; the platform projects it to `.ai-factory/ARCHITECTURE.md` |
| `database` | ✓ | ✓ (leased) | ✓ | `db.query` | — | all | `db.query` is read-write only on the sandbox DB service |
| `uiux` | ✓ | ✓ (leased) | `exec.run`, `exec.logs` | `browser.check` | — | all | Looks at built screens with `browser.check`; its design review reports findings in the code review's shape |
| `frontend_dev` | ✓ | ✓ (leased) | ✓ | `http.request` | — | all | |
| `backend_dev` | ✓ | ✓ (leased) | ✓ | `http.request`, `db.query` | — | all | |
| `integrator` | ✓ | ✓ (shared files + leased) | ✓ | ✓ | — | all | Owns adapter-declared shared files (08 §E) |
| `migration` | ✓ | ✓ (leased) | ✓ | ✓ | — | all | Reads the source snapshot read-only; writes the target tree |
| `testing` | ✓ | ✓ test paths only | ✓ | ✓ | — | all | Cannot modify non-test source; requests changes instead |
| `debugging` | ✓ | `fs.apply_patch`, `fs.write_new` (granted paths) | ✓ | ✓ | — | all | Paths granted per debug task from gate blockers + `code.related` |
| `code_review` | ✓ | — | `exec.logs` | — | — | `task.report` | Read-only judge |
| `devops` | ✓ | ✓ on `Dockerfile*`, `docker-compose*.yml`, `.github/workflows/**`, `.env.example`, `deploy/**`, `Makefile` | `exec.run`, `exec.logs` | — | — | all | Never runs `docker`; image builds are platform jobs (08 §C4) |
| `documentation` | ✓ | ✓ on `README.md`, `docs/**`, `*.md` (non-`.ai-factory`) | `exec.run` (doc tooling) | — | — | all | |
| `security` | ✓ | — | `exec.run` (scanner commands only), `exec.logs` | `http.request` | — | `task.report` | Scanner command allowlist in 09 |

**Global path rules** apply to every role regardless of the matrix (§8.3). `.git/**`, `.ai-factory/**`, real `.env` files and key material are never writable by agents. `.ai-factory/` is written only by the platform's memory projection (14).

### 4.3 Playbook sources

Playbooks are rendered from pinned sources (§6). Section names refer to headings in the current `skills/` tree (revision `f91c705`).

| Role | CLI skill sources (sections) | Platform playbooks (new) |
|---|---|---|
| `orchestrator` | `aif-plan` → *Shared Steps: Step 2 Analyze Requirements*, *Step 3 Explore Codebase*, `references/TASK-FORMAT.md`; `aif-improve` → *Step 3 Deep Codebase Analysis*, *Step 4 Identify Improvements* (plan self-critique); `subagents/claude/agents/implement-coordinator.md` → *Execution algorithm* (implemented as code in 08, not prompted) | `roles/orchestrator.md` (task-graph schema, ownership rules, mode templates §14) |
| `requirements_analyst` | `aif-explore` → *The Stance*, *What You Might Do*, *Active Summary*; `aif-grounded` → *Steps 1–5* (classify, evidence and unknowns, verification, confidence gate, strict output) | `roles/requirements_analyst.md` (user-story and acceptance-criteria format, conflict taxonomy, traceability) |
| `research` | `aif-explore` → `references/ULTRA-RESEARCH-FORMAT.md`; `aif-reference` (knowledge-reference structure); `aif-grounded` (evidence gate) | `roles/research.md` (source citation format, licence/maintenance checks) |
| `architect` | `aif-architecture` → *Step 1 Recommend Architecture*, *Step 1.5 Codebase Alignment Check*, *Step 2* template sections (Overview, Decision Rationale, Folder Structure, Dependency Rules, Layer/Module Communication, Key Principles, Legacy vs New Code Policy), `references/architecture.md`; `docs/research.md` C4/ADR shapes | `roles/architect.md` (API contract format, module map schema) |
| `database` | `aif-best-practices` → *Naming Conventions*; `aif-build-automation` → *§2.6 Database & Migrations* | `roles/database.md` (normalisation, index rules, reversible migrations, seed data, destructive-change policy) |
| `uiux` | `aif-best-practices` → *Code Structure* | `roles/uiux.md` (design tokens, responsive breakpoints, WCAG 2.2 AA, component inventory, screenshot-to-layout procedure) |
| `frontend_dev` | `aif-implement` → `references/IMPLEMENT-TASK.md`, `IMPLEMENTATION-GUIDE.md`, `LOGGING-GUIDE.md`; `aif-best-practices` → *Code Structure*, *Error Handling*, *Testing Practices* | `roles/frontend_dev.md`, `stacks/{frontend_adapter}.md` |
| `backend_dev` | same as `frontend_dev` | `roles/backend_dev.md`, `stacks/{backend_adapter}.md` |
| `integrator` | `aif-implement` → `references/IMPLEMENT-TASK.md`; `aif-verify` → *Code and context consistency* | `roles/integrator.md` (shared-file protocol, conflict resolution, dependency changes) |
| `migration` | `aif-review` → `references/API-COMPATIBILITY.md` (contract comparison lens) | `roles/migration.md`, `migration/{source}-to-{target}.md` (mapping tables from 15) |
| `testing` | `aif-qa` → *Principles*, `references/TEST-PLAN.md`, `references/TEST-CASES.md`; `aif-qa-check` → *Step 3 Agent Mode*; `aif-best-practices` → *Testing Practices* | `roles/testing.md`, `stacks/{adapter}.testing.md` (framework conventions per stack) |
| `debugging` | `aif-fix` → *Canonical Regression-First Policy*, `references/FIX-INVESTIGATION.md`, `FIX-IMPLEMENTATION.md`, `FIX-LOGGING.md` | `roles/debugging.md` (gate-result-driven triage) |
| `code_review` | `aif-review` → *Finding stage*, *Findings taxonomy and the validation boundary*, *Confidence markers*, *Review Checklist*, `references/SEVERITY.md`, `VALIDATOR.md`, `API-COMPATIBILITY.md`, `COUPLING-REVIEW.md`; `aif-best-practices` → *Code Review Checklist*; `aif-verify` → `references/VERIFY-AUDIT.md`, `VERIFY-CONSISTENCY.md`; `aif-rules-check` (rules lens) | `roles/code_review.md` |
| `devops` | `aif-dockerize` → *Step 2 Deep Project Analysis*, `references/BEST-PRACTICES.md`, `SECURITY-CHECKLIST.md`, `COMPOSE-PATTERNS.md`, `templates/*.sh`; `aif-ci` → *Step 2*, *Step 3*, `references/BEST-PRACTICES.md`, `TOOL-COMMANDS.md`, `SERVICE-CONTAINERS.md`; `aif-build-automation` → *Step 2* | `roles/devops.md` |
| `documentation` | `aif-docs` → *Core Principles*, *Step 2 (State A): Generate from Scratch*, `references/REVIEW-CHECKLISTS.md` | `roles/documentation.md` |
| `security` | `aif-security-checklist` → *Quick Reference*, *Critical: Pre-Deployment Checklist*, *Authentication & Sessions*, *Injection Prevention* and later OWASP sections, `references/AUTH-PATTERNS.md`, `PROMPT-INJECTION.md`, `RACE-CONDITIONS.md` | `roles/security.md` (finding severity mapping to gate v2) |

All roles also receive `common/platform-rules.md`: tool semantics, the report contract, the evidence rule and the non-interactive rule.

### 4.4 Role cards

Each card lists **inputs**, **outputs** (`task_artifacts.type`), **default owned paths** (the planner may narrow them, never widen beyond policy) and **must-pass gates** for the role's own tasks. Gate semantics are defined in 08 Part B.

**`orchestrator` (planner)** [P3]
- Inputs: unified spec (`requirements_spec`), `architecture_spec`, `db_design`, stack adapter capabilities, mode template (§14), remaining budget.
- Outputs: `task_graph` (§10), `replan_diff`, `triage_report` for blocked runs.
- Owned paths: none. Gates: code-level plan validation (§8.3) is mandatory.

**`requirements_analyst`** [P3, P4]
- Inputs: `document_chunks` via `doc.read_chunk`, the user prompt, existing-repo feature inventory (Mode B/C).
- Outputs: `requirements_spec` (§11.1), the `ambiguity_list`, and `human_question` messages for blocking ambiguities.
- Owned paths: none (requirements persist to `project_requirements`). Gates: schema-valid; every `must` requirement has ≥ 1 testable acceptance criterion.

**`research`** [P3]
- Inputs: a research question from the planner or architect.
- Outputs: `research_notes` (claims with source URLs, retrieved-at timestamps and confidence).
- Owned paths: none. Gates: every recommendation cites ≥ 1 source, or is marked `unverified`.

**`architect`** [P3, P4]
- Inputs: `requirements_spec`, research notes, stack preferences, the existing-architecture report (B/C).
- Outputs: `architecture_spec` (§11.2), ADR files.
- Owned paths: `docs/architecture/**`, `docs/adr/**`. Gates: schema-valid; every module maps to ≥ 1 requirement; API contracts are OpenAPI 3.1-valid.

**`database`** [P4]
- Inputs: `architecture_spec.data_model`, adapter ORM conventions.
- Outputs: `db_design` (§11.3), ORM models, migrations, seeds.
- Owned paths: adapter-declared model and migration directories (e.g. `backend/app/models/**`, `backend/migrations/**`, `backend/app/seeds/**`). Gates: `compile`, `db_migration`.

**`uiux`** [P4]
- Inputs: UI requirements, uploaded screenshots/images (vision), exported Figma frames, `architecture_spec.frontend`.
- Outputs: design tokens, layout shell, shared components, `ui_inventory`.
- Owned paths: `frontend/src/styles/**`, `frontend/src/components/ui/**`, `frontend/src/layouts/**`. Gates: `install`, `compile`, `build`.

**`frontend_dev`** [P4]
- Inputs: module spec, API contract, design tokens and component inventory, generated API client types.
- Outputs: pages, hooks/state, forms, its unit tests, `task_report`.
- Owned paths: `frontend/src/features/<module>/**`, `frontend/src/pages/<module>/**`. Gates: `compile`, `unit_tests` (own scope), `frontend_start`.

**`backend_dev`** [P4]
- Inputs: module spec, API contract, `db_design`, auth design.
- Outputs: routers/handlers, services, schemas, validation, its unit/API tests.
- Owned paths: `backend/app/<module>/**`, `backend/tests/<module>/**` (own tests). Gates: `compile`, `unit_tests`, `api_tests` (own scope), `backend_start`.

**`integrator`** [P3, P4]
- Inputs: merged run-branch head, `task.request_change` queue, failing integration gates, merge conflicts.
- Outputs: wiring edits, dependency changes, conflict resolutions, `integration_report`.
- Owned paths: adapter `shared_files()` (e.g. `package.json`, lockfiles, `pyproject.toml`, `backend/app/main.py`, `frontend/src/App.tsx` routes, `docker-compose.yml`, `.env.example`) plus explicitly granted paths. Gates: `install`, `compile`, `backend_start`, `frontend_start`, `integration_tests`.

**`migration`** [P6]
- Inputs: AppModel IR slice, source files (read-only snapshot), mapping playbook, target scaffold.
- Outputs: converted module, `mapping_notes` (unmapped constructs, limitations), `equivalence_hints`.
- Owned paths: target module directories. Gates: `compile`, `unit_tests`, `equivalence` (module scope). Details in 15.

**`testing`** [P3 basic, P4]
- Inputs: acceptance criteria, API contract, module code, existing tests (B/C), baseline results.
- Outputs: test files, `test_plan`, `test_report` (§11.7).
- Owned paths: adapter test directories (`backend/tests/**`, `frontend/src/**/*.test.ts(x)`, `e2e/**`). Gates: the test gates it targets must have **executed** (≥ 1 test collected). A failing test that reveals a product bug is a valid outcome: it is reported as a finding, not "fixed" by weakening the test.

**`debugging`** [P3]
- Inputs: gate result v2 (blockers, `evidence_ref`s), log excerpts, `code.related` neighbourhood, last diff, error fingerprint history.
- Outputs: minimal patch, `debug_report` with `pre_fix_exec_ref` (reproduces the failure) and `post_fix_exec_ref` (the same check passes), following the **Canonical Regression-First Policy** from `aif-fix`.
- Owned paths: granted per debug task. Gates: the originally failing gate, then `regression_tests`. Since P3 slice 25, the grants are the files the failing gate names plus their import and test neighbours (08 §B5 status).

**`code_review`** [P3 basic, P8]
- Inputs: diff of the task or checkpoint (`git.diff`), architecture and rules, test results.
- Outputs: `review_findings` → `code_review` gate result v2 (§11.5). Only `error` findings with `confidence: high`, or `medium` findings confirmed by a validation pass, are blocking (the `aif-review` validation boundary).
- Owned paths: none.

**`devops`** [P4 basic, P9]
- Inputs: architecture, adapter profiles, ports, env vars.
- Outputs: Dockerfiles, compose file, CI workflow, `.env.example`, deploy scripts.
- Owned paths: see the matrix. Gates: `build`, `runtime` (production-mode start in a sandbox), plus a Dockerfile lint (hadolint, warn).

**`documentation`** [P4 basic, P9]
- Inputs: architecture, API (OpenAPI generated by the adapter), env templates, gate results, migration report data.
- Outputs: README, `docs/*.md`.
- Owned paths: docs only. Gates: markdown link check (`warn`, non-blocking).

**`security`** [P4 basic, P8]
- Inputs: diff or full tree, dependency manifests, scanner outputs (dependency audit, secret scan, SAST, run by the gate runner, 08 §B2), auth design.
- Outputs: `security_findings` → merged into the `security` gate result v2.
- Owned paths: none.

## 5. Agent definitions

### 5.1 Storage and versioning

- Source of truth: `platform/playbooks/agents/<role>.yaml` in git, reviewed like code.
- On deploy, a seed step upserts each definition into `agent_definitions` as an **immutable** row keyed by `(role, version)` with `content_sha256`. A changed file without a version bump fails CI.
- A run **pins** the definition version of every role when it is created (stored in the run snapshot). Upgrades never change behaviour mid-run.
- Org-level overrides (custom playbook additions, tighter tool sets) are `[P10]`, layered as `org_id`-scoped rows that may only *narrow* tools and *add* instructions.

### 5.2 Definition schema (example)

```yaml
# platform/playbooks/agents/backend_dev.yaml
role: backend_dev
version: 3
display_name: Backend Developer
kind: writer                         # planner | analyst | writer | judge
model:
  default_tier: t2_balanced
  default_effort: medium             # low | medium | high | xhigh | max (provider mapping in 06)
  escalation: { tier: t3_reasoning, effort: high }   # used on attempt 3 only (00 §3.5)
  required_capabilities: [tool_use, structured_output]
  optional_capabilities: [vision]
playbook:
  max_tokens: 6000                   # hard cap for rendered L1 (§6)
  sources:
    - { skill: aif-implement,      include: ["references/IMPLEMENT-TASK.md", "references/IMPLEMENTATION-GUIDE.md", "references/LOGGING-GUIDE.md"] }
    - { skill: aif-best-practices, include: ["Code Structure", "Error Handling", "Testing Practices"], priority: optional }
    - { platform: roles/backend_dev.md }
    - { platform: "stacks/{backend_adapter}.md" }      # resolved per stack; still project-agnostic
    - { platform: common/platform-rules.md }
tools:
  allow: [fs.read, fs.list, fs.search, git.diff, git.log, code.search_symbols, code.get_symbol, code.related,
          context.get_spec, context.get_architecture, context.get_decisions,
          fs.write_new, fs.apply_patch, fs.move, fs.delete,
          exec.run, exec.start_service, exec.stop_service, exec.logs,
          http.request, db.query, task.report, task.request_change, human.ask]
  overrides:
    fs.delete: { max_calls: 10 }
    db.query:  { mode: read_write_sandbox_only }
output_schema: schemas/task_report/backend_dev.v1.json
limits:
  max_tool_turns: 40
  max_output_tokens_per_call: 16000
  max_tool_calls: 200
  max_exec_calls: 30
default_owned_paths: ["backend/app/{module}/**", "backend/tests/{module}/**"]
must_pass_gates: [compile, unit_tests, api_tests, backend_start]
```

## 6. PlaybookLoader

### 6.1 Pipeline

```
manifest.yaml (pinned skills commit + file sha256)
   │
   ├─ resolve sources for (role, definition.version, task_type, adapter keys)
   ├─ parse Markdown → heading tree (ATX headings; fenced code blocks preserved)
   ├─ select sections (include list; "file.md" = whole reference file; "Heading" = subtree)
   ├─ apply rewrite/strip rules (§6.2)
   ├─ render platform template variables (§6.3) — role/stack-level only
   ├─ prepend common/platform-rules.md, append output-contract excerpt
   ├─ count tokens (provider counter when available; else heuristic, 07)
   ├─ enforce budget: drop `priority: optional` sources lowest-first; mandatory overflow ⇒ CI failure
   └─ emit RenderedPlaybook{bytes, sha256, token_count, sources[]} → cached by key
```

Cache key: `(role, definition_version, manifest_sha256, task_type, adapter_keys)`. Rendering is **deterministic**: the same key always yields byte-identical output. This is a prerequisite for provider prompt caching (07). A golden-snapshot test renders every role/stack combination in CI.

### 6.2 Rewrite and strip rules

The CLI skills target interactive host agents. The loader converts them into **non-interactive, delegated** semantics, equivalent to the CLI's `HANDOFF_MODE=1` behaviour: return blockers instead of asking mid-flow.

| Pattern in skill text | Treatment |
|---|---|
| `## Runtime-aware questions` sections, `AskUserQuestion`, "ask the user" steps | Replaced by: "If a decision is genuinely blocking, call `human.ask` with options; otherwise choose the documented default and record it in `task.report.decisions`." |
| `## Shared project skill-context`, `Step 0: Load Config`, reading `.ai-factory/config.yaml` / `DESCRIPTION.md` | Removed. The platform supplies this context as layers L2–L4 (14). |
| `TaskCreate`, `TaskList`, plan checkbox editing, `HANDOFF_MODE` detection blocks | Removed (the orchestrator owns task state). |
| Git branch/worktree creation, `git commit`, `git push`, `/aif-commit` invocation | Removed (WorkspaceService commits; 08 §A15). |
| `allowed-tools:` frontmatter, `Bash(...)`, `Read/Edit/Glob/Grep` tool names | Mapped to canonical names in a glossary appended once: Read→`fs.read`, Grep→`fs.search`, Glob→`fs.list`, Edit→`fs.apply_patch`, Write→`fs.write_new`, Bash→`exec.run`. |
| `{{skills_dir}}`, `{{config_dir}}` and other CLI template variables | Rendered to neutral text ("platform-provided") or removed with their sentence. |
| Cross-skill invocations (`/aif-verify`, `/aif-docs`, …) | Rewritten to "the platform runs gate X after your report" or removed. |
| Logging requirements (`aif-implement` LOGGING-GUIDE) | Kept: generated code must have configurable logging. |

Rules live in `platform/playbooks/rewrite_rules.yaml` and are unit-tested against fixture skill files.

### 6.3 Template variables

Allowed in L1: `{role}`, `{task_type}`, `{frontend_adapter}`, `{backend_adapter}`, `{db_adapter}`, `{language}`, `{mode}`. **Project-specific values (names, paths, requirements) are forbidden in L1.** They belong in L2+ so that the L1 prefix stays identical across projects and cacheable (07).

### 6.4 Provenance

- `platform/playbooks/manifest.yaml` records `skills_commit` (currently `f91c705`) and the sha256 of every referenced source file. CI recomputes the hashes and fails on drift. Upgrading skills means bumping the commit, re-rendering the goldens and bumping the affected definition versions.
- Every `agent_execution` stores `playbook_sha256`, `manifest_version` and `definition_version`. This is the platform equivalent of the CLI's instruction manifest: the exact instructions behind any output can be reproduced.

### 6.5 Organization playbooks (FR-PLG-05, P10 slice 3)

An organization may add its own instructions for a role: its conventions, or its review checklist (`/orgs/{id}/playbooks`, 13 §2.2a; `aifp/agents/org_playbooks.py`). They are untrusted input that would become instructions, so:

- **Each version is scanned when written,** with the platform's injection scanner (09 SC-38) in strict mode: an example in a code block is not excused. A critical finding makes the version `blocked`, and it can never be activated.
- **A person activates a version** (`org:manage_settings`), acknowledging any warnings. This retires the version that was active for the same `(role, name)`.
- **The role's agents in that organization** get each active version as an L2 context item after the L1 playbook. The item says the platform rules take precedence. L1 stays the same bytes for every organization, so its cache prefix is still shared, and the context builder keeps the item within L2's budget or records the drop.
- **Versions are never edited.** A change is a new version, scanned again.
- **The planner and run triage** (the `orchestrator` role, P10 slice 11) get the organization's `orchestrator` playbooks the same way, as L2 items after their L1 playbook (`org_playbooks.context_items`).
- **The `claude_session` runtime** builds its system prompt from the same context items, so it gets them too.
- **Not yet:** per-project playbooks.

## 7. Agent runtime loop

### 7.1 Types

```python
@dataclass(frozen=True)
class AttemptContext:
    agent_execution_id: UUID
    task_id: UUID
    run_id: UUID
    project_id: UUID
    org_id: UUID
    role: AgentRole
    attempt_no: int                    # 1..3
    worktree: PurePosixPath            # task attempt worktree (08 §A15)
    granted_paths: tuple[str, ...]     # lease globs
    failure_digest: FailureDigest | None   # from previous attempt (08 §A8)

class AttemptOutcome(StrEnum):
    reported = "reported"              # valid task.report received (its status may still be blocked/partial)
    needs_human_input = "needs_human_input"
    failed = "failed"
    cancelled = "cancelled"
    budget_denied = "budget_denied"

@dataclass
class AttemptResult:
    outcome: AttemptOutcome
    report: TaskReport | None
    error_class: AgentErrorClass | None   # §10
    error_fingerprint: str | None
    tool_turns: int
```

### 7.2 Loop

```python
async def run_attempt(ctx: AttemptContext) -> AttemptResult:
    definition = registry.pinned(ctx.run_id, ctx.role)
    playbook   = playbooks.render(definition, task_type_of(ctx.task_id), adapters_of(ctx.project_id))
    tools      = gateway.effective_tools(definition, ctx)            # allowlist ∩ grants ∩ mode policy
    prompt     = await context_builder.build(ctx, playbook, tools)   # 14 (layers) + 07 (budgeting, cache breakpoints)
    messages   = prompt.initial_messages                             # append-only from here on
    turns = nudges = 0

    while True:
        if await cancellation.requested(ctx):                         # cooperative check (08 §A10)
            return AttemptResult(AttemptOutcome.cancelled, None, None, None, turns)

        route = router.select(definition, ctx, prompt.estimated_input_tokens)       # 06
        resv  = await budget.reserve(ctx, route, prompt.estimated_input_tokens, route.max_output_tokens)  # 07
        if not resv.granted:
            return AttemptResult(AttemptOutcome.budget_denied, None, AgentErrorClass.budget_denied, None, turns)

        resp = await llm.stream(route, system=prompt.system_blocks, tools=tools.wire_specs, messages=messages)
        await budget.settle(resv, resp.usage, resp.meta)                # writes model_usage + cost_records
        await store.append_message(ctx, "assistant", resp)              # agent_messages

        match resp.stop_reason:
            case "refusal":            # adapter already attempted configured fallbacks (06)
                return fail(ctx, AgentErrorClass.provider_refusal, turns)
            case "max_tokens" if not resp.tool_calls:
                if nudges >= 1:
                    return fail(ctx, AgentErrorClass.output_truncated, turns)
                nudges += 1
                messages.append(user_text("Your output was cut off. Continue concisely; submit with task.report."))
                continue

        if not resp.tool_calls:
            nudges += 1
            if nudges > 2:
                return fail(ctx, AgentErrorClass.no_report, turns)
            messages.append(user_text("Submit your result by calling task.report."))
            continue

        results = await gateway.execute(ctx, resp.tool_calls)           # §8; parallel-safe reads run concurrently
        await store.append_tool_results(ctx, results)

        if results.report is not None:                                  # validated task.report
            return AttemptResult(AttemptOutcome.reported, results.report, None, None, turns)
        if results.human_question is not None:
            return AttemptResult(AttemptOutcome.needs_human_input, None, None, None, turns)

        messages.append(results.as_single_user_message())               # ALL tool_results in ONE message
        turns += 1
        if turns >= definition.limits.max_tool_turns:
            return fail(ctx, AgentErrorClass.turn_limit, turns)
        if stagnation.in_attempt(results):                               # same failing exec fingerprint ×3 within attempt
            return fail(ctx, AgentErrorClass.stagnation, turns)
        messages = await context_builder.maybe_compact(ctx, messages)   # 07: tool-result clearing, append-only safe
```

### 7.3 Stop conditions

| Condition | Outcome | Counted as attempt failure? |
|---|---|---|
| Valid `task.report` submitted | `reported` | No (the report status and gates decide) |
| `human.ask` called | `needs_human_input`; task → `waiting` | No |
| 40 tool turns reached | `failed` / `turn_limit` | Yes |
| 2 consecutive turns without tool calls after nudges | `failed` / `no_report` | Yes |
| Budget reservation denied | `budget_denied`; budget policy applies (07, 08 §A12) | No |
| Cancellation requested | `cancelled` | No |
| In-attempt stagnation (same failing command fingerprint three times) | `failed` / `stagnation` | Yes |
| Third identical tool call with no write in between (07 §7.7) | `failed` / `repetition` | Yes |
| Eight tool turns without a write or a new result (07 §7.7) | `failed` / `no_progress` | Yes |
| Attempt wall clock of 45 min (08 §A9) | `failed` / `attempt_timeout` | Yes |
| The task's total of 2 h across attempts runs out first (08 §A9) | `failed` / `task_timeout`; the task fails | Yes (terminal) |
| The run's model-call limit (07 §7.7) | `cancelled`; the run is `paused` with `call_limit` | No |
| The role's tokens for the run (07 §7.2 `max_tokens_per_agent_role`) | `cancelled`; the run is `paused` with `role_token_limit` | No |
| Provider refusal after fallbacks | `failed` / `provider_refusal` | Yes |

### 7.4 Structured completion

- `task.report` is a **strict** tool (`strict: true`, `additionalProperties: false`) whose input schema is the role's output schema (§11).
- **Forced tool choice is not available** on `claude-opus-5-5`, `claude-sonnet-5-5` or `claude-fable-5-1` (a request with `tool_choice` `any`/`tool` returns HTTP 400). The runtime therefore uses `tool_choice: auto`, a final instruction in L1 ("You MUST finish by calling task.report"), and the nudge loop above. Adapters for providers that support forced choice may use it (06).
- Tool-less roles (`orchestrator`, and `requirements_analyst` in single-shot mode) use **provider structured output** instead: `output_config.format` with a JSON schema on Anthropic, and the JSON-schema `response_format` on OpenAI-compatible providers (06).
- A report that fails schema validation is returned to the model once as an `is_error` tool result with the validator messages. A second failure ends the attempt with `output_invalid`.

### 7.5 Common report envelope

```json
{
  "$id": "schemas/task_report/common.v1.json",
  "type": "object", "additionalProperties": false,
  "required": ["status", "summary", "changed_files", "requirements", "self_checks", "decisions", "blockers", "role_payload"],
  "properties": {
    "status":        { "enum": ["completed", "partial", "blocked", "needs_human_input", "failed"] },
    "summary":       { "type": "string", "maxLength": 2000 },
    "changed_files": { "type": "array", "items": { "type": "string" }, "maxItems": 500 },
    "requirements":  { "type": "array", "items": { "type": "object", "additionalProperties": false,
                       "required": ["key", "impl_status", "evidence"],
                       "properties": { "key": { "type": "string", "pattern": "^REQ-[0-9]{3,5}$" },
                                       "impl_status": { "enum": ["implemented", "partial", "not_implemented", "blocked", "needs_human_input"] },
                                       "evidence": { "type": "string", "maxLength": 500 } } } },
    "self_checks":   { "type": "array", "items": { "type": "object", "additionalProperties": false,
                       "required": ["exec_ref", "purpose"],
                       "properties": { "exec_ref": { "type": "string" }, "purpose": { "type": "string" } } } },
    "decisions":     { "type": "array", "items": { "type": "object", "additionalProperties": false,
                       "required": ["title", "choice", "rationale"],
                       "properties": { "title": {"type":"string"}, "choice": {"type":"string"}, "rationale": {"type":"string"} } } },
    "blockers":      { "type": "array", "items": { "type": "string" } },
    "follow_ups":    { "type": "array", "items": { "type": "string" } },
    "deps_requested":{ "type": "array", "items": { "type": "object", "additionalProperties": false,
                       "required": ["ecosystem", "name", "version_spec", "dev"],
                       "properties": { "ecosystem": {"enum": ["npm","pypi","composer","nuget","maven"]},
                                       "name": {"type":"string"}, "version_spec": {"type":"string"}, "dev": {"type":"boolean"} } } },
    "learnings":     { "type": "array", "items": { "type": "string", "maxLength": 300 }, "maxItems": 5 },
    "role_payload":  { "type": "object" }
  }
}
```

`learnings` feeds the role's `agent_note` memory (14 §9.2). It was added in P3 slice 8; the field is optional.

Validation beyond the schema (performed by code):
- every `self_checks[].exec_ref` must exist in `sandbox_execs` for **this** agent execution. The `exit_code` is read from the record, never from the report;
- `changed_files` must equal the worktree diff (otherwise the report is rejected with the actual list);
- `requirements[].key` must exist in the project's `project_requirements`;
- `impl_status: implemented` is provisional until the gates and `requirements_coverage` confirm it (08 §B4).

### 7.6 Implementation status (P3 slice 3)

**Done:**
- **Definitions.** `platform/playbooks/agents.yaml` holds all 16 definitions in one file rather than one file per role. Tools come from the §4.2 groups (`@read`, `@write`, `@exec`, `@probe`, `@control`), and `write_scope` narrows where a role may write: architect, testing, devops and documentation.
  - `aifp/agents/definitions.py` seeds them as immutable `agent_definitions` rows through `python -m aifp.manage seed`. The executor also seeds when it finds them missing.
- **Playbooks.** `platform/playbooks/common/platform-rules.md` and `roles/<role>.md` are the platform playbooks.
  - `aifp/agents/playbooks.py` (`PlaybookLoader`) selects the manifest's sections, including headings nested inside another selected section. It refuses sources whose hashes have drifted, applies the §6.2 rewrites (interactive prompts are replaced inside code fences too), adds the tool glossary, and renders deterministically.
  - **Budget.** It keeps the 6,000-token budget: sources are kept in priority order while they fit, and the rendered `sources` list says which were included. Every role currently renders between about 1,200 and 5,900 tokens. The two judges are the exception (G-08, `ROLE_L1_BUDGETS` in `aifp/agents/playbooks.py`): at 6,000 tokens `code_review` lost five of its nine sources and `security` one, so they render within 18,000 and 9,000 tokens (about 16,400 and 6,300 today) and a test fails when a reviewer's source is dropped. The context builder takes the role's budget as its L1 ceiling.
- **Runtime.** `aifp/agents/runtime.py` runs the §7.2 loop and the §7.3 stop conditions. The report envelope (§7.5) is the `task.report` input.
  - `changed_files` must equal the worktree diff. A mismatch or an invalid report is returned once (and recorded in the transcript), and a second failure is `output_invalid`.
  - Budget denials and provider failures end the attempt as infrastructure outcomes, which are not counted.
- **Persistence.** `aifp/agents/store.py` persists the transcript per turn, plus the tool audit and the `agent.step` and `agent.tool_call` events.

**Not yet:**
- golden snapshot files and per-stack (`stacks/*.md`) sources;
- per-role payload schemas (§11) — `role_payload` is a free object for now;
- the `self_checks` and requirement-key checks (they need sandbox execs and requirements);
- in-attempt stagnation (added in P3 slice 15 with the other loop guards: `repetition`, `no_progress` and `attempt_timeout`, 07 §7.7a);
- history compaction (07 §5.7);
- continuation attempts.

## 8. ToolGateway

### 8.1 Tool specification

```python
@dataclass(frozen=True)
class ToolSpec:
    name: str                  # canonical, e.g. "fs.apply_patch"
    wire_name: str             # provider-safe: dots → "__", e.g. "fs__apply_patch" (tool names must match ^[a-zA-Z0-9_-]{1,64}$)
    description: str           # stable text; part of the cached prefix
    input_schema: dict         # JSON Schema, additionalProperties: false, strict-compatible
    side_effect: Literal["read", "write", "exec", "probe", "external", "control"]
    permission: str            # e.g. "workspace.read", "workspace.write", "sandbox.exec", "web.research"
    requires_lease: bool
    parallel_safe: bool        # read/probe tools only
    timeout_s: int
    max_result_bytes: int      # truncation threshold (§8.4)
    backend: Literal["workspace", "index", "memory", "sandbox", "research", "orchestrator"]
```

The tool list sent to the model is **sorted by canonical name** and rendered deterministically, which keeps the cached prefix stable (07).

### 8.2 Enforcement pipeline (every call)

1. **Authorisation:** the name is in the effective tool set (role allowlist ∩ task grants ∩ mode policy). Otherwise return `is_error: permission_denied`.
2. **Schema validation** of the input. Failures return `is_error` with the validator message; the model may retry within the attempt.
3. **Semantic validation:** the path policy (§8.3), the command policy (09 §tool security), `http.request` targets restricted to the sandbox network's service aliases, `db.query` statement class checks.
4. **Lease check** for `write` tools: every target path is covered by a lease held by this task (08 §A7). Otherwise return `is_error: lease_conflict {owner_task_id, owner_role}` and suggest `task.request_change`.
5. **Rate and size limits** (§8.5).
6. **Execute** via the backend. Reads, probes and memory/index lookups in the same turn run concurrently. Writes and execs run serially in call order.
7. **Truncate and point** (§8.4).
8. **Audit:** an `agent_messages` row of type `tool_call` / `tool_result` (input, result excerpt, duration, outcome), plus an `agent.tool_call` run event.
9. **Metrics:** counters by tool, role and outcome.

### 8.3 Path policy

- Paths are **workspace-relative POSIX** strings. Absolute paths, drive letters, `..` segments, NUL and control characters, and paths longer than 1,024 bytes are rejected.
- Resolution: `realpath(worktree / path)` must stay inside `realpath(worktree)`. Symlinks resolving outside are rejected, and `fs.write_new` refuses to write through a symlink.
- Never writable by agents: `.git/**`, `.ai-factory/**`, `.env`, `.env.*` (except `.env.example`), `**/*.pem`, `**/*.key`, `**/id_rsa*`, and the baseline snapshot directory (Mode B/C source mirror).
- `fs.read` of binary files returns metadata only; images go through `doc.read_chunk` or vision context assembly (14).
- `fs.write_new` fails if the file exists; existing files change only through `fs.apply_patch`. The patch format and validation are owned by 07 (§patch-based editing). The gateway applies patches atomically, per file.
- Limits: a single written file ≤ 512 KiB; binary writes are not allowed in v1.

### 8.4 Result truncation

| Tool | Default `max_result_bytes` | Truncation behaviour |
|---|---|---|
| `fs.read` | 32 KiB (or a line range) | Returns `{content, total_lines, next_range}`; the model must request ranges |
| `fs.search` | 16 KiB / 200 matches | Top matches by path proximity to owned paths, plus a total count |
| `exec.run` | 16 KiB | Head 4 KiB + tail 12 KiB, plus `exit_code`, `duration_ms`, `exec_ref`, `log_ref`; full output via `exec.logs {exec_ref, range}` |
| `exec.logs` | 16 KiB per range | Ranged reads of archived logs |
| `http.request` | 16 KiB body | Status, headers (allowlisted), body excerpt |
| `db.query` | 200 rows / 16 KiB | Row count and columns always returned |
| `browser.check` | 8 KiB + screenshot artifact ref | Console errors, failed requests, DOM assertions; screenshots stored as `task_artifacts` |

Truncation is always explicit (a `[truncated: …]` marker with a pointer), never silent.

### 8.5 Per-attempt limits

| Limit | Default |
|---|---|
| Tool turns | 40 |
| Total tool calls | 200 |
| `exec.run` calls | 30 (each within the command timeouts of 00 §3.5) |
| `exec.start_service` concurrent services | 4 |
| `web.research` calls | 15 (research role only) |
| `human.ask` per attempt | 1 (it ends the attempt) |
| `fs.delete` | 10 (overridable per definition) |

### 8.6 Implementation status (P3 slice 2)

**Done:**
- `aifp/tools/specs.py`: the workspace tools (`fs.read`, `fs.list`, `fs.search`, `fs.write_new`, `fs.apply_patch`, `fs.move`, `fs.delete`, `git.diff`, `git.log`) and the control tools (`task.report`, `task.request_change`, `human.ask`). Inputs are pydantic models with `additionalProperties: false`, and `llm_tools()` returns them sorted by canonical name.
- `aifp/tools/gateway.py` runs §8.2 steps 1–8:
  - authorisation against the effective tool set (`permission_denied`);
  - schema validation (`invalid_input` with the problems);
  - the §8.3 path policy (`path_denied`); `.git` and secret files are blocked for reads too;
  - the lease check for writes (`lease_conflict` with the holder's task and role when another task leases the path);
  - the §8.5 call limits (`limit_exceeded`);
  - execution, with reads in one turn running concurrently and writes in call order;
  - explicit truncation;
  - an audit sink for every call, denials included.
- `aifp/workspace/paths.py` holds the path policy and the lease glob semantics (`**`, `*`, `?`, `[…]`; a literal directory covers its contents).

**Not yet:**
- persisting audits as `agent_messages` and `agent.tool_call` events (the agent runtime does this, E3.3);
- task grants and mode policy in the effective tool set;
- the remaining tools (`code.*`, `context.*`, `exec.*`, `http.request`, `db.query`, `browser.check`, `web.research`, `doc.read_chunk`); slice 7 added some of them, see below;
- the per-tool timeouts.

**Since P3 slice 7:**
- **Project memory.** `context.get_spec`, `context.get_architecture` and `context.get_decisions` (`aifp/tools/context_tools.py`) read current project memory in the attempt's tenant (14 §3):
  - the `unified_spec` sections that mention the given requirement keys, and the keys not found;
  - the architecture summary, or the closest summarised module of a path;
  - decisions, filtered by text.

  They read memory until the requirement and architecture tables arrive in P4. Since P4 slice 14, `exec.run` commands carry `DATABASE_URL` for an empty PostgreSQL database of the attempt's own, once a stack is detected and the sandbox backend has a database service. Since P4 slice 11 the architect's `role_payload` (the §11.2 `architecture_spec`, bare or under that key) is stored as an architecture version when its task completes, and its rendering is the `architecture_summary` these tools return.
- **Commands.** `exec.run` and `exec.logs` (`aifp/tools/exec_tools.py`) are offered **only when the attempt has an isolated sandbox** (08 §C12). On the local development backend they are left out of the tool list, so the model never sees them.
  - `exec.run` checks the 09 SC-39 command policy (`aifp/sandbox/policy.py`) against the stack adapter's allowlist. It opens the attempt's sandbox on first use and closes it with the attempt, writes a `sandbox_execs` row with origin `agent_tool`, and archives the full output to the object store (`log_ref`). The result carries the exit metadata and the head 4 KiB and tail 12 KiB of output with an explicit marker (§8.4). At most 30 calls per attempt.
  - `exec.logs` reads byte ranges of that archive, for the project's own commands only.
- **Still not built:** `code.*`, `exec.start_service`, `exec.stop_service`, `http.request`, `db.query`, `web.research`, `doc.read_chunk`, and the security role's scanner-only command list.
- **`browser.check` (gap analysis G-01)** (`aifp/tools/browser_tools.py`, `sandbox_runner/browser.py`): one scripted call, not a session. `{steps: [{action: open|click|fill|snapshot|screenshot, path | ref | role + name | label, text}], viewport: desktop|tablet|phone, sign_in}` runs in one browser companion against the worktree's application, served as the `e2e_tests` gate serves it (built, a new migrated database, a seeded administrator). The result is the last screen as an outline (`- button "Create order" [ref=e3]`: the role and exact name a test's `get_by_role` finds, a `ref` on every control), each step's result, console and page errors, failed requests, the application's 5xx answers and sideways overflow. Paths of the application only; no step evaluates JavaScript, reads or uploads a file; other origins are aborted. Page text is marked `untrusted`, scanned, and stripped of issued credentials. A screenshot (the viewport, one per call) is kept in the object store and shown to the model only when the route that served its last call reads images (`ToolResult.image`, `ContentBlock.of_tool_result_with_image`); otherwise the result names its key. Limits per attempt: 15 calls, 6 screenshots (a call past the sixth runs without its picture). Granted to `testing`, `debugging` and `uiux`; offered only on an isolated sandbox, like `e2e.run`. The uiux design review uses it at desktop and phone width against `playbooks/standards/screen_review.md` and reports `role_payload.findings` (category `design`), which go through the reviewers' change-request cycle (`aifp/agents/executor.py::is_review`).
- **Since P4 slice 3:** `doc.read_chunk {document_id?, ordinal?, count?, query?}` (`aifp/tools/doc_tools.py`). Without arguments it lists the ingested documents; with `query` it searches all chunks; with `document_id` it reads chunks in order. Quarantined chunks are withheld and counted, content is the redacted text, and every chunk is marked `untrusted` with its scan verdict.

**Since P3 slice 20:**
- **Symbol lookup.** `code.search_symbols` and `code.get_symbol` (`aifp/tools/code_tools.py`) read the code index (14 §7) through `aifp/indexing/lookup.py`. Both are `read` tools with the permission `index.read`, so every role with the `@read` group gets them.
  - `code.search_symbols {query, kinds?, path?, limit?}` ranks definitions by the 14 §8 `S_symbol` rules and returns their kind, qualified name, path, lines, signature and the first line of their docstring.
  - `code.get_symbol {qualified_name, path?}` returns one definition: its source lines read from the worktree (with the file's `sha256` for `fs.apply_patch`), its signature, docstring and members. Several matches return the candidates; none returns the closest names.
  - Both see the run branch's index plus the attempt's own changes, so results always match the files the agent reads. A `path` goes through the same path policy as `fs.*` (secret files are refused).
- **Since P3 slice 21:** `code.related {path | qualified_name, depth?, limit?}` (`aifp/indexing/related.py`) returns a file's neighbours in the import graph:
  - what it imports: project files with the imported names, unresolved project paths and external packages;
  - what imports it; for a symbol, the files that import it by name come first, marked `uses_symbol`;
  - the tests that cover it (test files that import it, and the naming convention), and for a test file what it tests;
  - with `depth: 2`, the next ring of files, ordered by how many links lead there.

  Like the other `code.*` tools, it sees the attempt's own uncommitted imports and files.

### 8.7 Plugin tools (FR-PLG-03, P10 slices 4-5)

An organization's active plugins (13 §2.2b) add tools named `plugin.<plugin>.<tool>` to the roles their manifest names.

- **Offering them:** the runtime offers them next to the platform's tools, sorted by name with them, so the cached prefix is stable (`aifp/agents/plugin_calls.tools_for`).
- **In the gateway** (`aifp/tools/plugin_tools.py`), a plugin tool takes the same authorisation, call limit and audit as any tool. Then:
  - its input is validated against its own JSON Schema, and an invalid one never leaves the platform (`invalid_input`);
  - the worker's `HttpPluginCaller` makes the call (below);
  - the result is untrusted text from outside. It is scanned for injection and withheld from the model when the scan is critical; otherwise it is marked as data, never instructions. Issued credentials in it are hidden, and it is cut to the tool's `max_result_bytes`.
- **The call:** the caller checks the endpoint again by the outbound rules (`plugin_endpoint_rejected`) and unseals its token with the system role. It POSTs `{tool, input, context: {organization_id, project_id, task_id, run_no, role}}` with `Authorization: Bearer`, the tool's timeout, no redirects, and the answer read up to 256 KiB.
- **Failures** are typed tool errors: `plugin_unavailable`, `plugin_error` (with the status) and `plugin_bad_response`.
- **Not yet:** the `claude_session` backend's runtime, which offers only its own session tools; the planner and triage roles.
- **MCP servers (FR-PLG-04, P10 slice 6):** a plugin may name a remote MCP server (`aifp/agents/mcp_client.py`, the MCP SDK's streamable HTTP client).
  - Its tools are discovered once, when the plugin is installed, and agents are offered that scanned snapshot only. A tool the server adds later is never offered, and a tool left out of the allowlist is not callable (`permission_denied`).
  - A call opens an MCP session with the plugin's token, sends `tools/call` within the tool's timeout, and returns the text and structured content. Images and other content kinds are named but not passed on.
  - The gateway's steps are the same as for any plugin tool: schema check, scan and withholding, credential hiding, size limit.
  - **A signed-in server** (P10 slice 27): a plugin installed with an OAuth sign-in calls its server with the sign-in's access token. The worker refreshes it under a row lock before it expires, and a refused refresh ends the sign-in (`plugin_unavailable`, "sign in again"). See 13 §2.2b.

## 9. Communication

### 9.1 Message types (`agent_messages.type`)

| Type | Producer | Purpose |
|---|---|---|
| `system` | platform | Rendered system blocks (stored once per attempt as references plus sha256, not duplicated text) |
| `user` | platform | Task brief, nudges, injected change notices, human answers |
| `assistant` | model | Model output (text and thinking metadata as returned) |
| `tool_call` | model | One tool invocation (canonical name, validated input) |
| `tool_result` | gateway | Result or `is_error` payload |
| `report` | model via `task.report` | Final structured report |
| `request_change` | model via `task.request_change` | Change request to a path owned by another task |
| `human_question` | model via `human.ask` | Question with options and context |
| `note` | platform | Orchestrator annotations (escalation, retry reason, failure digest) |

### 9.2 No agent-to-agent chat

Agents never receive another agent's conversation. Information flows through:
1. **Workspace files** on the run branch (merged dependencies).
2. **Artifacts** (`task_artifacts`): specs, reports, screenshots, test reports. Read via `context.*` tools.
3. **Project memory** (decisions, module summaries, known issues; 14).
4. **Structured requests** through the orchestrator (`request_change`, `human_question`).

### 9.3 `task.request_change` flow

```
writer A (task TA) needs to change path P owned by task TB
  ├─ gateway rejects the write with lease_conflict{owner: TB}
  ├─ A calls task.request_change {path: P, rationale, proposed_patch?, blocking: bool}
  └─ orchestrator:
       if P ∈ adapter.shared_files():     → dependency/wiring micro-task for `integrator`
            (deps_requested ⇒ deterministic adapter.add_dependency() + install; NO LLM call)
       elif TB.status == completed:       → follow-up task for TB.role on P (depends_on: TB), proposed_patch attached
       elif TB.status == running:         → queued notice appended as a `user` message at TB's next turn boundary
       if blocking: TA → waiting(wait_reason=change_request) until the follow-up merges, then a new attempt of TA
                    starts (not counted as a failed attempt)
       else:        TA continues; the change merges later; integration gates catch residual issues
```

**Implementation status (P3 slice 10).** `aifp/orchestrator/followups.py` implements the flow.
- **Paths.** Requested paths are checked first: `.git`, `.ai-factory` and secret files are dropped.
- **Owners.** Each path's owner is the run task whose globs cover it: planned tasks first, then the most specific glob. The requester itself and failed, blocked, cancelled or skipped tasks don't count.
- **Follow-ups.**
  - One follow-up per owner, in the owner's role and task type, owning exactly the requested paths and running the owner's gates. Its key is `cr-<task>-<n>`.
  - It depends on the owner, so a still-running owner finishes first. v0 has no turn-boundary notice.
  - An owner that itself depends on the requester, directly or transitively, is not waited for: that would deadlock. Its follow-up runs at once, and the owner later builds on the changed file.
  - Paths nobody can take go to an `integrator` follow-up.
- **Waiting and resuming.** The requester waits (`change_request`). When its follow-ups complete, it gets a new attempt that is not counted (`max_attempts` + 1). The attempt's task text lists the earlier requests and their status.
- **Failures.** A follow-up that fails, blocks or is cancelled blocks the requester (`follow_up_<status>:<key>`). A request with no usable path, or a fourth request, is a counted failure.
- **Not yet:**
  - non-blocking requests (every request ends the attempt, and work done before it is redone by the next attempt);
  - the `adapter.shared_files()` and `deps_requested` micro-tasks.

### 9.4 `human.ask` flow

- Input: `{question, options[≤5], default_option, impact, blocking_requirements[]}`.
- Effect: the attempt ends (`needs_human_input`), the task moves to `waiting` (`wait_reason=human_input`), and a `human_question` appears in the project inbox (API in 13) with an `approval.requested`-style event.
- Answer: a new attempt starts with the Q&A appended as L5 task context. It does not count toward the 3 attempts.
- Timeout (default 72 h): the task becomes `blocked`, and affected requirements get `impl_status = needs_human_input`. The run continues with independent tasks.
- The orchestrator rate-limits questions: ≤ 3 open questions per run. Additional questions are converted into documented default decisions (`decisions[]`) when a default exists.

**Implementation status (P3 slice 13).** `aifp/orchestrator/questions.py`, with the API in 13 §2.13.
- **Asking.** `human.ask` takes `{question, options[≤5], default_option, impact, blocking_requirements}`. The default must be one of the options. The task's wait and its `human_questions` row are written in one transaction, with the event `question.asked`.
- **The limit.** With 3 questions already open in the run, a question that has a default is answered with it at once. The choice becomes an accepted decision in project memory. A question without a default is still asked.
- **Answers.** An option, a text, or both, by an editor or maintainer (`project:control_run`). The answer goes into the task's spec and is shown in the next attempt's task text under "Answers to your questions". That attempt is not counted (`max_attempts` + 1, at most 10). The answer emits `question.answered` and is audit-logged.
- **Timeout.** An open question past its deadline (72 h) expires in the tick, and its task becomes `blocked` (`question_timeout`); triage then takes over (§10.5). A finished run's open questions are cancelled.
- **Not yet:** `impl_status = needs_human_input` on requirements (P4) and notifications.

## 10. Orchestrator planner

### 10.1 When it runs

| Trigger | Action |
|---|---|
| Plan phase of `build`, `feature`, `modernize`, `migrate` runs | Full task graph |
| User changes requirements mid-run | Re-plan of non-completed tasks |
| ≥ 30% of the tasks in a layer fail or block | Triage + re-plan proposal (requires `plan` approval when enabled) |
| Integrator reports an unresolvable conflict | Re-plan of the affected subgraph |
| Blocked run (no ready tasks, non-terminal) | `triage_report`: unblock suggestions, questions, or recommend failing |

Completed tasks are immutable. A re-plan emits a `replan_diff` (add / remove / modify pending tasks only).

### 10.2 Task graph schema

```json
{
  "$id": "schemas/task_graph.v1.json",
  "type": "object", "additionalProperties": false,
  "required": ["schema_version", "tasks", "checkpoints"],
  "properties": {
    "schema_version": { "const": 1 },
    "tasks": { "type": "array", "maxItems": 200, "items": {
      "type": "object", "additionalProperties": false,
      "required": ["key", "role", "task_type", "title", "spec", "requirements", "owned_paths", "depends_on", "gates", "priority"],
      "properties": {
        "key":          { "type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{1,79}$" },
        "role":         { "enum": ["requirements_analyst","research","architect","database","uiux","frontend_dev","backend_dev",
                                   "integrator","migration","testing","debugging","code_review","devops","documentation","security"] },
        "task_type":    { "enum": ["extract_requirements","research_stack","design_architecture","design_database","design_ui",
                                   "scaffold","implement_backend","implement_frontend","implement_db_migration","integrate",
                                   "generate_tests","debug_failure","review_code","security_review","generate_devops",
                                   "generate_docs","extract_app_model","migrate_module","impact_analysis"] },
        "title":        { "type": "string", "maxLength": 160 },
        "spec":         { "type": "string", "maxLength": 8000 },
        "requirements": { "type": "array", "items": { "type": "string", "pattern": "^REQ-[0-9]{3,5}$" } },
        "owned_paths":  { "type": "array", "items": { "type": "string" }, "maxItems": 40 },
        "read_paths":   { "type": "array", "items": { "type": "string" }, "maxItems": 80 },
        "depends_on":   { "type": "array", "items": { "type": "string" } },
        "gates":        { "type": "array", "items": { "enum": ["requirements_coverage","install","compile","db_migration",
                                   "backend_start","frontend_start","unit_tests","api_tests","integration_tests","e2e_tests",
                                   "regression_tests","security","code_review","build","runtime","equivalence"] } },
        "priority":     { "type": "integer", "minimum": 0, "maximum": 100 },
        "estimate":     { "type": "object", "additionalProperties": false,
                          "properties": { "complexity": { "enum": ["s","m","l"] }, "tokens": { "type": "integer" } } },
        "condition":    { "type": ["object","null"] }
      } } },
    "checkpoints": { "type": "array", "items": { "type": "object", "additionalProperties": false,
      "required": ["name", "after"], "properties": {
        "name":  { "type": "string" },
        "after": { "type": "array", "items": { "type": "string" } },
        "gates": { "type": "array", "items": { "type": "string" } } } } }
  }
}
```

The enum is the **planner-emittable** subset of the canonical `task_type` vocabulary ([03 §7.2](03_SYSTEM_ARCHITECTURE.md#72-canonical-enums)). System-created types (`classify_input`, `extract_metadata`, `triage_files`, `summarize_document`, `summarize_module`, `unify_spec`, `generate_task_graph`, `analyze_repository`, `equivalence_triage`, `failure_triage`, `final_validation`) are inserted by code only. The planner may reference `final_validation` in `depends_on`. Routing defaults per `task_type` are in [06 §6.4](06_AI_MODEL_STRATEGY.md).

### 10.3 Validation rules (code, `aifp.orchestrator.plan_validator`)

| # | Rule | On violation |
|---|---|---|
| V1 | Schema-valid; unique keys; `task_type` compatible with `role` (compatibility table in code) | Reject; feedback to planner |
| V2 | `depends_on` keys exist; graph is acyclic (Kahn's algorithm) | Reject |
| V3 | Every in-scope requirement with priority `must`/`should` maps to ≥ 1 implementing task **and** ≥ 1 `generate_tests` task | Reject (lists unmapped keys) |
| V4 | For every pair of tasks that could run concurrently (no path between them), `owned_paths` globs do not intersect (conservative prefix/glob intersection) | **Auto-fix:** add an `order` dependency (lower priority waits), and record it in the plan notes |
| V5 | No writer task owns a path in `adapter.shared_files()` unless its role is `integrator` or its type is `scaffold` | Auto-fix: strip the path; the writer uses `deps_requested` / `request_change` |
| V6 | Every `gates[]` entry is supported by the selected adapters | Reject |
| V7 | Σ `estimate.tokens` ≤ 80% of remaining project budget | Warn; raise `budget_overrun` approval if over 100% |
| V8 | Every leaf task reaches a checkpoint; a final checkpoint covers all tasks | Auto-fix: add the final checkpoint |
| V9 | Mode B/C: no task owns the baseline source mirror; destructive DB tasks are flagged for `destructive_db_change` approval | Reject / flag |

**Implementation status (P3 slice 1).** `aifp/orchestrator/plan.py` implements V1 (with a role/task-type compatibility table whose first role is the routing default), V2, V4 and V8. Rejections list every problem as `V<n> <key>: …`. V3, V5, V6, V7 and V9 need requirements, adapters and budgets in the planner context and arrive with the planner (E3.10). A `final_validation` dependency is rejected until the gate engine inserts that task.

The planner gets at most **2 repair rounds** with the validator's messages. A third failure ends the run as `failed` with reason `planning_failed`. The validated graph is inserted in a single transaction together with the `run.planned` event (08 §A5).

### 10.4 Implementation status (P3 slice 4)

**Done:** `aifp/agents/planner.py`.
- **Trigger.** The tick enqueues `run_plan` while a planning run (`build`, `plan`, `feature`, `modernize`, `migrate`) has no plan. The job is deduplicated per run.
- **Context.** The orchestrator playbook (L1), project memory (L2/L3), and a planning brief (L5): the request, the project's documents, the P3 scope (backend-only FastAPI under `app/` and `tests/`) and the graph rules.
- **The call.** One structured-output call with task type `generate_task_graph`. The provider schema keeps only types, enums and required fields; the §10.2–10.3 rules are checked in code.
- **Repairs.** A rejected graph goes back with the validator's problems, at most twice. A third rejection fails the run with `planning_failed` and the problems in `execution_runs.error`. Every answer is kept as a `task_graph` artifact (revision per round).
- **Result.** A `build` run gets its tasks inserted. A `plan` run keeps the validated plan and completes, so `/execute` can build from it.
- **Provider failures.** A transient failure retries the job; its last attempt fails the run instead of leaving it in planning.

Build plans get the final-checkpoint gates `compile`, `unit_tests` and `backend_start` (08 §B8) unless the planner set its own; V8 keeps the planner's gates when it extends the final checkpoint to every leaf.

**Not yet:** re-planning and triage (§10.1 rows 2–5), plan approval (08 §A12), the planner's own `agent_executions` record (that table needs a task), and the V3/V5–V7/V9 rules.

### 10.5 Implementation status (P3 slice 11): triage and re-plan

**Done:** `aifp/orchestrator/replan.py` (triggers, rules, applying) and `aifp/agents/triage.py` (the `run_triage` job).

- **Triggers.** The tick asks for a triage round when a mandatory task failed or blocked since the last round (a new task, or a new attempt of a known one), and either:
  - the run is stuck: nothing is ready, running, retrying or waiting (row 5, cause `blocked_run`); or
  - at least 30% of the tasks at one dependency depth failed or are blocked (row 3, cause `layer_failures`). Independent work keeps running meanwhile.

  Row 4 arrives the same way: an integrator that cannot resolve a conflict fails its resolution task, which blocks the task waiting for it (08 §A15.3). Debugging tasks belong to their checkpoint (08 §B5) and are not triaged.
- **Limits.** At most 2 rounds per run. While a round is pending the run does not fail. A round that nobody answers within 15 minutes is dropped.
- **The call.** One structured-output call by the `orchestrator` role, routed like planning (`generate_task_graph`), because its answer is a re-plan diff:
  - context: the orchestrator playbook, project memory (known issues included), the request, and every task with its status, attempts, dependencies, blocked reason and last error;
  - answer: a `triage_report` with a diagnosis per failing task, a summary and a `decision`, which is either `no_replan` or `replan` with a `replan_diff`.

  A rejected diff goes back with the problems, at most twice, like the planner's (§10.3). Every answer is kept as a `triage_report` artifact.
- **The diff.** Completed tasks are immutable, and running and waiting tasks are fixed.
  - `add`: new tasks (cause `replan`) with the planner's task schema.
  - `modify`: a pending, ready, retrying, failed or blocked task, with only the fields that change (`title`, `spec`, `owned_paths`, `depends_on`, `gates`, `priority`). It goes back to `pending` with 3 more attempts (at most 10 in all) and a new failure history. The tasks it blocked reopen with it. A failed task with no field changes is retried as it is.
  - `remove`: open tasks are cancelled; failed ones stay failed as history. Neither stays mandatory.
- **Rules (code).** Rejections name the rule:
  - **R1** the diff is not empty and the run stays within 200 tasks;
  - **R2** added keys are new, and the role can do the task type;
  - **R3** changed and removed tasks exist, are editable, are named once, and have attempts left;
  - **R4** dependencies exist, and no task depends on a removed or still-failed task;
  - **R5** the graph stays acyclic;
  - **R6** every failed or blocked task ends up reopened or removed.

  Overlapping paths need no V4 edge: file leases serialise such tasks at dispatch (08 §A7.2).
- **Applying.** The answer is checked again under the run lock and applied in one transaction:
  - `plan_version + 1`;
  - edges rewritten for the added and changed tasks;
  - critical paths recomputed;
  - the plan document updated: removed keys leave the checkpoints, new leaves join `final`, and a note is added;
  - a `replan_diff` artifact;
  - the events `task.created` (cause `replan`), `task.status_changed` (`replanned`, `upstream_replanned`) and `run.replanned`.

  A diff that no longer fits the graph is refused, never half applied. Reopened tasks see the triage's diagnosis in their task text.
- **Outcome.** `no_replan`, no valid answer, or a timeout records the round in `execution_runs.summary.triage`. A run that is still stuck then fails with `all_blocked`, and the last round is copied into `execution_runs.error.triage`.
- **Plan approval of re-plans** (08 §A12, P3 slice 18). When the run needs plan approval (the same rule as its first plan), a valid re-plan is held as a `plan` approval, and the round is recorded as `awaiting_approval`. The run waits.
  - **The approval's details:** `replan: true`, the round, the summary, the diagnosis, the diff and the full report.
  - **Approve:** the diff is checked again against the graph as it is then and applied in one transaction. A diff that no longer fits is refused (`409`) and nothing is applied.
  - **Reject or expiry:** the round is recorded as `replan_rejected` or `replan_expired`, and the run continues without it. A run that is still stuck fails as above.
  - **A suspended run** gives the round back when the answer arrives, and asks again after the resume.

**Not yet:**
- user-requested re-plans after requirement changes (row 2; requirements arrive in P4);
- triage questions for the user (`human.ask` has no answer API yet);
- the per-task `failure_triage` classification (06 §8).

### 10.6 Implementation status: building a release, and the starter kit

The LMS build (45 tasks) showed why plans came out "basic": the planner was told to keep a graph to 3–20 tasks, so each task built a whole module and stopped at its main path, and an agent saw only the keys of its requirements, never their acceptance criteria. Most of the spend went to retries of oversized test and fix tasks.

**Done:**
- **Features in the agent's context.** Every attempt whose task names requirements gets an L5 item, `task:features`, with each feature's title, story, description, priority and module and its acceptance criteria (`aifp/requirements/features.py`). Rejected, duplicate, conflicting and superseded requirements are left out. The item says the criteria define done and how a test names the requirement it verifies (`@pytest.mark.req`).
- **Release builds plan story by story.** A `build` or `plan` run with `params.release` (started from an approved scope, 02/13 §scope) gives the planner every feature of that release by module, with its priority, size and first acceptance criteria. The rules change for such a run:
  - one backend and one frontend task per group of one to three related features (a large feature alone), instead of "3 to 20 tasks";
  - a module's tasks own `app/modules/<module>/**`, `tests/<module>/**` and `frontend/src/features/<module>/**` and run in order, while modules run in parallel;
  - implementation tasks write their own tests (no separate test tasks for them);
  - up to 150 tasks.
- **V3 (release builds).** Every feature key of the release is in the `requirements` of at least one `implement_backend`/`implement_frontend` task. Review tasks repeat the keys of what they review and do not count. A plan that misses keys is rejected with the missing keys (at most 40 listed), and the planner repairs it. Unlike the table above, V3 asks for no separate `generate_tests` task: a release's implementation tasks write their tests.
- **V14, the starter kit.** A `build` or `plan` run of a `build` project whose stack names React (FastAPI and PostgreSQL or unset), before any of the project's code is merged, starts from `platform/kits/fastapi-react/`. A project with no chosen stack gets the kit only for a release of an approved scope, so a backend-only service never gets a React app it did not ask for. The project setting `starter_kit: false` turns it off.
  - V14 adds a `starter-kit` task (role `integrator`, task_type `scaffold`, gates `install`, `compile`, `build`, `unit_tests`) with `spec.kit` (the kit and its values: the project's name, a slug, a one-line summary, and the approved scope's roles with `admin` first). The development's first tasks depend on it, and the analysis stages run alongside.
  - The executor runs no model for such a task. It renders the kit (`aifp/adapters/kits.py`), writes it into the worktree, and reports the diff. The gates check it and it merges like any other change.
  - The planner is told what the kit provides (`kit.yaml`) and plans no scaffold, frontend-scaffold or ui-shell task. Extra packages go into one `dependencies` task after the kit.
  - The kit holds auth, users and roles, router and model auto-discovery, Alembic, pytest fixtures, the React shell, the design system, self-registering features (`defineFeature`), test helpers, Docker files and a README. The backend_dev (v3) and frontend_dev (v7) playbooks name its conventions.

**Not yet:** a contract-first API design stage, and a post-release coverage check that offers to build the features a release left unfinished.

### 10.7 Implementation status: choosing the phase, the look, and changes after the preview

The decisions a person makes around a build, so the application matches what they want without extra model calls:

- **A new application starts from its scope.** On *Build new application* the default start is *Review the scope and phases first*: creating the project uploads its documents and calls `POST /projects/{id}/scope/propose`, then opens the Scope page; no run starts. The analyst (`propose_scope`) first waits for the project's documents still being read (`uploaded`, `validating`, `extracting`, `indexing`; polled every 5 s for up to 5 minutes, then it works with what was read), so a PRD uploaded with the project is in the proposal. While no build has started and none is running, approving the first scope is *Approve and build*: approval, then `POST /execute` with `options.release = 1`, so the orchestrator plans only phase 1's confirmed features; later phases are built from the Scope page. Releases are shown as phases ("Phase 1 (MVP)"). *Start building right away* (the whole description, no scope review) and *Create only* remain.
- **A phase in sprints** (`aifp/requirements/sprints.py`, `aifp/orchestrator/sprints.py`, migration 0029, the *Sprints* view of the Scope page). No model call: a phase's approved features are its user stories, each with its story, acceptance criteria and points from its size (S 1, M 2, L 4). They are ordered the way a team builds them (the foundation modules first: accounts, sign-in, roles, organisations, profiles; then must, should, could, the core modules before the ones that read across them, in the analyst's module order) and fill sprints next fit, sized to the phase (about six sprints, at least 8 points each: every sprint ends at a checkpoint that builds and checks the application) unless a person sets the points (`project_scopes.sprint_points`); a story larger than a sprint gets one of its own. Before the phase's build starts a person moves a story to another sprint (`project_scope_items.sprint_no`, kept; the others plan around it), changes the points per sprint or plans everything again: `GET /projects/{id}/scope/sprints?release=n`, `POST /projects/{id}/scope/{scope_id}/sprints`. A feature moved to another phase loses its sprint.
  - The planner reads the phase by sprint (and plans a migration per sprint). After validation each task gets its sprint, platform-set like the kit (`spec.sprint`, `TaskOut.sprint`, the plan approval's tasks): the latest sprint of the features in its `requirements`, never earlier than a task it waits for; a task with neither is the foundation, sprint 0 (analysis, design, the starter kit). Sprints are built in order (`order` edges from each sprint's first tasks to the previous sprint's last ones), and each but the last ends at a checkpoint `sprint-<n>` with `compile`, `unit_tests`, `backend_start` and `e2e_tests`: a tag and an integration version per sprint, failures debugged while small. The Sprints view shows each story's development tasks, each sprint's progress and its checkpoint during the build.
- **Stories in a browser, and the phase's demo** (`aifp/gates/e2e.py`, the runner's `POST /v1/sandboxes/{id}/e2e`, `sandbox_runner/e2e.py`). The starter kit has `e2e/`: one Playwright test per story (`STORY = "REQ-..."`, `test_*(page, app, step)`, one `step("AC-...")` per acceptance criterion; the contract is `e2e/README.md`), and the planner gives each sprint of an application with them (the kit copied by this run, or `e2e/README.md` in its code index; applications built before have neither) a `generate_tests` task (role `testing`, playbook v4) that writes them after its screens. The `e2e_tests` gate builds the web app, starts the backend on a new migrated database serving that build (`FRONTEND_DIST`: one origin; the application settings travel with the example env, as the runner passes only its own env keys) with an administrator made for the run, and runs the runner's harness in a browser companion of the backend's sandbox. A test that fails is a blocker naming its story, step and error; what keeps the tests from running (none yet, no web app, a backend that does not serve the build, no browser image, a harness that did not finish) is a `warn`, so a delivery never stops on the browser's infrastructure. At a release's final checkpoint (and in a `test` run of the `e2e` suite, *Record again* on the Delivery page) the harness records: a title card per story, the test at a person's pace with each step as a caption (in a closed shadow root, out of every locator's reach), one WebM clip per story with a screenshot per step, kept under `objects/<org>/<project>/demos/<run>/` with a manifest. `GET /projects/{id}/demos` lists them; `GET /projects/{id}/demos/{run}/files/{name}` serves a clip with byte ranges or a screenshot. The *Phase demo* section of the Delivery page plays each story's clip beside its acceptance criteria (a click plays from that step) and shows where a failing one stopped.

- **Complex features: build now or later.** The Scope page lists the features that take the most work (size L, or an optional extra such as AI or an integration), grouped by where the proposal puts them, each with a checkbox that builds it in the current phase. Before approval the phase is release 1 and the ticks change the approval's choices. After approval the phase is the next release no build has delivered or is delivering (`built_through` + 1), and `POST /projects/{id}/scope/{scope_id}/releases` moves features between unbuilt releases, or adds a feature that was left out as a confirmed requirement with its acceptance criteria. A release a build has started is fixed: nothing moves into it or out of it.
- **The release board.** The Scope page shows the product as a board by default: a column per release, the MVP first, then *Not planned*, with one empty release after the last one in use to plan into. A feature moves by dragging its card or with the card's Move menu (the keyboard and touch way); the card opens the feature's details, with its release and, before approval, its priority. Large features and optional extras carry a *Complex* marker, and a filter shows only them; search, module and tier filters narrow the cards but never a column's totals. After approval each column builds its release, built releases are locked, and moves wait in a save bar until `POST .../releases` stores them: a release builds from the saved plan only. The rules live in one pure, unit-tested module (`features/scope/scope-board.ts`). The List view keeps the earlier layout (the complex-features panel and the lists by module or release), and the browser remembers which view a person chose.
- **Look and feel** (`aifp/brand`, page `/projects/:id/brand`, table `project_brands`, migration 0025). The application's name, tagline, theme and logo. Each has a default, so a build never waits for a choice: the project's name, the first sentence of the scope's summary, the theme the catalog suggests for the product's domain, and a monogram of the initials.
  - The catalog has 12 themes in the restraint of professional software: one brand colour on calm neutrals, solid colours rather than multi-colour gradients, a single-colour sign-in panel and charts in shades of the primary. Each has light and dark palettes, a heading and body font self-hosted from npm (`@fontsource`) and a radius. Unit tests check the contrast of every palette against WCAG AA.
  - A person can set their own colours on top of any theme (`aifp/brand/custom.py`, `project_brands.custom`, migration 0026): a brand colour, an optional accent, the sidebar (light, dark or in the brand colour), corners and a font pairing. The platform derives every shade for both modes and moves each in lightness until it reads (4.5:1 for text, 3:1 for the accent); a randomized test checks every theme, sidebar and edge colour. `POST /brand/preview-theme` returns the result without saving, for the live preview.
  - The sign-in page's brand panel shows the logo and name, the tagline as its headline, three highlights (the person's, else the product's first modules without the machinery every product has) and a footer, on a faint grid.
  - Logos are uploaded (SVG, PNG, JPEG or WebP; an SVG is rebuilt from an allowlist of drawing elements, with no script, event handler, external reference or DTD) or chosen from four ideas the `brand_logo_ideas` job asks a model for (task type `design_ui`, one call, every idea sanitized the same way).
  - The starter-kit task applies the brand without a model (`aifp/brand/look.py`): `theme.css`, `fonts.ts`, the font packages, `public/logo.*`, the favicon, and `APP_LOGO` and `DEFAULT_MODE` in `config.ts`.
  - Once a brand is stored, the roles that build screens (`frontend_dev`, `uiux`, `integrator`) get an L5 item, `project:design`: the theme, fonts, colours and logo path, and the rule to style screens with the tokens only.
- **The change chat** (Live Preview page). Beside the running application, a person describes a change in their own words. Each message starts a `feature` run (`POST /features`): the planner reads the existing code and puts an impact analysis first, the plan waits for approval in the conversation, and the final checkpoint runs the regression tests. A follow-up carries the conversation's last three finished requests as context, so "make it bigger" has a referent. `GET /projects/{id}/changes` gives each request with its progress, cost, task summaries, changed files, the plan waiting for approval and open questions. A finished change offers to restart the preview on the new checkpoint.
- **Demo sign-in.** A preview's backend gets the app's own example settings (`.env.example`); the account they seed (`SUPERADMIN_EMAIL` and `SUPERADMIN_PASSWORD`, `ADMIN_EMAIL` and `ADMIN_PASSWORD`...) is recorded on the backend service and shown on the Live Preview page. Each app has its own: an app built before the starter kit does not use the kit's defaults.
- **Adding a feature to the scope** (`aifp/agents/scope_requests.py`, "Add a feature" on the Scope page). A person describes a feature in their own words; `POST /projects/{id}/scope/{scope_id}/requests` queues the job `scope_feature_request`, and `GET /projects/{id}/scope/requests/{request_id}` answers `checking` until the outcome is stored (in the object store, under the job's id). The scope analyst checks the request against every feature of the latest proposed or approved scope (the closest ones in full, the rest by title; one structured call; the request wrapped as untrusted data), so nothing is added twice:
  - **exists**: a feature already does it. It is chosen if it was left out (after approval, a confirmed requirement in the next release to build). A request worded exactly like a feature's title needs no model call.
  - **extend**: a related feature exists. The request is added to it: its description, the new acceptance criteria (only those it did not have) and its size when the change is bigger, with its confirmed requirement after approval. A feature a build already delivered keeps its built card; the change becomes a feature of the next release (`<feature>: <change>`) that extends it, and the built card names it.
  - **new**: a new feature (tier `prd`, chosen) in the module it belongs to, or a new module when none fits, in the release the person picked, else the module's release (before approval) or the next one to build (after).
  - **not_a_feature**: a bug report, a technical task or a question: nothing changes, and the reason is shown.
  Built releases are never offered. The page shows the outcome with the added criteria, opens the feature on the board ("Show it") and reads the scope again; the request is audit-logged (`scope.request_feature`).

**Not yet:** applying a new theme to an application that is already built costs a change request (agents edit `theme.css`); a zero-token re-theme of a kit-built application could write the same files the kit writes.

### 10.8 Implementation status: production standards

Generated applications are held to production standards in three places, so an application scores well on scalability, performance and security without a reviewer asking:

- **The starter kit** (`platform/kits/fastapi-react`) has the building blocks, so the right way is the easy way:
  - **Server and data:** gunicorn with several uvicorn workers; migrations as a release step (`migrate` in docker-compose, never at start); a sized connection pool; `app/core/pagination.py` (pages counted and cut in SQL).
  - **Jobs and files:** a durable job queue in PostgreSQL (`app/modules/jobs`, `@job` handlers, `python -m app.worker`, retries with backoff, `FOR UPDATE SKIP LOCKED`); `app/core/storage.py` (local or S3).
  - **Security:** rate limits on sign-in, sign-up and password changes, shared through Redis; `SafeHtml` for rich text, cleaned with nh3 on the server and DOMPurify in the browser; security headers on the API and in nginx (CSP, nosniff, no framing; HSTS in production); a production start refused with the example or a short `SECRET_KEY`; the query cache cleared at sign-out.
  - **Sessions:** the access token lives in the web app's memory only (15 minutes by default); a refresh token in an HttpOnly, SameSite=Strict cookie for the `/api/v1/auth` routes restores it after a reload (`POST /auth/refresh`, which also needs the `X-Requested-With` header). Refresh tokens are stored hashed, rotated at every use, and a spent one coming back revokes its whole family; one spent seconds ago by a sibling tab is answered 409 so the web app asks again with the new cookie. Sign-out and password changes revoke sessions on the server (`app/modules/auth/service.py`, migration 0003).
  - **Operations:** JSON logs with a request id on every line; `/ready`; pages loaded on demand (`lazyPage`); gzip; ESLint (no raw HTML); a CI workflow.
- **The playbooks** (`platform/playbooks/standards/*.md`, `standards:` per role in `manifest.yaml`): the backend, frontend and delivery rules, rendered after the role card and before any skill reference, so the L1 budget never drops them. The code review and security roles carry the production checklist with each item's minimum severity, and the security role reports findings in the code review's shape.
- **Review enforcement:** the security role is a reviewer like the code review (`REVIEWER_ROLES` in `aifp/agents/executor.py`): its blocking findings fail the review gate of its task (`security_review`; counted by the `code_review` checkpoint gate) and go to the files' owners as change requests, and it reviews again after the fix (§11.5).
- **The security gate** (`aifp/gates/security.py`, `scan_code`): HTML set from data with no sanitizer in the file blocks. Migrations in a container's start command, a single-process Python server and FastAPI `BackgroundTasks` are warnings.
- **The readiness scorecard** (`aifp/scorecard`): deterministic checks of the code of the project's current version in ten areas (security, scalability, performance, observability, delivery, testing, type safety, code quality, accessibility, documentation), each check weighted and decided pass, warn or fail with the files and lines behind it; an area scores the weighted share of what passed, and the overall score is the mean of the areas that apply. No model is called. `GET /projects/{id}/scorecard` queues the worker job `scorecard_assess` the first time a version is asked for; the result is kept in the object store per commit and checks version (`scorecards/v<N>/<commit>.json`), so a version is scored once. The Delivery page shows the score, the areas and what to fix with links to the lines; an editor can also choose checks (failures by default) and send them, after reading and editing the request, as one change (`POST /features`) whose plan they approve before anything is built. An export's ZIP carries `READINESS_REPORT.md` and `reports/readiness-scorecard.json` for its commit (given to the export job as the worker's `readiness_reports` service). The starter kit scores 9.8 and fails no check.
- **Readiness built in, not repaired afterwards.** The scored projects built before the starter kit lost most of their points on the project's foundation (no CI, no structured logs, no `/ready`, no security headers or rate limits, one server process, migrations at start), and the rest on code problems a task could have fixed as it wrote them (raw HTML, lists cut in Python, a query per item). So prevention comes first:
  - **The foundation is the kit.** A new product whose stack nobody chose starts from the starter kit (the platform's default stack, 9.8 on the scorecard, no tokens), unless its request asks for an API only (`api_only` in `aifp/agents/planner.py`: it says so, or names an API and no screen). A chosen stack the kit fits gets it as before.
  - **Each task checks its own work** (`aifp/scorecard/selfcheck.py`). When a task of a role that writes the application (backend, frontend, integration, database, UI, delivery, debugging, testing, documentation) reports, the scorecard's checks run on its worktree (no model call), and the findings on the lines it added or changed, or anywhere in a file it created, go back to its agent as the report's answer: what is wrong, the fix, file and line. The delivery role is also asked for the project's missing delivery pieces (CI, server processes, migrations as a release step, health checks, compression), the testing role for the missing test suites, the documentation role for the README and `.env.example`. It is asked once per attempt and it does not count as an invalid report; the next report is accepted, with the reason in its summary if a finding was wrong for that code. A migration run is not checked: its code keeps the source's behaviour. A project can turn the check off with `settings.readiness.self_check: false` (the scripted integration world does, and the self-check's own tests turn it back on).
- **Readiness before delivery** (`aifp/orchestrator/readiness.py`), the fallback. Nobody is asked. A `build`, `modernize` or `migrate` run that completes with a new version queues `readiness_review`, which scores the version. Below the target (`settings.readiness.target`, default 8.5) it starts a fix round: a `feature` run (trigger `system`) whose request is the scorecard's findings, failures first and the heaviest first, at most 12 per round, each with its fix and its files and lines (`aifp/scorecard/fixes.py`), with constraints to keep every existing behaviour and test. Its plan needs no approval unless the project or organization settings require plan approval explicitly. The findings are the round's impact analysis: the planner gets `READINESS_RULES` instead of the feature rules and V10 is not applied, so the plan starts fixing; it adds no review task per fix (V9) and no `code_review` final gate, since the scorecard and the gates check the fixes again, which halves a round's tasks. When the round ends, its new version is scored and the loop goes on. It stops when the target is met (`met`), after `max_rounds` rounds (default 1: a build that checked its own work rarely needs more; a project may ask for up to 5: `exhausted`), when a round raised the score by less than 0.2 (`stalled`), after two failed rounds (`failed`; with more than one round allowed, a failed round leaves the version as it was and is tried once more from it), or when a budget is used up (`budget`). `settings.readiness.auto: false` turns the fixes off (`off`); the version is still scored. A person's own change (the change chat) is scored but starts no fixes. `POST /projects/{id}/readiness` starts the loop for the current version, for a project delivered before the loop existed. The loop's state (rounds, scores, the fix run going on, why it stopped) is kept in the object store and served with the scorecard; the Delivery page follows it, and its *Production-ready* verdict needs the score at the target, as the backend reports it.

**Not yet:** a round still plans a code review per implementation task; a cheaper review for small, mechanical fixes would cut the cost of a round.

## 11. Per-role output contracts (`role_payload`)

Schemas live in `platform/backend/aifp/agents/schemas/`. Abbreviated shapes:

### 11.1 `requirements_spec` (requirements_analyst)

```json
{ "requirements": [{ "key": "REQ-001", "type": "functional|non_functional", "title": "...", "statement": "...",
                     "priority": "must|should|could|wont", "module_hint": "orders",
                     "acceptance_criteria": [{ "id": "AC-001-1", "given": "...", "when": "...", "then": "..." }],
                     "sources": [{ "document_id": "uuid", "chunk_id": "uuid", "quote": "≤200 chars" }],
                     "conflicts_with": ["REQ-014"], "confidence": "high|medium|low" }],
  "user_stories": [{ "id": "US-001", "as_a": "...", "i_want": "...", "so_that": "...", "requirements": ["REQ-001"] }],
  "ambiguities": [{ "id": "AMB-001", "question": "...", "options": ["..."], "default": "...", "blocking": false }],
  "conflicts": [{ "requirements": ["REQ-003", "REQ-014"], "kind": "contradiction|duplicate|version_mismatch|api_mismatch|db_mismatch",
                  "resolution": "proposed|needs_human_input", "note": "..." }],
  "out_of_scope": ["..."] }
```

### 11.2 `architecture_spec` (architect)

```json
{ "style": "modular_monolith|layered|hexagonal|microservices", "rationale": "...",
  "stack": { "frontend": "react-vite-ts", "backend": "fastapi", "database": "postgres" },
  "modules": [{ "name": "orders", "responsibility": "...", "requirements": ["REQ-010"], "depends_on": ["catalog", "auth"],
                "backend_paths": ["backend/app/orders/**"], "frontend_paths": ["frontend/src/features/orders/**"] }],
  "api_contract": { "format": "openapi-3.1", "artifact_ref": "artifact:art_..." },
  "auth": { "scheme": "session_cookie|jwt|oidc", "roles": ["admin", "customer"], "rules": [{ "resource": "orders", "action": "read", "roles": ["admin", "owner"] }] },
  "data_model": { "entities": [{ "name": "Order", "fields": [...], "relations": [...] }] },
  "integrations": [{ "name": "stripe", "mode": "test", "local_stub": "stripe-mock" }],
  "nfr_decisions": [{ "requirement": "REQ-040", "decision": "..." }],
  "adrs": [{ "id": "ADR-P-001", "title": "...", "path": "docs/adr/0001-....md" }] }
```

### 11.3 `db_design` (database)

```json
{ "tables": [{ "name": "orders", "columns": [{ "name": "id", "type": "uuid", "nullable": false, "default": "gen_random_uuid()" }],
               "primary_key": ["id"], "foreign_keys": [{ "columns": ["customer_id"], "references": "customers(id)", "on_delete": "restrict" }],
               "indexes": [{ "columns": ["customer_id", "created_at"], "unique": false }], "checks": ["total_cents >= 0"] }],
  "migrations": [{ "revision": "0003_orders", "path": "backend/migrations/versions/0003_orders.py", "reversible": true, "destructive": false }],
  "seed": { "path": "backend/app/seeds/dev.py", "deterministic": true } }
```

### 11.4 Writer `task_report` payloads

`frontend_dev` / `backend_dev` / `integrator`: `{ "endpoints_implemented": [...], "components": [...], "env_vars_added": [...], "notes_for_integrator": [...] }`.
`debugging`: `{ "root_cause": "...", "fingerprint": "...", "pre_fix_exec_ref": "exec_...", "post_fix_exec_ref": "exec_...", "files_patched": [...], "regression_check": "..." }`. A debugging report missing either exec ref is rejected (regression-first).

### 11.5 `review_findings` (code_review) → gate result v2

```json
{ "findings": [{ "id": "rev-1", "severity": "error|warning|info", "confidence": "high|medium|low",
                 "category": "correctness|security|performance|maintainability|architecture|api_compat|tests",
                 "file": "backend/app/orders/service.py", "line": 88, "summary": "...", "suggested_fix": "...",
                 "validated": true }] }
```

Mapping (code): blocking = `severity=error ∧ (confidence=high ∨ validated)`. `status = fail` if any blocking, `warn` if any warning, otherwise `pass`. Evidence = the reviewed diff hash plus `report_ref`.

**Implementation (P4 slice 23, `aifp/gates/review.py`).** `findings` is required (`[]` when nothing was found); a missing or malformed list is `output_invalid`. A non-blocking `error` also makes the gate `warn`. The stored result has the blocking findings as `blockers` and `metrics: {reviewed_commit, findings, blocking, errors, warnings, non_blocking[]}`. On `fail`, the blocking findings become a change request to the files' owners (§9.3) and the reviewer runs again after they merge; when no owner can change the files, the attempt fails.

**After the last round of fixes (P10 slice 21, `_review` in `aifp/agents/executor.py`).** A task may ask for `MAX_CHANGE_REQUESTS` (3) rounds of fixes. A review that still finds blockers after them stops asking:
- **Findings that soften:** every finding of the code review, and a security reviewer's findings outside the `security` category (performance, correctness, ...). They move from `blockers` to `metrics.softened`, the gate is `warn`, and the task completes. The Delivery page lists them for the owners.
- **Findings that stay blocking:** a security reviewer's `security` findings (`STRICT_REVIEWERS`). The gate is `fail` with only those as `blockers`, and the task fails once, not retried: `error_class = stagnation`, `last_error.reason = review_unresolved`, with the open findings. Triage or a person takes it from there. A further change request is never made (it would be refused).

**Evidence and a second opinion (G-08, `aifp/gates/review.py`, `aifp/gates/review_check.py`).** Each finding also carries `quote`, the exact line or lines it is about (at most 600 characters). The platform looks for the quote in the file at the reviewed commit, at or within 6 lines of `line`, ignoring whitespace, and records `evidence: verified|unverified`. A finding at blocking level whose quote is missing or not found is lowered to `medium` confidence, loses a `validated` the reviewer gave itself, and warns instead of blocking; a finding whose quote was never checked does not block. Before a fix cycle starts, the blocking findings of the review get one cheap structured model call (`task_type: classify_input`) that sees only each claim, its file and line and about 15 lines of code either side (credentials redacted), never the reviewer's confidence or suggested fix. `reject` turns the finding into a warning with the reason (`check: rejected`, `check_reason`); `confirm` sets `validated` (`check: confirmed`); `unsure` blocks as before. The check fails closed for both reviewers: no provider, a refused budget, a failed call, an invalid answer, or code that the injection scanner flags leave the findings blocking (`check: not_checked`). So blocking = `severity=error ∧ (confidence=high ∨ validated) ∧ evidence=verified`. The new fields are optional in the stored result; `metrics` gains `unverified` and `rejected`. The security reviewer's verdict is recorded as gate type `security_review` (migration 0039) instead of `code_review`; the `code_review` checkpoint gate counts the task reviews of both types.

### 11.6 `security_findings` (security)

Same shape as 11.5 plus `cwe`, `owasp`, `cvss` (optional) and `source: agent|dependency_audit|secret_scan|sast`. Severity mapping follows the CLI contract: `critical`/`high` → `error` (blocking); `medium`/`low` → `warning`.

### 11.7 `test_report` (testing)

`{ "suites": [{ "framework": "pytest|vitest|jest|playwright|phpunit|xunit", "files": [...], "exec_ref": "exec_...", "report_ref": "artifact:..." }], "coverage_ref": "artifact:...", "requirements_covered": ["REQ-001"], "product_bugs_found": [{ "test": "...", "summary": "..." }] }`. Counts are read from the parsed report artifact, not from this payload.

## 12. Failure handling at agent level

`AgentErrorClass` (stored on `agent_executions.error_class`):

| Class | Typical cause | Handled by | Counts toward the 3 attempts? |
|---|---|---|---|
| `provider_transient` | 429, 5xx, timeouts, connection reset | Adapter retry with backoff (06); circuit breaker | No |
| `provider_refusal` | `stop_reason=refusal` after configured fallbacks | Attempt fails; next attempt may route to another model family | Yes |
| `output_invalid` | Report schema invalid twice | Retry with validator messages in the failure digest | Yes |
| `output_truncated` | `max_tokens` without completion after one continuation | Retry with a smaller task scope note | Yes |
| `no_report` | Model stops calling tools | Retry | Yes |
| `turn_limit` | 40 tool turns | Retry; escalation on attempt 3 | Yes |
| `stagnation` | Same failing fingerprint repeated | **No retry**: task → `blocked`, `needs_human_input` | Yes (terminal) |
| `tool_error` | Validation or permission errors on individual calls | Returned to the model in-loop | No (in-loop) |
| `lease_conflict` | Write outside the lease | `task.request_change` path | No |
| `sandbox_unavailable` | Capacity exhausted, sandbox-runner down | Task back to `retrying` with infra backoff (08 §A8) | No (cap of 5 infra retries) |
| `budget_denied` | Reservation refused | Budget policy (`stop` / `pause_for_approval` / `downgrade_tier`) | No |
| `worker_lost` | Worker crash or lease expiry | Recovery (08 §A14); worktree reset | No (counts after 2 occurrences) |
| `task_timeout` | The task's total across attempts (2 h, 08 §A9) ran out | **No retry**: task → `failed`; triage may take it over (§10.5) | Yes (terminal) |
| `cancelled` | User / run cancellation, or a run limit (model calls 07 §7.7, a role's tokens 07 §7.2) that pauses the run | — | No |

**Gate failures after a valid report** are handled by the orchestrator (08 §B5). Failures of the task's own gates count as a failed attempt and retry the same task with the gate result in the failure digest. Failures at integration and verify scope spawn `debugging` tasks (≤ 3 debug cycles per failing gate).

## 13. Agent quality evaluation

| Element | Definition |
|---|---|
| Golden tasks | `platform/fixtures/golden/<role>/<case>/`, containing an input snapshot (workspace tarball + artifacts), the task spec and expected properties (not exact text): gates that must pass, files that must or must not change, required report fields |
| Deterministic mode | `ReplayProvider` (11) replays recorded responses to test runtime, gateway and validators without model cost |
| Live mode | Nightly real-model run on a budget-capped subset (cap and selection owned by 11) |
| Metrics per role | First-attempt success rate (all own gates pass) · mean attempts per task · tokens and cost per completed task · tool turns per attempt · `output_invalid` rate · lease conflicts per task · review blocking findings per KLOC · regressions introduced (regression gate failures attributed to the task) · `human.ask` rate · stagnation rate |
| Promotion rule | A new definition version or playbook change may ship only if first-attempt success does not drop > 2 percentage points and cost per completed task does not rise > 10% on the golden set, or with an explicit sign-off recorded in the PR |

## 14. Mode workflows (task-graph templates)

Templates are expanded by the planner (`roles/orchestrator.md` embeds them). Code validates the result (§10.3). `∥` marks tasks eligible to run in parallel when leases are disjoint.

### 14.1 Mode A — build from scratch (`run_kind = build`)

```
extract_requirements + unify_spec (requirements_analyst)            phase: analyzing
  └─▶ [human_question(s) if blocking ambiguities]
research_stack? (research; only if stack unspecified or unknown integration)
  └─▶ design_architecture (architect) ──▶ [approval: plan, if enabled]  phase: planning → architecture_ready
        └─▶ design_database (database)
        └─▶ generate_task_graph (orchestrator)
scaffold (integrator; deterministic adapter.init_project + install)    phase: developing
  ├─▶ design_ui: design system (uiux)
  ├─▶ implement_db_migration (database)
  ├─▶ implement_backend ×N (backend_dev)      ∥ per module
  └─▶ implement_frontend ×M (frontend_dev)    ∥ per module (after uiux + API contract)
        └─▶ generate_tests ×K (testing)       ∥ per module (can start from contract before code completes)
checkpoint "integration-1": integrate (integrator) + gates install/compile/db_migration/backend_start/frontend_start
                                                                       phase: integrating
generate_tests: e2e + integration (testing) → gates unit/api/integration/e2e   phase: testing
  └─▶ debug_failure ×≤3 per failing gate (debugging)                   phase: debugging
review_code (code_review) ∥ security_review (security)                 phase: reviewing
generate_devops (devops) ∥ generate_docs (documentation)
final_validation (code): requirements_coverage + build + runtime + all mandatory gates → checkpoint "final"
```

### 14.2 Mode B — modernize existing repository (`run_kind = modernize`)

```
import + baseline (code): clone/unpack into sandbox → baseline commit + tag aif/baseline (immutable)
index (code, 14) ─▶ analyze_repository tasks (research/architect) ∥:
     architecture report · dependency inventory · API inventory · DB inventory · feature inventory
     · technical debt · security (security role + scanners) · code quality (code_review role)
baseline gates (code): install, compile, unit_tests, api_tests on the untouched baseline → recorded as reference
recommendations (architect) → user selects operations → [approval: plan] (+ dependency_major_upgrade where applicable)
per selected operation: impact_analysis (architect) → implement_backend/implement_frontend (writers) → generate_tests (testing)
regression_tests vs baseline (code) → debug_failure loop → review_code ∥ security_review → generate_docs (change report) → final_validation
```

### 14.3 Mode C — migrate stack (`run_kind = migrate`)

```
import + baseline (as B) → extract_app_model (migration, per source module ∥) → AppModel IR (15)
characterization capture (testing + code): run source app in sandbox where possible, record HTTP golden masters
mapping + migration architecture (architect + migration) → [approval: plan]
scaffold target (integrator) → design_database (database: schema conversion + data migration scripts)
migrate_module ×N (migration)  ∥ per module, ordered by AppModel dependency graph
generate_tests (testing): contract tests from IR + ported unit tests
equivalence gate (code; replay golden masters against target) → equivalence_triage → debug_failure loop
review_code ∥ security_review → generate_docs (migration report) → final_validation (+ equivalence mandatory)
```

### 14.4 Feature addition (`run_kind = feature`)

```
impact_analysis (architect; routed per 06 §6.4, escalates on high complexity): relevant modules (code.related), conventions, DB/API/UI changes, risk
  → plan diff → [approval: plan] (+ destructive_db_change if detected)
design_database? → implement_db_migration? (database) → implement_backend/implement_frontend (writers ∥) → generate_tests (testing)
regression_tests (code): full existing suite + baseline comparison → debug_failure loop
review_code ∥ security_review → generate_docs (change report) → final_validation
```

---
**Related:** [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [06 Model Strategy](06_AI_MODEL_STRATEGY.md) · [07 Token Optimization](07_TOKEN_OPTIMIZATION.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [14 Context Management](14_PROJECT_CONTEXT_MANAGEMENT.md) · [15 Migration Engine](15_MIGRATION_ENGINE.md)
