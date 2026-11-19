# 15 — Migration Engine (Mode C) and Modernization Engine (Mode B)

> **Status:** Approved design baseline for Phase 5–6 · **Owner:** AI/agent lead with backend lead · **Last updated:** 2026-11-03
> Part A specifies **technology-stack migration** (`project_mode = migrate`). Part B specifies **modernization and feature addition** on existing repositories (`project_mode = modernize`, `run_kind ∈ {modernize, feature}`). Both share one analysis pipeline, the **Application Model (AppModel)** IR, the golden-case machinery and the gate engine.
> Owned elsewhere (referenced, not redefined): agent roles and tools → [04](04_AGENT_ARCHITECTURE.md); orchestration, gate execution, sandbox, `TechnologyAdapter` interface → [08](08_EXECUTION_ENGINE.md); DDL for `migration_jobs`, `migration_reports`, `task_artifacts`, `quality_gate_results` → [05](05_DATABASE_DESIGN.md); code index and retrieval → [14](14_PROJECT_CONTEXT_MANAGEMENT.md); security controls → [09](09_SECURITY_ARCHITECTURE.md); test suites TS-D…TS-H → [11](11_TESTING_STRATEGY.md).

---

# Part A — Technology stack migration

## 1. Principles

| # | Principle | How it is enforced |
|---|---|---|
| M-1 | **Semantic, not syntactic.** Translate *behaviour* (routes, rules, data contracts, auth decisions), not lines of code. | Code is generated per target idioms from the AppModel + source excerpts; line-by-line transliteration is a review finding (`code_review`). |
| M-2 | **Behaviour preservation is measured.** | `equivalence` gate on golden cases recorded from the *running* source app (§5.8–5.9). Without runtime evidence the gate cannot be `pass` (§5.9). |
| M-3 | **Incremental by default.** | Migration is planned module-by-module with a strangler-fig routing option (§10). `strategy ∈ {incremental, complete}`; `incremental` is the default for > 30 endpoints. |
| M-4 | **Source is immutable.** | Source is imported as the baseline commit (ADR-008) and never modified. The target lives in a separate directory of the workspace (`target/`) on the run branch. |
| M-5 | **Every element is traceable.** | Each AppModel element becomes a `project_requirements` row with `impl_status`, linked to source refs, target files and golden cases via `requirement_links`. |
| M-6 | **Impossibility is documented, never hidden.** | Unmappable elements get `impl_status = blocked` or `needs_human_input` plus a recorded alternative (§11), and they appear in the report. |
| M-7 | **Deterministic extraction before LLM inference.** | Framework introspection (e.g. `php artisan route:list --json`) and parsers run first; LLM output can only *add* semantics with a confidence score, and conflicts with deterministic facts are flagged (§5.2). |

## 2. Supported migration pairs

Source execution (needed for golden-case recording) uses the sandbox images from [03 §6](03_SYSTEM_ARCHITECTURE.md#6-repository-layout): `node22`, `python312`, `php83-composer`, `dotnet8`, `jdk21`, `polyglot`.

| Source → Target | Release | Source runnable in sandbox | Notes |
|---|---|---|---|
| Laravel (8–11) → FastAPI | **M3** | ✅ `php83-composer` (Laravel ≤ 7 / PHP 7 needs a `php74` image — Later) | Reference pair; most detailed mapping (§7.1) |
| Plain PHP (≥ 7.4) → FastAPI | **M3** | ✅ | Front-controller/router inference is LLM-heavy; lower default confidence |
| Express → FastAPI | **M3** | ✅ `node22` | |
| Flask → FastAPI | **M3** | ✅ `python312` | |
| React JS → React TS | **M3** | ✅ | Frontend-only; equivalence by build + tests + Playwright smoke |
| JavaScript → TypeScript (Node backends/libraries) | **M3** | ✅ | `tsc --strict` must compile; behaviour via existing tests |
| MySQL → PostgreSQL | **M3** | ✅ (MySQL container in the sandbox network) | Used standalone or inside any pair (§9) |
| ASP.NET Core (6–8) → FastAPI | **M4** | ✅ `dotnet8` | Identity hash compatibility (§7.3) |
| Spring Boot (2.7/3.x) → FastAPI | **M4** | ✅ `jdk21` | |
| Vue (2/3) → React | **M4** | ✅ | |
| Angular (≥ 12) → React | **M4** | ✅ | |
| React → Next.js | **M4** | ✅ | |
| Laravel → Django | **M4** | ✅ | Reuses the Laravel extractor; Django target adapter |
| MongoDB → PostgreSQL | **M4** | ✅ (MongoDB container) | Document-modelling rules (§9.3) |
| PHP → Node.js Express / NestJS, Laravel → NestJS, .NET → Node.js, .NET → Spring Boot, Java → Node.js, Spring Boot → Node, Django → NestJS, Express → NestJS | **Later** (GA+) | ✅ | The extractors exist; only target adapters and mapping catalogues are missing. Prioritised by demand. |
| **.NET Framework 4.x (MVC 5, WebForms, WCF), classic ASP** | **Static only** | ❌ Windows-only runtimes cannot run in Linux sandboxes | AppModel extraction + migration plan + target code with `equivalence` = `not_run`; WebForms/WCF are redesigned, not ported (§11) |

A pair outside this table is rejected at project creation with a clear message. The user can choose "analysis only" (Part B reports), which works for any language the indexer supports ([14](14_PROJECT_CONTEXT_MANAGEMENT.md)).

## 3. User inputs (migration job definition)

Logical fields of a `migration_jobs` row (DDL in [05](05_DATABASE_DESIGN.md)):

| Field | Values / example |
|---|---|
| `source_stack`, `target_stack` | `{"backend":"laravel@11","frontend":"blade","db":"mysql@8"}` → `{"backend":"fastapi","frontend":"react-ts","db":"postgresql@16"}` |
| `strategy` | `incremental` \| `complete` |
| `scope` | `all` or a list of modules/endpoints/screens |
| `preservation` | `strict` (all endpoints, payload shapes, status codes) \| `contract` (business behaviour; payload shapes may change with approval) \| `rewrite_ui` (backend strict, UI re-designed) |
| `ui` (P6 UI slice 1) | `{mode: same}` (default: the source's pages rebuilt as they are) \| `{mode: modernize, layout}` (a layout of `GET /migration/ui-layouts`: `sidebar`, `topnav`, `dashboard`, `split`; sets `preservation = rewrite_ui`) |
| `test_requirements` | `golden_cases_min_per_endpoint` (default 2), `critical_endpoints[]`, `e2e_flows[]` |
| `data_migration` | `none` \| `schema_only` \| `schema_and_sample` (dump uploaded by the user, processed in the sandbox only) |
| `app_model_ref` | Artifact ref of the current AppModel revision |
| `status` | Follows the run's `run_status`; migration-stage progress is in `run_events` |

## 4. Pipeline overview

```
[1 Analyse] → [2 Extract AppModel] → [3 Map] → [4 Plan] ──approval: plan──▶ [5 Scaffold target]
                                                                │
                      ┌─────────────── per module (DAG, parallel where leases are disjoint) ──────────────┐
                      │ [6 DB schema + data scripts] → [7 Migrate code] → [8 Generate tests]             │
                      └───────────────────────────────────────────────────────────────────────────────────┘
                                                                │
                                      [9 Equivalence validation] ⇄ [10 Bounded fix loop]
                                                                │
                                                  [11 Reports + checkpoint]
```

| # | Stage | Roles ([04](04_AGENT_ARCHITECTURE.md)) | Inputs | Outputs (`task_artifacts` type) | Gates | Phase |
|---|---|---|---|---|---|---|
| 1 | Source analysis | `research`, `architect` (t2) + deterministic adapters | Baseline commit, code index | `source_analysis`, baseline runtime snapshot | `install`, `build`, `backend_start` on **source** (informational) | P5 |
| 2 | AppModel extraction | `migration` (t3 for business rules, t2 elsewhere), `database` | Index, introspection output, source files | `app_model` (versioned) | AppModel schema validation; coverage vs index (§5.2) | P6 |
| 3 | Compatibility mapping | `migration` | AppModel, mapping catalogue (§7) | `compatibility_matrix` | 0 unclassified elements | P6 |
| 4 | Migration architecture & plan | `architect` (t3), `orchestrator` planner | AppModel, matrix, user inputs | `migration_plan` (task DAG + file ownership), target `ARCHITECTURE.md` | Plan validation ([08](08_EXECUTION_ENGINE.md)); approval `plan` | P6 |
| 5 | Target scaffold | `devops`, `backend_dev`, `frontend_dev` | Target adapter `init_project()` | `target/` skeleton, `.ai-factory/` | `install`, `compile`, `backend_start` on target | P6 |
| 6 | DB conversion | `database` | AppModel entities, source schema dump | Target models + Alembic revisions, data scripts, `db_verification_report` | `db_migration` (incl. verification); approval `destructive_db_change` where applicable | P6 |
| 7 | Module migration | `backend_dev`, `frontend_dev`, `migration` (advisor), `integrator` | AppModel slice, source excerpts, mapping rules | Target code per module | `compile`, `unit_tests` per module | P6 |
| 8 | Test generation | `testing` | Running source, AppModel | `golden_cases`, contract tests, target unit tests | — | P6 |
| 9 | Equivalence validation | gate engine (deterministic) | Golden cases, running target | `equivalence_report` | `equivalence`, `api_tests`, `e2e_tests` | P6 |
| 10 | Fix loop | `debugging`, `migration` | Failing case groups | Patches | Re-run of failing gates (bounded) | P6 |
| 11 | Reports | `documentation`, `security`, `code_review` | All artifacts | `migration_reports` row + Markdown/JSON report | `security`, `code_review`, `requirements_coverage` | P6/P9 |

## 5. Stage details

### 5.1 Stage 1 — Source analysis
1. Import (Git/ZIP, [09](09_SECURITY_ARCHITECTURE.md) import controls) → baseline commit.
2. `TechnologyAdapter.detect()` across all registered adapters, in the order from `skills/aif-build-automation` §2: language → package manager → frameworks → Docker → CI → migrations → tests → linters → monorepo.
3. Code index build (tree-sitter symbols, imports, routes; [14](14_PROJECT_CONTEXT_MANAGEMENT.md)).
4. **Baseline runtime snapshot:** run the source's `install_cmd`, `build_cmd`, `migrate_cmd` (on an empty DB, or the user's uploaded dump), `dev_cmd`, then `runtime_probe()`. Record exit codes, startup log, open port, and the response of `GET /`. A failing source build is not fatal: it is recorded, and golden-case recording falls back to static mode (§5.8).
5. For Node/PHP sources, run `ai-factory commands --json` inside the sandbox (reused CLI command catalog) to discover declared scripts without executing them.

### 5.2 Stage 2 — Extraction into the AppModel

**Deterministic extractors (run in the source sandbox):**

| Stack | Introspection | Static parsing |
|---|---|---|
| Laravel | `php artisan route:list --json`, `php artisan model:show {Model} --json` (Laravel ≥ 10), `php artisan schema:dump` | tree-sitter-php: FormRequest `rules()`, Policy methods, middleware groups (`app/Http/Kernel.php` / `bootstrap/app.php`), `config/*.php`, jobs, events/listeners |
| Plain PHP | — | Front controller routing tables, `$_GET/$_POST` access, PDO SQL strings (SQL parsed with `sqlglot`) |
| ASP.NET Core | Swashbuckle/`Microsoft.AspNetCore.OpenApi` document if present (`/swagger/v1/swagger.json` from the running app); a small Roslyn-based extractor tool shipped in the `dotnet8` image (`aifp-dotnet-extract`) dumping controllers, minimal-API maps, attributes, DI registrations, EF Core model (`DbContext` model via design-time services) | `appsettings*.json`, `Program.cs` pipeline |
| Spring Boot | `/actuator/mappings` when actuator is present (enabled temporarily in the sandbox copy only); `springdoc` OpenAPI if present | tree-sitter-java: `@RestController`, `@RequestMapping`, JPA `@Entity`, Bean Validation annotations, Spring Security config |
| Express | Runtime router walk (`app._router.stack`) via an injected inspector script in the sandbox | tree-sitter-js/ts: `router.get/post…`, middleware chains, Knex/Sequelize/Prisma schemas |
| Flask | `flask routes` + `app.url_map` dump | Blueprints, Marshmallow/WTForms schemas, SQLAlchemy models |
| Vue / Angular / React | Build manifest; router config evaluation | Components, routes, forms, state stores, API client calls |

**LLM enrichment** (`migration` role, `t3_reasoning` for business rules, `t2_balanced` for descriptive fields): reads source excerpts selected by retrieval for each element and adds `business_rules[]`, validation semantics not expressible statically, side effects and integration semantics. Every LLM-added fact carries `source_refs` and a `confidence ∈ [0,1]`.

**Merge rules:** deterministic facts win. An LLM claim contradicting a deterministic fact is dropped and logged as `extraction_conflict`. Elements with `confidence < 0.6` are flagged for `code_review` and appear in the report.

**Extraction coverage check (deterministic):** every route reported by introspection, every model/table in the schema dump, and every controller/handler symbol in the index must map to an AppModel element. Missing ones → stage fails, with the list.

**Implementation notes (P5 slice 5).** Laravel's route introspection runs: with the application installed in its sandbox (`GateRunner.run_source`, the same session that records golden cases in a migration), `php artisan route:list --json --except-vendor` lists the application's own routes, without packages' (Sanctum's CSRF cookie) and the framework's health route. `aifp/analysis/introspection.py` maps each route to an AppModel endpoint by method and path: `HEAD` beside `GET` is ignored, one of a route's methods (`PUT|PATCH`) is enough, and parameter names may differ. A listed route with no endpoint is `missing`: migration planning stops with the list; an endpoint the framework does not list is `static_only`, reported. The source analysis (`analyze` with `include_repository`) runs the same check and shows it. ASP.NET Core has no runtime listing yet (the Roslyn extractor or an OpenAPI document), and the schema dump and `model:show` are not used yet; when the source cannot be installed (no egress, or Composer packages needing the GitHub opt-in), the check says why it did not run.

### 5.3 Stage 3 — Compatibility mapping

Each AppModel element is classified using the pair's mapping catalogue (§7):

| Mapping status | Meaning | Typical handling |
|---|---|---|
| `direct` | 1:1 idiomatic equivalent | Generated by the module tasks |
| `adapted` | Equivalent with a known semantic difference (§8) | Generated + explicit test + note in the report |
| `manual` | Needs a design decision (e.g. server-rendered → SPA) | `human.ask` or planner default with approval |
| `unsupported` | No equivalent | `impl_status = blocked`, alternative recorded (§11) |

Output `compatibility_matrix`: `[ { element_id, kind, mapping_status, rule_id, target_construct, notes, risk: low|medium|high } ]`.

### 5.4 Stage 4 — Migration architecture and plan

- The `architect` produces the target `ARCHITECTURE.md` (layering, module boundaries, auth design, error format) using the target stack's playbooks.
- The planner converts AppModel modules into a task DAG ([08](08_EXECUTION_ENGINE.md)). Module order: shared kernel (config, DB models, auth, error handling) → modules in topological order of `code_edges` dependencies → frontend → integrations/jobs. Each task declares owned paths under `target/`.
- `strategy = incremental` adds a routing-layer task (§10) and orders modules by risk (low first) unless the user pins an order.
- Approval `plan` is always required for migrations (not configurable off). It shows the matrix summary, `unsupported` items, known semantic differences and the estimated cost (router estimate, [07](07_TOKEN_OPTIMIZATION.md)).

### 5.5 Stage 5 — Target scaffold
Target adapter `init_project()` (from [08](08_EXECUTION_ENGINE.md)) creates `target/` with the platform's reference layout for the stack, settings management, logging, error handler emitting the chosen error format, health endpoint, test scaffold, Dockerfile, `.env.example` and the `.ai-factory/` context (ADR-015). Gates: `install`, `compile`, `backend_start`.

### 5.6 Stage 6 — Database conversion and data migration
1. AppModel entities → target ORM models (SQLAlchemy 2 typed models for FastAPI/Django models for Django) + an initial Alembic revision generated from the models, then **compared against the converted source schema** (type map §9.1). The schema diff after normalisation must be empty, or explained in the report.
2. Data migration scripts (`target/migrations/data/`): MySQL → PostgreSQL via `pgloader` load commands, or via Python scripts for MongoDB (§9.3).
3. Execution only in the sandbox on: (a) the source app's seed data, or (b) a user-uploaded dump. **The platform never connects to a customer production database in v1.** Production data migration is delivered as scripts + a runbook in the export.
4. Verification (part of the `db_migration` gate evidence):
   - row counts per table equal;
   - per-table checksum over normalised column values (`md5(string_agg(normalised_row, '' ORDER BY pk))` on both sides, with the type normalisations of §9.1);
   - FK integrity (`0` orphan rows);
   - sequence/identity values ≥ max(pk);
   - 20 random rows per table compared field-by-field;
   - `alembic upgrade head` / `downgrade base` round-trip on an empty DB.
5. Approval `destructive_db_change` whenever scripts drop/rename columns or transform data lossily (e.g. precision reduction).

**Implementation status (P6 slices 8 and 9).** Planning runs the source's own seeder in its sandbox and keeps the rows as the run's snapshot (step 3a). Before the `equivalence` gate starts the target, it loads that snapshot into the target's freshly migrated database (`aifp/migration/dataload.py`). The load runs with the target's own SQLAlchemy and covers only the AppModel entities' tables, parents first, in one transaction, with values converted to the target column types. On PostgreSQL the sequences are then set past the carried keys. The gate then verifies the copy (step 4): carried rows equal stored rows, a checksum per table over the shared columns with the first differing row, and orphan rows per foreign key. Every difference is a gate blocker (`data-<table>-columns`, `-rows`, `-checksum`, `-orphans`, `data-<table>-table`, `data-load`), and the report's section 6 shows the result. Not built yet: the 20-row sample (the full checksum covers it), the `alembic` round trip on this data, user-uploaded dumps, `pgloader` scripts for MySQL, and the `destructive_db_change` approval for lossy conversions.

### 5.7 Stage 7 — Module-wise migration

Per module task context (built by the context builder, [07](07_TOKEN_OPTIMIZATION.md)/[14](14_PROJECT_CONTEXT_MANAGEMENT.md)): the AppModel slice, the relevant mapping rules, source excerpts by `source_refs` (not whole files), target conventions from `ARCHITECTURE.md`, already-migrated interfaces the module depends on, and the module's golden cases.

| Sub-area | Rules |
|---|---|
| Business logic | Ported into a service layer (`target/app/services/…`), never into route handlers. Every rule in `business_rules[]` maps to ≥ 1 unit test. |
| API contracts | Path, method, status codes and payload field names preserved under `preservation = strict`. Response models are generated from AppModel schemas (Pydantic), so contract tests are mechanical. |
| Auth / authz | Auth scheme + password-hash compatibility (§7.1, §7.3), role/permission checks as dependencies; every policy/gate becomes a named authorization function with tests for allow **and** deny. |
| Frontend | Per `preservation`: identical routes and form fields (strict) or redesigned with the `uiux` role (`rewrite_ui`). |
| Integrations | Each external call goes behind an interface with a test stub; credentials only in `.env.example` placeholders. Unavailable sandbox egress means integrations are verified against stubs and flagged `partial` until verified by the user. |
| Jobs / events | Queue → ARQ/background worker (FastAPI) or Celery (Django); scheduling (`cron`) → APScheduler or platform-neutral cron in compose. |

### 5.8 Stage 8 — Test generation (golden master + contract)

**Golden-case recording (runtime, preferred):**
1. Start the source app in its sandbox with a deterministic seed DB snapshot (`snapshot_id`), the clock frozen where the stack allows (e.g. `Carbon::setTestNow` via a test bootstrap, `TimeProvider` for .NET 8 apps), and fixed random seeds.
2. Generate a request corpus per endpoint:
   - happy-path requests built from AppModel request schemas and seed data;
   - validation-failure requests derived from validation rules (missing required, wrong type, boundary values);
   - authz requests (anonymous, each role, cross-owner access);
   - existing source tests converted where possible (their requests are replayed through the recorder);
   - LLM-proposed edge cases (`testing` role, t2), each tagged `origin = llm`.
3. Send the corpus through an HTTP recording proxy inside the sandbox network; record `{request, response.status, selected headers, body, db_effects}`. `db_effects` is a normalised row diff of the tables the AppModel says the endpoint writes.
4. Classify each case `critical` (user-marked endpoints, auth, payments, money/quantity calculations, data deletion), `standard`, or `informational` (HTML pages, debug endpoints).

**Implementation status (P6 slice 10): recording on the seeded source.** The source's seeder runs before any request (P6 slice 8), so every recorded case carries the seed snapshot's id. The target loads the same data before the replay (P6 slice 9). Two kinds come from that data (`golden.seeded`).
- `existing`: a public read of the first seeded record of every entity a `GET /{param}` endpoint names.
- `sign_in`: the seeded user of the seeder, signing in with its literal password and with a wrong one. The AppModel (1.4.0) carries `sign_in` and `seed_users` on the session scheme, read from the action that calls `Auth::attempt(` and from `database/seeders`.

A sign-in case is one session. It gets the login page, posts the credentials as JSON, then sends a **probe**: an empty write that needs sign-in. Each request carries one CSRF header: the current `XSRF-TOKEN` (or `csrftoken`) cookie when the server sets one, else the page's hidden `_token`, never both. Laravel renews the token when a sign-in regenerates the session, and reads `X-CSRF-TOKEN` first, so a stale page token would refuse the signed-in user with 419. The source runs it in its own image with `sh`, `curl` and `sed` (`recording.SIGN_IN_SCRIPT`); the target runs it in the replay script. The case is compared by **outcome**, not HTTP shape: signed in means the probe is not refused with 401 or 419. A Laravel form login redirects while its FastAPI rebuild answers JSON, and both are equal when the same user gets in and the wrong password does not. With the seeded `$2y$` hash carried into the target, the first case proves that a source-format hash verifies there (M3 exit criterion 4). Since P6 slice 11, a third kind, `signed_in`, makes every write that needs sign-in as the seeded user (`as_user`, its `session` being the same sign-in). An empty body is sent where the endpoint validates a schema (the validation failure, 422 with the errors as the source answers them), then a valid body on the seeded records. The valid writes run after every invalid one, and deletes come last because they remove the record the others use. The replay keeps that order. Each case is recorded and compared like a plain one (status and normalised body). Since P6 slice 12, each `signed_in` case also carries its `db_effects` (step 3). The application's own tables (the entities') are read before the first such write and after each one: on the source through the runner's snapshot, on the target in the replay script with the target's own SQLAlchemy. The worker computes the difference with one function for both sides (`aifp/migration/effects.py`): per table, the rows added (normalised as bodies are), the number removed, and the rows changed with their key and new values. `created_at`/`updated_at` are left out. The target must change the data the same way, so a target that answers 201 without saving differs. Since P6 slice 13, every write a policy guards is also sent by a seeded user who does not own the record (matched by identity in the users table and compared with the record's `user_id`), in that user's own session, after the validation failures and before the valid writes. The source's refusal (403 on laravel-mini) and the absence of any data change become the expectation, so a target whose policy lets a stranger in fails. The case is critical and traced to the policy's requirement. Since P6 slice 15, a sign-in may answer with a bearer token: the scheme's `sign_in.token` names the field (ASP.NET Identity's API answers `{"accessToken": ...}` at `POST /login`). The source script and the target replay both read the token from the answer and send `Authorization: Bearer` on every request that follows. The same golden cases then cover ASP.NET Core: the seeded product, the administrator's sign-in, the writes, with an update's texts changed so it never collides with the store before it, and the data effects. A source answer of 500 or more keeps the static expectation and is reported with the server's own failure lines (`source_log`). Not yet: seeders for Express, Flask and Spring.

**Static fallback** (source cannot run): contract tests generated from the AppModel only. These cases have `origin = static`, can produce `fail`, but can **never** make the `equivalence` gate `pass` — the gate is `not_run` for runtime equivalence, and the report says so.

Golden case format (`golden_cases` artifact, JSONL):

```json
{ "case_id": "GC-posts-store-003", "endpoint_id": "EP-posts-store", "class": "critical", "origin": "derived_validation",
  "snapshot_id": "snap_laravelmini_v1", "as_user": "author@fixture.test",
  "request": { "method": "POST", "path": "/api/posts", "headers": { "Accept": "application/json" },
               "json": { "title": "", "body": "x" } },
  "expected": { "status": 422,
                "body": { "message": "<any:string>", "errors": { "title": ["<any:string>"] } },
                "db_effects": [] },
  "source_refs": ["app/Http/Requests/StorePostRequest.php:14"] }
```

### 5.9 Stage 9 — Equivalence validation (`equivalence` gate)

The target runs in its sandbox, with its DB migrated from the **same** `snapshot_id`. Cases replay in recorded order (the DB is reset per mutating case, or per sequence for stateful flows).

**Normalisation rules** (applied to both expected and actual before comparison):

| Element | Rule |
|---|---|
| Timestamps | ISO-8601 parsed and compared at second precision in UTC; `created_at`/`updated_at` → `<ts>` unless the frozen clock is effective |
| Generated IDs | Mapped by first occurrence (`<id:1>`, `<id:2>`); references checked for consistency, not value |
| Collections | Order-insensitive unless the AppModel endpoint declares an ordering (`order_by`) |
| Numbers | Decimal comparison at the field's declared scale; `"10.50"` vs `10.5` equal only if the field is declared `decimal` and `preservation ≠ strict` |
| Whitespace / HTML | JSON: exact strings. HTML: text content with collapsed whitespace; markup differences ignored for `informational` cases |
| Error payloads | Compared by **field-level structure** (`errors.title` present) plus status code; message text ignored unless the case is marked `message_exact` |
| Headers | Only `content-type` (media type), `location` (normalised), `set-cookie` presence/flags, `cache-control` when declared |
| `<any:type>` placeholders | Type check only |

**Thresholds (default, per migration job configurable upward only):**

| Metric | Threshold for `pass` |
|---|---|
| `critical` cases equal | 100% |
| All runtime cases equal (excluding approved known differences) | ≥ 95% |
| Endpoints with ≥ `golden_cases_min_per_endpoint` runtime cases | 100% of in-scope endpoints |
| DB-effects equal for mutating cases | 100% of `critical`, ≥ 95% overall |

Below threshold → `fail`. Only static cases → `not_run`. A difference listed in the user-approved **known differences** list (e.g. "validation error payloads switch to the target framework's format") is excluded from the denominator and reported.

```json
{ "schema_version": 2, "gate_type": "equivalence", "status": "fail", "blocking": true,
  "blockers": [ { "id": "eq-GC-orders-total-007", "severity": "error", "file": "target/app/services/orders.py",
                  "summary": "Order total 109.99 != 110.00 (rounding mode differs)", "evidence_ref": "artifact:eq_report#GC-orders-total-007" } ],
  "affected_files": ["target/app/services/orders.py"],
  "evidence": { "command": ["aifp-equivalence", "--cases", "golden_cases.jsonl", "--target", "http://target:8000"],
                "exit_code": 1, "duration_ms": 61234, "log_ref": "log:run_2c1/exec_88", "report_ref": "artifact:eq_report" },
  "metrics": { "cases_total": 214, "runtime_cases": 214, "equal": 207, "critical_total": 41, "critical_equal": 40,
               "known_differences_excluded": 3, "equal_pct": 0.967 },
  "suggested_next": { "role": "debugging", "reason": "1 critical monetary rounding difference" } }
```

**Implementation notes (P6 slice 3).** Until the source can run in a sandbox (P7 images), the cases are static, built from the AppModel's endpoint `responses` (`aifp/migration/golden.py`): `route` (the target's OpenAPI has the source's method and path; parameter names may differ; ASP.NET paths ignore case), `anonymous` (401 without sign-in, the request otherwise valid; not for Laravel web routes, whose CSRF check answers 419 first), `missing` (404 for an id that does not exist), `constraint` (ASP.NET route constraints answer 404), `listing` (Laravel's paginator with its `per_page`, or a JSON array) and `literal` (a constant answer). The run stores them as its `golden_cases` artifact, which the gate reads, so editing the copy under `docs/migration/` changes nothing. Only static cases, all equal: the gate is `warn` with the reason "runtime equivalence not run", not `not_run`, because a mandatory gate that does not run fails the final checkpoint (08 §B6); a static case still never makes the gate `pass`. Any difference: `fail`, one blocker per case. Normalisation is not needed yet (no recorded values); thresholds apply once runtime cases exist.

**Implementation notes (P7 slice 3).** Recording, runtime half: when a migration is planned, the imported commit is checked out outside the run branch (`WorkspaceService.checkout_source`) and `GateRunner.record_source` installs, builds and starts the source as a deployment runs it (its own image: `php83`, `dotnet8`), on a freshly migrated empty database (`snapshot_id = empty`), then sends every non-route static case's request with `curl`, one configuration file per case, so nothing read from the source becomes part of a shell command (`aifp/migration/recording.py`). The answer becomes the case's expectation (`origin = recorded`, the static one kept as `static_expected`); where static analysis predicted another status, the recording wins and the disagreement is listed. Normalisation at recording time: the server's own address is removed from every string (the target's replay does the same), ISO-8601 timestamps and integer ids become typed placeholders, an error's `message` is not compared, and a key the static case accepted anything for keeps a type check. A source that cannot be recorded (an install that needs an egress opt-in, a failed migration, a start that never answers) leaves the static cases, with the reason in `equivalence_summary.golden.recording` and on the plan approval. Gate: any difference fails; recorded cases all equal pass, or `warn` while some endpoint has only static cases (routes, Laravel web routes); only static cases stay `warn`. Not built yet: seed snapshots, cases as each role (signed-in users), validation-failure requests, DB effects, and the 95% threshold (every difference still fails).

### 5.10 Stage 10 — Bounded fix loop
- Failing cases are grouped by **failure fingerprint** (endpoint + diff path + normalised message), so one root cause makes one debugging task.
- Limits from [00 §3.5](00_INDEX.md#35-default-operational-limits-admin-configurable): ≤ 3 debug cycles per failing gate; stagnation (same fingerprint on 2 consecutive attempts) stops the group. The stop precedence is reused from the CLI reflex loop (`threshold_reached → no_major_issues → user_stop → stagnation → budget_exceeded → iteration_limit`).
- Residual groups end as `blocked`, or are proposed to the user as known differences (approval). They are never silently dropped.

### 5.11 Stage 11 — Reports
See §12. Generated by `documentation`; `security` and `code_review` gates run on the full target before the final checkpoint.

## 6. AppModel IR

### 6.1 Schema (v1)

Stored as a versioned JSON artifact (`task_artifacts`, type `app_model`) referenced by `migration_jobs.app_model_ref`. `schema_version` follows semver (minor = additive). Each revision has `revision` (int) and `parent_revision`. Revisions are created by extraction, enrichment and user edits; the diff between revisions is shown in the UI.

```json
{
  "schema_version": "1.0.0", "revision": 3, "parent_revision": 2,
  "source": { "stack": "laravel@11", "commit": "f00d…", "snapshot_ids": ["snap_laravelmini_v1"] },
  "modules": [ { "id": "MOD-posts", "name": "Posts", "element_ids": ["ENT-post","EP-posts-store","POL-post-update"] } ],
  "entities": [ {
    "id": "ENT-post", "name": "Post", "table": "posts",
    "fields": [
      { "name": "id", "type": "integer", "pk": true, "generated": "auto_increment" },
      { "name": "title", "type": "string", "max_length": 255, "nullable": false },
      { "name": "price", "type": "decimal", "precision": 10, "scale": 2, "nullable": true },
      { "name": "published_at", "type": "datetime", "timezone": "naive_app_tz", "nullable": true },
      { "name": "deleted_at", "type": "datetime", "nullable": true, "semantic": "soft_delete" } ],
    "relations": [ { "name": "author", "kind": "many_to_one", "target": "ENT-user", "fk": "user_id", "on_delete": "cascade" } ],
    "constraints": [ { "kind": "unique", "fields": ["slug"] } ],
    "indexes": [ { "fields": ["user_id", "published_at"] } ],
    "provenance": { "source_refs": ["app/Models/Post.php:8-41", "database/migrations/2024_01_01_create_posts.php:12"], "extractor": "artisan_model_show", "confidence": 1.0 } } ],
  "endpoints": [ {
    "id": "EP-posts-store", "method": "POST", "path": "/api/posts", "module": "MOD-posts",
    "auth": { "scheme": "AUTH-sanctum", "required": true }, "authorization": ["POL-post-create"],
    "request": { "content_type": "application/json", "schema_ref": "SCH-StorePostRequest" },
    "responses": [ { "status": 201, "schema_ref": "SCH-PostResource" }, { "status": 422, "schema_ref": "SCH-LaravelValidationError" }, { "status": 401 } ],
    "writes": ["ENT-post"], "reads": ["ENT-user"], "side_effects": ["EVT-post-created"],
    "business_rules": ["BR-post-slug-unique", "BR-post-publish-date"],
    "provenance": { "source_refs": ["routes/api.php:21", "app/Http/Controllers/PostController.php:30-58"], "extractor": "artisan_route_list", "confidence": 1.0 } } ],
  "schemas": [ { "id": "SCH-StorePostRequest", "json_schema": { "type": "object", "required": ["title","body"],
                 "properties": { "title": { "type": "string", "maxLength": 255 }, "body": { "type": "string" } } },
                 "provenance": { "source_refs": ["app/Http/Requests/StorePostRequest.php:14-22"], "extractor": "formrequest_rules", "confidence": 0.95 } } ],
  "auth_schemes": [ { "id": "AUTH-sanctum", "kind": "token_and_session", "password_hash": { "algorithm": "bcrypt", "prefix": "$2y$", "cost": 12 },
                      "session": { "driver": "cookie", "lifetime_min": 120 } } ],
  "roles": [ { "id": "ROLE-admin", "name": "admin" }, { "id": "ROLE-author", "name": "author" } ],
  "policies": [ { "id": "POL-post-update", "subject": "ENT-post", "action": "update",
                  "rule": "user.id == post.user_id OR user.role == 'admin'", "rule_lang": "pseudo",
                  "provenance": { "source_refs": ["app/Policies/PostPolicy.php:20-27"], "extractor": "llm", "confidence": 0.88 } } ],
  "business_rules": [ { "id": "BR-post-publish-date", "statement": "published_at cannot be in the past when status becomes published",
                        "applies_to": ["EP-posts-store","EP-posts-update"],
                        "provenance": { "source_refs": ["app/Services/PostService.php:44-51"], "extractor": "llm", "confidence": 0.74 } } ],
  "jobs": [ { "id": "JOB-send-digest", "trigger": "schedule", "cron": "0 7 * * *", "queue": "default", "provenance": { "source_refs": ["app/Console/Kernel.php:18"] } } ],
  "events": [ { "id": "EVT-post-created", "listeners": ["LST-notify-followers"] } ],
  "integrations": [ { "id": "INT-mail", "kind": "smtp", "config_keys": ["MAIL_HOST","MAIL_PORT"], "test_strategy": "stub" } ],
  "config": [ { "key": "APP_TIMEZONE", "default": "UTC", "secret": false }, { "key": "STRIPE_SECRET", "secret": true } ],
  "ui": {
    "routes": [ { "id": "UI-posts-index", "path": "/posts", "screen": "SCR-posts-list", "auth_required": false } ],
    "screens": [ { "id": "SCR-posts-list", "components": ["CMP-post-card","CMP-pagination"], "data": ["EP-posts-index"], "forms": [] } ],
    "forms": [ { "id": "FRM-post-create", "fields": ["title","body"], "submits_to": "EP-posts-store", "client_validation": "mirror_server" } ],
    "i18n": { "locales": ["en","de"], "source": "lang/*.json" } },
  "known_gaps": [ { "element_ref": "routes/web.php:40", "reason": "dynamic route registration via loop over config", "confidence": 0.4 } ]
}
```

Schema 1.2.0 (P6 slice 3) fills `endpoints[].responses` statically: `{status}` with an optional `shape` (`paginator` with `per_page`, `list`, `html`, `redirect`, `empty`), `literal` (a constant JSON body) and `when` (`anonymous`, `denied`, `not_found`, `invalid`, `constraint`: when the framework itself answers with that status).

Every element ID (`ENT-`, `EP-`, `POL-`, `BR-`, `JOB-`, `INT-`, `UI-`, `SCR-`, `FRM-`) gets a `project_requirements` row, so the traceability matrix ([02](02_PRODUCT_REQUIREMENTS.md)) and `requirements_coverage` gate work identically in Modes A and C.

## 7. Mapping catalogues

Catalogues live in `platform/backend/aifp/migration/catalogues/<pair>.yaml` as rule lists (`rule_id`, `source_pattern`, `target_construct`, `mapping_status`, `notes`, `test_hint`). They are injected into module task context by rule ID, not wholesale.

### 7.1 Laravel → FastAPI (reference pair, M3)

| Laravel construct | FastAPI construct | Status | Notes / tests |
|---|---|---|---|
| `routes/api.php`, `routes/web.php`, route groups, prefixes, names | `APIRouter` per module; prefixes; route names → `name=` | direct | Route table diff = 0 under `strict` |
| Route model binding (`{post}`) | Path param + dependency `get_post_or_404()` | adapted | 404 shape matched by golden cases |
| Controllers (resource controllers) | Thin handlers + `services/` layer | direct | Business logic must live in services |
| Eloquent models, casts, accessors/mutators | SQLAlchemy 2 typed models; casts → column types/`TypeDecorator`; accessors → properties / Pydantic computed fields | adapted | Lazy loading → explicit `selectinload` (N+1 check in review) |
| Eloquent scopes (global/local), soft deletes (`SoftDeletes`) | Query helpers; soft-delete mixin with default filter via `with_loader_criteria` | adapted | Golden cases for deleted rows |
| Migrations (`database/migrations`) | Alembic revisions generated from models; verified against the converted schema | direct | §5.6 verification |
| Seeders / factories | Seed scripts + `polyfactory` factories in tests | direct | |
| FormRequest `rules()`, custom rules | Pydantic models + validators; custom rules → `field_validator`/`model_validator` | adapted | Validation golden cases per rule |
| Validation error format (`{message, errors{field:[]}}`) | Custom `RequestValidationError` handler emitting the Laravel shape when `preservation = strict` | adapted | Default otherwise: target-native format + known difference approval |
| Middleware (auth, throttle, CORS, custom) | Dependencies (per route) or ASGI middleware (global); throttle → rate-limit dependency | direct/adapted | |
| Policies / Gates (`authorize`, `can`) | Named authz functions + `Depends(require(...))` | direct | Allow + deny tests per policy |
| Sanctum (SPA cookie + API tokens) | Session cookie auth + hashed personal tokens; Passport (OAuth2) → `manual` (OAuth server choice) | adapted / manual | Token hashes migrated (SHA-256 of plain token in Sanctum → same verification) |
| Password hashes `$2y$` bcrypt | `bcrypt` verification normalising `$2y$` → `$2b$` (same algorithm); rehash to argon2id on successful login (opt-in) | adapted | TS-G login test with a seeded Laravel hash |
| Blade views | Decision rule: if the app is primarily server-rendered **and** `preservation ≠ rewrite_ui` → Jinja2 templates in FastAPI; else React SPA + JSON API | manual (rule-driven default) | Screens become `UI-` requirements either way |
| Queues (`ShouldQueue` jobs) | ARQ worker (PostgreSQL-only deployments: a PG-backed queue such as `procrastinate`; recorded as an ADR in the target) | adapted | Job tests with an in-memory runner |
| Scheduler (`Kernel::schedule`) | APScheduler in the worker process or compose cron | adapted | |
| Events / listeners | Domain event dispatcher (in-process) + jobs for async listeners | adapted | |
| Mail / Notifications | `fastapi-mail`/SMTP adapter behind an interface; channels → strategy classes | adapted | Stubbed in sandbox |
| `config/*.php` + `.env` | `pydantic-settings` with identical env var names | direct | `.env.example` generated |
| Storage (`Storage::disk`) | Storage interface (local/S3) | adapted | |
| Localisation (`lang/`) | Babel/gettext or JSON i18n loader, identical keys | adapted | |
| Artisan commands | Typer CLI commands | direct | |
| Facades, service container bindings | Explicit dependency providers | adapted | |
| Dynamic PHP (`$$var`, `__call`, `eval`) | — | manual/unsupported | Flagged low confidence (§11) |

**Implementation notes (P6 UI slice 1, the UI choice).** The Laravel extractor reads each page an endpoint renders (`return view('auth.login')`, `Route::view`) from its Blade template into AppModel 1.3.0 `screens[]` (`UI-`: title, heading, form fields with their labels and browser-side `required`, submit actions with method and target, links, the layout it `@extends`) and `layouts[]` (`LAYOUT-`: the layout's navigation and its signed-in-only parts), statically (`aifp/analysis/views.py`); a page whose template is missing is a gap. Each screen is classified (`LV-SCREEN`/`AN-SCREEN`, adapted) and becomes a `UI-` requirement claimed by its module's screen task. The person chooses the UI on the Source Analysis page, where each option is previewed with the application's own areas, fields and pages: **keep the same UI** (the ui-shell task rebuilds the source's layout and navigation from its template, each screen task rebuilds its pages from theirs) or **modernize** in one of four layout templates (`aifp/migration/ui.py`: sidebar workspace, top navigation, dashboard, list and detail), whose shell and screen patterns brief the same tasks while every field and action stays. The React SPA is the target either way (the Jinja2 rule above is not built). Since P6 UI slices 2 and 3, the source analysis and migration planning photograph the pages a browser can open as they are and measure them (each element's box and computed style); planning commits both under `docs/migration/screens/` and quotes the measured look in the same-UI briefs. Since P6 UI slice 4 the final checkpoint of a migration that keeps the UI has the `visual_parity` gate (08 §B2): every migrated page measured at the source's path and compared fact by fact with the source's (`aifp/migration/visual.py`); pixels are not compared, since fonts render differently across machines and text may wrap differently on a page that looks the same.

### 7.2 Plain PHP → FastAPI (M3)
Front controller/`switch` routing → routers; `$_SESSION` → server-side sessions; PDO SQL → SQLAlchemy Core with parameterised queries (raw SQL kept where complex and verified by golden cases); `password_hash()` (bcrypt `$2y$` / argon2 `$argon2id$`) → compatible verifiers; `include`-based templates → Jinja2 or React per the Blade rule; `mysql_*` legacy calls → flagged `manual`.

### 7.3 ASP.NET Core → FastAPI (M4)

| ASP.NET Core construct | FastAPI construct | Status | Notes / tests |
|---|---|---|---|
| Controllers (`[ApiController]`, attribute routing), minimal APIs (`MapGet`…) | Routers; route templates → path params with converters (`{id:int}` → `int`) | direct | Route constraints become validation |
| Model binding (`[FromBody]`, `[FromQuery]`, `[FromRoute]`) | Pydantic body / `Query` / path params | direct | |
| DataAnnotations, FluentValidation | Pydantic constraints / validators | adapted | `ProblemDetails` (RFC 7807/9457) error format preserved under `strict` |
| `IActionResult` / `Results.*` status semantics | Explicit `status_code` + response models | direct | Golden cases per status |
| EF Core `DbContext`, entities, Fluent API config, migrations | SQLAlchemy 2 models, Alembic; Fluent API constraints → `__table_args__` | adapted | Schema diff = 0 after normalisation; owned types → embedded columns or child tables |
| LINQ queries | SQLAlchemy select expressions; complex LINQ → reviewed by `code_review` for semantics (null comparisons, `StringComparison`) | adapted | |
| ASP.NET Core Identity (users, roles, claims, `PasswordHasher` v2/v3) | Auth module with identical tables or mapped columns; **PBKDF2 verifier compatible with the Identity formats**: v3 = `0x01 ‖ PRF(uint32) ‖ iterations(uint32) ‖ saltLen(uint32) ‖ salt ‖ subkey` (HMAC-SHA256/512, `hashlib.pbkdf2_hmac`); v2 = `0x00 ‖ salt(16) ‖ subkey(32)`, PBKDF2-HMAC-SHA1, 1000 iterations. Rehash to argon2id on login. | adapted | **Verification:** create users via the running source app with known passwords → verify on the target (TS-H) |
| Cookie auth / JWT bearer (`AddAuthentication`) | Session cookie or JWT dependency with the same claims mapping | adapted | Existing sessions do not survive cut-over (known difference) |
| Authorization policies (`[Authorize(Policy=…)]`, requirements/handlers) | Named authz dependencies | direct | Allow/deny tests |
| DI (`AddScoped/Singleton/Transient`) | FastAPI dependencies / app-state singletons; scoped → request-scoped dependency | adapted | |
| Middleware pipeline (`app.Use…`) | ASGI middleware in the same order | direct | Order documented in `ARCHITECTURE.md` |
| `IHostedService` / `BackgroundService` | Worker process (ARQ/PG queue) or lifespan tasks | adapted | |
| `appsettings*.json` + env overrides | `pydantic-settings` (nested env keys `Section__Key` preserved) | direct | |
| `ILogger<T>` structured logging | `structlog`, same event names | direct | |
| Razor Pages / MVC views / Blazor | React (default) or Jinja2 (server-rendered rule) | manual | Blazor Server → React + API, always `manual` |
| SignalR | WebSockets (Starlette) or SSE; protocol differences documented | manual | |
| gRPC services | `grpcio` server or REST redesign | manual | |
| `decimal` arithmetic | `Decimal` with an explicit context/rounding (`ROUND_HALF_EVEN` — .NET's default `Math.Round` mode) | adapted | Money golden cases |

### 7.4 Spring Boot → FastAPI (M4, brief)
`@RestController`/`@RequestMapping` → routers · `@Valid` + Bean Validation → Pydantic · JPA `@Entity`/repositories → SQLAlchemy models + repository modules · Spring Data derived queries → explicit queries (reviewed) · `@Transactional` → explicit unit-of-work dependency (boundaries preserved per service method) · Spring Security filter chain → dependencies + middleware · BCrypt `{bcrypt}` prefixed hashes (DelegatingPasswordEncoder) → strip the `{id}` prefix and verify · `@Scheduled` → APScheduler · `application.yml` profiles → settings + env · Jackson naming (camelCase) → Pydantic `alias_generator=to_camel` under `strict`.

**Implementation notes (P5 slice 9, the Spring Boot analyser).** `aifp/analysis/spring.py` reads Java sources as text, as the ASP.NET Core extractor reads C# (detection: `spring-boot-starter-web` in `pom.xml` or `build.gradle(.kts)`). Controllers give endpoints from the class's `@RequestMapping` prefix(es) and each method's mapping annotations (HEAD and OPTIONS are not endpoints); answers come from `@ResponseStatus`, the return type (a list, a Spring Data `Page`, `void`), `ResponseEntity` calls (`status(HttpStatus.X).body(Map.of(...))` gives a constant body) and the exceptions a method throws (also through `orElseThrow`) as the `@RestControllerAdvice` handlers or the exception's own `@ResponseStatus` answer them; an exception nothing handles is a gap (Spring answers 500). Access is the `SecurityFilterChain`'s `requestMatchers` rules evaluated per endpoint in order, first match wins (Ant patterns, `HttpMethod` filters, `permitAll`/`authenticated`/`hasRole`), plus `@PreAuthorize`, `@Secured` and `@RolesAllowed`; the mechanism (HTTP Basic, form login, a JWT resource server) and the password encoder (BCrypt with its strength, the delegating `{bcrypt}` format) are recorded. JPA entities keep Spring Boot's physical names (snake case of the entity and the field unless `@Table` or `@Column` names them; the Java property is kept as `property`), `@Enumerated(STRING)` values and JPA's ORDINAL default (`enum_ordinal`), `@JoinColumn` foreign keys, `mappedBy` relations, unique constraints, and the Spring Data query methods of each entity's repositories; Flyway or Liquibase are framework tables, and the Flyway script that creates each table is provenance. Request DTOs (records and classes) carry their Bean Validation annotations; `@Scheduled` crons are resolved through `application*.yml`/`.properties` (Spring's six-field format is marked); configuration keeps the `${ENV:default}` variables. Kotlin, WebFlux and Thymeleaf are gaps. Since P5 slice 12 the Spring source runs too (the `spring-boot` adapter and the `jdk21` image, 08 §E3): Maven packages it through the proxy, Flyway migrates the PostgreSQL sidecar as it starts, the handler mappings Spring logs at startup are checked against the AppModel (instead of `/actuator/mappings`, which needs a dependency the source may not have), and the golden cases are recorded on the started application. Catalogue: `aifp/migration/catalogues/spring-fastapi.yaml`; golden cases add a Spring Data page listing (`content`, `size`, `number`, the totals).

### 7.5 Express → FastAPI and Flask → FastAPI (M3, brief)
**Express:** `router.METHOD` → routers; middleware chains → dependencies (per route) / ASGI middleware (global); `req.body` validation (Joi/Zod/express-validator) → Pydantic; Knex/Sequelize/Prisma → SQLAlchemy (Prisma schema parsed into AppModel entities); Passport/JWT → auth dependency; error middleware → exception handlers (preserve the JSON error shape); `async` error propagation differences reviewed.

**Implementation notes (P5 slice 7, the Express analyser).** `aifp/analysis/express.py` reads an Express 4/5 application statically (detection: `express` in `package.json`'s dependencies, not NestJS). It follows `require`/`import` bindings and exports across the project's `.js`/`.ts` files, so a name in a route is resolved to the function it is; walks the route tree from each `express()` application through `use(prefix, ..., router)` mounts (prefixes compose, `:id` becomes `{id}`, `:id(\d+)` becomes `{id:int}`), applying the middleware of a `use` to the routes registered after it, in source order. Middleware is classified by what its code does: a function that answers 401 signs in (its body becomes the expected 401 body), a factory called with literals whose function answers 403 is a role check (a `POL-` per call, the literals as roles), a function that calls `validationResult` ends the express-validator chains before it (its status is the invalid-input status). express-validator chains become JSON schemas, sanitizers kept as `x-sanitizers` (`normalizeEmail` changes the value), unexpressible checks as `x-rules`; responses come from `res.status(n).json(...)`, `sendStatus`, `render` (a page, read as an EJS screen), `redirect` and constant bodies. Entities are what the Knex migrations leave, in file order (`createTable`/`alterTable`, modifiers, foreign keys, `dropColumn`); Knex columns are nullable unless `notNullable()`. Also read: the JWT settings (claims signed, lifetime, the secret's variable), the bcrypt cost and library (`$2a$` for bcryptjs), `node-cron` schedules, `.env.example` and every `process.env.X`. A route path that is not a literal, `all`, optional or patterned parameters, ORMs other than Knex (Sequelize, Mongoose, Prisma...), queue workers, timers and template engines other than EJS are gaps; routers never mounted and exported controller functions no route reaches are unmapped. The catalogue is `aifp/migration/catalogues/express-fastapi.yaml`; golden cases expect the application's own error bodies (Express has no framework error format; its unknown-route answer is a 404 HTML page), and paths match without regard to case, as in Express. Joi/Zod schemas, Passport strategies and Prisma schemas are not read yet. Since P5 slice 10 the Express source also runs in its sandbox (the `node22` image with a PostgreSQL sidecar): npm installs it through the proxy, its Knex migrations run, and the Express adapter lists its routes as Express registered them (`aifp/adapters/express_routes.cjs`, run with `node -e` so nothing is written into the project: it records every `express()` application while the entry module loads, with `listen` binding nothing, and walks Express 4's router stack, reading mounted routers' paths back from their layers' regular expressions); the listing, in the format the coverage check reads (`introspection.listed_routes`), must cover the AppModel as `artisan route:list` must for Laravel. The golden cases are recorded on the started application and its pages photographed in the same session. A database driver that needs a native build (sqlite3, better-sqlite3) cannot install without GitHub's download hosts; express-mini uses PostgreSQL through the pure-JavaScript `pg`, which also shows a semantic difference the catalogue now names: node-postgres returns NUMERIC as a string.
**Flask:** blueprints → routers; `before_request` → dependencies; Flask-Login → session auth; Marshmallow/WTForms → Pydantic; Flask-SQLAlchemy → SQLAlchemy 2 (session scoping changes from thread-local to per-request dependency); Jinja2 templates kept as Jinja2 (FastAPI `Jinja2Templates`) under `strict`.

**Implementation notes (P5 slice 8, the Flask analyser).** `aifp/analysis/flaskapp.py` parses the application with Python's `ast` (detection: `flask` among the requirements, `pyproject.toml`, `Pipfile` or `setup.py`). It resolves imports, also those inside an application factory, finds `Flask(...)` applications and `Blueprint(...)` objects and composes their prefixes (the blueprint's `url_prefix`, or the one `register_blueprint` gives; nested blueprints compose), and reads `@x.route(..., methods=[...])` and `@x.get/post/...`. Converters become typed parameters (`<int:id>` is `{id:int}`, and Flask answers 404 to another type); only the decorators below a route decorator wrap the view, so one above it is reported as a gap. Decorators are classified by what they do (`login_required`, a project decorator that aborts with 403 is a role check named after the `is_<role>` it tests, a blueprint's `before_request` that aborts with 401 signs in every route). A view that branches on `request.method` gives each method only what its branch answers. Bodies come from `return body, status`, `jsonify`, dict and list returns, `abort(n)` and `get_or_404` with the application's error handlers' bodies (`@app.errorhandler(404)`, `ValidationError`, `unauthorized_handler`). Marshmallow schemas a view loads become request schemas (`partial=True` a schema without required fields); models (Flask-SQLAlchemy and declarative, `Column` and `Mapped` styles, Flask-SQLAlchemy's generated table names) are the entities, with relationships and backrefs and the Alembic revision that creates each table. Also read: the Werkzeug hash method (explicit, else Werkzeug's default for its pinned version: `scrypt:32768:8:1` since 3.0), click and `app.cli` commands, Celery and APScheduler jobs, `.env.example`/`.flaskenv` and `os.environ`, and Jinja pages (`views.read(..., dialect="jinja")`: `{% extends %}` as the layout, `{% block title %}`, `url_for(...)` links as `route:<endpoint>`). Flask routing is case-sensitive, so its golden route cases are too. Catalogue: `aifp/migration/catalogues/flask-fastapi.yaml`. Not read yet: class-based views (`MethodView`), Flask-RESTful/flask-smorest resources, WTForms and association tables (`db.Table`). Since P5 slice 11 the Flask source runs too (the `flask` adapter, 08 §E3): pip installs it in the `python312` image, Flask-Migrate upgrades a PostgreSQL sidecar (psycopg 3), `flask run` starts the application `flask` finds (`FLASK_APP`, `wsgi.py` or `app.py`), `app.url_map` is listed and checked against the AppModel, the golden cases are recorded and the Jinja pages photographed.

### 7.6 Laravel → Django (M4, brief)
Same extractor and AppModel; Django adapter targets: URLconf, class-based views/DRF viewsets, Django ORM models + migrations (generated, then verified with the same schema diff), DRF serializers for FormRequests, permissions classes for policies, Django auth with a custom `PasswordHasher` for `$2y$` bcrypt, Celery for queues, Django templates for Blade under the server-rendered rule.

### 7.7 Frontend migrations (M3/M4)

| Pair | Key mappings | Equivalence evidence |
|---|---|---|
| React JS → React TS (M3) | File-by-file `.jsx → .tsx` in dependency order (leaves first); props → interfaces inferred from usage + PropTypes; `any` budget ≤ 2% of identifiers, tracked; `tsc --strict` | Existing tests pass; `tsc --noEmit` exit 0; Playwright smoke equal |
| JS → TS (Node) (M3) | `checkJs` first pass to collect errors, then conversion; JSDoc → types | Existing tests + `tsc --strict` |
| Vue → React (M4) | SFC → function components; `v-if/v-for` → JSX; `computed`/`watch` → `useMemo`/`useEffect` (reviewed); Vuex/Pinia → Zustand/Redux Toolkit; Vue Router → React Router (same paths); scoped CSS → CSS modules | Route parity, form-field parity, Playwright DOM-text + screenshot diff (threshold) per screen |
| Angular → React (M4) | Components/templates → JSX; services + DI → hooks/context modules; RxJS streams → TanStack Query / explicit subscriptions; reactive forms → React Hook Form + Zod; guards → route loaders/wrappers; HttpInterceptors → API client middleware | Same as Vue |
| React → Next.js (M4) | React Router routes → App Router segments; data fetching → server components/route handlers where safe; env var prefix `NEXT_PUBLIC_`; client-only components marked `'use client'` | Route parity + Playwright smoke + build |

## 8. Semantic-difference catalogue

Every `adapted` mapping references one or more entries; every entry has a mandatory test hint that the `testing` role must implement.

| ID | Topic | Typical difference | Rule / mitigation | Test |
|---|---|---|---|---|
| SD-01 | Nulls & empty strings | PHP `""`/`null`/`0` loose comparisons; MySQL empty string vs NULL | Explicit Optional types; preserve stored values exactly; no implicit coercion | Golden cases with empty/zero/null |
| SD-02 | Decimal precision & rounding | PHP float money, .NET `decimal` banker's rounding, JS `number` | `Decimal` with an explicit rounding mode copied from the source behaviour | Monetary golden cases (`critical`) |
| SD-03 | Timezones | Laravel app TZ + naive DATETIME; .NET `DateTime.Kind` | Store `timestamptz` in UTC on the target; convert using the source app TZ during data migration; record in the report | Cases around DST/day boundaries |
| SD-04 | Integer overflow / sizes | MySQL `UNSIGNED INT`, PHP int on 32-bit, JS 2^53 | Widen to `bigint`; check ranges | Boundary-value cases |
| SD-05 | String collation / case sensitivity | MySQL `_ci` collations make `WHERE email = 'A@x'` match `a@x` | `citext` or `lower()` functional unique indexes where the source relied on CI matching | Login with a different-case email |
| SD-06 | Sorting stability | Unspecified `ORDER BY` returns arbitrary but stable-looking order | Add explicit ordering where the UI depends on it; equivalence order-insensitive otherwise | Paginated list cases |
| SD-07 | ORM lazy loading / N+1 | Eloquent/EF lazy loads silently | Explicit eager loading; query-count assertions in tests | Query counter in API tests |
| SD-08 | Transaction boundaries | Implicit per-request or per-`SaveChanges` transactions | Unit of work per service method, mirroring the source's boundaries | Failure-injection test: partial writes rolled back |
| SD-09 | Validation error payloads | Laravel `{message, errors}`, ASP.NET `ProblemDetails`, FastAPI `{detail:[…]}` | Preserve the source format under `strict`; otherwise a known difference with approval | 422/400 golden cases |
| SD-10 | Pagination formats | Laravel `{data, links, meta}`; Spring `Page` | Response models replicate the shape under `strict` | List endpoint cases |
| SD-11 | Auto-increment vs UUID | Changing ID type breaks clients | Keep the source key type in v1; UUID migration only as an explicit modernization op | Schema diff |
| SD-12 | Soft deletes | Global scopes hide rows | Default query filter + explicit `with_deleted` | Deleted-row cases |
| SD-13 | Session & cookie formats | Encrypted framework cookies are unreadable by the target | Users re-authenticate after cut-over; documented; incremental mode shares a session store only when explicitly designed | Report entry, auth cases |
| SD-14 | File uploads | Size limits, temp storage, MIME detection differ | Same limits configured; storage interface | Upload golden cases (size/type) |
| SD-15 | Encoding | Latin-1 tables, double-encoded UTF-8 | Detect during schema analysis; convert in data migration with verification | Checksum after conversion |
| SD-16 | Boolean representation | `TINYINT(1)`, `'Y'/'N'` | Map to `boolean`; data migration converts | Schema + data diff |
| SD-17 | HTTP method override & trailing slashes | Laravel `_method`, framework redirect rules | Middleware replicating `_method` for form posts; `redirect_slashes` set to match | Route cases |
| SD-18 | Background job semantics | At-least-once vs at-most-once delivery | Idempotent job handlers; documented delivery guarantee | Job retry test |

## 9. Database migration details

### 9.1 MySQL → PostgreSQL type map

| MySQL | PostgreSQL | Notes |
|---|---|---|
| `TINYINT(1)` / `BOOLEAN` | `boolean` | Values outside 0/1 flagged during verification |
| `TINYINT`, `SMALLINT` (± `UNSIGNED`) | `smallint` / `integer` (unsigned widened) | |
| `INT UNSIGNED` | `bigint` | SD-04 |
| `BIGINT UNSIGNED` | `numeric(20,0)` (or `bigint` if max value fits, verified) | |
| `AUTO_INCREMENT` | `GENERATED BY DEFAULT AS IDENTITY` + sequence reset to max(pk) | |
| `DECIMAL(p,s)` | `numeric(p,s)` | |
| `FLOAT`, `DOUBLE` | `real`, `double precision` | Money in float flagged (SD-02) |
| `VARCHAR(n)`, `CHAR(n)` | `varchar(n)`, `char(n)` | Collation SD-05 |
| `TEXT`, `MEDIUMTEXT`, `LONGTEXT` | `text` | |
| `BLOB` family, `BINARY` | `bytea` | |
| `DATETIME` | `timestamp` (naive) **or** `timestamptz` (default, with TZ conversion) | SD-03; decision recorded |
| `TIMESTAMP` | `timestamptz` | |
| `DATE`, `TIME`, `YEAR` | `date`, `time`, `smallint` | |
| `'0000-00-00'` zero dates | `NULL` (column made nullable) or a sentinel, by decision | Flagged count in the report |
| `ENUM(...)` | `text` + `CHECK` constraint (preferred) or a PG enum type | |
| `SET(...)` | `text[]` + check, or a join table | `manual` if heavily queried |
| `JSON` | `jsonb` | |
| `ON UPDATE CURRENT_TIMESTAMP` | ORM `onupdate` + optional trigger | |
| `FULLTEXT` + `MATCH … AGAINST` | `tsvector` generated column + GIN index | Ranking differences documented |
| `REPLACE INTO`, `INSERT … ON DUPLICATE KEY UPDATE` | `INSERT … ON CONFLICT … DO UPDATE` | |
| Backtick identifiers, case-insensitive names | Lower-case snake identifiers; mapping recorded | |
| Stored procedures, triggers, views | Views ported; procedures/triggers → `manual` (port to PL/pgSQL or move into services) | §11 |

### 9.2 Tooling
- **`pgloader`** (PostgreSQL licence, permissive) for MySQL → PostgreSQL data loads, with a generated load file using the type map above, run in the sandbox.
- **`sqlglot`** (MIT) for parsing/transpiling raw SQL strings found in source code (plain PHP, raw queries); the results are reviewed, never trusted blindly.
- Verification queries are generated per table (§5.6) and stored with the `db_verification_report`.

### 9.3 MongoDB → PostgreSQL modelling rules
1. **Schema inference** from a bounded sample (default 10,000 documents per collection, or all if fewer): field presence %, types per field, array cardinalities, nested object shapes.
2. **Field placement:** fields present in ≥ 95% of documents with a single scalar type → columns; polymorphic or sparse fields → `jsonb` "attributes" column; nested objects queried by the app (from the code index: query filters/projections) → columns or child tables; others → `jsonb`.
3. **Arrays:** arrays of scalars → `text[]`/`int[]` or a child table if filtered/joined; arrays of sub-documents → child tables with FK + `position` column.
4. **References:** `ObjectId` refs → FKs; IDs kept as `text` (24-hex) by default (`uuid` only as an explicit modernization op); `DBRef` → FK.
5. **Transactions/atomicity:** single-document atomic updates become multi-table transactions; reviewed per write endpoint.
6. **Queries:** aggregation pipelines → SQL (with tests per pipeline); `$regex` → `ILIKE`/`~*` with index review.
7. Data migration via Python (`pymongo`, Apache-2.0) streaming batches → `COPY`; verification by document count, per-field checksums and sampled document reconstruction (rebuild JSON from rows and compare with the source document).

## 10. Incremental migration (strangler fig)

```
client ──▶ [routing layer: generated nginx/Caddy config, or FastAPI fallback proxy]
              ├── migrated routes ──▶ target (FastAPI)
              └── all other routes ─▶ source (Laravel/.NET/…)
                       both ──▶ shared database (phase 1) ──▶ target-owned schema (phase 2)
```

| Phase | Description | Constraints |
|---|---|---|
| 0. Prepare | Routing layer deployed in front of the source; 100% to the source; golden cases recorded | No behaviour change |
| 1. Shared DB | Target reads/writes the **existing** schema (SQLAlchemy models mapped to source tables, `alembic` disabled for shared tables); modules migrated one by one and switched per route | Target must not change the shared schema; dual-write prohibited |
| 2. Cut-over per module | Route switched after module `equivalence` pass + smoke; rollback = route switch back | Per-module checklist below |
| 3. Schema ownership | After all modules move, the target takes over migrations (Alembic baseline from the current schema), then the DB engine migrates if requested (MySQL → PostgreSQL) | Approval `destructive_db_change` for any schema change |
| 4. Decommission | Source removed from the routing layer | User confirmation |

**Platform scope in v1:** the platform generates the routing config, runs source and target side by side **in the same sandbox network** for equivalence testing, and produces the cut-over runbook. Production cut-over is executed by the customer (deployment jobs require approval and arrive in P9, [03 §15](03_SYSTEM_ARCHITECTURE.md#15-explicitly-out-of-scope-for-v1)).

**Module cut-over checklist:** equivalence gate `pass` for the module · `api_tests`, `integration_tests` pass · auth parity verified (same users, roles, deny cases) · logging/monitoring parity · rollback route tested · known differences for the module approved · data written by the target readable by the source (shared-DB phase).

## 11. Limitations and impossibility handling

| Category | Example | Handling | Alternative offered |
|---|---|---|---|
| Runtime-only dynamism | PHP `$$var`, `__call`, `eval`, reflection-driven routing; .NET runtime code generation | Elements marked low confidence; golden cases become the spec | Characterization-driven reimplementation |
| No target equivalent library | PHP extension with no Python equivalent; a proprietary .NET SDK | `unsupported` → `impl_status = blocked` | Wrap the original as a sidecar service, call an external API, or a manual port |
| Windows-only runtimes | .NET Framework 4.x, WebForms, WCF, COM interop, Windows auth (NTLM/Kerberos) | Static analysis only; `equivalence = not_run` | WebForms → React + REST redesign; WCF → REST/gRPC; Windows auth → OIDC (Entra ID) |
| Stored procedures / triggers | Business logic in SQL Server/MySQL procedures | `manual`: keep in the DB (ported to PL/pgSQL) or move into services | Golden cases at the API level protect either choice |
| External integrations unavailable in the sandbox | Payment providers, SMTP, SaaS APIs | Stubs + contract tests; `impl_status = partial` until verified by the user | Verification checklist in the report |
| Performance characteristics | Synchronous PHP request model vs async Python | Not part of equivalence by default; optional load comparison | k6 profile generated for the user |
| Data the user did not provide | No dump uploaded | `data_migration = schema_only`; scripts generated, not executed on real data | Run book + dry-run instructions |

Every limitation produces a report entry: element ref, category, impact, chosen alternative, `impl_status`, and owner (`human` or `agent`).

## 12. Migration report structure

Stored as a `migration_reports` row (DDL in [05](05_DATABASE_DESIGN.md)) with a JSON body and a rendered Markdown file in `target/docs/MIGRATION_REPORT.md`; included in the export ([03 §8.5](03_SYSTEM_ARCHITECTURE.md#85-export)).

| Section | Contents | Source |
|---|---|---|
| 1. Summary | Pair, strategy, scope, verdict per gate, totals by `impl_status`, cost (Σ `model_usage.cost_usd`), duration | Run + gates + usage |
| 2. Scope & inputs | Source commit, snapshot IDs, user choices (`preservation`, critical endpoints) | `migration_jobs` |
| 3. AppModel coverage | Elements by kind × `impl_status`; low-confidence elements; `known_gaps` | AppModel + requirements |
| 4. Compatibility matrix | Counts by `mapping_status`; full table in the appendix | Stage 3 |
| 5. Equivalence results | Per endpoint: cases, equal, critical equal, diffs (top 20 with links to the diff viewer); static-only endpoints listed separately | `equivalence_report` |
| 6. Database migration | Schema diff result, type decisions (SD-03, zero dates…), verification table (counts, checksums, orphans) | `db_verification_report` |
| 7. Known differences | Approved differences with reason and approver | Approvals |
| 8. Limitations | §11 entries | Stage 3/10 |
| 9. Security & review | `security` and `code_review` gate summaries | Gates |
| 10. Tests | Generated test counts, pass rates, coverage | `test_runs` |
| 11. Manual steps & runbook | Cut-over checklist, data migration commands, environment variables to set | Plan + scripts |
| 12. Next steps | Remaining blocked items, recommended follow-ups | Planner |

**Implementation notes (P6 slice 4).** `aifp/migration/report.py` builds the report on request (`GET /migrations/{id}/report`, `progress` or `final`) and a worker job stores the final one when the run completes: Markdown and JSON in the object store, one `migration_reports` row per format. The Markdown is not committed to the target repository yet (the run's final checkpoint has already moved `main` when the report is written); it is downloaded from the platform. Sections 6 and 7 report what exists: the `db_migration` gate, no data verification without a dump or seed data, and no approved known differences (approvals of that kind are not built yet).

## 13. Migration gates (summary)

| Gate | Blocking in migrate mode | Notes |
|---|---|---|
| `equivalence` | Yes | §5.9; `not_run` for static-only sources is a **non-pass** and the run ends `completed` only with the user's explicit acceptance (approval `plan` addendum). Implemented (P6 slices 3-4) as `warn` with the reason, and the plan approval of every migration states that runtime equivalence is not proven, so approving it is the acceptance |
| `db_migration` | Yes | Includes §5.6 verification |
| `requirements_coverage` | Yes | Over AppModel-derived requirements |
| `install`, `compile`, `backend_start`, `frontend_start`, `unit_tests`, `api_tests`, `build`, `runtime` | Yes | Standard set ([08](08_EXECUTION_ENGINE.md)) |
| `e2e_tests` | Yes for `critical` UI flows | |
| `security`, `code_review` | Yes for `error` severity | |

---

# Part B — Modernization and feature addition (Mode B)

## 14. Baseline capture

Executed once per imported source revision, before any change. Reused by every later `modernize` and `feature` run.

| Baseline element | How | Stored as |
|---|---|---|
| Immutable baseline commit | Import → commit `baseline` + tag `aifp/baseline` (ADR-008) | `project_sources`, `project_versions` |
| Dependency lock snapshot | Lockfiles parsed (npm/pnpm/yarn, `uv.lock`/`requirements*.txt`/`poetry.lock`, `composer.lock`, `packages.lock.json`/`*.csproj`, `pom.xml`/Gradle lock) | `dependency_inventory` artifact |
| Baseline test run | Adapter `test_cmd()` on the baseline; pre-existing failures recorded as known | `test_runs` (baseline-flagged) + `quality_gate_results` |
| Baseline runtime snapshot | Install/build/start/probe as in §5.1 | `source_analysis` artifact |
| Baseline API contract | Existing OpenAPI if present, else derived from the AppModel (endpoints + schemas) and exported as OpenAPI 3.1 | `api_inventory` artifact (+ `baseline.openapi.yaml`) |
| Baseline behaviour | Golden cases recorded against the running baseline (§5.8 machinery) — mandatory when the repo has < 30% line coverage or no tests | `golden_cases` artifact |
| Feature inventory | §15 | `feature_inventory` artifact — **the preservation contract** |

## 15. Analysis reports

All reports are `task_artifacts` with types listed below, rendered in the workspace's "Reports" panel and exportable. Deterministic tools run first in the sandbox; LLM roles summarise and prioritise with `source_refs`.

| Report (`task_artifacts` type) | Computation | Tools (in sandbox) | LLM role |
|---|---|---|---|
| Architecture (`architecture_report`) | Module graph from `code_edges`; layering violations; entry points; C4 context/container views (reusing the `aif-explore` ultra research format) | Index + `import-linter`-style rules / `madge` (JS) / `deptrac`-style PHP layer checks | `architect` (t2) |
| Dependency inventory (`dependency_inventory`) | Direct/transitive deps, versions, licences, outdated, end-of-life frameworks | `npm/pnpm outdated --json`, `uv pip list --outdated`, `composer outdated --format=json`, `dotnet list package --outdated --format json`, `mvn versions:display-dependency-updates`; licence via package metadata | `research` (t1) |
| Vulnerabilities (part of `security_report`) | Known CVEs in deps | `osv-scanner` (offline DB snapshot mounted read-only, refreshed daily) + `npm audit`/`pip-audit`/`composer audit` through the egress proxy where allowed | `security` (t2) |
| API inventory (`api_inventory`) | Endpoints, methods, auth, request/response schemas | AppModel extractors (§5.2) | `migration` (t2) |
| DB inventory (`db_inventory`) | Tables, columns, relations, indexes, missing FK indexes, migrations history | Schema dump from the running baseline DB + migration files | `database` (t2) |
| Feature inventory (`feature_inventory`) | Features = clusters of {endpoints, screens, entities, jobs} by module + naming + call graph, each with evidence paths | Index + AppModel; clustering is deterministic (connected components over `code_edges` restricted to module boundaries) | `requirements_analyst` (t2) names and describes the clusters |
| Technical debt (`tech_debt_report`) | Hotspots = churn (git log 12 months) × complexity; duplication; dead code; TODO/FIXME density; outdated patterns | `radon`/`lizard` (complexity), `jscpd` (duplication), `knip`/`vulture`/`phpstan` dead-code levels | `code_review` (t2) |
| Security (`security_report`) | OWASP-oriented review (reusing `aif-security-checklist`), secrets in history, insecure configs | `gitleaks` (history), `semgrep` OSS rules, framework config checks | `security` (t3 for critical paths) |
| Code quality (`code_quality_report`) | Lint/type errors, test coverage, test quality (assertion density), formatting | Native linters/typecheckers per stack (eslint, tsc, ruff, mypy, phpstan, `dotnet build -warnaserror` dry-run) | `code_review` (t1/t2) |
| Modernization recommendations (`modernization_plan_draft`) | Ranked operations (§16) with effort, risk and impact, linked to findings | All of the above | `architect` (t3) |

**Implementation notes (P5 slice 13, the reports without a model).** `aifp/analysis/reports.py` computes eight of the reports in the analysis job from the source tree taken out of git and the AppModel, with no model call and nothing executed: **features** (the AppModel's modules with their endpoints, screens, entities, policies and jobs, and the files that are their evidence), **API** (endpoints with auth, roles, request schemas and statuses, and the framework's own route listing when the source ran), **database** (tables, columns, relations, indexes; a table without a primary key and a foreign key without an index are findings; the migration files), **dependencies** (direct dependencies per manifest with the version and licence from the lockfile, the transitive count, versions a Maven parent manages, runtimes), **architecture** (entry points, layers by directory convention, internal imports resolved per language, a lower layer importing the presentation layer as a violation, a C4 context and container list from the settings' external systems), **security** (keys and tokens of a known shape in every file, credentials with literal values or hardcoded fallbacks, a committed `.env`, CORS for every origin, debug mode, CSRF off, insecure cookies, TLS verification off, SQL built by concatenation, writes without sign-in (sign-in and sign-up by design are `info`), a bcrypt cost below 10, instruction files that try to steer AI tools; only where a match is, never the value), **technical debt** (TODO/FIXME markers, functions over 60 lines or with complexity over 15, files over 500 lines, duplicated blocks of six lines, unrouted controller functions, the analysis's gaps) and **code quality** (test files, test cases and assertions per framework, the linters and formatters configured, typing). What needs a sandbox, the network or a model is in each report's `not_checked` with the reason: newer versions and end-of-life frameworks, OSV vulnerabilities, lint and type errors, coverage, churn and secrets in the history (the import keeps one commit), and the written summaries of the roles in the table above. The analysis job now takes every analysed stack's files out of git (JavaScript and TypeScript, Python, Java, templates, settings, manifests and lockfiles), not only PHP and C#; the Source Analysis page shows the reports in a Reports tab.

## 16. Modernization operations

The user selects operations; each becomes one or more planned tasks with gates. Approvals use canonical `approval_kind` values.

| # | Operation | Mechanism | Default roles (tier) | Risk | Approvals | Gates (beyond the standard set) |
|---|---|---|---|---|---|---|
| 1 | Code refactoring | Targeted refactors from hotspots; patch-based edits; behaviour locked by tests/golden cases first | `backend_dev`/`frontend_dev` (t2), `code_review` | Medium | `plan` | `regression_tests`, golden-case replay |
| 2 | Framework upgrade | Version-by-version upgrade path (never skip majors); official upgrade guides fetched by `research` (allowlisted domains); codemods where available (e.g. `rector` for PHP, `ng update`, React codemods) | `research` (t2), `backend_dev`/`frontend_dev` (t2), `debugging` | High | `dependency_major_upgrade`, `plan` | `regression_tests`, `build`, `runtime` |
| 3 | Dependency upgrade | Minor/patch batch first; majors one at a time; lockfile regenerated in the sandbox | `devops` (t1/t2) | Medium | `dependency_major_upgrade` for majors | `install`, `regression_tests`, `security` |
| 4 | Performance optimization | Profile first (query counts, slow endpoints via k6 smoke in the sandbox), then fix N+1, indexes, caching | `backend_dev` (t2), `database` | Medium | `plan` | `regression_tests` + perf smoke (no regression > 10%) |
| 5 | UI modernization | Design system + component replacement screen by screen; routes and form fields preserved | `uiux` (t2), `frontend_dev` | Medium | `plan` | `e2e_tests`, visual smoke, a11y (axe) |
| 6 | Backend modernization | Layering (services/repositories), typing, async where beneficial, error handling | `architect` (t3), `backend_dev` | Medium | `plan` | `api_tests`, API contract diff = 0 breaking |
| 7 | Database optimization | Missing indexes, constraint hardening, normalisation fixes via reversible migrations | `database` (t2) | High | `destructive_db_change` when applicable | `db_migration`, `regression_tests` |
| 8 | Security improvements | Fix findings from `security_report`; secret removal (+ rotation instructions); header/CSRF/authz fixes | `security` (t3), `backend_dev` | Medium | `plan` | `security` (no `error` findings), `regression_tests` |
| 9 | Architecture improvements | Module boundary enforcement, dependency inversion; incremental only | `architect` (t3) | High | `plan` | `regression_tests`, layering check |
| 10 | Add new features | §17 impact analysis → plan → implement | per plan | Varies | `plan` | `regression_tests`, new feature tests |
| 11 | Implement missing functionality | Gaps between the user's spec/docs and the feature inventory → requirements → plan | per plan | Varies | `plan` | `requirements_coverage` |
| 12 | Improve testing coverage | Characterization tests first, then unit tests on hotspots; no production code changes except testability seams (reviewed) | `testing` (t2) | Low | — | coverage delta ≥ target; all new tests pass on the baseline code |
| 13 | Generate missing documentation | README, API docs from the OpenAPI, architecture docs, `.ai-factory/` context; reuses `aif-docs` | `documentation` (t1/t2) | Low | — | Docs command check (README commands executed in a fresh sandbox) |

## 17. Feature-impact analysis (before modifying code)

Required for `run_kind = feature` and operations 10–11. Produces an `impact_report` artifact shown to the user with the plan approval.

```python
def analyse_impact(request: str, project: Project) -> ImpactReport:
    spec = requirements_analyst.structure(request)                  # → new/changed requirements, acceptance criteria (t2)
    features = retrieve_features(spec, project.feature_inventory)  # lexical + embedding match over feature names/evidence (14)
    seeds = retrieval.search_symbols(spec.terms, k=40) ∪ symbols_of(features)
    graph = code_index.expand(seeds, edges={"calls","imports","uses_model","routes_to","extends","implements"},
                              depth=2, max_nodes=400, weight_decay=0.5)  # dependency-graph expansion
    impacted = rank(graph.nodes, score=relevance × centrality × churn_risk)
    db = diff_entities(spec, project.app_model.entities)           # new tables/columns/constraints; destructive?
    api = diff_endpoints(spec, project.app_model.endpoints)        # added/changed; breaking changes flagged
    ui = map_screens(spec, project.app_model.ui)
    tests = code_index.tests_for(impacted)                         # via "tests" edges + naming conventions
    conventions = summarise_conventions(project)                   # from ARCHITECTURE.md / RULES.md / module summaries
    risk = score_risk(impacted, db, api, coverage(impacted))
    return ImpactReport(spec, features, impacted[:100], db, api, ui, tests, conventions, risk,
                        owned_paths=propose_ownership(impacted, db, api, ui))
```

`ImpactReport` JSON (abbreviated):

```json
{ "request": "Add subscription management",
  "new_requirements": ["REQ-031 Plans CRUD (admin)", "REQ-032 Subscribe/cancel (user)", "REQ-033 Gate premium routes"],
  "matched_features": [ { "id": "F-billing", "similarity": 0.71 }, { "id": "F-rbac", "similarity": 0.64 } ],
  "impacted": [ { "path": "server/src/middleware/rbac.ts", "symbols": ["requireRole"], "reason": "premium gating", "change": "modify" },
                { "path": "server/src/routes/index.ts", "reason": "router registration", "change": "modify" },
                { "path": "server/src/routes/subscriptions.ts", "change": "create" } ],
  "db_changes": [ { "kind": "create_table", "table": "subscriptions", "destructive": false } ],
  "api_changes": [ { "kind": "add", "endpoint": "POST /api/subscriptions" } ],
  "breaking_changes": [],
  "ui_changes": [ { "screen": "SCR-account", "change": "add subscription panel" } ],
  "tests_to_run": ["server/test/rbac.test.ts", "server/test/routes.test.ts"],
  "regression_suite": "full",
  "risk": { "level": "medium", "factors": ["touches auth middleware", "coverage of rbac.ts 58%"] },
  "owned_paths": { "backend_dev": ["server/src/routes/subscriptions.ts", "server/src/services/subscriptions/**"],
                   "integrator": ["server/src/routes/index.ts"], "database": ["server/migrations/**"] } }
```

Rules: files outside `impacted ∪ owned_paths` may not be modified without a `task.request_change` that the orchestrator approves and records ([04](04_AGENT_ARCHITECTURE.md)). Breaking API changes require `plan` approval listing them explicitly. A risk level of `high` forces golden-case recording of the impacted endpoints before implementation.

**Implementation notes (P6 slice 7).** The deterministic half of `analyse_impact` is built (`aifp/indexing/impact.py`): from the plan's tasks and the code index of `main`, the files the tasks' owned paths cover (the most a task may change, since leases hold it to them), the new places, the importers of the changed files, the tests reaching them within two hops, migrations, sensitive paths and a risk with its factors. It goes into the plan approval of modernize and feature runs, so it is shown before the first write. The rule that files outside `impacted ∪ owned_paths` need an approved change is enforced by the leases; the change report lists every changed file outside the approved plan's paths with its reason. The requirement structuring, feature matching and DB/API/UI diffs of `analyse_impact` are not built.

## 18. Regression validation (baseline vs changed)

| Check | Method | Blocking rule |
|---|---|---|
| Tests | Baseline suite on the changed code vs the baseline run (§14) | Any test passing on the baseline and failing now; removed tests without approval |
| API contract | `oasdiff` (Apache-2.0) between `baseline.openapi.yaml` and the regenerated contract | Breaking changes not listed in the approved plan |
| Behaviour | Golden-case replay (§5.9 rules) on endpoints in the impact set (all endpoints for operations 2, 6, 9) | Below the equivalence thresholds |
| Runtime smoke | `backend_start`, `frontend_start`, `runtime` gates; `browser.check` of the baseline's main routes | Any failure |
| Feature inventory | Recompute and diff against the baseline inventory (§19) | Missing feature |
| Performance (optional, op. 4/6) | k6 smoke on the top 5 endpoints | p95 regression > 10% → `warn` (blocking if op. 4 is selected) |

All checks map to the `regression_tests` gate (with sub-results in `metrics`) except the performance check (its own `runtime` sub-metric).

**Implementation notes (P6 slice 5).** Each `modernize` run records the baseline of §14 before it plans, on the commit it starts from (`aifp/agents/modernize.py`): compile, migrations, backend start, runtime, the frontend's dev server and build, and every test suite with each test's result (`test_runs.is_baseline`). The dependency snapshot, API contract, golden cases and feature inventory of §14 are not recorded yet. All thirteen operations of §16 reach the planner as rules; their extra gates exist where the platform has them (`security`, `build`, `runtime`), and a major upgrade is approved with the plan, not with a separate `dependency_major_upgrade` approval yet. Of §18, the Tests row is built: `regression_tests` (`aifp/gates/regression.py`) holds every test that passed to still pass, refuses removed or skipped tests and failing new tests, and never blocks on tests that already failed. The API contract, behaviour, feature inventory and performance rows are not built. The final checkpoint requires what the untouched code passed and `regression_tests`; a gate the untouched code failed is not required (the run was not asked to fix it) unless an operation is about it (`security`).

## 19. Never remove features — enforcement

1. The baseline `feature_inventory` is the contract. Each feature has evidence (endpoints, screens, entities, files).
2. After every task merge, the orchestrator recomputes affected parts of the inventory and the AppModel diff (endpoints/screens/entities removed?).
3. A removal is **blocking** unless the user's request explicitly asked for it **and** the removal appears in the approved plan's `removals[]` list. Removed endpoints/screens are matched by ID and path.
4. `fs.delete` is granted only for paths listed in an approved removal, or for files created in the same run ([04](04_AGENT_ARCHITECTURE.md)/[09](09_SECURITY_ARCHITECTURE.md)).
5. The change report lists every feature as `preserved`, `modified` (with reason) or `removed (approved: <approval id>)`.

## 20. Change report format

Produced at the end of every `modernize`/`feature` run: `task_artifacts` type `change_report`, rendered to `docs/CHANGE_REPORT_<run_no>.md` in the workspace and selectable in the export.

```markdown
# Change Report — Run #14 (feature: "Add subscription management")
Baseline: aifp/baseline (f00d1e2) → Result: aifp/run-14 (9ab3c4d) · Status: completed · Cost: $3.84
## Summary of changes            (operations, requirements by impl_status)
## Files                         (path · change type · owning task · reason · requirement IDs)
## Database changes              (migrations, destructive? approval id)
## API changes                   (oasdiff summary; breaking changes + approval)
## Feature inventory             (preserved / modified / removed-with-approval)
## Regression results            (baseline vs now: tests, golden cases, smoke, performance)
## Security & review             (gate summaries)
## Known issues & next steps
```

**Implementation notes (P6 slice 6).** The change report is built by `aifp/migration/change_report.py` from what the run recorded, and stored once as the run's `change_report` artifact (JSON with the sections and the Markdown) by a worker job queued when a modernize or feature run completes or fails; it is downloaded from the platform, not rendered into the workspace, because the final checkpoint has already moved `main`. Files carry the task whose commit changed them last (the `Task:` trailer); the API changes and feature inventory sections say that the contract diff and the inventory are not built yet, and the known issues name the checks each chosen operation would need that the platform does not have.

## 21. Rollout by phase and release

| Capability | Phase | Release |
|---|---|---|
| Import, baseline commit, index, stack detection, baseline runtime snapshot, analysis reports (architecture, dependency, API, DB, feature, tech debt, security, code quality) | P5 | M3 (alpha) |
| Laravel / plain PHP / Express / Flask extractors, AppModel v1, Laravel→FastAPI catalogue, golden-case recorder, equivalence gate, MySQL→PostgreSQL, JS→TS, React JS→TS | P6 | M3 |
| Modernization ops 1, 3, 10, 11, 12, 13; impact analysis; regression validation; change report | P6 | M3 |
| ASP.NET Core / Spring Boot extractors and catalogues, Identity hash compatibility, Vue/Angular→React, React→Next.js, Laravel→Django, MongoDB→PostgreSQL | P6 (late) – P8 | M4 |
| Modernization ops 2, 4–9 | P6 – P8 | M4 |
| Incremental routing-layer generation and side-by-side equivalence | P6 | M4 |
| Remaining pairs (Later list in §2) | P10+ | GA+ |

## 22. Risks specific to migration and modernization

| Risk | Impact | Mitigation |
|---|---|---|
| Source app cannot be started (missing services, secrets, old runtime) | No runtime golden cases → weaker guarantees | Service stubs, seed DB from schema, legacy runtime images (Later); report `not_run` honestly |
| LLM-inferred business rules are wrong | Silent behaviour change | Deterministic-first extraction; confidence flags; golden cases as the arbiter; `code_review` on low-confidence elements |
| Golden-case corpus misses edge cases | False confidence | Corpus from validation rules + authz matrix + existing tests + LLM edge cases; coverage of endpoints and branches reported |
| Token cost on large repositories | Budget exhaustion | AppModel slices instead of source files; module-level tasks; t3 only for business rules ([06](06_AI_MODEL_STRATEGY.md)/[07](07_TOKEN_OPTIMIZATION.md)); cost estimate shown in the plan approval |
| Password/session incompatibility locks users out | Outage at cut-over | Hash-compatible verifiers tested with source-created users; re-login documented |
| Licence contamination from codemods/tools | Legal | Only permissive-licence tools in images; licence list maintained in [09](09_SECURITY_ARCHITECTURE.md) |

---
**Related:** [00 Index](00_INDEX.md) · [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [08 Execution](08_EXECUTION_ENGINE.md) · [11 Testing](11_TESTING_STRATEGY.md) · [14 Context](14_PROJECT_CONTEXT_MANAGEMENT.md)
