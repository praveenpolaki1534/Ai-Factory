# 18 · Intelligent Transformation (Migrate, extended)

> **Status:** T0–T7 built on `platform/transformation`; T8 run live in part (§19) · **Owner:** platform · **Last updated:** 2026-11-26
> **Applies to:** `platform/` · Requirements prefix `FR-TRN-nn` · Extends [15](15_MIGRATION_ENGINE.md) (Mode C) and reuses [17](17_EXTEND_EXISTING_APPLICATION.md) (Mode D)

The brief asks for more than a stack migration. Before any code is written, the platform should understand the business, research better approaches, find commercial opportunities, compare strategies, write a PRD and show a clickable prototype. The person approves each recommendation on its own. Only then does the platform migrate, and it migrates only what was approved.

This document records what the platform already does, what is missing, the decisions that keep cost and risk down, and the phases T0–T8. No code exists for it yet.

---

## 1. What already exists, and what is missing

The facts below were read from `platform/main` at `bde632dc`.

### 1.1 Today's migration, end to end

1. **Creation** (`frontend/src/features/projects/creation/CreateProjectPage.tsx`):
   - The person enters the source (Git URL, branch and token, or a ZIP) and picks From and To stacks.
   - The platform imports the source and runs a source analysis.
   - The person lands on the Source Analysis page.
2. **Starting the migration** (`features/analysis/AnalysisPage.tsx`, `UiChoice.tsx`): the person keeps the same UI or picks one of four layout templates, then presses *Start migration*.
   - The request always sends FastAPI + React, whatever the person chose at creation (`analysis/queries.ts:434`).
   - The API accepts nothing else (`api/v1/migrations.py:_check`). It refuses another target, `incremental`, `schema_and_sample` and a partial scope with `422 unsupported`.
3. **Planning, with no model call** (`agents/migration.py:plan_migration`):
   - Extracts the AppModel (Laravel, ASP.NET Core, Express, Flask, Spring Boot).
   - Maps each element through the catalogues (`migration/compat.py`, five pair catalogues).
   - Runs the source in a sandbox: lists routes, records golden cases, snapshots seed data and photographs screens.
   - Writes one confirmed requirement per element.
   - Builds a fixed task graph (`migration/plan.py`).
   - The plan approval is mandatory.
4. **Build:** LLM agents take the tasks (migration role, t3). The final gates are `equivalence`, `visual_parity`, `requirements_coverage` and `api_contract`.
5. **Report:** `migration/report.py` produces Markdown and JSON.

### 1.2 Brief areas against the platform

| Brief area | Already in the platform | Missing |
|---|---|---|
| **1 Reverse engineering** | AppModel: modules, use cases, entities, endpoints, schemas, auth, roles, policies, jobs, screens, with provenance and confidence (`analysis/appmodel.py`). Eight deterministic reports: feature, API, DB, dependency, architecture, security, tech debt, code quality (`analysis/reports.py`). The nine-document knowledge base: discovery, workflows, roles, component catalog, frontend-to-API map, module graph (`knowledge/*`). | AppModel `business_rules`, `events` and `integrations` are always empty (`appmodel.py:85-88`); the LLM enrichment of 15 §5.2 was never built. **A migrate run neither builds nor reads the knowledge base** (`planner.py:1157` returns before it). The eight reports are stored by the source analysis that precedes a migration (`agents/analysis.py`), not by `plan_migration`. No purpose or objectives, no user journeys, no revenue signals, no redundancy findings, no "verified vs assumed" view. |
| **2 R&D** | The `research` role exists (t2) and is granted `web.research` (`playbooks/agents.yaml:51`). | **`web.research` is not implemented** (`tools/specs.py:684`, `PLANNED_TOOLS`). Agents have no internet: the sandbox refuses `://` and the Claude-session backend strips WebFetch. No evidence model and no research cache. |
| **3 Ten-year vision** | Phases and releases for builds (`requirements/phases.py`, at most 9 releases). | Nothing strategic: no horizons, scenarios or trigger signals. |
| **4 Process simplification** | `knowledge/logic.py` reads workflows (state sets, action endpoints) and role checks. | No before/after workflow comparison and no automation candidates. |
| **5 Services and monetization** | Module graph with edges and hubs (`knowledge/modules.py`); third-party services, payments among them, from `knowledge/discovery.py`. | No extraction rule, no coupling score per module, no opportunity cards (customers, pricing, demand, effort, run cost). |
| **6 Multiple strategies** | `strategy` (`complete` only), `preservation` (strict / contract / rewrite_ui), UI layouts, 13 modernize operations. | Nothing proposes or compares alternatives. **Incremental (strangler) is designed (15 §10) but not built.** |
| **7 PRD** | Scope proposals (prd / standard / extra tiers), requirements with acceptance criteria, contradiction questions, spec score, sprints. | No PRD for a migration. Requirements are not classed as existing, mandatory, improvement or future. |
| **8 Prototype** | Live preview of built apps (`preview/`), source screenshots, layout miniatures (`UiChoice`), brand style catalog with live miniatures (`features/brand/StylePreview.tsx`, 10 styles). | No prototype before the build and no side-by-side compare. The migration UI choice does not use the brand styles. |
| **9 Review and approval** | Approvals with hashed payloads, approve or reject, a note, 7-day expiry (`orchestrator/approvals.py`). Scope items are selected per item and approved together. Requirements can be edited one at a time. | **No decision per recommendation** (approve, reject, edit or defer each one), no versioned document with diffs, and no "nothing is built until the dossier is approved" rule. |
| **10 Agents and office** | 16 roles with versioned playbooks; the office renders any role the backend reports and gives unknown roles a spare desk (`features/office/layout.ts:506`). Prompt caching with three breakpoints, six context layers with budgets, a budget chain (org → project → run → task). | No product strategy, business innovation or cost role. A new role touches about ten places, including four DB CHECK constraints (§6.4). |
| **11 Execution** | Equivalence, data load and checksum, DB effects, visual parity, requirements coverage, regression against a baseline for feature runs, change report, versions and restore, ZIP export, push to a branch. | Execution does not know about approved improvements. There is no follow-up from "migrated" to "improved". |

**Target stacks:** one kit exists (`platform/kits/fastapi-react`). This plan does not add targets (§2, decision 10).

---

## 2. Decisions

1. **Transformation is a run that writes documents, not code.**
   - A new run kind, `transform`, produces a versioned **transformation dossier**: reverse-engineering report, business analysis, research, strategies, opportunities, roadmap, PRD and prototype.
   - It never writes target code.
   - The code migration stays today's `migrate` run, fed by the approved dossier.
   - This keeps the office, budgets, events, resumability and task leases for free, and leaves `migrate` intact.
2. **Parity first, improvements after.**
   - The `migrate` run preserves behaviour, and the `equivalence` gate proves it.
   - Each approved improvement then becomes a follow-up **feature run on the migrated project**, held to the migrated version as its baseline (17 §5.2).
   - Mixing redesign into the migration would make "behaviour preserved" impossible to prove.
   - The one exception is approved **known differences** (15 §5.9, never built). The dossier approval carries them, which fills that gap too.
3. **Deterministic first, then a model over summaries.** Code facts come from the existing extractors and the knowledge base at no model cost. Agents read the knowledge documents, AppModel slices and reports, not source files. Source excerpts are fetched only by `source_refs`.
4. **Every claim carries its evidence class:**
   - `code`: a file and line;
   - `runtime`: a golden case or screenshot;
   - `web`: a URL with retrieval date and quote;
   - `client`: an answer the person gave;
   - `assumption`.

   A number, such as a price, demand figure or saving, without `web` or `client` evidence is shown as an assumption, never as fact. "Verified business logic" means `code` or `runtime` evidence.
5. **Recommendations are rows, not prose.** Each finding or recommendation is a dossier item with:
   - a stable key and a revision;
   - a status: proposed, approved, rejected, deferred or edited;
   - its evidence.

   Documents (PRD, roadmap) are rendered from the items. Per-item decisions, edits, versions and diffs are then simple, and editing one item regenerates only the sections that depend on it.
6. **Reuse roles; add three.** Nine of the brief's twelve agents are existing roles under the brief's names (§5). Only Product Strategy, Business Innovation and Cost Optimization are new roles.
7. **The prototype is data rendered by a fixed renderer.**
   - The prototype is a JSON spec (screens, navigation, components, fields, actions, sample data, change markers), derived without a model from the AppModel screens plus the approved changes.
   - A prebuilt renderer draws it in the chosen brand style.
   - Only new or redesigned screens cost model calls.
   - No `npm install` or app build per prototype, and specs diff cleanly between versions.
8. **Research is opt-in and honest offline.**
   - `web.research` needs an organization-configured search provider and the egress opt-in.
   - Without them, R&D runs on the platform's own catalogues, and every market or competitor claim is marked "not researched".
   - Fetched pages are untrusted text (09): scanned, quoted, never followed as instructions.
9. **Modular monolith by default.**
   - Service extraction is recommended only when a module passes the extraction rule (§4.5): low coupling from the module graph, its own data, a distinct scaling or release need, and, for a commercial service, demand evidence.
   - Otherwise the recommendation is "keep as a module with a clean boundary".
10. **No new target stacks in this plan.**
    - The dossier can recommend a stack the platform cannot build. It says so and marks that strategy **not executable here**.
    - Adding kits (Django, NestJS, Next.js) is a separate track.
    - The creation page stops implying otherwise (T0).
11. **Long-term horizons are scenarios.** Years 3–10 carry confidence, trigger signals ("revisit when X") and assumptions, never dates or commitments.

---

## 3. Flow

```
import ─▶ analysis (exists) ─▶ TRANSFORM RUN ─────────────────────────────────────────────────┐
                                │ T1 reverse engineering ─▶ business analysis                │
                                │        │                         │                         │
                                │        ▼                         ▼                         │
                                │   T2 research ──▶ T3 strategy · innovation · cost          │
                                │                                  │                         │
                                │                                  ▼                         │
                                │                    T4 PRD ──▶ T5 prototype                 │
                                └──────────────────────────────────┬─────────────────────────┘
                                                                   ▼
                     REVIEW WORKSPACE: approve / reject / edit / defer each item; versions + diffs
                                                                   │ approval `transformation` (T6)
                                                                   ▼
                     MIGRATE RUN (exists): parity, equivalence, known differences from the dossier
                                                                   │
                                                                   ▼
                     FEATURE RUNS per approved improvement group, baselined on the migrated version
                                                                   │
                                                                   ▼
                     delivery: code, preview, reports, dossier, PRD, roadmap, runbook, rollback
```

The transform run is a task DAG like any other, so the office shows each agent at work. Its tasks are listed in §4.

---

## 4. The transformation dossier

### 4.1 Inputs

- **The source.** Import and analysis exist.
- **The business context** (all optional, each named in the dossier when missing):
  - objectives;
  - target users and markets;
  - budget range;
  - timeline;
  - team size;
  - compliance regimes (GDPR, HIPAA, PCI DSS, SOC 2);
  - must-not-change constraints;
  - a preferred target stack.
- **Depth:**
  - **Quick:** reverse engineering, business analysis, two strategies, PRD.
  - **Standard:** adds research, all five strategies, opportunities, roadmap and the prototype.
  - **Deep:** adds more research queries, per-module opportunity analysis and compliance mapping.

  Depth sets which tasks the plan contains and the budget cap.

### 4.2 Tasks and agents

| Task (`task_type`) | Role | Tier | Reads | Writes (dossier sections) |
|---|---|---|---|---|
| `reverse_engineer` | deterministic + `migration` | none; t3 only for business rules | AppModel, eight reports, knowledge base, `source_refs` excerpts | Purpose and objectives (inferred, marked), modules, business rules, roles and permissions matrix, journeys, data model, APIs and integrations, events and jobs, UI patterns, tech debt and risks, redundancy and over-complex flows, revenue signals. Business rules are dossier items with their evidence and confidence, deterministic facts winning (15 §5.2); the AppModel artifact stays as the analysis wrote it. |
| `business_analysis` | `requirements_analyst` | t2 | RE sections | Workflows as current-state flows, pain points (steps, hand-offs, manual operations), current requirements, verified / assumed / missing split, questions for the person (existing question machinery, at most 10) |
| `research` | `research` (+ `web.research`) | t2 | RE + BA summary, client context | Competitors and standards, alternative approaches, automation and AI opportunities, infrastructure and operating cost options, performance, security and scale practices, new segments. Each claim with evidence. |
| `compliance_review` | `security` | t2 (t3 for critical paths) | security report, data model, roles, client regimes | Security risks, compliance gaps per regime, mandatory controls for the target |
| `architecture_options` | `architect` | t3 | all above | Target architecture per strategy, module boundaries, the extraction rule's verdict per module, data migration approach |
| `process_redesign` | `innovation` (new) | t2 | BA workflows, research | Current against proposed workflow per process (steps, roles, automation, decision support), benefits and risks |
| `opportunities` | `innovation` (new) | t2 | modules, extraction verdicts, research | Service and monetization cards (§4.5) |
| `cost_model` | `cost_analyst` (new) | t1 over deterministic numbers | plan sizes, estimate history, pricing table | Platform AI cost (p25–p75), team effort at the org's rates, infrastructure run cost per strategy, savings per recommendation |
| `strategy` | `strategist` (new) | t3 | everything | Five strategies compared (§4.4), the recommendation with reasons, the ten-year roadmap (§4.6) |
| `prd` | `requirements_analyst` + deterministic render | t2 | approved and proposed items | PRD (§4.7) |
| `prototype_spec` | deterministic + `uiux` for changed screens | t2 | AppModel screens, layouts, brand style, approved UI items | Prototype spec (§4.8) |

Dependencies follow the table's order. `research` and `compliance_review` run in parallel, and `process_redesign`, `opportunities` and `cost_model` run in parallel after `architecture_options`.

### 4.3 Dossier items

Every recommendation, finding and requirement is an item with these fields:

- `key`: `RE-`, `BA-`, `RD-`, `PR-`, `OP-`, `ST-`, `RM-`, `RQ-`, `UI-`;
- `section`;
- `class`: `existing`, `mandatory` (needed to migrate), `improvement` or `future`;
- `title` and body;
- `evidence[]` (decision 4);
- `confidence`;
- for recommendations, structured fields:
  - why;
  - expected impact;
  - complexity (S/M/L/XL);
  - cost range with its basis;
  - risks;
  - horizon;
  - dependencies on other items;
- `status`, with who decided it and when, and a note.

An edit makes a new revision of the item, and the old one is kept. Items whose dependencies changed are marked *stale* and are regenerated on request. Only their tasks re-run, each with an input hash, so unchanged inputs cost nothing.

### 4.4 Strategies

The strategy section compares the five brief strategies and maps each to what the platform executes:

| Strategy | Executed as | Executable today |
|---|---|---|
| Direct migration | `migrate`: complete, preservation strict, same UI | Yes |
| Intelligent modernization | `migrate` with a modernized layout and brand style, then feature runs for approved architecture, performance, security and test items | Yes |
| Business transformation | the above plus feature runs for approved process redesigns, with known differences approved in the dossier | Yes |
| Platform transformation | the above plus service-ready module boundaries and a public API for each module that passes extraction; separate deployables are a later track | Partly: built as modules with their own API inside one deployable |
| Incremental migration | `migrate` with `strategy = incremental`, using the routing layer of 15 §10 | Partly (§18): the shared-database phase and production cut-over are the customer's |

Each strategy has scores, and each score states its basis:

- development cost;
- duration;
- complexity;
- business value;
- scalability;
- maintainability;
- operational risk;
- growth potential.

Cost and duration come from `cost_model` (deterministic estimates and the organization's rates). The qualitative scores come from the strategist, with reasons tied to items. The recommendation names the client inputs it used, and the assumptions it made where inputs were missing.

### 4.5 Services and monetization

**The extraction rule.** A module is a candidate service only when all four hold:

1. coupling below a threshold in the module graph: in-degree, out-degree and shared tables;
2. its own entities, or a clean split of them;
3. a distinct scaling, release or ownership need, from evidence or the person's input;
4. for a commercial offer, demand evidence (`web` or `client`).

A module that fails stays a module, and the card says why.

**Each opportunity card has:**

- capability (payments, documents, notifications, an industry engine…);
- offer form: microservice, API product, SaaS, white label, subscription, usage-based API, integration;
- target customers;
- pricing models;
- demand evidence;
- development effort;
- operating cost;
- competitive advantage;
- risks;
- a verdict: pursue, explore or keep internal.

### 4.6 Roadmap

The roadmap has four horizons from the brief: 0–1 years, 1–3, 3–5 and 5–10. Each roadmap item links to the items it builds on. Years 0–1 are concrete, made of approved items mapped to runs. Later horizons are scenarios, with confidence, trigger signals and assumptions (decision 11). The architecture section names the extension points the near-term design keeps open, and it never builds them early.

### 4.7 PRD

The PRD is rendered from the items and covers the brief's sections, from executive summary to innovation roadmap. Its requirements are grouped by class: **existing** (the preservation contract), **mandatory migration**, **approved improvements** and **optional future**.

Requirements become `project_requirements` rows with the class and the item key:

- Existing AppModel requirements stay as they are today.
- Acceptance criteria and traceability use the existing machinery and the `requirements_coverage` gate.
- Sprints use `orchestrator/sprints.py` and releases use `requirements/phases.py`.
- Testing, deployment and rollback sections come from the strategy and the gates the plan will run.

The PRD is versioned with the dossier, and the review workspace shows the diff between versions.

### 4.8 Prototype

**The spec** is built without a model from:

- AppModel screens, layouts and forms;
- the chosen layout (`migration/ui.py`);
- the brand style and theme (`brand/styles.py`);
- the seed snapshot's shapes, never real rows. Sample values are generated.

Screens a recommendation changes or adds get a `uiux` pass that edits the spec, not code. Each change carries a marker linking to its item.

**The renderer** is a prebuilt React bundle (`platform/kits/prototype-renderer`) that uses the kit's components and the style layer. Preview serves it with the spec, so no install and no build happen per prototype.

**In the review workspace:**

- **Compare** shows the source screen (the analysis screenshot, where the source ran) beside the proposed screen.
- **Current / Proposed** switches the whole prototype between the two.
- Each change marker opens its item to approve or reject.

---

## 5. Agents in the office

| Brief agent | Platform role | New? | Notes |
|---|---|---|---|
| Reverse Engineering | deterministic analysis + `migration` | no | t3 only for business-rule enrichment |
| Business Analyst | `requirements_analyst` | no | playbook section for current-state workflows |
| R&D | `research` | no | needs `web.research` (T2) |
| Product Strategy | `strategist` | **yes** | t3, analyst kind, writes `docs/transformation/**` |
| Business Innovation | `innovation` | **yes** | t2, analyst |
| Solution Architect | `architect` | no | adds the strategy options section |
| UI/UX Designer | `uiux` | no | edits the prototype spec |
| Security and Compliance | `security` | no | compliance regimes section |
| Migration Planning | `migration/plan.py` + `orchestrator` | no | deterministic plan, unchanged |
| Cost Optimization | `cost_analyst` | **yes** | t1, judge; reads numbers, never invents them |
| Development | `backend_dev`, `frontend_dev`, `integrator`, `database` | no | |
| Quality Assurance | `testing`, `code_review` | no | |

In a transform run, the office labels the existing desks with the brief's names (a persona map per run kind in `features/execution/roles.ts`) and seats the three new roles in a Strategy room. The deliverables panel lists the dossier sections as they land, with their item counts and evidence mix.

**Token discipline:**

- **A shared dossier context.** One context pack is built once per run (RE summary, BA summary, client context) and sits in the cached prefix (bp2) for every strategy-side task.
- **Summaries, not code.** Tasks read summaries; code is read only by `source_refs`.
- **A shared research cache.** Results are cached per organization (query, URL, retrieved date, quote), and each task reuses them before searching again.
- **Input hashes** skip regeneration when nothing changed.
- **A depth-set budget.** Each depth has its budget, stated in the estimate before the run starts and enforced by the existing chain. The targets are set in T8 from measured runs, not guessed here.

---

## 6. Model, API and UI

### 6.1 Data (one migration, additive)

New tables:

- **`transformation_dossiers`**: project, run, `version`, `parent_version`, status (`draft`, `in_review`, `approved`, `superseded`), client context, depth, `selected_strategy`, the PRD and prototype artifact ids, `approval_id`, `inputs_hash`.
- **`dossier_items`**: dossier, `key`, `revision`, section, class, title, `body_md`, `data` (jsonb), `evidence` (jsonb), confidence, status, `stale`, `decided_by`, `decided_at`, note. `UNIQUE (dossier_id, key, revision)`.
- **`research_sources`**: org-scoped cache of query, URL, title, quote, `retrieved_at`, content hash and scan verdict. RLS by organization; never shared across organizations.

CHECK constraints widened:

- run kind `transform`;
- approval kind `transformation`;
- the three new roles;
- task types `reverse_engineer`, `business_analysis`, `research`, `compliance_review`, `architecture_options`, `process_redesign`, `opportunities`, `cost_model`, `strategy`, `prd`, `prototype_spec`.

### 6.2 API (13 §2.x additions)

- `POST /projects/{id}/transform`: context, depth and budget. Starts a transform run.
- `GET /projects/{id}/dossiers`, `GET …/dossiers/{version}`, `GET …/dossiers/{a}/diff/{b}`.
- `PATCH …/dossier-items/{key}`: decide or edit, which makes a new revision.
- `POST …/dossiers/{version}/regenerate`: stale sections only.
- `POST …/dossiers/{version}/submit`: creates the `transformation` approval. The hashed payload is the selected strategy, approved items, PRD version and prototype version.
- `GET …/dossiers/{version}/prototype`: the spec and a preview URL.
- `POST /projects/{id}/migrate` accepts `dossier_version`. When the project has a transformation, the migration is refused until that dossier is approved.

### 6.3 UI

- **Creation:** Migrate gets an optional *Business context* step and a depth choice. The target stack picker shows only what the platform can build, and names the rest as "recommendable, not buildable".
- **Transformation** page (new) with these sections:
  - the review workspace: report, analysis, R&D, strategies, opportunities, cost, roadmap, PRD, prototype;
  - per item: approve, reject, edit or defer, plus the evidence chips (code, runtime, web, client, assumption);
  - a version picker and diff;
  - "Submit for approval".
- **Prototype** viewer: Current / Proposed, Compare with the source screens, the brand style picker, and change markers.
- **Inbox:** the `transformation` approval card summarises counts by class and status, the strategy and the cost.

### 6.4 Places a new role touches (from the audit)

1. `playbooks/agents.yaml`
2. `playbooks/roles/<role>.md`
3. `playbooks/manifest.yaml`
4. `playbooks/check_manifest.py:AGENT_ROLES`
5. `orchestrator/plan.py:PLANNER_ROLES`, `TASK_ROLES`
6. `llm/seed/routing.yaml`
7. `api/v1/projects.py:TaskRole`
8. the CHECK constraints first defined in migrations 0008, 0009 and 0015
9. `features/execution/roles.ts`, `features/office/layout.ts`
10. `tests/unit/test_agents.py`, `test_tool_manifest.py`, `office/layout.test.ts`

---

## 7. Requirements

| ID | Requirement | Phase | Acceptance |
|---|---|---|---|
| FR-TRN-01 | Migrate offers only targets the platform builds; others are recommendable only | T0 | The creation page and the API agree; no hard-coded target in the start request |
| FR-TRN-02 | A source analysis queues the knowledge base of the commit it read, beside the eight reports it already stores | T0 | One `knowledge_build` job per analysed commit |
| FR-TRN-03 | `transform` run producing a versioned dossier; never writes target code | T1 | Run diff touches only `docs/transformation/**` |
| FR-TRN-04 | Reverse engineering fills business rules, events and integrations with evidence and confidence; deterministic facts win | T1 | laravel-mini: known rules found with `source_refs`; a contradicting LLM claim is dropped and logged |
| FR-TRN-05 | Every item shows its evidence class; numbers without `web`/`client` evidence are assumptions | T1 | Unit test on the renderer; UI chips |
| FR-TRN-06 | Per-item approve, reject, edit or defer; revisions; diffs between dossier versions | T1 | Edit → new revision, dependants stale, regenerate re-runs only them |
| FR-TRN-07 | `web.research` with an org provider, egress opt-in, injection scan, citations, org cache | T2 | No provider → "not researched" labels; cached query reused at no cost |
| FR-TRN-08 | Five strategies compared on eight criteria with stated basis; a recommendation with reasons | T3 | Each score references items or estimates |
| FR-TRN-09 | Process before/after, extraction rule, opportunity cards, ten-year roadmap as scenarios | T3 | A module failing the rule is never proposed as a service |
| FR-TRN-10 | PRD with the four classes, traceability to requirements, sprints, test/deploy/rollback | T4 | Requirements rows carry class and item key; coverage gate counts them |
| FR-TRN-11 | Prototype from a spec in the chosen brand style; Current/Proposed; compare with source screens | T5 | No model call for unchanged screens; spec diff between versions |
| FR-TRN-12 | No migration before the dossier approval; the approval hash covers strategy, items, PRD and prototype versions | T6 | `POST /migrate` refused before; stale hash refused |
| FR-TRN-13 | Approved known differences reach the equivalence gate | T6 | An approved difference is excluded from the denominator and reported |
| FR-TRN-14 | Approved improvements become baselined feature runs on the migrated version, in roadmap order | T6 | Each run's regression baseline is the migrated version |
| FR-TRN-15 | Incremental strategy with a generated routing layer and side-by-side equivalence | T7 | Module cut-over checklist (15 §10) evidenced in the sandbox |
| FR-TRN-16 | Delivery bundle adds dossier, PRD, roadmap and prototype spec to the export | T6 | Export ZIP contents test |
| FR-TRN-17 | Everything without the transformation still works as today | all | Existing migrate tests unchanged and green |

---

## 8. Phases

Each phase is one branch and is merged when its exit criteria pass, like E1–E15. No phase changes the behaviour of an existing migrate run unless that run opts in through a dossier.

| Phase | Scope | Exit criteria |
|---|---|---|
| **T0** Groundwork | Remove the hard-coded target from the start request, and make the creation page honest about targets. Build the knowledge base when a source is analysed. Fill AppModel `integrations` and `events` from the discovery and extractor facts (no model). | FR-TRN-01, 02 |
| **T1** Dossier and review workspace | The `transform` run kind and its migration. Dossier and item tables and API. Tasks `reverse_engineer` (business-rule enrichment, 15 §5.2) and `business_analysis`. The Transformation page with per-item decisions, revisions and diffs. The office persona map. | FR-TRN-03 to 06 |
| **T2** Research | The `web.research` tool, worker side, for both agent backends: provider adapter, egress rules, injection scan, quotes and citations, org cache. The research task and the evidence policy in the playbooks. The `compliance_review` task. | FR-TRN-07 |
| **T3** Strategy | The roles `strategist`, `innovation` and `cost_analyst`, in the same migration as T1's widening where possible. Tasks `architecture_options`, `process_redesign`, `opportunities`, `cost_model` and `strategy`. The extraction rule over the module graph. The pricing table and org rate settings. | FR-TRN-08, 09 |
| **T4** PRD | PRD rendering, requirement classes and item keys, sprints and releases, versions and diff. | FR-TRN-10 |
| **T5** Prototype | Prototype spec builder, the prebuilt renderer kit, preview serving, Current/Proposed and Compare, brand styles, `uiux` edits for changed screens. | FR-TRN-11 |
| **T6** Approval and execution | The `transformation` approval. The migrate run driven by the dossier, with known differences. Follow-up feature runs per improvement group. The delivery bundle. | FR-TRN-12, 13, 14, 16 |
| **T7** Incremental | The routing layer, shared-DB phase, side-by-side equivalence and cut-over runbook (15 §10). | FR-TRN-15 |
| **T8** Verification | End to end on a real repository with the person's account: cost and time per depth measured, budget targets set, evals of evidence quality (a sample of claims checked by hand), office walkthrough. | All; a report like doc 17 §24 |

T0 is safe to start at once. T1 and T2 can run in parallel worktrees after T0. T3 needs both, T4 and T5 need T3, and T6 needs T4 and T5. T7 is independent of T1–T6 and can be scheduled whenever incremental migration is wanted.

---

## 9. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Invented market facts or prices | Bad business decisions | Evidence classes; numbers without `web`/`client` evidence are assumptions; T8 hand-checks a sample |
| Prompt injection through fetched pages | Agent misdirected | Scan, quotes only, no tool calls taken from page text, the research role has no write tools |
| Token cost on large applications | Budget exhausted | Deterministic first, summaries not code, a shared cached prefix, research cache, input hashes, depth budgets |
| Over-engineering (services everywhere) | Cost and fragility for the client | Modular monolith default and the extraction rule |
| Redesign hides behaviour changes | Client's business broken | Parity first; improvements are separate baselined runs; known differences need approval |
| Recommending stacks the platform cannot build | Expectation gap | "Not executable here" label; creation page honest (T0) |
| Long-term roadmap read as promises | Credibility | Scenarios with confidence and trigger signals |

---

## 10. Open questions for the owner

1. **Search provider.** Decided in T2: the operator sets `AIFP_RESEARCH_PROVIDER` (`brave`, `tavily`, or the keyless and free `duckduckgo`) and its key. Research is off until then, and a dossier says so. Still open: whether each organization should bring its own key (sealed like a model provider's).
2. **Team-cost rates.** Decided in T3: the person starting a study may state what a person-day costs them (`day_rate_usd` in the business context). Without it, people's time is shown in days only.
3. **Migration numbering.** `platform/enterprise` (brand kit 0048, sprint sync 0049) is not merged. Merging it first lets T1's migration follow it cleanly.
4. **Incremental (T7):** is it part of this track or scheduled separately?
5. **More target kits:** a separate track, or should one (for example NestJS or Next.js) join this plan?

## 11. T0 status (2026-11-26, branch `platform/transformation`)

**Built.**

- **AppModel 1.5.0** (`aifp/analysis/signals.py`, called from `analysis/extract.py`), with no model:
  - `integrations`: one per outside service, from configuration keys with a known prefix (`MAIL_HOST`, `STRIPE_SECRET`) and SDK packages in the manifests (npm, Composer, pip, Maven, Gradle, NuGet). 28 services in 14 kinds. The application's own database is never an integration.
  - `events`: Laravel event classes, listeners and dispatches; Spring `@EventListener` and `publishEvent`; MediatR handlers and `Publish`; Node emitters (stream and server events left out); blinker signals. An event with both a listener and a dispatch gets confidence 0.9, otherwise 0.7.
  - `business_rules` stays empty here: T1's reverse engineering fills it.
  - The compatibility matrix lists only the element kinds it classifies, so the new lists cannot fail a migration's planning.
- **The knowledge base** is queued when a source analysis has read a commit (`agents/analysis.py`), once per commit, for any stack.
- **`GET /migration/targets`** lists the stacks a migration can be built to (today one: FastAPI + React + PostgreSQL), the same constant `POST …/migrate` checks against.
- **Web UI:**
  - The start request sends the listed target instead of a literal in the page.
  - The Source Analysis page names the target from the backend and from the job, and says so when the project was created with another one.
  - The creation page marks presets the platform cannot build as "(plan only)" and explains under the To picker when the chosen stack is not buildable.

**Also fixed.** The generated API types were behind `openapi.json` (findings, release report, scope questions). Regenerating them showed that a usage row's `model_config_id` can be null, which the usage card now handles.

**Tests.** `tests/unit/test_signals.py` (4), `test_source_analysis.py` extended (integrations, the queued knowledge build, the targets endpoint), `target.test.ts` (3), the creation page test extended. Backend unit suite: 1,989 passed.

**Decided against.** Storing the reports again in `plan_migration`: the source analysis already stores them for the same commit.

## 12. T1 status (2026-11-26, branch `platform/transformation`)

**Built.** A `transform` run that writes a versioned dossier of reviewable items, with its first two sections, the review workspace and the office names.

**The run.**

- Migration `0050_transformation` (after `0043_tree_hash_text_index`; 0048 and 0049 are `platform/enterprise`'s):
  - tables `transformation_dossiers`, `dossier_items` and `research_sources`, each with row-level security;
  - widened checks: run kind `transform`, approval kind `transformation`, the three roles, the eleven section task types.
- `aifp/agents/transform.py` plans the run without a model: one task per section, in the order the sections read each other. The plan has no gates, so the run tags no version and never moves `main`. It needs no plan approval of its own.
- A section's task runs in the task executor in place of the tool loop. It is one structured answer over the facts pack, so budgets, the call limit, the usage ledger, events and the office work as for any task.
- Every section shares the same system prefix (rules, then the application brief), so the prompt cache serves later sections of the same tier.
- Dossier task types and roles are kept out of the model planner's schema (`plan.MODEL_TASK_ROLES`), so an ordinary build can never contain them.
- A stored routing policy now takes the shipped route for a task type added after it was seeded (`llm/policies.py`), instead of the generic fallback.

**The facts pack** (`aifp/transform/facts.py`), built once per commit and kept in the object store: the AppModel, the eight reports, the nine knowledge documents and the commit's file list.

**Sections.**

- **Reverse engineering.**
  - Facts first, with no model: what the application is made of, modules with their use cases, access rules, input rules, the data model, outside services, background work, screens, signs of a revenue model, security findings, technical debt, and what could not be read.
  - Then one model answer over numbered source excerpts adds the purpose, business rules, journeys and needless complexity.
- **Business analysis:** workflows as they are with their manual steps, pain points, requirements as verified, assumed or missing, and up to ten questions for the client.

**What the platform enforces after a writer answers.**

- A citation must point into what the writer was shown. A line number in a file it did not see stands only when the brief printed it. A web entry's address and title come from the stored source, never from the model.
- A business rule with no surviving code line is dropped.
- A rule that contradicts the AppModel on sign-in is dropped and logged as `extraction_conflict`.
- An item with no evidence of its own inherits the evidence of the items it builds on (`via`). Otherwise it is stored as an assumption.
- A figure with no `web` or `client` evidence is flagged (`assumed_figures`).
- What was removed is kept in the section's notes and shown on the page.

**Review** (`aifp/transform/store.py`, `api/v1/transformation.py`).

- Each item is approved, rejected, deferred, edited or answered on its own.
- An edit is a new revision in the person's wording. A writer never replaces it, and finds it by the titles it had before.
- Rejecting or editing an item marks the sections written from its section stale. An item the person words after that is fresh.

**Versions.**

- `regenerate` starts a new version from an earlier one. Every item is carried forward with its decision, and the stale sections and everything written from them are written again.
- A section whose inputs did not change is kept at no model cost (its input hash).
- An unchanged item keeps its key and its decision. A changed one is proposed again, with a note.
- `GET …/dossiers/{a}/diff/{b}` lists what was added, changed and withdrawn.

**Web UI.**

- The **Transformation** page (Plan station):
  - the start form, with the depth and the business context;
  - the version picker, with progress while a study is written;
  - sections with their items, each showing its class, decision, basis and evidence;
  - filters, what changed since the parent version, the stale-sections notice, and the Markdown download.
- The Source Analysis page points to it.
- In the office, the three new roles have desks, and a study's agents carry the brief's names (`roleName`).
- The hall seats nine at a table.

**Tests.** `tests/unit/test_transform.py` (22), `tests/integration/test_transformation.py` (3: write, review and write again; unchanged inputs cost no call; permissions), `TransformationPage.test.tsx` (6). Backend unit suite 2,014 passed; frontend suite green.

**Found, not fixed.** `tests/scenarios/test_build_from_prompt.py` fails on `platform/main` too (`no script for task 'starter-kit'`): its script predates the starter kit.

**Decided against.**

- Writing the dossier into git: a commit on the run branch would need a checkpoint to reach `main`, and the imported source must stay as it was.
- Filling the AppModel's `business_rules`: the dossier holds them with their decisions, and T6 hands the approved ones to the migration as requirements.

## 13. T2 status (2026-11-26, branch `platform/transformation`)

**Built.** The research and the security-and-compliance sections, and the search service behind research.

**The search service** (`aifp/transform/research.py`).

- **Off unless configured.** `AIFP_RESEARCH_PROVIDER` (`brave`, `tavily`, or the keyless and free `duckduckgo`) and `AIFP_RESEARCH_API_KEY`. `GET /transformation/sections` reports whether it is on, and the start form says so before a study begins.
- **What leaves the platform** is the search text only. A query is dropped, and the drop noted, when it:
  - names the client: the project's name or the application's own name, when the name is one that identifies someone. A made-up or compound name does; an everyday word (`Blog`) or an acronym (`CRM`) does not;
  - contains a host name, an e-mail address or an identifier-shaped token.
- **What comes back is untrusted.** Titles and passages are reduced to plain text and scanned for instructions aimed at AI tools. A critical finding drops the result.
- **Kept per organization** in `research_sources` for 14 days. The same question asked again makes no call.
- **Outbound rules** apply to every call: https, a DNS name, no private address, pinned to the checked addresses, no redirects.
- **A provider error** carries its status only, never the key or the response body.

**Research section** (role `research`).

1. One structured answer proposes general questions (6 for standard, 12 for deep).
2. The platform filters, searches and numbers the sources.
3. A second answer writes the findings, citing sources by number.

The checks on what it writes:

- A web entry's address, title, passage and date are the stored ones.
- A finding about competitors, standards, prices or segments with no source left is shown as an assumption even when it builds on code items (`basis_cap`). A finding that follows from the code alone keeps the code's basis.
- Without a provider, only step 3 runs, over the code's facts, and the section opens with "No web research was done".

**Security and compliance section** (role `security`).

- The personal data and credentials each entity holds are listed from field names, with no model.
- One answer then gives the risks to leave behind, the controls each named regime asks for (met, partly, missing or unknown), and what the target must do.
- A control for a regime the client did not name is dropped. With no regime named, only `baseline` controls stand.
- What a regime asks is general knowledge, so a control is never shown as verified, and its text says to confirm with the client's compliance owner.

**Also.**

- `basis_cap` in an item's data caps the basis it is shown with. A claim about the world outside the code can list the code it was judged against and still be an assumption.
- A dossier section written by a reviewer role no longer goes through the executor's code-review path.

**Tests.** `tests/unit/test_transform_research.py` (11), two more in `tests/integration/test_transformation.py` (research with a provider: filtered queries, a dropped trap result, a failed search, cited and uncited findings, cache reuse, compliance; and research without a provider).

**Decided against.**

- **The `web.research` agent tool** (it stays in `PLANNED_TOOLS`): the search is a step of the worker, so no model browses on its own and nothing a page says can make it call a tool.
- **Fetching the result pages:** the provider's passage is what is quoted. A page fetch would add the outbound risk of arbitrary hosts for little gain at this depth.

## 14. T3 status (2026-11-26, branch `platform/transformation`)

**Built.** Six sections: architecture options, process simplification, services and monetization, cost, the strategies and the roadmap. In each, the platform states what it can compute, the writer adds judgement, and the judgement is held to rules.

**What the platform computes** (`aifp/transform/strategies.py`, no model).

- **The five strategies:** each with how the platform executes it, the migration it would start, the kinds of approved items it builds afterwards, and whether it is executable today. Direct, modernization and business transformation: yes. Platform: partly (services are built as modules with their own API inside one deployable). Incremental: no, until T7.
- **The extraction rule** (§4.5, the two conditions the code can show). A module is a candidate only when:
  - it owns data, and
  - that data is tied to at most one entity of another module (a relation in both directions is one tie).

  On the clinic fixture, Doctor and Patient are candidates and Appointment is not. On the blog fixture, nothing is.
- **What a strategy would plan:** the migration's tasks for the application's size, plus feature-run tasks for each recommendation it carries out, sized S to XL. The run estimator prices them from the organization's finished tasks, or from default figures.
- **Rules of thumb,** each labelled an assumption: person-days for a manual rewrite and for reviewing what the platform builds, and a monthly hosting range by size tier. Money appears only with the day rate the client stated.

**What each writer is held to** (`aifp/agents/transform_strategy.py`).

- **Architecture** (`architect`):
  - The built target and each module's verdict are items of their own.
  - A module the writer would make a service is kept only when its verdict is `candidate`; the others are noted.
  - A preferred stack the platform cannot build is said to be recommendable, not executable here.
- **Process** (`innovation`):
  - A redesign names an analysed workflow, or it is dropped.
  - Today's steps and manual steps come from that workflow's item. Tomorrow's are counted from the proposed steps.
  - A redesign that removes nothing is marked `no_gain`.
- **Opportunities** (`innovation`):
  - An offer that needs a separable service is set to keep internal unless its module passed extraction.
  - `pursue` without a cited source or the client's statement becomes `explore`.
  - A price is flagged as assumed, and the item is never shown as more than an assumption without a source.
- **Cost** (`cost_analyst`, light tier):
  - The writer explains the platform's figures.
  - A driver that states an amount is removed, and a saving that states one is flagged.
- **Strategies** (`strategist`):
  - All five are always listed.
  - Scores are clamped to 1–5, and a score that rests on no item is listed as unsupported.
  - A recommended strategy the platform cannot execute says so, and names what can be started instead.
  - Approving a strategy selects it for the dossier (one at a time).
- **Roadmap** (`strategist`):
  - A first-year entry that builds on no item is marked unanchored.
  - Later horizons are scenarios: confidence capped by horizon (0.7, 0.5, 0.3), trigger signals required, a date flagged, never shown as more than an assumption.

**Also.** The cost section reads the research and compliance recommendations, so a saving can attach to one.

**Web UI.** The start form takes the day rate. The study header names the chosen strategy. A strategy item's approve action reads "Choose this strategy".

**Tests.** `tests/unit/test_transform_strategy.py` (8), one more in `tests/integration/test_transformation.py` (a standard study through all six sections, each rule above asserted, and the strategy selection), one more page test.

**Decided against.**

- **A separate comparison table endpoint:** each strategy item carries its scores in `data.scores`, which the prototype and PRD phases read.
- **Asking the model for figures:** every amount a person sees is either the estimator's, a labelled rule of thumb, or their own day rate.

## 15. T4 status (2026-11-26, branch `platform/transformation`)

**Built.** The requirements section and the PRD document.

**The PRD is assembled, not written as prose** (`aifp/transform/prd.py`). Every statement of substance in it is a dossier item, so the document always says what was decided:

- a rejected item is left out everywhere;
- a deferred item is listed under the optional future, whatever its class was;
- each requirement shows its class, priority, decision, what it rests on and the item it came from.

It has the brief's sections, from the executive summary to the long-term roadmap. Section 11 groups the requirements under four headings: existing (to be preserved), mandatory for the migration, recommended improvements, and optional future. `GET …/dossiers/{version}/prd` serves it as Markdown and `…/prd/summary` gives its figures. Both are computed when asked, so a decision shows at once.

**The requirements section** (`aifp/agents/transform_prd.py`, role `requirements_analyst`).

- **Existing behaviour, with no model.**
  - One requirement per module with its use cases, and one per rule the application enforces. Each is a `must`.
  - Acceptance is the migration's own proof: the equivalence gate, or an allow-and-refuse test.
  - A module or rule a person rejected is not carried.
- **What changes, in one structured answer** over the items a requirement is written for (`prd.requirement_sources`). Those items are:
  - recommendations, risks, unmet controls, decisions, stated needs and first-year roadmap entries a person has not rejected;
  - of the architecture options, only the chosen (or recommended) strategy's.

  The rules on that answer:
  - A requirement names its source item, or it is dropped.
  - Its **class is the source item's**, never the writer's.
  - A mandatory one is phase 1, whatever phase was suggested.
  - One without acceptance criteria is marked.
- **Phases.** Phase 1 is the migration (everything existing and mandatory). Improvements follow in the phases they were given. The optional future is not phased.

**Also.**

- An item that rests only on other items is now shown no stronger than the weakest of them. A requirement written for an unresearched market claim is an assumption, though the claim cites code.
- Choosing another strategy marks the requirements (and the prototype) stale.
- The requirements section also reads the research findings.

**Web UI.** A dossier with requirements has a second view, **Requirements document**: the four class counts, what is still to decide, the strategy and whether it was chosen or only recommended, the phases, the document, and its download.

**Tests.** `tests/unit/test_transform_prd.py` (4), one more in `tests/integration/test_transformation.py` (existing behaviour from the facts, classes from the source items, the document's sections, and a rejection, a deferral and a strategy choice changing it), one more page test.

**Decided against.**

- **Storing the PRD as an artifact per version:** the items are the versioned record, and a stored copy could drift from them. The export (T6) renders it at delivery.
- **Writing `project_requirements` rows now:** they are written when the dossier is approved (T6), so only approved requirements reach the migration. (T6 decided otherwise: see §17.)

## 16. T5 status (2026-11-26, branch `platform/transformation`)

**Built.** The prototype: the application as it is and as proposed, with every visible change an item a person decides on.

**The screens as they are** (`aifp/transform/prototype.py`, no model).

- From the AppModel:
  - a list, a form and a detail screen per module that owns data, from its endpoints and their input rules (a form's fields are the endpoint's validation schema);
  - the pages the templates render.
- A module of endpoints over no data of its own (sign-in, health checks) gets no made-up list.
- A record created under a parent (`POST /posts/{post}/comments`) still gets its form.
- Secrets are never a column.
- Sample values are made up from field names. No row of the client's data is used.
- A stack without a detailed model gets its declared routes, marked approximate.

**A change is an item** (`aifp/agents/transform_prototype.py`, role `uiux`).

- One structured answer says which screens the requirements and process redesigns change, as operations: add or remove a field, a column, an action or a screen, or a note where the system now does something for the person.
- Each becomes a `screen_change` item.
- A change that serves no listed item is dropped. So is an operation on a screen the application does not have.
- A change's class is its source item's.

**The proposed prototype follows the review.** It applies the changes a person has not rejected or deferred. Reject a new screen and it is gone, along with what was done on it.

**Drawn with the application's own CSS, with no script.**

- `GET …/prototype/page` returns one self-contained HTML document: the kit's design system, a theme's tokens and a UI style's layer.
- Screens are shown one at a time by following links (`:target`).
- It is served with `default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox`, and the page shows it in a sandboxed frame.
- "As it is" is drawn in the plain default look on purpose: it is the application's structure, not its appearance.
- "Proposed" uses the project's theme and UI style, or the ones asked for (any of the ten styles, sidebar or top navigation, light or dark).
- `GET …/prototype` lists both sets of screens, the changes and whether each stands.

**Web UI.** A third view, **Prototype**:

- Proposed, As it is, or Side by side;
- the style and layout pickers;
- the counts;
- the screen changes with their decisions, each opening among the items.

**Fixed while building.** The proposal was first drawn on shallow copies of the screens, so it changed the screens it started from. It now works on deep copies, and a test holds it to that.

**Tests.** `tests/unit/test_transform_prototype.py` (6: derivation on the fixtures, operation checks, decisions, escaping and no script, every style draws), one more in `tests/integration/test_transformation.py` (items, both endpoints, the policy header, a rejection and a deferral redrawing it), one more page test.

**Decided against.**

- **A separate renderer kit served by the preview gateway** (§2 decision 7's first sketch): a document the API draws needs no sandbox, no install and no build, and it also opens from the delivered ZIP.
- **Showing the source's screenshots in the frame:** they are on the Source Analysis page. "As it is" here is the structure the proposal is compared against.

## 17. T6 status (2026-11-26, branch `platform/transformation`)

**Built.** The approval of a dossier, and what it starts. Nothing is migrated or built from a study nobody approved.

**Submitting a version** (`aifp/transform/approval.py`, no model).

- `GET …/dossiers/{v}/approval` says whether the version can be submitted and what stands in the way:
  - a section still being written, or stale;
  - no strategy chosen, or one this platform cannot execute (incremental, until T7);
  - a requirement or a screen change nobody decided on. Existing behaviour needs no decision: the migration preserves it.
- `POST …/submit` creates an approval of kind `transformation`. It belongs to no run, and a project maintainer decides it in the inbox.
- Its payload, which the approval's hash covers:
  - the strategy and what the migration is asked for;
  - every approved item with a hash of its content;
  - a hash of the requirements document;
  - the screen changes that stand;
  - the steps after the migration and the known differences.
- A version that waits cannot be edited, decided on or regenerated. `POST …/withdraw` takes it back.
- Approved: the version is read-only and the project's earlier approved version is superseded. Rejected or expired: it is back in review.

**The migration follows the approved version** (`POST …/migrate`, field `dossier_version`).

- A project with a study under review starts no migration (409).
- A project with an approved version migrates only from it (422 without `dossier_version`, or with another version).
- The approved strategy decides what is preserved. One that keeps the UI is always `strict`; one that redesigns it needs a layout.
- A project with no dossier migrates exactly as before.

**Known differences reach the equivalence gate** (FR-TRN-13, fills 15 §5.9).

- A person names, on an item, the endpoints that may answer differently because of it (an endpoint id, or `METHOD /path`, checked against the application's endpoints).
- Approved with the item, they travel in the migration's parameters.
- The gate takes a differing case of such an endpoint out of its counts and its blockers and reports it with the item that accepts it (`equivalence.waive`). A case that answers the same still counts as equal, and a difference nobody approved still fails.
- The migration report's "Known differences" section lists them. It said "None approved" unconditionally before.

**After the migration: one feature run per step** (FR-TRN-14).

- `GET …/execution` lists the migration and the steps, with what can start now and why not.
- A step holds the approved requirements of one phase of the requirements document that are not existing behaviour. Mandatory ones come first.
- `POST …/steps/{n}/start` starts a `feature` run with the step's requirements, their acceptance criteria and the approved screen changes as its brief. It records what the migrated code passes first and is held to it at its final check.
- Steps run in order: the migration must have completed, then each earlier step.
- No table was added. A run names its dossier and step in its parameters.

**The delivery folder** (FR-TRN-16). An export of a project with an approved dossier adds `delivery/transformation/`: the approval record, the dossier, the requirements document, the roadmap and both prototype pages.

**Choosing a strategy needs no rewrite when nothing changes.** The requirements section records the strategy it was written for. Choosing that one marks nothing stale; choosing another still does.

**Web UI.**

- An **Approval** panel on the Transformation page:
  - before: the blockers, or what the approval covers, and Submit;
  - while it waits: who decides it, and Withdraw;
  - after: the migration and each step, with a button for the one that can start.
- An item's **Known difference** field.
- The inbox card of a submitted dossier.
- The Source Analysis page starts the migration from the approved version, and refuses to start one while a study is under review.

**Tests.** `tests/unit/test_transform_approval.py` (5), two more in `tests/integration/test_transformation.py` (the whole path from an unapproved study to a started step and the delivery documents; a rejected dossier), three more page tests.

**Decided against.**

- **Writing `project_requirements` rows at approval** (planned in §15): the migration creates its own requirements from the code, and rows for improvements it does not build would fail its coverage gate. An improvement's requirements are created by the feature run that builds it.
- **A `dossier_runs` table:** a run's parameters already say which dossier and step it serves.
- **Building improvements inside the migration run:** parity is proven first, on its own. An improvement mixed into it would make every difference ambiguous.

**Not proven here.** No migration or feature run was executed end to end from an approved dossier with a real model: the tests stop at the runs being created with the right parameters. That is T8.

## 18. T7 status (2026-11-26, branch `platform/transformation`)

**Built in part.** An incremental migration (15 §10): the application moves module by module, each checked before the next starts. `POST …/migrate` accepts `strategy: incremental`, and the dossier's incremental strategy is now executable "partly".

**The cut-over order** (`aifp/migration/incremental.py`, no model).

- The modules that have endpoints, lowest risk first:
  - a module that only reads goes before one that writes;
  - then fewer ties to other modules' data, fewer writing endpoints, fewer routes;
  - sign-in goes last, because every other module depends on it answering.
- Each entry says why it sits where it does. The order is stored on the migration job and shown on the Source Analysis page.

**The routing layer, generated with the plan.** Three files are committed under `docs/migration/routing/` before any task starts:

- `routes.json`: every module with its routes and the upstream that serves it. All start on the source.
- `nginx.conf`, generated from it: each route by method and path, everything else to the source. Switching a module is one field of `routes.json` and a reload. Only the migrated methods of a path move. Switching back is the same operation.
- `CUTOVER_RUNBOOK.md`: the phases of 15 §10, how to switch a module, and each module's checklist.

**The plan moves one module at a time** (`migration/plan.py`, `cutover=`).

- The modules are chained in cut-over order: a module starts after the one before it is tested.
- Each module has a checkpoint `cutover-<module>` after its tests, with the gates compile, unit tests, backend start and equivalence.
- The scaffold is told to mount each module's router as it appears, so a module answers before the others exist.
- A complete migration's plan is unchanged.

**The equivalence gate at a cut-over checkpoint** replays the golden cases of that module and of every module cut over before it. An earlier module must still answer the same. The final checkpoint replays everything, as before.

**Tests.** `tests/unit/test_migration_incremental.py` (9: the plan on all five source stacks), one more in `tests/integration/test_migration.py` (planned by the real planning job: the order on the job, the checkpoints, the chained tasks, the committed routing files).

**Not built, and said so.**

- **The shared-database phase.** The platform's checks run the migrated application on its own database. They do not prove that the source reads what the target wrote. The strategy's limits, the runbook and the page all say this.
- **Both applications side by side in one sandbox network behind the generated routing layer.** The gate replays the source's recorded answers against the target, as it does for a complete migration. nginx itself is not started by the platform, so the generated configuration has not been loaded by a real nginx.
- **Production cut-over.** It is the customer's step (15 §10, platform scope).

**Not proven here.** No incremental migration was executed with a real model. Whether agents mount routers by discovery as the scaffold asks, so that a cut-over checkpoint passes mid-plan, is first seen in a live run (T8).

**Another session's work.** The worktree `aif-wt/incremental` (branch `platform/incremental-migration`) holds three uncommitted files that import an `aifp.migration.incremental` module which no longer exists there. It was not touched. This slice uses the same module name, so the two cannot both be merged as they are: one has to be chosen.

## 19. T8 status (2026-11-26): a live run

**Done in part.** A real study, its rewrite as a later version, its approval and a migration started from it were run with a live model on an isolated stack. The follow-up feature steps were not run.

**How it was run.**

- Its own database (`aifp_t8`), API and worker from this branch. The live application was not used.
- Model: the Claude session backend. Web research: the keyless `duckduckgo` provider.
- Source: the Flask library fixture (30 files, 14 endpoints, 3 tables). It is a small application.
- Drivers, logs and results are in `C:\Users\ppolaki\aifp-t8`.

**Measured.**

| Step | Time | Cost (USD, at list price) | Result |
|---|---|---|---|
| Standard study, 12 sections | 11 min | 2.30 | 281 items: 187 from code, 27 client, 3 web, 64 assumptions |
| Rewrite of two sections and what follows from them (version 3) | 9 min | 1.34 | 283 items |
| Approval | seconds | 0 | approved in the inbox; payload hash checked |
| Migration from the approved dossier (business transformation, redesigned UI) | 95 min | 23.34 | failed at the final checkpoint: see below |

The migration's estimate before it started was 3.60 to 11.63 USD (median 6.92). It cost twice the upper figure. Review follow-up rounds and a debugging cycle account for most of the difference.

**A sample of claims was checked by hand.** Six business rules and validation items were read against the files and lines they cite (`library/api/loans.py:15-17`, `library/models.py:37`, `library/api/users.py:12-15`, `library/auth.py:18`, `library/api/books.py:27-30` and `:49-53`). All six say what the code does, at the lines given. One research finding said the client "has asked for" something the stated objective only implies.

**The migration.**

- All six modules were migrated. Build, compile, install, unit tests, backend start, frontend start and requirements coverage passed. No recorded answer differed.
- It failed on one mandatory check that could not run: the scaffold task had turned the OpenAPI document off "because the source has none", and the contract check reads it.
- With that one line changed by hand on the run branch, the final checks were run again without a model: `api_contract` passes (14 routes, none missing) and equivalence is 27 of 27 equal, 19 of 19 critical. Two endpoints have only static cases.
- The plan now tells the scaffold to keep the document published. Whether a new run then passes by itself has not been run.
- One review follow-up (a login rate limit) stagnated: it needed files outside its task. The run went on without it.
- The run asked a person one question (where the rate limit is stored) and waited for the answer.

**What the live run found, and what was done.**

| Found | Done |
|---|---|
| The process section answered with no redesign, silently, for three workflows with manual steps | Instructions say when a redesign is worth proposing; an empty answer is noted. Version 3 has three redesigns |
| Asking for named sections to be written again did nothing while their inputs were unchanged | A section a person names is written again; what follows from it may still be carried over |
| A finding resting on a web page showed as verified in code | Its basis is capped at web |
| The free search endpoint refused a burst (HTTP 202) | Searches are spaced and tried once more. One search was still refused in version 3 |
| A column named beside the operation was dropped from the prototype | It is read |
| One follow-up step held 45 requirements | A step holds at most ten, musts first |
| The migrated application had no OpenAPI document | The scaffold is told to keep it |

**Seen in the running UI** (the page against the live data, in a browser).

- The Transformation page: version, status, chosen strategy, counts, the approval panel with the migration and its steps, the requirements document and the prototype view.
- The prototype drawn in a real browser, with the approved changes marked.
- The office with 19 agents, the three new desks among them.

**Not done.**

- **The follow-up feature steps.** They need a completed migration, and this one failed. Running the migration again and then a step is about two more hours and 25 to 30 USD at list price.
- **An incremental migration.** None was run live.
- **A large application.** The source was a fixture of 30 files.
- **Depth budgets.** `llm/ceilings.py` still holds placeholders. One standard study is not enough to set them.

**Limits seen.**

- When a section is written again with other wording, its items get new keys. Version 3 replaced 109 items with 111, and decisions made on the replaced ones do not carry over.
- 62 of 283 items are assumptions. Most are market and cost statements, which is the intended labelling.
- The free search provider is best effort. It gave 25 sources for the first study and refused one search in each run.

**Known beside this work.**

- `tests/scenarios/test_build_from_prompt.py` fails on `platform/main` too (no script for the `starter-kit` task).
- `platform/enterprise` adds migrations 0048 and 0049 after the same parent as `0050_transformation`. Merging both gives two Alembic heads: one has to be re-parented.

---
**Related:** [15 Migration Engine](15_MIGRATION_ENGINE.md) · [17 Extend](17_EXTEND_EXISTING_APPLICATION.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [07 Token Optimization](07_TOKEN_OPTIMIZATION.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [13 API](13_API_SPECIFICATION.md)
