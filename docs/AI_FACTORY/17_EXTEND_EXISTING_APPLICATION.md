# 17 · Extend Existing Application (Mode D)

> **Status:** E1–E15 built on `platform/extend-app` · **Owner:** platform · **Last updated:** 2026-11-21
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

Today (E1) the import is the existing pipeline: a Git clone in a sandbox, or a ZIP extraction, recorded as the immutable baseline commit and indexed. From E6 the import form lists a GitHub, GitLab or Bitbucket repository's branches, the default first. The feature run's baseline proves that the platform can build, start and test the code. Code it cannot build gets a clear reason before any planning: the list of supported stacks, or the adapter that is missing.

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
| 4 Feature planning | From E4, the requirements analyst first turns the request into requirements, user stories and acceptance criteria, stored in the project's requirements and listed in `run.summary.stories`. Then the planner writes its tasks, each with its complexity, under the extend rules (§5.3) and the stories |
| 5 Sprint planning | From E6, an extend feature of two layers or more is built in sprints: Data and APIs, Screens, Tests and review. Each but the last ends at a checkpoint held to the baseline (§14) |
| 6 Development | The agents, each owning its paths, with gates on every task |
| 7 Testing | `regression_tests` on tasks and checkpoints; the final checkpoint holds the code to the baseline (§5.2) |
| 8 Review and delivery | The change report: what changed and why, the files, tests and risks, the baseline against the result, and, from E4, the extend-rules verdict, the tasks left and how to get the result. Also the preview, a ZIP export and, from E4, a push to a new branch of the source repository (§5.4) |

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

From E4 the checkable rules are enforced:

- **The `extend_rules` gate** (`aifp/knowledge/checks.py`) is the last gate of an extend feature run's final checkpoint, never a task's: a task sees only its own part of the change. It reads the run's whole change against the baseline commit (`.ai-factory/` aside) and fails on:
  - an edited, deleted or renamed migration (the migration directories of Alembic, Django, Laravel, Rails, Flyway, Liquibase, Knex, Prisma and similar tools);
  - a new UI library or styling approach added to a `package.json` (Material UI, Ant Design, Chakra UI, Tailwind CSS and the other libraries the knowledge base recognizes) that the request does not name;
  - an endpoint the untouched code served and the result no longer does, compared through the knowledge base's index. When the request asks to remove it, this is a warning instead.

  It warns on major dependency upgrades, and on hard-coded colours in changed styles or components when the application has design tokens. It runs no sandbox command, so it is a judgement gate: evidence-exempt, like `code_review` (migration `0039_extend_rules_gate`).
- **Changed files stay within the plan**: each task writes only its own paths, and the change report lists every file outside the approved plan's paths with its reason (FR-MOD-06).
- **The design review** (E6): an extend feature that builds screens gets a `design-review` task. The code reviewer checks the screens against `DESIGN_SYSTEM.md` and `FRONTEND_COMPONENTS.md`, and its blocking findings go back to the screens' owners (§14).

### 5.4 Delivery

The change report is the feature's delivery summary. It is stored as a `change_report` artifact when the run ends and shown under the run in the office. It covers:

- what was asked and the files changed, with their tasks;
- the gates and tests before and after, against the baseline;
- the API changes;
- from E4: the extend-rules verdict, the tasks not completed, and how to get the result (the preview, the ZIP export, and the push when one was made).

Checkpoints and versions, the preview and the ZIP export work as for every run.

**Pushing to the source repository** (E4, `aifp/sources/push.py`, 13 §2.17a) is for an application imported from Git. A project maintainer (`project:approve_deployment`) asks for the push of a completed feature run, naming a new branch (default `ai-factory/feature-<n>`) and giving a token that can write to the repository:

- **The token** is sealed into the push job for the worker, as for the import (09 SC-31). It is deleted from the job once used, and never logged, stored or audited.
- **The branch** carries every change since the import: the diff from the platform's baseline commit to the run's final checkpoint, `.ai-factory/` left out unless asked for. In a one-off import sandbox (`git.PUSH_SCRIPT`), the upstream commit the import came from is fetched and the change applied to it as one commit by "AI Factory". Only that new branch is pushed. An existing branch is refused, never overwritten, and nothing is force-pushed. The branch therefore merges into the repository like any contributor's branch.
- **The result** goes in `run.summary.push`: `pushed` with the commit and the provider's pull-request link (GitHub, GitLab, Bitbucket), or `failed` with the reason. The worker also emits `project.source_pushed`.

The request itself is the approval. It is an explicit action by a maintainer with their own token, made after the run's result can be inspected, rather than an `external_side_effect` approval inside the run.

## 6. Project-management integrations (E5)

**Providers** (`aifp/integrations/providers.py`), each with the user's own token, sent only in a header:

| Provider | API | Credential | Resource |
|---|---|---|---|
| Jira Cloud | REST v3 | the account e-mail and an API token, on the site URL | a project |
| Jira Data Center and Server (E11) | REST v2 | a personal access token (or a user name and password), on its base URL | a project |
| Azure DevOps (and Server, E11) | REST 7.1 (7.0 on a server; WIQL, work items) | a personal access token, on the organization or collection URL | a project |
| Linear | GraphQL | a personal API key | a team |
| Trello | REST | an API key and a token | a board |
| GitHub Projects v2 | GraphQL | a personal access token (`project` and `repo` scopes) | a project of the user or one of their organizations |

**Model** (migration `0040_integrations`):
- `integration_connections` (organization-scoped):
  - the provider, its URL where it has one, and the user name where it needs one;
  - the token, sealed like a provider key (`token_*` columns): the api seals it and cannot read it back;
  - the status (`checking`, `connected`, `failed` with the reason), the account, and the resources it reaches, as the worker last read them.
- `integration_bindings`: one per project. It holds one resource of a connection, the provider's workflow states, and the mapping of the platform's four states (planned, in progress, in review, done) onto them.
- `external_items`: each pulled item (key, URL, type, title, status, revision, scan verdict), one to one with a requirement. `UNIQUE (project_id, connection_id, external_id)`, so pulling again never duplicates.
- `integration_sync_events`: append-only history of every pull and every status update or comment sent back. `aifp_app` may only insert and read it.

**Flow.**
1. **Connect** (Settings → Integrations, `org:manage_settings`), in either of two ways. The `integration_check` job then reads the account and what it can reach.
   - **With a token**: the token is sealed.
   - **By signing in at the tool** (from E7, §15), for Jira Cloud, Azure DevOps, Linear and GitHub where the platform has an OAuth app (`AIFP_OAUTH_<TOOL>_CLIENT_ID` and `..._CLIENT_SECRET`, with the redirect URI `<app>/api/v1/integrations/oauth/callback`). The authorization-code flow uses PKCE and a one-use state. The worker exchanges the code, keeps the access and refresh tokens sealed, and refreshes them before they expire. Trello's authorization page returns a token for the platform's API key (`AIFP_TRELLO_API_KEY`) to the browser, which connects it as a token.
2. **Bind** (the project's **Work Items** page, `project:manage_sources`). Choose one of the connection's projects or boards. Binding queues the first pull.
3. **Pull** (`integration_pull`). It reads the resource's states and, on the first pull, guesses the state mapping from their categories and names; the person can change it. It reads up to 500 items, newest first.
   - Each item is scanned for prompt injection. A critical finding holds the item: it gets no requirement and cannot be built.
   - Every other item becomes a requirement: a user story for a story, otherwise a functional requirement. Its description keeps the item's key and link, and its acceptance criteria become child requirements.
   - Criteria come from Azure DevOps' acceptance-criteria field, a Trello checklist named for them, or a description's "Acceptance criteria" section (bullets, checkboxes, numbered items or Given/When/Then lines). Jira's document format and Azure DevOps' HTML are read as text.
   - A changed item updates its requirement and adds new criteria. Nothing is deleted.
   - From E8, bound projects are also pulled without being asked, every `AIFP_INTEGRATION_PULL_INTERVAL_MIN` minutes (§16).
   - From E9, the tool can call a webhook URL when its items change, and each call queues a pull (§17). From E12, the platform registers that webhook in the tool itself (§20).
   - From E8, the project's own stories (written here, for example by the requirements analyst) can be sent to the tool as new items with their criteria, linked like pulled ones (§16).
4. **Build.** Selected items start a feature run (`POST /features` with `external_item_ids`, at most 20). Its stories are the items' requirements and criteria, with no model call (§5.1 step 4), on any project, not only an extend project.
5. **Status back** (`integration_status`):
   - When the run starts, each item moves to the state mapped to *in progress*. When it completes, to the one mapped to *in review*. Each move gets a comment linking the run's page.
   - A failed run gets a comment only. *Planned* and *done* are not used: a person closes the item after merging the pull request.
   - Each move or comment is one provider call and one history row. A retry skips what already succeeded.

**Security.**
- Only the worker unseals a token, through `aifp_system`, filtered by the job's organization.
- Every call goes through the outbound rules: https, a DNS name, no private, loopback or reserved address, pinned to the checked addresses. Redirects are not followed and answers are capped at 8 MiB.
- Tokens are never shown again, logged, audited, put in prompts or given to sandboxes. Error messages carry the provider's status, never its body.
- The user's own credential is used, so provider permissions apply as they are.
- Pulled text is untrusted (09) and is scanned before it reaches a requirement.

Every feature can still be developed without any integration.

**Setting up sign-in, the GitHub App and webhooks (operators).** All of this is optional: without it, people connect each tool with a token. `<base>` is `AIFP_APP_BASE_URL`. Sign-in returns only need the browser to reach it. Webhooks need the tool to reach it, so they require a public address.

| Tool | Register | Return address | What the platform asks for | Settings |
|---|---|---|---|---|
| Jira Cloud | An OAuth 2.0 (3LO) app in the Atlassian developer console. Turn on sharing (distribution): Jira delivers a private app's dynamic webhooks only for its owner. | Callback URL `<base>/api/v1/integrations/oauth/callback` | `read:jira-work`, `write:jira-work`, `read:jira-user`, `manage:jira-webhook`, `offline_access` | `AIFP_OAUTH_JIRA_CLIENT_ID`, `_SECRET` |
| Azure DevOps | An app registration in Microsoft Entra ID for accounts in any organizational directory, because the platform signs in through `/organizations`. Add a Web redirect URI, a client secret, and the delegated Azure DevOps permission `user_impersonation`. | Redirect URI as above | Azure DevOps' `.default` and `offline_access` | `AIFP_OAUTH_AZURE_DEVOPS_CLIENT_ID`, `_SECRET` |
| Linear | An OAuth application (Linear settings → API) | Callback URL as above | `read,write`. Not `admin`, which every admin endpoint needs, so webhooks are registered with a workspace administrator's API key or added by hand from the manual URL. | `AIFP_OAUTH_LINEAR_CLIENT_ID`, `_SECRET` |
| GitHub, as a person | An OAuth app (Developer settings → OAuth Apps) | Authorization callback URL as above | `project`, `repo`, `read:org`, `admin:org_hook` (organization webhooks only) | `AIFP_OAUTH_GITHUB_CLIENT_ID`, `_SECRET` |
| GitHub, as the app (E14) | A GitHub App (Developer settings → GitHub Apps). Tick "Request user authorization (OAuth) during installation". GitHub then disables the Setup URL and returns people to the Callback URL. Leave the app's own webhook off: the platform registers organization webhooks itself. | Callback URL `<base>/api/v1/integrations/github-app/callback` | Organization: Projects (read and write), Webhooks (read and write). Repository: Issues and Pull requests (read and write, for comments), Metadata (read). Generate a private key. | `AIFP_GITHUB_APP_ID`, `_SLUG` (from `github.com/apps/<slug>`), `_CLIENT_ID`, `_CLIENT_SECRET`, `_PRIVATE_KEY` (worker only) |
| Trello | The API key of a Trello Power-Up (Power-Up admin portal), with `<base>`'s origin in its allowed origins | Trello returns to `<base>/settings/integrations/trello` with the token in the address fragment | `read,write`, never expiring | `AIFP_TRELLO_API_KEY` |

To check a new setup: sign in to the tool from Settings → Integrations, bind a project, run one pull, then use "Register it in <tool>" and edit an item in the tool. Then make sure the Work Items history shows the webhook's pull. For the GitHub App, the first install also confirms that GitHub hands back the install link's `state`. GitHub documents `state` for this purpose, and the callback depends on it.

## 7. Requirements

| ID | Requirement | Phase | Acceptance |
|---|---|---|---|
| FR-EXT-01 | `extend` project mode, created from a Git repository (branch, private token used once) or a ZIP | E1 | An extend project is created, imported and listed with `mode=extend` |
| FR-EXT-02 | Every feature on an extend project records the untouched code's baseline before planning; the changed code passes what the untouched code passed; known failures never block | E1 | `test_extend_runs.py`: baseline recorded, final gates are the baseline's passing gates plus `regression_tests` |
| FR-EXT-03 | Impact analysis before the first write: modules, components, endpoints, tables, auth checks, navigation | E1 (rules), E3 (report) | Plan rejected without `impact_analysis` (V10); approval shows impact and baseline |
| FR-EXT-04 | Extend rules: reuse, design system, conventions, migrations, compatibility, no unneeded refactoring | E1 (brief), E4 (gates) | Brief carries the rules; E4: the `extend_rules` gate fails on a new UI library, an edited migration or a removed endpoint |
| FR-EXT-05 | Knowledge base of nine documents per commit, reused across runs, refreshed incrementally | E2 | A second feature on the same commit builds no new knowledge base |
| FR-EXT-06 | Discovery for any stack the platform can import | E2 | The FastAPI, Express, Laravel, .NET and Spring fixtures each get a complete overview |
| FR-EXT-07 | Business logic: modules, workflows, roles, entities, rules with source references | E3 | Fixture roles and entities match `fixture.yaml` |
| FR-EXT-08 | UI understanding: components, tokens, libraries, layouts, navigation, responsive rules | E3 | React fixture component inventory and token list match |
| FR-EXT-09 | Feature planning: requirements, stories, acceptance criteria, tasks, dependencies, complexity, sprints | E4, E6 (sprints) | A feature run's stories appear on the Requirements page, in the planner's brief and in the plan approval |
| FR-EXT-10 | Changed files within the impact set plus new files; exceptions justified | E4 | Automated diff check in the final gates |
| FR-EXT-11 | Delivery summary; ZIP; push to a branch of the source repository | E4 | The pushed branch is the imported upstream commit plus one commit with exactly the run's change since the import |
| FR-EXT-12 | Connect Jira, Azure DevOps, Linear, Trello and GitHub Projects securely; pick a project or board | E5 | Credentials sealed; absent from jobs, audit, logs and prompts |
| FR-EXT-13 | Read epics, stories, tasks and criteria as requirements with external IDs | E5 | Re-sync creates no duplicates |
| FR-EXT-14 | Push status and links back; keep a sync history | E5 | Each transition is one provider update and one history row |
| FR-EXT-15 | Everything works without an integration | E1 | — |

## 8. Phases

| Phase | Scope | Exit criteria |
|---|---|---|
| **E1** | The `extend` mode end to end on existing runs: mode, baselined feature runs, extend rules, approval details, creation flow, start dialog | FR-EXT-01, 02, 15; FR-EXT-03 and 04 at the brief level. Tests below |
| **E2** | Knowledge base and stack-independent discovery; ZIP exclusions; Knowledge page | FR-EXT-05, 06 |
| **E3** | Business logic and UI analysis in depth (workflows, roles, component props and uses, frontend-to-API map); what changed between versions and refresh on delivery; how a plan fits, on the approval | FR-EXT-03, 07, 08 |
| **E4** | Feature stories and acceptance criteria; the extend-rules gate; the delivery sections of the change report; push to a new branch of the source repository | FR-EXT-04, 09 (without sprints), 10, 11 |
| **E5** | Project-management integrations: connect, bind, pull as requirements, build from items, status and comments back with a history | FR-EXT-12, 13, 14 |
| **E6** | What E4 left out: the branch picker at import, a feature in layered sprints, the design review of its screens | FR-EXT-04, 09 (sprints) |
| **E7** | Signing in to the project-management tools with OAuth (Trello through its authorization page), with refresh | FR-EXT-12 |
| **E8** | Sync both ways without webhooks: scheduled pulls, and the platform's stories sent to the tool as items | FR-EXT-13, 14 |
| **E9** | Instant updates: a webhook URL per binding whose calls queue a pull | FR-EXT-13 |
| **E10** | Push onto the latest code (three-way); the pull request's link in the tool | FR-EXT-11, 14 |
| **E11** | Self-hosted tools: Jira Data Center, Azure DevOps Server, private networks behind an operator's opt-in | FR-EXT-12 |
| **E12** | Webhooks registered in the tool by the platform (and removed with it) | FR-EXT-13 |
| **E13** | A rejected requirement told to its item in the tool | FR-EXT-14 |
| **E14** | GitHub App installations (an organization's projects as the app) | FR-EXT-12 |
| **E15** | Knowledge-base depth: props for up to 400 components | FR-EXT-07 |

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

`0038_extend_mode` follows `0038_audit_anchors` (it keeps its revision id) since `platform/main` was merged into the branch.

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
- `tests/integration/test_knowledge_base.py`: a ZIP of the kit imported; `unavailable`, then `pending` with one deduplicated job, then `ready` with nine documents; `text/markdown` documents and `404` for any other name; memory written, an architect's entry kept, and a rebuild of the same commit writing nothing. A build that ran out of deliveries is `failed` with its reason, not queued again on each poll, and queued again after ten minutes (found in the live walkthrough).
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
- Props for components outside the 60 most reused (built in E15, §23).

## 12. E4 status (2026-11-21, branch `platform/extend-app`)

**Done**
- Feature stories (`aifp/agents/feature_stories.py`). An extend feature run's planner job first keeps the request as a project document, ingests it and has the requirements analyst extract it: one structured model call through the gateway. The results are:
  - requirements, user stories and acceptance criteria in the project's requirements (the Requirements page);
  - `run.summary.stories`;
  - a "Stories and acceptance criteria" section in the planner's brief;
  - `details.feature.stories` on the plan approval.

  Stories that cannot be written never stop the feature: the run records why.
- The `extend_rules` gate (§5.3): `aifp/knowledge/checks.py`, injected into the gate runner by the worker, since gates cannot import the knowledge layer. It is added last to an extend feature run's final checkpoint. Migration `0039_extend_rules_gate` adds it to the gate-type checks and the evidence exemption.
- The change report's delivery sections: the extend-rules verdict and the API changes it found, the tasks left, and how to get the result.
- Push to the source repository (§5.4):
  - `POST` and `GET /projects/{id}/runs/{run_id}/push` (13 §2.17a);
  - the `source_push` worker job;
  - `git.PUSH_SCRIPT` and `git.compare_url`;
  - in the web UI, **Source repository** under a completed extend feature run in the office, with the branch, token, optional user name and `.ai-factory/` choice, the push's progress, the pushed commit, a pull-request link, or why it failed.

**Evidence**
- `tests/unit/test_extend_delivery.py`:
  - the gate's verdicts: a passing change; edited and renamed migrations; new UI libraries; a library the request names; removed endpoints with and without a request to remove them; major upgrades and hard-coded colours;
  - migration paths;
  - the gate's place at the final checkpoint only;
  - the stories in the brief;
  - the pushed commit message and the pull-request links;
  - the change report's new sections.
- `tests/integration/test_extend_runs.py`: the extend feature's request becomes a story with two criteria before the planner runs, in its prompt and on the approval. The final gates end with `extend_rules`. A change dropping `DELETE /api/notes/{id}` on the run branch fails the gate, and the stored result names the endpoint.
- `tests/integration/test_source_push.py` runs the real push script against a local upstream repository:
  - who may push (a viewer gets `403`), a run not completed (`409`), a missing token and a bad branch (`422`), one push at a time (`409`);
  - the token sealed, and absent from jobs, runs and audit;
  - the upstream gets a new branch with one commit by AI Factory on the imported commit: the application's changes only, without `.ai-factory/`, and `main` untouched;
  - `summary.push` with the commit and the GitHub compare link, the token deleted from the job, and the event;
  - pushing to the same branch again fails and leaves it as it was.
- `PushPanel.test.tsx`: a maintainer's push (token as a password, never kept), a pushed branch with its pull-request link, a failed push and another try, an editor's disabled button, and no panel for ZIP-imported code.

**Not in this slice:**
- **Sprints for a feature run** (built in E6, §14).
- **A design-consistency review** (built in E6 as a review by the code reviewer, §14).
- **A branch picker at import** (built in E6 through the Git hosts' APIs, §14).
- **Rebasing a pushed branch onto newer upstream commits** (built in E10 as pushing onto the latest code, §18).

## 13. E5 status (2026-11-21, branch `platform/extend-app`)

**Done**
- `aifp/integrations`, a layer beside `sources` and `knowledge`:
  - `providers` (five clients behind one interface);
  - `http` (calls through the outbound rules);
  - `text` (Jira's document format, HTML and acceptance criteria as text);
  - `service` (the api side);
  - `jobs` (the worker side).
- Migration `0040_integrations`, with the four tables of §6.
- The api (13 §2.17b): `/orgs/{org_id}/integrations` and `/projects/{project_id}/integration` (plus `/pull`, `/items`, `/history`), and `external_item_ids` on `POST /features`.
- The worker jobs `integration_check`, `integration_pull` and `integration_status`. The last is queued when a feature run built from items is started and when it ends (`orchestrator/tick.py`).
- Feature stories from pulled items, without the analyst, on any project's feature run.
- Web UI:
  - **Settings → Integrations**: connections, a write-only token, the check's outcome, check again, remove;
  - **Work Items** in the project sidebar: bind, state mapping, pull, items with held ones marked, build selected items as a feature, history.

**Evidence**
- `tests/unit/test_integrations.py`: each of the five clients against a stand-in provider (an httpx mock transport). It checks:
  - the requests each client sends, with the token only in the `Authorization` header and never in a URL;
  - accounts, resources, states with their categories, and items with types, statuses, parents and acceptance criteria;
  - paging, transitions and comments;
  - identifiers that would inject into JQL or a path, which are refused;
  - failures said without the token or body (401, 429 retryable, a redirect not followed, GraphQL errors, non-JSON answers);
  - a provider host resolving to a private address, which is refused;
  - the text helpers and the default state mapping.
- `tests/integration/test_integrations.py`, a stand-in Jira Cloud with real PostgreSQL, sealing and jobs:
  - an editor cannot connect; bad input gets `422`; the token is in no job, audit entry or row;
  - the check lists the project, and an editor binds it (an unknown resource gets `422`);
  - the pull makes a story with two criteria and a functional requirement, and holds an item with an instruction override;
  - pulling again updates the changed story (version 2, one new criterion) and duplicates nothing;
  - building the held item gets `422`; building the story records it in the run's params, and its stories come from it without a model call;
  - starting the run moves the issue to In Progress with a comment, and running the job again sends nothing;
  - completing the run through the orchestrator's finish queues the move to In Review, and the history has four rows;
  - the history is append-only and the token column unreadable for `aifp_app`;
  - removing the connection unbinds the project and keeps its requirements.
- `Integrations.test.tsx`: connecting with a write-only token, the fields each tool needs, a failed check, members only looking. It also covers binding, building selected items (a held one cannot be chosen), the mapping and history in the tool's words, viewers, no connected tool, and a refused binding.

**Not in this slice:**
- **OAuth sign-in with each provider.** It needs an app registered by the organization with each provider. Tokens work with every provider today.
- **Provider webhooks.** Pulls are on request (Pull now, and on binding); changes made in the tool appear on the next pull.
- **Moving items to *done*,** which a person does after merging. *Planned* is not sent either, since items are already planned in the tool.
- **Jira Data Center and Azure DevOps Server** on private networks: the outbound rules allow only public addresses.
- **Pushing the platform's own requirements to the tool as new items.**

## 14. E6 status (2026-11-21, branch `platform/extend-app`)

E6 covers the three items of the brief that E4 left out: the branch at import, sprints for a feature, and the design review.

**Done**
- **A feature in layered sprints** (`orchestrator/sprints.py`, `with_feature_sprints`), with no model call:
  - each task's layer comes from its kind: *Data and APIs* (database design, migrations, backend, integration), then *Screens* (UI design and frontend), then *Tests and review* (tests, security review, docs);
  - a task with no layer of its own (the impact analysis, a review, debugging) goes with what it depends on, and a task never comes before what it waits for;
  - sprints are numbered from 1 without gaps, and only when the feature has two layers or more;
  - each sprint but the last ends at a `sprint-<n>` checkpoint, held to the baseline like the final one (test gates run as the regression check). As for a release, a sprint does not wait for the one before.
  - The plan approval names the sprints (`details.sprint_names`, "Sprint 1: Data and APIs").
- **The design review** (`orchestrator/plan.py`, `_with_design_review`). An extend feature that builds screens gets a `design-review` task after them: the code reviewer reads `DESIGN_SYSTEM.md`, `FRONTEND_COMPONENTS.md` and the files the screens changed.
  - Blocking findings are clear breaks only: a new UI library or styling approach, a hard-coded value where a token exists, a component that duplicates one in the catalog, a screen outside the layout, navigation or permission checks, or a pattern built differently.
  - Like any review's, they become the `code_review` gate result and go back to the screens' owners as change requests, then are reviewed again.
- **The branch picker:**
  - `POST /orgs/{org_id}/git/branches` (13 §2.8) lists a GitHub, GitLab or Bitbucket repository's branches, the default first, through the host's REST API and the outbound rules. The token is used for that request only, and the endpoint is limited to 20 lists a minute per person.
  - The import form's **List branches** fills the branch with the default and suggests the others; a branch can still be typed for any host.
  - The HTTP client the integrations use moved to `aifp/core/provider_http.py`, so `sources` and `integrations` share it.

**Evidence**
- `tests/unit/test_extend_planning.py`:
  - the design review after the screens, with its documents, paths and requirements, and none without screens or outside extend projects;
  - the layers (`impact` 0, the API and migration 1, the screen 2, the tests 3; a review with what it reviews);
  - numbering without gaps, and no sprints for a single layer;
  - the `sprint-1` checkpoint held to the baseline (`compile`, `regression_tests`, `backend_start`);
  - the sprint names on the approval.
- `tests/integration/test_extend_runs.py`: the fastapi-mini feature's tasks in sprints 0, 1 and 2, its `sprint-1` checkpoint with the regression check, and the names on the approval.
- `tests/unit/test_git_branches.py`: the three hosts, with the default branch first and the token in a header only. It also covers a private repository without a token, a refused token (not echoed), a host without a branch API, a URL that names no repository, and a list cut at 100.
- `tests/integration/test_git_import.py`: the endpoint with a stand-in GitHub, an outsider's `404`, refused URLs, a missing repository, no token in the audit trail, and the rate limit. Without the sandbox-runner, the endpoint is not served.
- `BranchField.test.tsx` and `Inbox.test.tsx`: listing and picking the default, keeping a typed branch, the refusal message; the named sprints on the approval card.

**Not in this slice:** OAuth for the integrations (built in E7, §15), provider webhooks, and the other items listed under E5.

## 15. E7 status (2026-11-21, branch `platform/extend-app`)

E7 adds signing in to the project-management tools, the item E5 left for the organization's app registrations. The flow is built; each tool turns on when its app is configured.

**Done**
- **OAuth 2 with PKCE** (`aifp/integrations/oauth.py`) for Jira Cloud (Atlassian 3LO), Azure DevOps (Microsoft identity platform), Linear and GitHub (OAuth app), and Trello's authorization page (§6):
  - the api builds the consent URL with a one-use state, stores only the state's hash, and seals the returned code;
  - the worker exchanges it with the client secret, finds Jira Cloud's site, and keeps the tokens sealed as a connection (`auth_kind: oauth`);
  - tokens are refreshed shortly before they expire, under a row lock; a revoked sign-in fails the connection with "sign in again".
- Migration `0041_integration_oauth` adds the OAuth columns and `integration_oauth_states`. A new `sealed_columns_grants` helper hides several sealed values on one table.
- The api: `GET /integrations/sign-in`, `POST /orgs/{org_id}/integrations/oauth` and `GET .../oauth/{id}`, and the callback (13 §2.17b).
- The worker seals the tokens it obtains itself through `KeyRing.sealer()`, the public half of its own key; it still never seals a value the api handed it.
- Web UI:
  - **Sign in** on Settings → Integrations, with the site or organization URL where a tool needs one;
  - the sign-in followed after returning from the tool;
  - Trello's return page, which takes the token from the URL's fragment and clears it from the address;
  - connections labelled "Signed in" with their renewal time.
- Settings: `AIFP_OAUTH_<TOOL>_CLIENT_ID` and `..._CLIENT_SECRET`, and `AIFP_TRELLO_API_KEY` (12 §9).

**Evidence**
- `tests/unit/test_integration_oauth.py`:
  - the consent URL (PKCE S256, the state, Atlassian's audience);
  - what a platform offers, with and without apps;
  - the code exchange for the four tools (JSON for Atlassian, a form for the others; the secret never in a URL);
  - GitHub's error-in-200, and refused and revoked grants;
  - refreshes that keep or rotate the refresh token;
  - Jira's site chosen among the accessible ones;
  - signed-in tokens sent as bearer tokens on Jira's API base, and pasted Linear keys still sent as they are.
- `tests/integration/test_integration_oauth.py`, a stand-in Atlassian:
  - who may start, and the tools a platform has no app for;
  - the callback refusing a forged state, another person, a signed-out browser and a second use;
  - the code sealed and then erased, and the verifier and sealed columns unreadable for `aifp_app`;
  - the exchange, and the check with a bearer token on `api.atlassian.com/ex/jira/<cloud id>`;
  - a refresh before expiry, with a new fingerprint;
  - no token, code or secret in any row, job or audit entry;
  - a revoked refresh failing the connection, and a person who cancels at the tool.
- `SignIn.test.tsx`: the consent page with the site, the Trello page, no options without apps (tokens still offered), a sign-in followed to connected, a refused return, Trello's token connected and cleared, and Trello without a token.

**Found and fixed while testing:** the sign-in status query shared the connections' query key prefix. Refreshing the connections once signed in refetched the status forever.

**Not in this slice:** provider webhooks (from E8 pulls are also scheduled, §16), GitHub App installations (built in E14, §22), and Jira Data Center or Azure DevOps Server on private networks.

## 16. E8 status (2026-11-21, branch `platform/extend-app`)

E8 keeps the platform and the tool in sync both ways, without webhooks. Webhooks would need the platform reachable from the internet and per-tool setup.

**Done**
- **Pulls without being asked:** the worker's maintenance task `integration_pulls` runs every minute. It queues a pull for each bound project with a connected connection whose last pull, successful or not, is older than `AIFP_INTEGRATION_PULL_INTERVAL_MIN` (default 30; 0 turns it off). A pull already queued is not queued twice. The binding's `auto_pull_minutes` says so on the Work Items page.
- **Stories sent to the tool** (`POST /projects/{id}/integration/export`, the `integration_export` job). A project's top-level user stories and functional requirements that the tool does not have yet become items, with their acceptance criteria:
  - Jira: a Story (else a Task) with the criteria as a list;
  - Azure DevOps: the process's story type, with the acceptance criteria field (in the description for Basic's Issue);
  - Linear: an issue with a Markdown list;
  - Trello: a card in the list mapped to *planned*, with an "Acceptance criteria" checklist;
  - GitHub Projects: a draft item placed in the *planned* status.

  Each one is linked like a pulled item: its status follows the runs that build it, and pulling never duplicates it. Each item has one `create` history row (migration `0042_integration_create`), and a retry skips the stories already created.
- Web UI on Work Items: the pull interval, and **Stories <tool> does not have**, whose selected stories are sent and leave the list once they are items.

**Evidence**
- `tests/unit/test_integrations.py`: `create` for the five tools (the issue type or process type chosen, the criteria in each tool's form, Trello's planned list and checklist, GitHub's draft placed in its column).
- `tests/integration/test_integrations.py`, the stand-in Jira:
  - a story written on the platform with two criteria is the only one to send, and a pulled one is refused;
  - it is created as a Story with its criteria and linked to its requirement, with its `create` history row;
  - nothing is created twice, whether sent again (`422`) or the job is run again;
  - the scheduler queues no pull right after one, none with the interval at 0, one once the interval has passed, and no second while it is queued.
- `Integrations.test.tsx`: the pull interval, and sending a story until it leaves the list.

**Not in this slice:** provider webhooks (built in E9, §17); deleting or closing items in the tool when their requirement is rejected (from E13 they get a comment, §21); items created for acceptance criteria on their own.

## 17. E9 status (2026-11-22, branch `platform/extend-app`)

E9 gets a tool's changes as they happen, through a webhook. A call only triggers a pull: what changed is read from the tool as before, never from the call. This needs AI Factory reachable from the internet; the scheduled pull (§16) covers the rest.

**Done**
- **A webhook URL per binding** (migration `0043_integration_webhooks`), made by an editor or maintainer on Work Items:
  - `<app>/api/v1/integrations/webhooks/<project id>/<secret>`, shown once; only the secret's hash is kept;
  - a new URL replaces the old one, and the URL can be turned off.
- **The receiver** (`POST` and `HEAD`, outside the API contract) runs without a session; the secret in the URL is the credential.
  - A known URL counts the call and queues a pull: none within 30 seconds of the last pull, and never two at once, so a burst of changes is one pull. It answers `202`.
  - The body is not read. `HEAD`, which some tools send before saving a URL, only checks it (`200`).
  - Anything else is `404`, whatever was wrong. Calls are limited to 120 a minute per project (`429`).
- The binding shows when the URL was made, how many calls came and the last one.
- Web UI: **Instant updates** on the Work Items binding card, with the URL shown once, Copy, where each tool takes it, the calls so far, a new URL and Turn off.

**Evidence**
- `tests/integration/test_integrations.py`:
  - the URL made by an editor, with the project and the app's origin;
  - `HEAD` 200 without counting; two calls (one with no JSON at all) `202` but one queued pull;
  - a wrong secret or an unknown project `404`;
  - the calls counted and the last one recorded;
  - a new URL ending the old one, turning off ending both (and `404` when there is none);
  - the rate limit `429`, and only the hash stored.
- `Integrations.test.tsx`: making the URL, shown once with the tool's instructions, copied; the calls shown with Turn off.

**Not in this slice:**
- Registering the webhook in the tool from the platform (built in E12, §20).
- Verifying each tool's request signature: the URL's secret is the credential, and a call triggers nothing but a pull.

## 18. E10 status (2026-11-23, branch `platform/extend-app`)

E10 closes two gaps that grow with time between the import and the delivery.

**Done**
- **Push onto the latest code** (`onto: latest` on `POST /projects/{id}/runs/{run_id}/push`):
  - the branch starts at the latest commit of the imported branch (the repository's default without one);
  - the change since the import is applied three-way, the imported commit's files being the common ancestor;
  - a conflict is refused with "the change conflicts with the latest commit of the branch: push it onto the commit the application was imported from instead" (exit 95), and nothing is pushed. An unfetchable branch is exit 94;
  - `onto: imported` stays the default. The Source repository panel offers the choice.
- **The pull request in the tool:** after a successful push of a run built from items of the project's tool, each item gets a comment with the branch and the pull request's link (`integration_status`, event `pushed`). It is sent once per pushed branch, and nothing is moved.

**Evidence**
- `tests/integration/test_source_push.py` runs the real push script against a local upstream that moved on after the import:
  - the branch's parent is the new head, and it holds both the feature and the upstream's change;
  - the comment job is queued with the branch and the link;
  - an unknown `onto` is refused;
  - an upstream edit of the same lines is refused with the exit-95 message, and no branch appears.
- `tests/integration/test_integrations.py`: the stand-in Jira item gets the pull request's comment, nothing is moved, and running the job again sends nothing.
- `tests/unit/test_extend_delivery.py`: the new exit codes, and the status job's name kept equal across the two layers.
- `PushPanel.test.tsx`: the choice sent with the push.

## 19. E11 status (2026-11-23, branch `platform/extend-app`)

E11 connects the tools companies run themselves.

**Done**
- **Jira Data Center and Server**, provider `jira_dc` (migration `0044_integration_self_hosted`):
  - REST v2, with a personal access token sent as a bearer token, or a user name and password (basic);
  - the base URL with its context path (`https://jira.corp/jira`);
  - the issue search by offsets, and descriptions in wiki markup read as text (`h3.` headings, `*` and `#` lists), so acceptance criteria are found as for Jira Cloud;
  - comments and created issues written in wiki markup. Everything else (states, transitions) is shared with the Jira Cloud client.
- **Azure DevOps Server**: a collection URL (`https://ado.corp/tfs/DefaultCollection`) as the organization URL; the server's API version (7.0) instead of the cloud's (7.1).
- **Private networks:** `AIFP_ALLOW_PRIVATE_INTEGRATION_URLS` (off by default) lets the worker reach a tool on a private address, and allows plain http there. Each connection's audit entry records whether it was on. The outbound rules otherwise stay as they were: pinned addresses, no redirects.
- Web UI: Jira Data Center in the connection form, with where its webhook goes.

**Evidence**
- `tests/unit/test_integrations.py`:
  - Jira Data Center: the account, projects, offset paging, criteria in wiki markup, the issue link with the context path, comments and created issues in wiki markup, bearer and basic authentication;
  - Azure DevOps Server's API version against the cloud's;
  - self-hosted URLs (http refused without the opt-in, the context path and collection kept);
  - a private address refused without the opt-in and allowed with it.
- `Integrations.test.tsx`: the Jira Data Center fields.

## 20. E12 status (2026-11-23, branch `platform/extend-app`)

E12 registers the webhook in the tool, so nobody copies a URL.

**Done**
- **Register it in <tool>** (`POST /projects/{id}/integration/webhook/register`, the `integration_webhook` job; migration `0045_webhook_registration`):
  - the worker makes the secret itself, so even the person never sees it, and keeps its hash before registering (Trello calls the URL before it accepts it);
  - it registers through the tool's API and keeps what the tool calls the webhook. A registration replaces the platform's earlier webhook, and turning it off removes it from the tool too.
- **Per tool:**
  - Trello: a board webhook (Trello's only way).
  - Linear: a team webhook for issues (a workspace administrator's key).
  - Azure DevOps and Server: service-hook subscriptions for work item created and updated.
  - Jira Cloud and Data Center with a token: the webhooks API, filtered to the project, without bodies (a Jira administrator's token).
  - Jira Cloud signed in with OAuth: a dynamic webhook. Those lapse after 30 days, so the pull renews them after 20.
  - GitHub: an organization webhook for project items (the token needs `admin:org_hook`; GitHub sends no events for user-owned projects, and says so).
- A failed registration leaves no URL behind and records why. The panel shows registering, registered with when, or the reason (with the manual URL as the way out).
- A unit test now guards every migration's revision id against alembic's 32-character column. This bug was found here: a longer id fails only when the upgrade records it.

**Evidence**
- `tests/unit/test_integrations.py`: registering and removing in Trello, Linear and Azure DevOps (both subscriptions); Jira's admin API, and the dynamic API with its renewal; GitHub's organization webhook, and the refusal for a user's project.
- `tests/integration/test_integrations.py`, the stand-in Jira:
  - registered with the project filter, the binding saying when, and the registered URL called;
  - turning it off removes it from Jira, and the URL stops answering;
  - a refusing token leaves no URL and records the 403.
- `tests/unit/test_migration_ids.py`: revision ids within 32 characters, and one head.
- `Integrations.test.tsx`: registering, registered, and a refusal.

## 21. E13 status (2026-11-23, branch `platform/extend-app`)

**Done**
- **A rejected requirement, told to the tool** (the `integration_notes` job):
  - a requirement rejected on the platform, superseded, or found a duplicate (directly or by resolving its conflict group) gets a comment on its pulled or sent item: it will not be built from AI Factory, with a link to the requirements;
  - it is sent once per item, as the history records. Nothing is moved: the tool's own workflow decides what becomes of the item.
- The Work Items history reads comments as what they were about: a run, "pushed to <branch>", or "rejected here". Created items name their requirement.

**Evidence**
- `tests/integration/test_integrations.py`: rejecting the pulled task's requirement comments on its Jira issue with the requirement's key and link, and running the job again sends nothing.
- `Integrations.test.tsx`: a rejection in the history.

## 22. E14 status (2026-11-23, branch `platform/extend-app`)

E14 connects GitHub the way organizations prefer: the platform's GitHub App, installed on the organization, instead of a person's token.

**Done**
- **Installing the app** (`POST /orgs/{org_id}/integrations/github-app`, then GitHub's return to `/integrations/github-app/callback`):
  - the same one-use state as a sign-in (migration `0046_github_app`: a state's `kind`, and the installation's id);
  - the app requests user authorization during installation, so GitHub returns a code. The worker exchanges it for the installing person's token and checks that the installation is one of theirs (`GET /user/installations`). This check is the security point: without it, a crafted callback could carry another organization's installation of the same app.
- **Installation tokens** (`aifp/integrations/github_app.py`):
  - minted with a JWT signed by the app's private key, which only the worker has;
  - kept sealed, and minted again under the row lock when they expire within two minutes (they last an hour);
  - an uninstalled app fails the connection with "install the app again".
- **The connection** (`auth_kind: github_app`) is named after the installation's owner, and reaches that organization's (or user's) projects. Its account is the owner, since an installation token has no person behind it.
- Settings: `AIFP_GITHUB_APP_ID`, `_SLUG`, `_CLIENT_ID`, `_CLIENT_SECRET`, `_PRIVATE_KEY` (12 §9). The app's Callback URL is `<app>/api/v1/integrations/github-app/callback`, with "Request user authorization (OAuth) during installation" ticked (GitHub then disables the Setup URL and sends people to the Callback URL).
- Web UI: **Install the AI Factory app on GitHub** among the sign-in options, followed back like a sign-in; connections labelled as installations.

**Evidence**
- `tests/unit/test_github_app.py`:
  - the JWT, its claims, and its signature checked with the public key;
  - the installation URL;
  - an installation that is the person's, and one that is not;
  - minting with the JWT, an uninstalled app (revoked), and a worker without the key;
  - the client reaching the installation's organization projects.
- `tests/integration/test_integration_oauth.py`, a stand-in GitHub:
  - the option offered, the installation page with the state, and the callback;
  - the ownership check and the mint, then an expired first token minted again before the check;
  - the organization's projects and the owner as the account;
  - no token in any row;
  - another organization's installation id refused with "not one of yours".
- `SignIn.test.tsx`: the installation page reached from the button.

## 23. E15 status (2026-11-23, branch `platform/extend-app`)

**Done**
- **Props past the most reused components:** the knowledge base reads the props of up to 400 components, not 60. The 60 most reused keep their example of a real use, and the 30 most reused their detailed section in `FRONTEND_COMPONENTS.md`. The others are listed in a table, **Other components and their props** (name, file, uses, props with the required ones marked), so an agent finds one to reuse before writing another.
- Generator version 3: stored knowledge bases are rebuilt when next asked for.

**Evidence**
- `tests/unit/test_knowledge_depth.py`: with the example cap at one, the next components still get their props, the table lists them, and none gets an example.

**Decided against, not deferred:**
- **Rebuilding only the documents whose sources changed:** a whole build takes seconds on real applications, and a partial one would risk documents that disagree with each other.
- **Business workflows or summaries written by a model:** the knowledge base stays deterministic. The same commit always gives the same documents, nothing is sent to a model, and nothing in it can be a model's invention. The planner and agents, which do call models, read it.

## 24. Verification (2026-11-23, branch `platform/extend-app`)

All fifteen phases, tested together at the branch's head: first as built, then again after `platform/main` (P10 slices 19 to 23) was merged in.

**Suites**
- Backend unit: 1580 passed and 1 skipped after the merge (symlinks need extra privileges on Windows). Ruff, mypy (353 files) and the import contracts (2 kept, 0 broken) are clean; `openapi.json` is current.
- Backend integration, on real PostgreSQL: as built, 365 passed, 18 skipped and 2 failed (1 h 54 min). `test_integrity_checks` depended on test order (fixed below). In `test_chaos_api`, the api it starts took more than 60 s on a loaded machine; that test passes alone.
- Backend integration after the merge: 368 passed, 18 skipped and 2 failed (1 h 39 min). Neither failure is Feature 4 code: a race in stopping a local preview service (fixed below), and a sandbox-quota test whose clock bound the database's latency exceeded once. Both files pass after the fixes.
- Frontend: 360 tests passed in 72 files after the merge; typecheck and lint are clean.

**Live walkthrough**
The API, worker and Vite ran from the branch on a database of their own, driven in Microsoft Edge through Playwright:
- registering;
- Settings → Integrations, which lists the six tools;
- a Jira Cloud connection to a made-up site: the worker checked it, and the page showed "Check failed" with the reason, cleared the token field and kept only the token's last characters;
- Jira Data Center, which asks for a base URL and no e-mail;
- an extend project created from a ZIP of `fixtures/fastapi-mini`. Its knowledge base was built in about a second with all nine documents, and the API document lists the five `/api/notes` routes;
- Work Items with no connected tool;
- Architecture before the architect has written it;
- all 17 project pages, each of which opened without an error.

The webhook receiver answered `404` to a wrong secret (POST and HEAD), to an unknown project and to a 3 MB body. Runs stopped at planning, because that database has no model provider; planning and the agents are covered by the integration suite's scripted models.

**Found and fixed**
- **Failed knowledge builds were queued again on every poll.** A knowledge build whose deliveries ran out was queued again each time the page polled (every 4 s), and the page said the base was being built forever. `GET /knowledge` now answers `failed` with the reason and `retry_at`, and queues nothing for ten minutes; the page says so and stops polling. Evidence: `test_knowledge_base.py::test_a_build_that_ran_out_is_reported_not_queued_on_every_poll` and `KnowledgePage.test.tsx`.
- **`integrity_checks` rows outlived the test cleanup.** No organization references the table, so `TRUNCATE … CASCADE` never reached it, and the integrity test failed whenever an earlier test had run the daily checks. The table is now truncated with the other roots. The failure reproduced without this change.
- **Office: a stopped run showed its code.** With no model provider set up, the Virtual Office showed "Stopped: the run failed" over the bare code `planning_failed`. Run progress now words each failure reason and says where to look next. When the planner recorded a model error, it says what to fix in Settings → Model providers; the recorded error text stays internal. Evidence: `test_run_progress.py::test_a_failed_run_says_what_to_do_not_its_code`.
- **Stopping a local preview service could fail.** The preview drains a local process's error pipe while it runs, and the sandbox client reads what is left when it stops the process. With both waiting on the pipe, asyncio refused the second reader. The drain now stops first, and the output keeps both parts in order. Evidence: `tests/unit/test_preview_stop.py`, which reproduced the error before the change.
- **A clock bound in `test_sandbox_quota`.** A third sandbox waited 1.16 s for the slot the first one left, against a bound of 1 s. Getting the sandbox at all proves the slot came within the wait (otherwise `open` raises), so the test now checks only that it waited for the close.

**Found checking the setup against each tool's reference**
- **Jira dynamic webhooks lacked their scope.** Signed-in Jira connections register dynamic webhooks, and Atlassian requires OAuth apps to ask for `manage:jira-webhook` to do that; the sign-in did not ask. It does now. GitHub sign-in also asks for `admin:org_hook`, which covers only organization webhooks. Linear's sign-in does not ask for `admin`, which would cover every admin endpoint. Evidence: `test_integration_oauth.py::test_a_sign_in_can_register_the_webhook`.
- **The GitHub App instructions named the wrong field.** They said to enter the callback as the app's Setup URL. GitHub disables that field once user authorization during installation is requested, and returns people to the Callback URL instead. `.env.example`, 12 §9, §22 and the code comments now say Callback URL, and §6 has the full setup per tool.

**A real build: full-stack-fastapi-template**
The public FastAPI + React template was imported by Git URL into an isolated stack of this branch, and the platform asked to add "tags on items, with a filter". The agents ran on the signed-in Claude account (`claude_session`), and the plan and its re-plan were approved in the inbox.
- **Import and planning:** the branch picker listed the repository's branches, the import and the knowledge base completed, and the planner made 14 tasks in 3 sprints from 7 stories.
- **Build:** all 14 tasks completed in about 21 minutes of building, touching 28 files (+2,223 lines):
  - backend: models, a reversible Alembic migration and the items API with a tag filter;
  - frontend: the generated client, the tags field in the item dialogs, and tag badges and a filter in the list;
  - tests: 13 pytest tests and Playwright tests, each marked with its story.
- **Checked independently, outside the platform:**
  - the template's own suite and the new tests pass, 71 of 71 (58 before the change, all still passing), on PostgreSQL 16;
  - the new migration goes down and up again;
  - `tsc` and the production build pass, and Biome's lint passes on the changed files.
- **In Edge,** the running app takes tags on new and edited items, shows them in the list, filters by a tag and back to all, and says when no item has the tag (10 of 10 steps).

The build found these bugs, all fixed with tests:
- **Git import:** symbolic links the clone wrote into a Windows workspace failed it (12d21e95).
- **npm workspaces:** a workspace member's dependencies were cached from the wrong `node_modules`, so every task after the baseline failed its compile (c05ceca4).
- **Approval cards:** "Expires just now" for a date a week away (743defb7).
- **Plan fit:** it listed unused `Route` exports and a file twice (87803aa2).
- **Stories:** an extend feature's stories were never judged for coverage, and Delivery counted constraints, and stories built but not verified by a test, as "not implemented" (2a51b4ee).

**Still open: a backend in a subdirectory**
The template keeps its backend in `backend/`, with `pyproject.toml` managed by uv and Python 3.14. Backend adapters are detected only at the repository's root, and the FastAPI adapter installs only from `requirements.txt` and runs on the `python312` image. So:
- the baseline measured the frontend alone;
- no gate ran the backend's tests or its migration, and coverage could only say "built but not verified by a test".

Frontends are already found in `frontend/`, `web/` and similar folders. Doing the same for backends, with uv and `pyproject.toml` installs and a newer Python image, is the next step for monorepos like this one.

**Environment issues, not product bugs**
- On Windows, a local object store with a deep root (here a 98-character temporary path) passes the 260-character path limit, and every knowledge build fails with `FileNotFoundError`. Production stores objects in S3; locally, a short `AIFP_OBJECT_STORE_LOCAL_ROOT` is enough.
- In a git worktree whose `node_modules` points into another checkout, Vite refuses to serve the self-hosted fonts (`403`, because they are outside `server.fs.allow`).

---
Related: [02 PRD](02_PRODUCT_REQUIREMENTS.md) · [13 API §2.17](13_API_SPECIFICATION.md#217-features-modernization-migration-p6) · [14 Project Context](14_PROJECT_CONTEXT_MANAGEMENT.md) · [15 Migration Engine, Part B](15_MIGRATION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md)
