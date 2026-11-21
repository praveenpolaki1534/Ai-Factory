# 17 · Extend Existing Application (Mode D)

> **Status:** E1–E3 built on `platform/extend-app`; E4–E5 planned · **Owner:** platform · **Last updated:** 2026-11-21
> **Applies to:** `platform/` · Requirements prefix `FR-EXT-nn`

AI Factory's fourth capability. The user imports an application they already run (an HRMS, LMS, CRM, ERP, …) from a Git repository or a ZIP. The platform understands it, then builds new features **inside** it: in its architecture, with its components, in its look, without disturbing what already works. It never builds a separate application beside it and never rewrites what works.

The other three modes are Build (Mode A, [02](02_PRODUCT_REQUIREMENTS.md) FR-BLD), Modernize (Mode B, FR-MOD) and Migrate (Mode C, FR-MIG, [15](15_MIGRATION_ENGINE.md)).

---

## 1. What already exists, and what is missing

Most of the machinery Extend needs is already in the platform: it was built for Modernize and for feature runs on generated projects. The table maps each area of the Feature 4 brief to today's platform.

| Brief area | Already in the platform | Missing | Phase |
|---|---|---|---|
| A fourth mode | Three modes; a `feature` run kind | `project_mode = extend`, its creation flow and its start dialog | **E1** |
| Git import | HTTPS Git URL, branch or tag, private repositories through a token used once and never stored (FR-REPO-01/03, 09 SC-31), clone in a sandbox with size limits | Branch listing for a picker | E2 |
| ZIP import | Upload, extraction with ZIP-bomb limits and symlinks dropped (09 SC-24…SC-30) | Leaving out `node_modules`, `dist`, `build`, `vendor`, caches at extraction; a validation summary before analysis | E2 |
| Phase 1, discovery | Stack detection (`aifp/adapters`), dependency inventory, instruction files scanned as untrusted (FR-REPO-04/07) | One discovery report for **any** stack: the AppModel reads only Laravel, ASP.NET Core, Express, Flask and Spring Boot | E2 |
| Phase 2, business logic | AppModel modules, endpoints, entities, auth schemes and roles; feature inventory report | Workflows, validation and business rules in plain language, with source references | E3 |
| Phase 3, UI and components | Screenshots of the running source; page inventory (migration UI) | Component inventory, design tokens, UI libraries, layouts, navigation, responsive rules, reuse candidates | E3 |
| Phase 4, architecture | Architecture, API, DB, tech-debt, security and code-quality reports (15 §15); code index with imports and dependents (FR-REPO-05) | Frontend-to-backend map; risks of adding to each module | E2/E3 |
| Phase 5, knowledge base | Project memory (14), `.ai-factory/` projection, analysis artifacts | The nine knowledge documents, stored per commit, reused by every later run | E2 |
| Impact analysis | Rule V10: every feature plan starts with an `impact_analysis` task; the plan approval shows what the plan reaches in the code (15 §17) | A structured impact report (modules, components to reuse, endpoints, tables, risks) | E1 rules, E3 report |
| Regression | Modernize baseline: build, start and every test suite on the untouched code, then `regression_tests` against it (15 §14, §18) | The same for features (`require_baseline_pass` answered `422`) | **E1** |
| UI consistency and code rules | Feature rules: change files where they belong, no new project | Extend rules (reuse, design system, conventions, migrations, compatibility); a check of the diff against them | **E1** rules, E4 checks |
| Planning and sprints | Requirements with stories and acceptance criteria; sprints for release builds | Stories, criteria, complexity and sprints for a feature run | E4 |
| Review and delivery | Change report with baseline-versus-after results (15 §20), ZIP export, preview, versions | A delivery summary per feature; pushing a branch to the source repository | E4 |
| Project-management tools | Nothing | Jira, Azure DevOps, Linear, Trello, GitHub Projects: connect, read, map, sync status, history | E5 |

---

## 2. Decisions

1. **`extend` is a project mode; its runs are `feature` runs.** No new run kind. A feature run already has impact analysis (V10), plan approval, regression gates and a change report. Extend adds the baseline, the extend rules and, later, the knowledge base. A new run kind would duplicate all of it.
2. **Every feature on an extend project records a baseline.** The imported code was never validated by a platform run, and some of its tests may already fail. Without a baseline, a failing test that was failing before the change would block the feature, and a test the change broke could not be told apart from one that was always broken. `regression.require_baseline_pass` defaults to the project: true for `extend`, false otherwise, and it can be set either way explicitly.
3. **The analysis belongs to the feature run.** A project has one active run at a time (00 §3.5), so a separate analysis run would make the first feature wait. The feature run measures the code before planning. From E2 it also builds the knowledge base when none exists for the commit, and later runs reuse it.
4. **The imported baseline stays immutable.** Knowledge documents are stored in the object store per commit and committed on run branches under `.ai-factory/knowledge/`, never onto the import itself.
5. **Integrations use the user's own credentials, sealed.** Provider tokens use the existing envelope encryption (09 SC-14): the API seals, only the worker unseals, and agents and sandboxes never see them. API tokens and personal access tokens come first; OAuth follows once the organization has registered an app with each provider.

---

## 3. The `extend` mode

- `projects.mode` accepts `extend` (migration `0038_extend_mode`). The API's `ProjectMode` and every list filter accept it.
- An extend project starts from an imported repository or ZIP, exactly like a modernize project (`POST /repository`, `POST /repository/upload`, 13 §2.8).
- Plans wait for approval by default on extend projects, as on modernize and migrate projects (`approvals.APPROVAL_MODES`).
- The web UI's project creation offers the fourth card, **Extend existing application**. Its inputs are the source (Git URL, branch, optional token, or ZIP), the feature, optional specification documents, and what must not change (one line each, the run's `constraints`).
- In the office, the Start dialog of an extend project offers **Add a feature** once the code is imported. It does not offer Build, Plan only or Modernize, which would treat the application as a different kind of project.

## 4. Application input and analysis

Today (E1) the import is the existing pipeline: a Git clone in a sandbox, or a ZIP extraction, recorded as the immutable baseline commit and indexed. The feature run's baseline proves that the platform can build, start and test the code. Code it cannot build gets a clear reason before any planning: the list of supported stacks, or the adapter that is missing.

**E2 adds the knowledge base** (`aifp/knowledge`). It is built for a commit once per generator version, by the worker job `knowledge_build` or by an extend project's feature run, after the baseline and before the planner. No model is called and nothing is executed. The commit's files are written to a temporary directory, never `.env`, and the following are read:

- **Discovery** (`discovery.py`), for any stack: languages by bytes, the frontend and backend roots of a monorepo, frameworks with versions, package managers, build tools, databases and ORMs, third-party services, authentication libraries, test and quality tools, CI, containers, migration directories and declared commands. Each finding names its evidence (`frontend/package.json: react ^18.3.1`). Example environment files give variable names only.
- **The AppModel and its reports** (15 §15) where the stack has an extractor (Laravel, ASP.NET Core, Express, Flask, Spring Boot): use cases, roles, policies, validation, jobs, entities and tables. The reports now run for every stack, so code without an AppModel still gets its dependency, tech-debt, security and code-quality findings.
- **Declared routes** (`endpoints.py`) where there is no AppModel: FastAPI and Flask decorators, Django `urls.py`, Express, Koa, Fastify, NestJS, Spring, ASP.NET Core, Laravel, Go and Rails routes. Comments and docstrings are blanked first, so example code is not taken for a route.
- **The UI** (`frontend.py`): UI libraries by role (components, primitives, styling, icons, charts, forms, data, routing, state), the styling approach, and the components of React, Vue, Svelte, Angular, Blade and Razor code. Each component counts the files that use its tag, so the most reused come first. Also layout and navigation components, CSS custom properties grouped by role (base values before their aliases), Sass variables, the Tailwind theme, dark-theme files, fonts, breakpoints and declared routes.
- **Modules** (`modules.py`): the code index's parsers and import resolver give file edges. The largest directory is split until about 40 modules remain, and module edges, the most depended-on modules and the most imported packages follow. Python and JavaScript/TypeScript resolve fully; PHP, C# and Java imports name namespaces, which are not resolved to files yet.

**E3 deepens it** (generator version 2):

- **The component catalog**: the 60 most reused components get their props, with types, optionality and defaults, read from React props interfaces and destructuring, Vue `defineProps`, Svelte `export let`, Angular `@Input()` and Blade `@props`. Each also gets a real use from another file (`<Button type="submit" size="lg" loading={busy} block>`).
- **Frontend to backend** (`apimap.py`): every HTTP call in the frontend (`fetch`, axios and `api`/`http`/`client` objects, `request(...)`, template literals) is matched to the endpoint that serves it. The matching ignores `/api` and version prefixes and treats parameters as wildcards, a literal segment winning over a parameter. Calls that reach nothing and endpoints that no screen calls are listed.
- **Business logic for any stack** (`logic.py`): state sets from enums, literal unions, SQL `CHECK … IN` and enum columns, as workflows when they are named like a status, state, stage or phase. Action endpoints (`POST /leaves/{id}/approve`) are read as the steps between states. Roles and permission checks are read from `require_roles`, Spring `@PreAuthorize`/`@Secured`, ASP.NET `[Authorize(Roles = …)]`, Laravel `role:` middleware and `Gate::define`, `can(...)`, `hasRole(...)` and role lists. Unquoted names count only as constants (`Role.ADMIN`), never as variables.
- **Design tokens by use**: every custom property is counted where `var(--…)` references it. The base values come first, most referenced first, whichever stylesheet sorts first.
- **What changed**: each knowledge base keeps an index (endpoints, tables, components, routes, modules, workflows, roles, packages, services). One built for a newer version is compared with the latest earlier version that has one. The project overview opens with what was added and removed, and the API summary counts it (`changes`, `changes_since`).
- **Refresh**: when an extend project's final checkpoint makes a new current version, its knowledge base is queued at once (`knowledge_build`), so the next feature starts from an up-to-date one. A build of a commit is still whole; what is new is that it says what changed.
- **The catalog** stored with each knowledge base: the most reused components with their props, the navigation (shells, sidebars, menus, then the files that declare most routes), the most depended-on modules and the modules without tests. It is what `fit.py` reads.

Its summaries become `project_summary`, `architecture_summary` and `convention` memory, which the planner and every agent read (14 §4). They are written by `orchestrator` with the source reference `knowledge_base`, and never replace an entry another writer made, such as the architect's architecture summary. The documents:

| Document | Built from |
|---|---|
| `PROJECT_OVERVIEW.md` | Discovery: languages, frameworks, package managers, build tools, databases, third-party services, module list |
| `BUSINESS_LOGIC.md` | Modules, workflows, roles and permissions, validation and business rules (E3 deepens) |
| `SYSTEM_ARCHITECTURE.md` | Architecture report, module boundaries, frontend-to-backend map |
| `FRONTEND_COMPONENTS.md` | Component inventory with props and usages, layouts, navigation, reuse candidates (E3) |
| `API_DOCUMENTATION.md` | API inventory: methods, paths, auth, request and response shapes, handlers |
| `DATABASE_SCHEMA.md` | DB inventory: tables, columns, keys, relations, indexes, migrations tool |
| `DESIGN_SYSTEM.md` | Design tokens (CSS variables, Tailwind or theme config, SCSS variables), typography, spacing, UI libraries, responsive breakpoints (E3) |
| `MODULE_DEPENDENCIES.md` | Code index imports and dependents per module; risky hubs |
| `DEVELOPMENT_GUIDELINES.md` | Conventions detected from the code and from `RULES.md`, test style, how to run, build and test |

The knowledge base is stored in the object store per commit (`knowledge/v<N>/<commit>.json`) and served by `GET /projects/{id}/knowledge` (13 §2.17a). The web UI shows it on the **Knowledge Base** page. On an extend project's run branch it is committed under `.ai-factory/knowledge/` (with a `README.md` index), where agents read it and cannot write it, and it travels with the delivered code. The planner's extend rules name the documents each kind of task reads first. A new commit (a completed feature) gets its own knowledge base when it is asked for, rebuilt in full; incremental refresh is E3 work.

ZIP imports leave out directories that are always regenerated, at any depth: `node_modules/`, `__pycache__/`, `.next/`, `.nuxt/`, tool caches, plus `.DS_Store` and `Thumbs.db`. This holds with or without a `.gitignore`, and the import event names what was left out (`left_out`). Directories that may be meant (`dist/`, `build/`, `vendor/`, `bin/`, `.venv/`) are left to the repository's own `.gitignore`, which the import already honours.

## 5. Feature development

### 5.1 Flow

| Brief step | What the platform does |
|---|---|
| 1 Feature request | `POST /projects/{id}/features` with the description, documents and constraints (or, from E5, items read from a connected board) |
| 2 Application context | The run checks out the project's current commit; from E2, the knowledge base for that commit |
| 3 Impact analysis | The baseline, then an `impact_analysis` task (role architect) that every implementation task depends on (V10). The plan approval shows the files the plan reaches, their dependents and tests, and the risk (15 §17). From E3 it also shows how the plan fits into the application (`details.fit`): modules changed and places added, endpoints, tables and workflows it works with, roles, components to reuse, where screens join the navigation, and the risky modules it changes |
| 4 Feature planning | The planner's tasks, with the extend rules (§5.3). From E4: requirements, stories, acceptance criteria and complexity stored with the run |
| 5 Sprint planning | From E4: the run's tasks in sprints, as for release builds |
| 6 Development | The agents, each owning its paths, with gates on every task |
| 7 Testing | `regression_tests` on tasks and checkpoints; the final checkpoint holds the code to the baseline (§5.2) |
| 8 Review and delivery | The change report (what, why, files, tests, risks, baseline against after); the preview; a ZIP export. From E4, a pushed branch and a delivery summary |

### 5.2 Baseline and regression

A feature run with `params.regression.baseline = true` (every extend project's, unless the request sets `require_baseline_pass: false`):

1. before the planner, records the untouched code's gates under the checkpoint `baseline` (compile, migrations, start, runtime, frontend start and build, every test suite) and its tests as baseline test runs; `run.summary.baseline` summarises them (the same code as Modernize, `modernize.ensure_baseline`);
2. gives the planner the baseline rules and results (tests that already fail are known failures; use `regression_tests`, not `unit_tests`);
3. maps every test gate in the plan to `regression_tests`, and gives the final checkpoint the gates the untouched code passed, plus `regression_tests` whenever there are tests (`modernize.with_gate_policy`);
4. shows the baseline and the constraints in the plan approval (`details.feature`).

Code the platform cannot build or test fails planning with the reason ("Extending needs code the platform can build and test in a sandbox …").

### 5.3 Extend rules (the planner's brief)

On an extend project the planner's brief adds `EXTEND_RULES` (`aifp/agents/planner.py`) to the feature rules:

- extend the application; never build a separate one beside it;
- the impact analysis also lists the modules, screens, components, endpoints and tables touched or reusable, the authentication and permission checks to go through, and where the feature joins the navigation;
- reuse existing components, hooks, services, validators, API clients and helpers; add a new one only when nothing fits, next to its peers and in their style;
- keep the look and feel: UI library, design tokens, layouts, navigation, form, table and dashboard patterns, responsive behaviour; no new design system unless asked;
- follow the code's conventions: naming, structure, error handling, API style, test style;
- new screens join the existing navigation and permission checks; new endpoints use the existing authentication and authorization;
- database changes are new, reversible migrations in the project's own tool; never edit an existing migration;
- keep API contracts and behaviour backward compatible; never remove or rename what other code uses;
- no refactoring, reformatting or dependency upgrades the feature does not need.

E4 turns the checkable rules into gates: changed files within the impact set plus new files (FR-MOD-06), no new UI library or styling approach, no edited migration, and a design-consistency review by the `uiux` role.

### 5.4 Delivery

Today: the change report (stored as a `change_report` artifact when the run ends), checkpoints and versions, the preview and the ZIP export. E4 adds the delivery summary per feature (implemented features, modified and new files, test results, remaining tasks) and a push of the run's branch to the source repository with a transient token. Pushing is an `external_side_effect` approval.

## 6. Project-management integrations (E5)

**Providers.** Jira Cloud (REST v3), Azure DevOps (REST 7.1, work items and WIQL), Linear (GraphQL), Trello (REST), GitHub Projects v2 (GraphQL).

**Model.**
- `integration_connections`: organization, provider, the account, sealed credential (envelope encryption, `purpose = integration`), scopes, status, the user who connected it.
- `integration_bindings`: a project bound to a provider project or board (and its sprint).
- `external_items`: the provider item (key, URL, type, title, status, revision) mapped one to one to a platform requirement, run or task. A unique `(connection, external_id)` key means a re-sync never duplicates.
- `integration_sync_events`: append-only history of every pull and push, with the outcome.

**Flow.** Connect, list accessible projects and boards, bind one, pull epics, stories, tasks and acceptance criteria into requirements (external keys kept), plan and build as in §5, push status transitions (configured mapping: *planned*, *in progress*, *in review*, *done*) and a comment linking the run, change report and preview.

**Security.**
- Calls run in the worker through the egress allowlist, per provider host.
- The user's own credential is used, so provider permissions apply as they are.
- Tokens are never shown again, logged, put in prompts, or given to sandboxes.
- Platform RBAC: `proj:editor` to bind and sync, `org:admin` to connect.
- Pulled text is untrusted data (09).

Every feature can still be developed without any integration.

---

## 7. Requirements

| ID | Requirement | Phase | Acceptance |
|---|---|---|---|
| FR-EXT-01 | `extend` project mode, created from a Git repository (branch, private token used once) or a ZIP | E1 | An extend project is created, imported and listed with `mode=extend` |
| FR-EXT-02 | Every feature on an extend project records the untouched code's baseline before planning; the changed code passes what the untouched code passed; known failures never block | E1 | `test_extend_runs.py`: baseline recorded, final gates are the baseline's passing gates plus `regression_tests` |
| FR-EXT-03 | Impact analysis before the first write: modules, components, endpoints, tables, auth checks, navigation | E1 (rules), E3 (report) | Plan rejected without `impact_analysis` (V10); approval shows impact and baseline |
| FR-EXT-04 | Extend rules: reuse, design system, conventions, migrations, compatibility, no unneeded refactoring | E1 (brief), E4 (gates) | Brief carries the rules; E4: diff checks fail on a new UI library or an edited migration |
| FR-EXT-05 | Knowledge base of nine documents per commit, reused across runs, refreshed incrementally | E2 | A second feature on the same commit builds no new knowledge base |
| FR-EXT-06 | Discovery for any stack the platform can import | E2 | The FastAPI, Express, Laravel, .NET and Spring fixtures each get a complete overview |
| FR-EXT-07 | Business logic: modules, workflows, roles, entities, rules with source references | E3 | Fixture roles and entities match `fixture.yaml` |
| FR-EXT-08 | UI understanding: components, tokens, libraries, layouts, navigation, responsive rules | E3 | React fixture component inventory and token list match |
| FR-EXT-09 | Feature planning: requirements, stories, acceptance criteria, tasks, dependencies, complexity, sprints | E4 | A feature run's stories appear on the Requirements and Sprints pages |
| FR-EXT-10 | Changed files within the impact set plus new files; exceptions justified | E4 | Automated diff check in the final gates |
| FR-EXT-11 | Delivery summary; ZIP; push to a branch of the source repository | E4 | The pushed branch's head equals the run's final commit |
| FR-EXT-12 | Connect Jira, Azure DevOps, Linear, Trello and GitHub Projects securely; pick a project or board | E5 | Credentials sealed; absent from logs, prompts, exports |
| FR-EXT-13 | Read epics, stories, tasks and criteria as requirements with external IDs | E5 | Re-sync creates no duplicates |
| FR-EXT-14 | Push status and links back; keep a sync history | E5 | Each transition is one provider update and one history row |
| FR-EXT-15 | Everything works without an integration | E1 | — |

## 8. Phases

| Phase | Scope | Exit criteria |
|---|---|---|
| **E1** | The `extend` mode end to end on existing runs: mode, baselined feature runs, extend rules, approval details, creation flow, start dialog | FR-EXT-01, 02, 15; FR-EXT-03 and 04 at the brief level. Tests below |
| **E2** | Knowledge base and stack-independent discovery; ZIP exclusions; Knowledge page | FR-EXT-05, 06 |
| **E3** | Business logic and UI analysis in depth (workflows, roles, component props and uses, frontend-to-API map); what changed between versions and refresh on delivery; how a plan fits, on the approval | FR-EXT-03, 07, 08 |
| E4 | Feature planning artifacts and sprints; diff and design checks; delivery summary; push to the source repository; branch picker at import (both need the same remote access) | FR-EXT-04, 09, 10, 11 |
| E5 | Project-management integrations | FR-EXT-12, 13, 14 |

## 9. E1 status (2026-11-21, branch `platform/extend-app`)

**Done**
- Migration `0038_extend_mode`: `projects.mode` accepts `extend` (the downgrade refuses while extend projects exist).
- `POST /projects/{id}/features`: `regression.require_baseline_pass` is optional and follows the project when unset (true for `extend`); it no longer answers `422`. An extend project without imported code gets `409` "import its repository or ZIP first".
- The planner job records the baseline for every run that needs one (`modernize.needs_baseline`): modernize runs, and feature runs with `regression.baseline`.
- The planner's brief: `EXTEND_RULES` on extend projects; the baseline rules and results on baselined feature runs.
- Final gates: a baselined feature run uses the Modernize gate policy.
- Plan approval: extend projects wait for approval by default; `details.feature` carries the constraints and the baseline.
- Web UI: the fourth mode card and its flow (create, documents, import, feature run, office); the office Start dialog for extend projects; the approval card shows a feature's baseline and constraints.

**Evidence**
- `tests/unit/test_extend_mode.py`: which runs record a baseline; the extend brief; the gate policy; approval details; the unsupported-code reason.
- `tests/integration/test_extend_runs.py`: the fastapi-mini fixture imported as an extend project. Its feature records a real baseline in a local sandbox before the planner runs. The prompt carries the extend and baseline rules. The plan's gates are held to the baseline, and the approval shows it. Also covered: the explicit opt-out and opt-in, and creating and listing extend projects.
- `tests/integration/test_feature_runs.py` and `test_modernize.py` unchanged in behaviour.
- `CreateProjectPage.test.tsx` and `ExecutionControls.test.tsx` gained extend cases.

**Not in this slice:** the knowledge base (E2), UI and business-logic analysis (E3), feature stories and sprints, diff checks, push to the source repository (E4), and integrations (E5).

`0038_extend_mode` follows `0037_org_plugins` since `platform/main` was merged into the branch.

## 10. E2 status (2026-11-21, branch `platform/extend-app`)

**Done**
- `aifp/knowledge`, a new layer beside `sources` and `gates` (import-linter contract), with `discovery`, `endpoints`, `frontend`, `modules`, `documents` and `service` (§4).
- The `knowledge_build` worker job and `GET /projects/{id}/knowledge` and `…/knowledge/{name}` (13 §2.17a).
- In the planner job of an extend project's feature run (`aifp/agents/knowledge.py`): the knowledge base of the baseline commit, its memory written, its documents committed to `.ai-factory/knowledge/` on the run branch, `run.summary.knowledge` and `run.knowledge_ready`. A knowledge base that cannot be built is recorded and never stops the feature.
- `EXTEND_RULES` point the planner at the documents and say which ones each kind of task reads first.
- ZIP imports leave out regenerated directories and system files, and name them in the import event.
- Web UI: the **Knowledge Base** page (sidebar, after Source Analysis). It shows the stack and counts, the nine documents with the chosen one in the URL (`?doc=`), and a notice while the build runs.

**Evidence**
- `tests/unit/test_knowledge.py`, on the starter kit (React + FastAPI, no AppModel) and the Laravel fixture (an AppModel):
  - discovery of a monorepo, and a `.env` never read;
  - component reuse counts and design tokens;
  - module splitting and import edges;
  - declared routes in seven stacks, with docstring and comment examples ignored;
  - the nine documents, deterministic for the same commit;
  - memory sizes within their context layers;
  - the `.ai-factory/knowledge/` files.
- `tests/unit/test_source_import.py`: what a ZIP leaves out.
- `tests/integration/test_knowledge_base.py`: a ZIP of the kit imported; `unavailable`, then `pending` with one deduplicated job, then `ready` with nine documents; `text/markdown` documents and `404` for any other name; memory written, an architect's entry kept, and a rebuild of the same commit writing nothing.
- `tests/integration/test_extend_runs.py`: the feature run's knowledge base is on the run branch, in the planner's prompt through memory, and recorded with its event.
- `KnowledgePage.test.tsx`: ready, pending then ready, unavailable, a failed document, and the endpoint not served.

**Not in this slice:** a branch picker at import (moved to E4); incremental refresh, business workflows and component props in depth (E3); model-written summaries (none needed so far).

## 11. E3 status (2026-11-21, branch `platform/extend-app`)

**Done**
- Knowledge generator version 2 (§4), which rebuilds every stored version-1 knowledge base when it is next asked for:
  - the component catalog with props and real uses;
  - the frontend-to-backend map;
  - workflows, action steps, roles and permission checks for any stack;
  - design tokens ranked by references;
  - the index and what changed since the previous version;
  - the stored catalog.
- `knowledge_build` is queued when an extend project's final checkpoint records a new current version.
- `fit.py` and the planner job store `run.summary.fit`. The plan approval carries it as `details.fit`, and the web UI's approval card shows **Fits into your application**.
- The Knowledge Base page says what changed since the previous version.
- Two E2 bugs found on real code and fixed:
  - the route scan took a frontend's `api.delete(...)` client calls for backend routes;
  - token sampling dropped base colours (`--color-primary`) when an alias-heavy stylesheet sorted first.

**Evidence**
- `tests/unit/test_knowledge_depth.py`:
  - props in five component stacks, and a real use past an arrow-function prop;
  - frontend calls found and normalized, with a commented example ignored;
  - links (prefixes, parameters, a literal winning over a parameter, unmatched calls, uncalled endpoints), and every screen of the kit reaching its endpoint;
  - workflows and role checks in Python, TypeScript, SQL, PHP, Java and C#, with a docstring example and a variable ignored;
  - the Spring fixture's `AppointmentStatus` and its `cancel` step;
  - the catalog in the document and in memory, and what changed against a previous index;
  - a leave-request plan placed in the kit: new places in their modules, DataTable, Modal and Badge to reuse, AppShell and the route files, the users-module risk; a backend-only plan gets no components.
- `tests/integration/test_extend_runs.py`: the extend feature's approval carries `details.fit`.
- `tests/integration/test_checkpoints.py`: an extend project's delivered version queues its knowledge base; a built project's does not.
- `Inbox.test.tsx`: the fit and the baseline on an extend feature's approval card. `KnowledgePage.test.tsx`: what changed.

**Not in this slice:**
- Rebuilding only the documents whose sources changed: a build is whole and takes seconds on the fixtures.
- Business workflows written as prose by a model.
- Props for components outside the 60 most reused.

---
Related: [02 PRD](02_PRODUCT_REQUIREMENTS.md) · [13 API §2.17](13_API_SPECIFICATION.md#217-features-modernization-migration-p6) · [14 Project Context](14_PROJECT_CONTEXT_MANAGEMENT.md) · [15 Migration Engine, Part B](15_MIGRATION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md)
