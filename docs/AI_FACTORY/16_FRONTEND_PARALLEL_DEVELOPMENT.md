# 16 — Frontend Parallel Development Plan

> **Status:** Working plan · **Owner:** Frontend lead · **Last updated:** 2026-11-10
> How the web UI is built alongside the backend for every phase of [10_IMPLEMENTATION_ROADMAP.md](10_IMPLEMENTATION_ROADMAP.md), without mocks. Screen requirements come from [02 §8](02_PRODUCT_REQUIREMENTS.md#8-ui-requirements); every endpoint and event comes from [13](13_API_SPECIFICATION.md).

---

## 1. How parallel UI development works

The backend and the frontend are built at the same time, often by separate sessions writing to the same repository. The UI never waits for the backend, and it never fakes it. Five rules make that possible.

### 1.1 Build against the contract, not the server

- The contract is [13 API Specification](13_API_SPECIFICATION.md) plus the canonical enums of [03 §7.2](03_SYSTEM_ARCHITECTURE.md#72-canonical-enums).
- Endpoints already in `platform/backend/openapi.json` are typed from `src/api/schema.gen.ts` (`npm run gen:api`) and called through `api`/`call` in `src/api/http.ts`.
- Endpoints that exist only in the spec are typed by hand in `src/api/contract.ts` and called through `request()` in `src/api/request.ts`. Runs and tasks there mirror `aifp/api/v1/runs.py` exactly.
- Clients tolerate unknown enum values (13 §1.1): every mapping over a status has a default branch.

### 1.2 Gate every feature on the live API catalog

`src/api/capabilities.ts` reads `GET /api/v1/openapi.json` from the running backend. Each feature asks for the operation it needs:

| `useEndpoint(op)` | Meaning | UI behaviour |
|---|---|---|
| `loading` | Catalog not answered yet | Wait (skeleton); send nothing |
| `available` | The running backend serves `op` | Call it; show real data, empty and error states |
| `missing` | The catalog lacks `op` | Render `WaitingOnBackend` with the exact operation and phase |
| `unknown` | The catalog could not be read | Try the request; its real outcome decides the state |

- This applies to endpoints in `schema.gen.ts` too. The running server can lag the repository: on 2026-11-05 the repo published 86 operations while the dev server served 48.
- A feature turns on by itself when the backend ships its operation. No frontend change, no flag.
- An unmounted route answers the same `404 not_found` problem as a missing resource, so the catalog is the only reliable signal.
- FR-UI-12 holds everywhere: no placeholder numbers, no simulated progress, no buttons that do nothing.

### 1.3 Consume events defensively

- One SSE connection per open project, shared by every view (`src/features/execution/`). Events are buffered and reduced in batches (`reducer.ts`); agent views are derived (`derive.ts`) and keep their identity when unchanged, so one event re-renders one robot.
- Payloads are read field by field. When an event mentions something not loaded yet (a new run, a task without a title), the store sets `needsRefetch` and the REST snapshot reloads.
- A REST snapshot never rolls a task back to an older status than an event already showed.
- Differences between the spec and what the backend emits go into the drift log (§7). The backend either aligns or updates 13 in the same PR (00 §3.8).

### 1.4 Simulated data only in the labelled replay

`/demo/office` replays a scripted run through the production reducer, outside sign-in, with a permanent "Simulated replay" banner. It exists for visual work while agent events do not flow yet. Rules:

- Never import `src/features/demo/` from project pages.
- When the UI starts handling a new event type, add one realistic step to `demo-script.ts` in the 13 §3.3 shape.
- Remove the route before external Beta if the PM rules it out under FR-UI-12 (§8).

### 1.5 Test both states of every gated feature

- Tests stub `fetch` per route (`src/test/api-stub.ts`); unknown routes fail the test.
- `catalogRoute([...])` (`src/test/catalog.ts`) declares which operations the stubbed backend serves. Cover the served state and the `WaitingOnBackend` state.
- Pages that need live execution state use `StaticExecutionProvider` with `executionActions.apply(store, envelopes)` and spec-shaped envelopes.
- jsdom has no WebGL and no `matchMedia`: the office renders its 2D map, and layout tests stub `window.matchMedia`.
- On a loaded Windows machine run `npx vitest run --maxWorkers=2`.
- Run Vitest from a working directory with an upper-case drive letter (`C:...`). From `c:...` Vite loads Vitest twice and every file fails with "Vitest failed to find the current suite".

---

## 2. Working agreement between parallel sessions

### 2.1 Who writes what

| Path | Owner | Others may |
|---|---|---|
| `platform/backend/**`, `platform/backend/openapi.json` | Backend session | Read only |
| `platform/frontend/src/api/schema.gen.ts` | Frontend, via `npm run gen:api` only | — |
| `platform/frontend/src/api/contract.ts` | Frontend | Add types; change or delete only after the endpoint moved to `schema.gen.ts` |
| `platform/frontend/**` (rest) | Frontend lanes (§4) | — |
| `docs/AI_FACTORY/13_API_SPECIFICATION.md` | Backend | Frontend proposes changes in its PR description |
| `docs/AI_FACTORY/16_*` (this file) | Frontend | Backend updates §3 and §7 when it ships or drifts |
| `platform/deploy/**`, `platform/justfile` | Platform | Frontend asks |

### 2.2 Handshake when the backend ships an endpoint

1. Backend: route merged, `openapi.json` exported (`scripts/export_openapi.py`), 13 updated, the dev server restarted.
2. Frontend: `npm run gen:api`; move the callers of that operation from `contract.ts` types to `Schemas[...]`; delete the hand-written type when nothing uses it.
3. Frontend: replace any assumption with the real response in tests (copy a real response body, trimmed); keep the `WaitingOnBackend` test, since gating stays.
4. Frontend: open the screen against the running server and check loading, empty, error and live states.
5. Both: tick the operation in §3 and close or add drift entries in §7.

### 2.3 Definition of done for a UI slice

From `platform/frontend`, all green, nothing skipped:

```bash
npm run lint            # strictTypeChecked, react-hooks (React Compiler rules), react-refresh, 0 warnings
npm run typecheck       # strict, exactOptionalPropertyTypes, noUncheckedIndexedAccess
npm run format:check
npm test                # served and not-served states covered
npm run build           # heavy views stay in lazy chunks (routes use `lazy`)
```

Plus: checked in a real browser against the dev server (light, dark, phone width), keyboard reachable, status never shown by colour alone (02 §8), copy in sentence case.

---

## 3. Baseline on 2026-11-12

The repository's backend publishes 161 operations (P3 built, P4 through slice 48; the terminal ticket joined in slice 48; the preview link operation joined in slice 45; the four preview state, start, stop and restart operations joined in slice 44; earlier: the three version read operations joined in slice 37, `POST …/tests/run` in slice 38, the nine sandbox, command and log read operations in slice 39, the ZIP source upload and the two source read operations in slice 41). Rows say "Live" when the repository serves every operation the screen needs; the dev server must run a current build.

Legend: **Live** = works against the current backend · **Gated** = built, waits for the named operations · **Missing** = not built.

| Screen (02 §8) | Route | State | Waiting for |
|---|---|---|---|
| Shell: nav rail, top bar, theme, notifications | all | Live | — |
| Sign in, sign up, reset, verify, invite, members, providers, models, tokens | `/login` … `/settings/*` | Live | — |
| Your account: name, password change, signed-in sessions | `/settings/account` | Live | — |
| Overview dashboard (8.1) | `/` | Live, including run and quality KPIs and recent activity (slice 26) | — |
| New project workspace, three modes (8.2) | `/projects/new` | Build mode Live end to end (create, upload, `POST …/execute`); Modernize/Migrate starts Gated | `…/repository`, `…/repository/upload`, `…/modernize`, `…/migrate` |
| Project overview: documents with ingestion state and scan flag, budget, usage, people, recent activity | `/projects/:id` | Live | — |
| Document review: chunks, injection-scan findings, quarantine release, reprocess | `/projects/:id/documents/:documentId` | Live | — |
| Run selector and run history; budget meter (8.3) | top bar | Live (earlier runs replay their stored timeline) | — |
| Virtual office, timeline, stages, agent inspector (8.3, 8.4) | `…/office` | Live (runs, tasks, plan, SSE); attempt history Gated | `agent.*` and `llm.usage` events; `GET …/agents`, `…/agent-executions` |
| Run controls Start / Pause / Resume / Stop; Start offers build, plan only, analyze only, build from a finished plan, and a per-run spending cap | top bar | Live | — |
| Agent workforce | `…/agents` | Live (derived from tasks and events) | as office |
| Task manager: stages, table, DAG, retry, diff, artifacts, skip | `…/tasks` | Live | — |
| File explorer, Monaco, diff, search (8.5) | `…/files` | Live in local development (slice 27); Gated where the api has no workspace access | Worker-routed reads for staging and production |
| Architecture and modules | `…/architecture` | Live | — |
| Version control, export ZIP (8.6, part of 8.8) | `…/versions` | Gated | `GET/POST …/versions`, `/versions/compare`, `/versions/{id}/restore`, `/commits`, `/exports` |
| Live preview (frames, refresh, fullscreen, new tab) | `…/preview` | Gated | `GET …/preview`, `/preview/start|stop|restart`, `/preview/{id}/url` |
| Terminal and logs | `…/logs` | Backfill and sandboxes live since slice 39; `log.lines` events since slice 40, one per command when it ends (no line-by-line streaming yet); terminal live since slice 48 where the api has a sandbox-runner | None |
| Testing center | `…/tests` | Live in the repository since P4 slice 19 (test runs, failed results, gates); Run tests live since slice 38 (unit, API, integration) | None |
| AI cost dashboard (8.7) | `…/usage`, `/analytics` | Live | — |
| Approvals inbox and dialogs (FR-UI-10): top-bar inbox, decision inline in the office | top bar, `…/office` | Live | — |
| Human questions | top bar, `…/office` | Live | — |
| Requirements, unified spec, traceability (CSV), extract, unify, conflict resolution | `…/requirements` | Live | — |
| Final delivery, basic (8.8): badge, reasons, features, limitations, deployment, stack, architecture, gates, downloads | `…/delivery` | Live, including the gate table (slice 19) and the source ZIP (slice 21) | Other export kinds P9; the README needs the file endpoints |
| Mode B/C reports, migration jobs, equivalence | — | Missing | 13 §2.8, §2.17, §2.24 |
| Routing policy editor, versions, simulator (8.9) | `/settings/routing` | Live | — |
| Organization budget (8.9) | `/settings/budget` | Live | — |
| Platform routing policy (platform admins) | `/admin/routing` | Live | — |
| Audit log, quotas (8.9) | — | Missing | 13 §2.25, FR-SEC-12 |
| Four resizable workspace panels (8.3) | — | Missing (views are separate routes today) | none (frontend only) |

---

## 4. Frontend lanes

Several UI sessions can work at once when each owns a lane. A lane owns its directories; shared files go through the integrator.

| Lane | Owns | Typical work |
|---|---|---|
| **A** Workspace and office | `src/features/{execution,office,agents,tasks,workflow,timeline,workspace,demo,approvals*}`, `src/app/shell/{ExecutionControls,NotificationCenter}.tsx` | Event handling, robots, agent monitor, approvals, questions, run selector |
| **B** Code and delivery | `src/features/{files,architecture,versions,requirements*,delivery*}` | Explorer, diffs, requirements and traceability, delivery screen, exports |
| **C** Runtime | `src/features/{preview,logs,testing}` | Preview, terminal, logs, tests and gates |
| **D** Money and admin | `src/features/{analytics,dashboard,budgets,usage,models,providers,members,tokens,routing*,audit*}`, `src/components/charts` | Cost dashboards, budgets, routing policies, audit log |
| **E** Existing code | `src/features/projects/creation`, `src/features/{repository*,modernization*,migration*,reports*}` | Import, analysis reports, modernize and migrate runs, equivalence |
| **F** Quality | `e2e/**`, `src/test/**` (append), Playwright and axe config | End-to-end suites, accessibility, performance budgets |
| **Integrator** (one at a time) | `src/app/routes.tsx`, `src/app/AppShell.tsx`, `src/app/shell/{Sidebar,TopBar}.tsx`, `src/index.css`, `src/api/{http,request,capabilities}.ts`, `package.json`, `vite.config.ts`, `eslint.config.js` | Routes, navigation, tokens, dependencies, lint config |

`*` = directory to create. New dependencies need the integrator and a one-line justification in the PR ("Do not introduce unnecessary dependencies").

**Brief for a lane session** (paste and fill in):

```text
You are lane <X> of the AI Factory frontend (platform/frontend). Read docs/AI_FACTORY/16 §1–§4 first.
Scope: create or change only <owned directories>. Add types to src/api/contract.ts if a spec resource
is missing; do not change existing ones. Ask the integrator for routes, nav, CSS tokens or dependencies.
Build <items from §5> against 13 §<n>. Gate every call with useEndpoint; no mock data (FR-UI-12).
Tests: served and not-served states with catalogRoute(). Verify with §2.3 and report what is gated.
```

---

## 5. Phase-by-phase UI plan

Each table lists what the UI builds in that phase, the lane, what it consumes, and whether work can start before the backend lands. "Contract-first" means build now against 13 and gate; "After backend" means the shape is not specified well enough to build without the real response.

### P1 — Foundation · W2–W4 · done

| UI item | Lane | Consumes | State |
|---|---|---|---|
| Shell, auth, projects, documents with live SSE, providers, members, tokens (E1.8) | — | 13 §2.1–§2.7, §3 | Done |
| Playwright e2e suite in CI (open in P1) | F | compose stack in CI | Suite written and green locally 2026-11-12 (5 specs: sign-in redirect, sign-up → project → upload → live ingestion → quarantine release, staged start dialog, account, org settings); running it in CI still needs the compose stack |

### P2 — AI Core · W4–W6 · backend mostly done

| UI item | Lane | Consumes | Start |
|---|---|---|---|
| Models page with pricing verification | D | §2.22 registry | Done |
| Project budget card, usage card | D | §2.21 | Done |
| Project and org cost dashboards (8.7) | D | `GET …/cost`, `…/usage?group_by=`, `/orgs/{id}/usage` | Built; live after dev-server restart |
| Budget configuration for maintainers: org budget edit | D | `PUT /orgs/{org_id}/budget` (in repo) | Done 2026-11-12 (`/settings/budget`) |
| Routing policy editor with versions and **simulate** | D | `GET/PUT /orgs/{org_id}/routing-policy`, `/versions`, `POST …/simulate` (in repo) | Done 2026-11-12 (`/settings/routing`) |
| Admin models usage column | D | `/orgs/{id}/usage?group_by=model` | Now |

### P3 — Agent orchestration + Sandbox MVP · W7–W10 · exit M1

Backend status: runs, tasks, plan, pause/resume/cancel and task retry are in the repo (slice 1); workspace and tool gateway done (slice 2). Agent runtime (E3.3), planner and run start (E3.10), approvals, sandboxes (E3.7) and gates v0 (E3.8) are next.

| UI item (E3.11) | Lane | Consumes | Start |
|---|---|---|---|
| Execution workspace v0: office, timeline, stages, task manager | A | `GET …/runs`, `/tasks`, `/runs/{id}/plan`, SSE `run.*`, `task.*` | Built; verify on the restarted dev server |
| Agent monitor table + drill-down: transcript, tool calls, `task.report`, context manifest | A | `GET …/agents`, `/agent-executions`, `/agent-executions/{id}/messages`, `/usage`; `agent.*`, `llm.usage` | Attempts and transcript done 2026-11-12 (slice 20); context-manifest and per-call views are next |
| Approvals inbox, pending badge in the top bar, in-context dialogs (plan, budget overrun) | A | §2.13 approvals; `approval.requested/decided`; `run.plan_ready` | Done 2026-11-10 |
| Human questions: answer from the office and the top bar | A | `GET …/questions`, `POST …/questions/{id}/answer`; `question.asked/answered/expired` | Done 2026-11-10 |
| Run selector and run history (header, 8.3) | A | `GET …/runs`, `GET …/runs/{id}/timeline` | Done 2026-11-12 |
| Budget meter in the header (8.3) | A + D | `GET …/budget`, `budget.warning/exhausted` | Done 2026-11-12 |
| Task diff and artifacts in the task panel; skip with reason | A + B | `GET …/tasks/{id}/diff`, `/artifacts`, `POST …/skip` | Done 2026-11-10 |
| Sandbox execs and logs, build status | C | §2.19 `sandboxes`, `execs`, `/execs/{id}/log`, `logs`; `log.lines`, `sandbox.status_changed` | Built (gated); exec detail view after E3.7 |
| Gates v0 results with evidence links | C | `GET …/gates`, `/gates/{id}`; `gate.*` | Live since P4 slice 19 (list); the evidence detail view is next |
| Start Factory flow end to end | A | `POST …/execute` (or `/analyze` + `/plan`) | Built; live when E3.10 ships |

**M1 demo, UI side** (10 §5): create project and enter the FastAPI prompt → plan and DAG in the task manager → agents commit code (office paths, timeline, files) → `unit_tests` gate evidence in the testing center → kill the worker and watch the office resume from events (AS-07) → compile error, debugger walks to the debug bay (AS-06) → USD 0.50 budget pauses the run and opens the approval dialog (AS-08). Zero fake statuses.

### P4 — Build from scratch · W11–W14 · exit M2 (MVP)

| UI item (E4.10) | Lane | Consumes | Start |
|---|---|---|---|
| Full Mode A flow; pre-run cost estimate before Start | E + A | `POST …/analyze`, `/plan`, `/execute`; `run.plan_ready.estimated_cost_usd` | Staged starts done 2026-11-12 (Start dialog); the estimate on a ready plan and spent-vs-expected in the run summary done 2026-11-17 (`Run.estimate`) |
| Requirements list, unified spec, traceability matrix (CSV export) | B | §2.14 `requirements`, `spec`, `traceability`; `requirement.*` events | Done 2026-11-10 |
| Document ingestion status, injection-scan warnings | B | `document.status_changed`, `document.ingested`, `document.chunk_released`; Document `injection_scan`; `…/chunks`, `…/release`, `…/reprocess` | Done 2026-11-12 (document review page) |
| File explorer: virtualized 10k-file tree, G/M/baseline indicators, two-ref compare | B | §2.15 | Built (gated); check virtualization with a 10k fixture |
| Basic preview in the right panel | C | §2.18 | Built (gated) |
| Delivery screen, basic (8.8): summary, gates table, Download ZIP | B | §2.23 exports, §2.20 gates, `GET …/architecture` | Done 2026-11-12 (`…/delivery`; ZIP and gate table gated) |
| Add feature to a generated project | E | `POST …/features` | Done 2026-11-12 (Start dialog, slice 25) |
| Org dashboard KPIs and org live stream | D | `GET /orgs/{id}/dashboard`, `GET /orgs/{id}/events` (§3.4) | Built (gated); org stream contract-first |
| E2E suites for TS-A/B/C UI paths | F | replay-provider stack | After the first green backend TS-A |

**M2 demo, UI side:** AS-01 e-commerce run in the office → requirements and traceability view → basic preview of the storefront → cost per agent → Download ZIP with the secret-scan result → AS-02 conflicts shown in the spec view.

### P5 — Repository intelligence · W13–W15

| UI item (E5.7) | Lane | Consumes | Start |
|---|---|---|---|
| Mode B/C import (Git URL with transient token, ZIP), import progress | E | §2.8 `repository`, `repository/upload`, `sources` | Built (gated); progress view contract-first |
| Analysis reports viewer (architecture, dependencies with OSV, API and DB inventories, debt, security) | E | §2.24 reports | After backend (report shapes not fixed in 13) |
| Imported git history with baseline marker | B | `GET …/commits?ref=baseline` | Built (gated) |
| Untrusted instruction files flagged (`AGENTS.md`, `CLAUDE.md`, …) | B | report or file flags | After backend |
| Baseline gate results labelled as baseline | C | `GET …/gates?history=true` | Contract-first |

### P7 — Execution and live preview (full) · W13–W16 · parallel platform track

| UI item (E7.3, E7.4) | Lane | Consumes | Start |
|---|---|---|---|
| Device frames, refresh, fullscreen, open in new tab, runtime status | C | §2.18 | Built (gated) |
| Exchange-URL refresh before expiry; Safari/ITP fallback to new tab | C | `POST …/preview/{id}/url` (`expires_in`) | Contract-first |
| Server logs panel per service | C | `log.lines`, preview sessions | Built |
| Terminal with recording banner, editor/maintainer only | C | §4 WebSocket, ticket | Built (gated); verify close codes on staging |
| Project env vars and sandbox secrets (write-only) | D | E7.5 endpoints | After backend (not in 13 yet) |
| Runtime errors surfaced on the preview and as notifications | C + A | `preview.runtime_error` | Built |

### P6 — Modernization and migration · W16–W21 · exit M3

| UI item | Lane | Consumes | Start |
|---|---|---|---|
| Modernize and Migrate starts with validation against the support matrix | E | `POST …/modernize`, `/migrate`, `GET /migration/support-matrix` | Built (gated) |
| Migration job view: modules progress, equivalence summary, AppModel viewer | E | `GET …/migrations`, `/migrations/{id}`, `/app-model` | Contract-first for the job view; AppModel viewer after the IR schema (15) is final |
| Compatibility report approval before generation | E + A | approvals of the migration run | After P3 approvals UI |
| Equivalence diff viewer (recorded vs target responses) | E | gate result `equivalence` evidence | After backend |
| Impact analysis approval for features on imported repos | E + A | `run.plan_ready`, approval details | After P3 approvals UI |
| Migration and change report viewers (Markdown + PDF download) | E | §2.24 reports | After backend |

### P8 — Quality and security hardening · W19–W22

| UI item | Lane | Consumes | Start |
|---|---|---|---|
| All 16 gate types with evidence and blockers | C | gate result v2 (00 §3.4) | Now (generic renderer) |
| Audit log with filters and export | D | §2.25 | Contract-first |
| Org quotas view | D | FR-SEC-12 endpoints | After backend |
| Accessibility: axe-core in Playwright for every route; manual WCAG 2.2 AA pass | F | — | Start now on built screens |
| Security findings view inside the testing center | C | `security` gate evidence | After E8.1 |

### P9 — Delivery · W22–W24 · exit M4 (Beta)

| UI item (E9.4, E9.6) | Lane | Consumes | Start |
|---|---|---|---|
| Final delivery screen, full (8.8) with the **Production-ready** badge only when FR-QG-03 holds | B | gates, requirements coverage, exports | Basic version in P4; full after E9.1 |
| Every export kind: docs, test reports, migration/change reports, project config, Git push | B | §2.23 export kinds | Contract-first |
| Restore checkpoint (new branch) and compare original / generated / previous / latest | B | §2.16 | Partly built; compare views contract-first |
| Memory revisions tied to checkpoints (FR-MEM-05) | B | 14 | After backend |

**M4 demo, UI side:** the full AS-01…AS-10 walkthrough on staging, including preview frames, terminal, Git export, restore and compare.

### P10 — Optimization and scale · W25–W28 · exit M5

| UI item | Lane | Consumes | Start |
|---|---|---|---|
| Performance budgets: initial JS ≤ 450 kB, office first frame ≤ 2 s on a mid laptop, timeline smooth at 2,000 events | F | — | Now (measure today's baseline) |
| SSE at scale: backfill of thousands of events without jank | A | §3.1 | Now (batching exists; measure) |
| Plugins and org playbooks screens | D | FR-PLG-03…05 | After backend |

---

## 6. Next-level UI backlog

These raise the UI beyond the P3/P4 baseline using data the backend already plans to provide. Items marked **proposal** go beyond 02 and need PM approval (10 §9 scope change).

| Priority | Item | Lane | Why | Data |
|---|---|---|---|---|
| 1 | Approvals and questions everywhere: top-bar badge, office overlay on the waiting robot, one-click decision with the required role | A | Runs stall on `waiting_approval` today with no way to act | §2.13 |
| 2 | Four resizable, collapsible panels with layout saved per user (8.3) | Integrator + A | Spec requirement; today each view is a route | needs `react-resizable-panels` (dependency decision) |
| 3 | Agent drill-down: transcript, tool calls with redacted args, `task.report`, context manifest per layer | A | Explains *why* an agent did something (8.4) | §2.12 |
| 4 | Requirements ↔ office link: clicking a requirement highlights the robots and files that implement it | B + A | Traceability you can see | §2.14 traceability rows |
| 5 | Cost estimate vs actual per run, with the plan's estimate on the Start dialog | D + A | 8.7 and E4.10 | `run.plan_ready`, `GET …/cost` |
| 6 | Delivery screen as the end of the run: gates, limitations, downloads, badge | B | 8.8, M2/M4 demos | §2.20, §2.23 · basic version done 2026-11-12 |
| 7 | **Proposal:** replay a finished run in the office from its stored events, with a scrubber | A | Review what happened without re-running; real data only | `GET …/runs/{id}/timeline` · replay without scrubber done 2026-11-12 (run selector) |
| 8 | **Proposal:** compare two runs side by side (tasks, cost, gates) | A + D | Tune prompts and routing | `GET …/runs`, `…/usage?run_id=` |
| 9 | **Proposal:** migration "before and after" view: source and target endpoints with equivalence verdicts | E | Makes M3 tangible | equivalence evidence |

---

## 7. Contract drift log

Differences between 13 and what the backend emits or serves. The reducer already tolerates each one; the backend aligns or updates 13.

| # | Where | Spec (13) | Backend today | UI handling | Status |
|---|---|---|---|---|---|
| D1 | `task.created` | Batched `tasks[]` with `title`, `status`, `depends_on` | One event per task: `task_id`, `key`, `role`, `cause` | Stub task + REST refetch | Open |
| D2 | `task.status_changed` | `attempt`, `wait_reason`, `blocked_reason`, `impl_status` | `task_id`, `key`, `from`, `to`, optional `reason` | Reads both | Open |
| D3 | `run.plan_ready` | `tasks_total`, `estimated_cost_usd`, `approval_id` | `plan_version`, `tasks` | Reads both; estimate missing | Open |
| D4 | Run events | Catalogue lacks them | `run.cancel_requested`, `run.pause_requested`; every run event adds `run_no` | Handled | Add to 13 §3.3 |
| D5 | Task resource | `task_key` | `key` | Uses `key` | Align 13 or `runs.py` |
| D6 | Run resource | `requested_by: {id, display_name}`, `params`, `budget` | `requested_by: uuid`; no `params`, `budget` | Typed as `runs.py` | Open |
| D7 | `budget.warning/exhausted` | `scope_id`, `policy`, `approval_id` | `budget_id`, `scope_type`, `pct`, `spent_usd`, `limit_usd` | Reads both | Open |
| D8 | Usage groups | — | `key` may be `null` or `""` for platform utility calls | Attributed to the orchestrator (04 §4.1) | Document in 13 §2.21 |
| D9 | Unmounted routes | — | Same `404 not_found` problem as a missing resource | Catalog gating | By design; keep `/api/v1/openapi.json` public |
| D10 | Event catalogue | Not listed in 13 §3.3 | `run.analysis_ready`, `run.triage_requested`, `run.triaged`, `run.replanned`, `agent.interrupted`, `question.expired`, `requirement.created`, `requirement.updated`, `architecture.recorded` (only in §2.14) | Handled (timeline, refetch, revisions) | Add to 13 §3.3 |
| D11 | Task `wait_reason` | `approval`, question | `approval`, `human_input`, `budget` | Labels for all three | Document the values in 13 §2.11 |
| D12 | `GET …/spec`, `GET …/traceability` | Typed rows and lists | Lists typed as plain objects in OpenAPI; traceability response untyped (it can also return CSV) | Parsed field by field (`requirements/queries.ts`) | Add response models for the list items |
| D13 | Document `injection_scan` | Example `{verdict: "warnings", findings_count}` | `{verdict: "clean" \| "warning" \| "critical", critical_chunks, warning_chunks, redactions, patterns_sha256, scanned_at}`; the current quarantined count (`quarantined_chunks`) is not on the Document resource | Reads both spellings; the list shows the count at scan time and links to the review page for the live state | Update 13's example; add `quarantined_chunks` to Document |
| D14 | Event catalogue | §3.3 lacks it (only §2.7 notes) | `document.chunk_released` (`document_id`, `chunk_id`, `ordinal`, `quarantined_chunks`) | Handled (timeline, document refresh) | Add to 13 §3.3 |
| D15 | Run `summary.tasks` | Counts by status | `{total, by_status}` (`tick.py`) | Typed as the backend sends it | Document in 13 §2.9 |
| D16 | File status and search bodies | Prose only | `FileStatusOut`, `SearchOut` (`api/v1/files.py`) | Generated types; the tolerant parsers in `features/files/types.ts` are removed. A null `base_ref` is shown as "no earlier checkpoint" and diffed against `empty` | None |

---

## 8. Open decisions and risks for the frontend track

| # | Decision or risk | Proposed answer | Owner |
|---|---|---|---|
| F1 | `/demo/office` shows simulated data, which FR-UI-12 forbids outside clearly labelled demos | Keep for internal alpha; remove or move behind an env flag before external Beta | PM |
| F2 | `react-resizable-panels` for 8.3 panels | Accept (small, spec names it) | Frontend lead |
| F3 | One scoped ESLint exception: `react-hooks/immutability` off in `src/features/office/scene/` (R3F mutates three.js objects by design) | Keep; review if the React Compiler adds R3F support | Frontend lead |
| F4 | Preview cookies on Safari/ITP (E7.2) | Fallback: open in a new tab with a fresh exchange URL | Platform + Frontend |
| F5 | Dev server lags the repository | Restart the API after each backend slice; the UI shows what is missing either way | Backend |
| F6 | Large plans (≤ 200 tasks, MAX_TASKS) in the DAG view | Layered SVG is fine to ~200 nodes; switch to canvas only if measured slow | Lane A |
| F7 | TypeScript pinned to 5.9 (TS 7 incompatible with current `typescript-eslint` and `openapi-typescript`) | Revisit when both support it | Integrator |

---

**Related:** [02 Product Requirements §8](02_PRODUCT_REQUIREMENTS.md#8-ui-requirements) · [10 Implementation Roadmap](10_IMPLEMENTATION_ROADMAP.md) · [13 API Specification](13_API_SPECIFICATION.md) · [11 Testing Strategy](11_TESTING_STRATEGY.md) · [`platform/frontend/README.md`](../../platform/frontend/README.md)
