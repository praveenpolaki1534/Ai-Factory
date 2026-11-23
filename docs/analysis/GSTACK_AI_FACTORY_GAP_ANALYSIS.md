# gstack and the AI Factory platform: gap analysis

Date: 2026-11-22, status updated 2026-11-23. Platform: `platform/` on `platform/main` at `490d5131`. gstack: `garrytan/gstack` at `00a6b7a3` (version 1.102.2.0).

Both codebases were read from source, not from their documentation. gstack was only read; none of its scripts were run and none of its files are copied here.

## 1. Summary

The two systems solve different problems. gstack is a set of interactive skills and local command-line tools for one developer working in a coding agent. The platform is a server: a planner turns requirements into a task graph, 16 roles execute tasks in sandboxes, and gates decide what lands.

The platform is already ahead of gstack on orchestration, isolation, cost accounting and git safety. Copying gstack's role list or its safety hooks would add nothing.

gstack is ahead in four areas, and those are where this document recommends work:

1. **Seeing the running application.** gstack's agents drive a real browser, read the console and look at screenshots. The platform's agents can only run test files written in advance, and never see a pixel.
2. **Refusing to call something verified without evidence.** gstack treats "zero tests ran", "unknown" and "could not run" as missing coverage, and scans for weakened tests. The platform downgrades several failures to warnings and has no check for weakened tests.
3. **Review depth chosen by risk.** gstack picks reviewers from what the change touches and demands a quoted line for every finding. The platform reviews only tasks the planner sized medium or large, with one reviewer and no second check.
4. **Learning from failures.** gstack keeps typed, trust-ranked learnings that decay. The platform records what agents volunteer and nothing from its own debug cycles.

There are 25 proposed enhancements: 7 at P0, 9 at P1, 6 at P2 and 3 at P3. Section 7 lists what was considered and rejected. Section 8 groups the work into six phases.

## 2. How each system works

### 2.1 The platform today

From the first prompt to a delivered application:

1. **Intake.** The prompt and uploaded documents are chunked, scanned for secrets and injected instructions, and stored. One model call per 24,000 characters extracts requirements. Duplicates and numeric conflicts are found by word overlap, without a model.
2. **Scope.** One call proposes modules and features in three tiers. A person selects and approves.
3. **Plan.** One planner call (up to three rounds) produces a task graph. Fifteen validation rules add reviews, checkpoints, an impact-analysis task for feature runs, and missing stages.
4. **Execution.** Up to four tasks per run execute in parallel, each in its own git worktree with write access limited to its owned paths. Each attempt ends with a report that must match the actual diff.
5. **Gates.** Each task's gates run on its commit before it merges. Sprint and final checkpoints run wider gate lists; a failure inserts a debugging task, up to five cycles.
6. **Delivery.** The final checkpoint tags a version and fast-forwards `main`. A deterministic scorecard rates the result and can start fix rounds. Exports are secret-scanned and rebuilt from the ZIP.

The four workflows share this engine:

| Workflow | What is specific to it | State on `platform/main` |
|---|---|---|
| Build new | Scope proposal, starter kit, sprints | Built. FastAPI and React only. Plan approval is off by default. |
| Modernize | Baseline of the untouched code, 13 operations, change report | Built for seven source stacks. |
| Migrate | Model-free extraction, golden cases, equivalence gate | Built. Target fixed to FastAPI and React. |
| Extend | Impact analysis, plan approval, regression suites | A `feature` run only. The knowledge base, baseline and design-system checks are on `platform/extend-app` (E1 to E8), not merged. |

### 2.2 gstack today

gstack is 63 skill templates plus deterministic tools under `bin/` and `lib/`. The tools print `STOP:` and `NEXT:` lines that the skill text must obey, so most gates are code, not prompt. Its distinctive parts:

- **A browser daemon** (`browse/src`). A local server drives Chromium. Pages are read as an accessibility tree with numbered references (`@e3`) that map to locators, so the model clicks by reference, not by selector. Page text is wrapped as untrusted content.
- **Planning reviews.** Separate product, engineering, design and developer-experience reviews of a plan, each with fixed sections and required artifacts such as a failure-mode table.
- **Review.** Two passes (critical first), reviewers chosen by diff scope, a fix-first split between mechanical and judgement fixes, and an adversarial reviewer from a different model family.
- **QA.** Browser exploration with a scored rubric, a regression test written and proven to fail before each fix, one commit per fix, and a hard stop after two reverts.
- **Evidence binding.** Review and test records are stamped by the tool with a content hash of the working tree, never by the model.
- **Learnings.** An append-only file of typed entries with confidence, source, decay and a write-time filter that rejects instruction-like text.
- **Safety hooks.** A pattern list for destructive shell commands and an edit boundary enforced on file tools.

Three points differ from gstack's own README and matter for this comparison. Its security skill has no numeric confidence gates and no false-positive list. Its `modernize` skill revives a stale pull request; it is not codebase modernization. It has no scheduler, task graph or sandbox.

## 3. Capability comparison

Legend for the last column: **Ahead** means the platform already does more; **Gap** means work is recommended; **Partial** means the platform has the mechanism but with a stated limit.

| Capability | gstack | Platform | Verdict |
|---|---|---|---|
| Specialist roles | 63 skills run one at a time by a person | 16 roles with versioned playbooks, tool grants and write scopes | Ahead. Six granted tools are not implemented (G-07). |
| Requirement validation | Forcing questions, premise check, scope modes, spec scored by a fresh reviewer | Extraction, lexical conflict detection, three-tier scope proposal, human approval | Partial. Ambiguities are stored and never asked (G-10). |
| Architecture planning | Plan review with failure modes and a test coverage map | Architect role, 15 plan validation rules, impact analysis | Partial. No review of the plan itself (G-11). |
| Design review | Scored passes on screenshots, slop blacklist, state coverage table | A `design_ui` task with no browser | Gap (G-15). |
| Code review | Risk-scoped specialists, quoted evidence, blind second opinion | One reviewer, size-triggered, after merge, verdict computed by code | Gap (G-08). |
| Browser automation | Interactive daemon with references, console and network buffers | Fixed Playwright harness that runs agent-written spec files | Gap (G-01). |
| QA and regression | Exploratory QA, red test before fix, evidence receipts | Story tests, regression gate against a baseline, demo videos | Partial. Console errors never fail; one viewport (G-02). |
| Security review | 15 phases, pinned scanners in locked containers | Regex secret scan, one XSS pattern, dependency audit, a reviewer role | Gap (G-05, G-21). |
| Release | Readiness dashboard, coverage audit, fresh-evidence rule | Scorecard, fix loop, rebuild check, immutable version tags | Partial (G-04, G-17). |
| Coordination | Sequential skills; file-based lanes on one vendor | Dependency-aware scheduler, leases, triage re-plan, recovery | Ahead. |
| Project memory | Typed learnings with trust and decay | Versioned memory; five of nine kinds written; nothing from failures | Gap (G-09, G-16). |
| Safety | Shell pattern list and edit boundary as hooks | No shell at all, command allowlist, containers, default-deny network, path leases | Ahead. Five approval kinds are never raised (G-14). |
| Cost control | Spend ledger with reservations, review depth by risk | Per-call ledger, budget chain, routing by task type, prompt caching | Ahead. No default per-task ceiling (G-06). |
| Documentation | Generation and release-time update skills | One README task, a projection of memory, test report export | Gap (G-17). |

## 4. Limits in the existing implementation

These are the code-verified limits behind the verdicts above. File references are relative to `platform/backend/aifp/` unless noted.

### 4.1 Verification

- **No agent can drive a browser.** `browser.check`, `http.request`, `db.query`, `exec.start_service`, `exec.stop_service` and `web.research` are granted in `platform/playbooks/agents.yaml` but have no implementation in `tools/specs.py`. The only browser access is `e2e.run`, which executes existing `e2e/test_*.py` files.
- **Agents never see a screenshot.** `e2e.run` returns an object-store key, not an image (`tools/e2e_tools.py:48-55`).
- **Console errors never fail a test.** They are collected per test and attached to a failure, but a passing test with console errors passes.
- **No failed-request detection, no traces, one viewport.** The viewport is fixed at 1280 by 800 in all three runner scripts.
- **Story test failures become warnings.** After two debugging cycles a failing `e2e_tests` gate is downgraded to `warn` (`orchestrator/checkpoints.py:89-92`), so a build can complete with failing stories. Any reason the tests cannot run is also a `warn`.
- **Nothing detects weakened tests.** The debugging role can write test files inside its grants. There is no check for removed tests, added skip markers or loosened assertions, although `docs/AI_FACTORY/11_TESTING_STRATEGY.md` §15.4 describes one.
- **Story test results do not count as coverage.** They are not stored as `test_runs`, so `requirements_coverage` cannot use them.
- **A `not_run` gate lets a task land.** Only `fail` blocks at task scope (`agents/executor.py:1415`).

### 4.2 Review and security

- **Review coverage follows the planner's own size estimate.** A task the planner sized small is never reviewed. Scaffold, test, integration, debugging and fix-round tasks are never reviewed (`orchestrator/plan.py:282-325`).
- **One false positive starts a fix cycle.** A single high-confidence `error` blocks, with no independent check. `validated` is the reviewer's own flag.
- **Five reviewer references are silently dropped** from the prompt by the 6,000-token playbook budget, including the validator and API-compatibility references.
- **The security gate is not in any default gate list.** It runs only when the planner lists it or a modernize run requests it. `pip-audit` is not installed in the sandbox image, so the Python dependency audit most likely records "not run" (inferred from code, not observed).
- **The security reviewer's result is stored as `code_review`** (`gates/review.py:113-114`).
- **No static analysis engine.** The scanners named in `09_SECURITY_ARCHITECTURE.md` (semgrep, gitleaks, osv-scanner, Trivy) appear only in docstrings.

### 4.3 Orchestration and safety

- **Five of seven approval kinds are never raised:** destructive database change, major dependency upgrade, network egress, deployment and external side effect (`orchestrator/approvals.py:72-89`).
- **No vetting of new dependencies.** `deps_requested` in the task report is read by nothing. Installs run package lifecycle scripts inside the sandbox with registry access.
- **No clarifying questions before planning.** Ambiguities are stored as notes.
- **Build runs skip plan approval by default.**

### 4.4 Cost, context and memory

- **No default per-task token ceiling.** `DEFAULT_TASK_LIMIT_TOKENS = None` (`llm/budget.py:64`). The docstring in `orchestrator/budgets.py` still says 400,000.
- **The Claude session backend bypasses the gateway.** It has no budget reservation, no call or role limits, and records cost as zero. It is the default where offered, so cost dashboards under-report and the estimate never gains history.
- **Only one provider adapter exists.** Fallback can only move up a tier within Anthropic.
- **The one-hour cache lifetime is never requested**, although the planner supports it. Pre-call estimates assume no cache hits.
- **Project memory is thin.** No writer exists for the project summary, conventions, glossary or module summaries, so the second context layer is mostly empty and `RULES.md` is never projected.
- **Nothing is learned from failures.** Debug cycles and failed attempts are not distilled. Only what an agent volunteers in `learnings` is kept.
- **The `embeddings` table is unused.** Retrieval is lexical, symbol and import-graph only.

### 4.5 Interface

- **No findings view.** Review and security findings are visible only as a blocker count or a raw artifact.
- **No test evidence in the Testing page.** Screenshots and video appear only in the phase demo on Delivery.
- **No per-task cost**, although the API supports `group_by=task`.
- **No viewer for generated documentation.**

## 5. Proposed enhancements

Each entry gives the gstack mechanism, why it helps, what the platform has, and how to build it on the existing architecture. Complexity is S (under a day), M (one to three days) or L (about a week), for one engineer with the test suite.

### P0: critical

**G-01. Browser tools for agents.** Complexity L.
- *gstack:* a daemon with an accessibility-tree snapshot, numbered references, click and fill by reference, console and network buffers, and screenshots.
- *Why:* the testing, debugging and design roles currently reason about a user interface they cannot see. The debugger's most common failure on record is a mismatch between test locators and screen labels.
- *Platform has:* the Playwright companion container, the e2e harness that already starts the application on a seeded database, and the declared-but-missing `browser.check` grant.
- *Build:* add a browser session to the sandbox runner beside the e2e harness, keyed by attempt. Expose `browser.open`, `browser.snapshot`, `browser.click`, `browser.fill`, `browser.screenshot` and `browser.console` through the tool gateway with per-attempt caps. Return screenshots as image content to vision-capable models. Wrap page text as untrusted content and scan it. Grant to testing, debugging and uiux only.

**G-02. Strict browser evidence.** Complexity M.
- *gstack:* console errors and failed requests are scored categories; QA runs at three viewport widths.
- *Why:* a story test that passes while the page throws errors is not a pass.
- *Build:* in the runner harness, record uncaught page errors, console errors, failed requests and same-origin responses of 500 or above. In the gate, fail a test that produced any. Add a phone-width pass that fails on horizontal overflow. Keep the last screenshot of every failing test at every checkpoint, not only the final one. Store story results as test runs so they count toward requirements coverage.

**G-03. Gate-integrity scan.** Complexity M.
- *gstack:* a deterministic scan tags diff hunks that remove tests, regenerate snapshots, add suppression markers or relax thresholds, and always asks.
- *Why:* five debugging cycles under pressure to turn a gate green is exactly when an agent deletes the assertion. Nothing detects this today.
- *Build:* a model-free scan of each attempt's diff: removed or renamed-away test functions, added skip and expected-failure markers, removed assertions, removed `step()` calls in story tests, and added lint or type suppression markers. Run it at task scope for every writing role. Findings block the attempt and are handed back to the agent; a test removed because its feature was removed is allowed when the plan says so.

**G-04. An honest delivery status.** Complexity M.
- *gstack:* "no completion claims without fresh verification evidence"; a missing result is never confirmed.
- *Why:* today a run can show as completed while story tests fail, with the fact recorded only as a warning.
- *Build:* give every feature one of three states derived from evidence: verified, built but unverified (with the reason), or failing. Show the count on the run and the Delivery page. Keep the softening after two cycles, so builds still finish, but stop calling the result verified. Treat a mandatory gate that is `not_run` at task scope the way a checkpoint already does.

**G-05. Security gate on by default.** Complexity M (raised from S after testing).
- *gstack:* scanners run on every security review, in pinned containers with no network.
- *Build:* add `security` to the default final checkpoint. Install `pip-audit` in the Python sandbox image. Record the security reviewer's result under its own gate type.
- *Blocked by a defect found on 2026-11-22:* the gate's secret scan reports five blocking credentials in the unmodified starter kit. All five are false: the example environment file, a lint message that mentions `PasswordInput`, a CSS comment, and two test fixtures. Turned on today, the gate would fail the final checkpoint of every build. The `credential_assignment` rule has to be narrowed first, with the kit as a regression fixture.

**G-06. Spend limits that cannot be bypassed.** Complexity M.
- *gstack:* admission requires `spent + reserved + next estimate <= cap`; unknown spend is "unknown, never zero".
- *Build:* set a default per-task token ceiling scaled by task size. Apply the per-run call limit and per-role limits to the session backend. Record session usage at list price as imputed cost, flagged as such, so budgets, dashboards and the estimate work for every organization.

**G-07. An accurate tool manifest.** Complexity S.
- *Build:* remove the six unimplemented tools from `agents.yaml` until they exist (G-01 restores the browser ones), and correct the role cards and `04_AGENT_ARCHITECTURE.md` that describe them as available. Add a test that fails when a granted tool has no implementation.

### P1: high value

**G-08. Review by risk, with evidence.** Complexity M.
- *gstack:* reviewers chosen by diff scope; a red-team pass only above 200 changed lines or after a critical finding; "if you cannot quote the motivating line, the finding is unverified".
- *Build:*
  - Choose review by what a task touches (authentication, payments, migrations, data deletion, file upload), not by the planner's size estimate. Low-risk small tasks stay unreviewed.
  - Require each finding to quote its line; the platform checks the quote against the file and lowers confidence when it does not match.
  - Before a blocking finding starts a fix cycle, one cheaper call sees only the finding's claim and the code, not the reviewer's reasoning, and confirms or rejects it.
  - Raise the playbook budget for the two reviewer roles so their references are not dropped.

**G-09. Learnings from failures.** Complexity M.
- *gstack:* typed entries with confidence, source and files; inferred entries lose a point every 30 days; instruction-like text is rejected at write time; only human-stated entries cross projects.
- *Build:* when a debugging cycle turns a failing gate green, the platform itself writes a learning: the failure fingerprint, the files, and the fix summary. Store it as a new memory kind with source and confidence. Retrieve by overlap with the task's owned paths and failure fingerprint, at most five per task. Apply the existing injection scanner at write time.

**G-10. Requirement intelligence.** Complexity M.
- *gstack:* premise challenge, scope modes, and a fresh reviewer that scores a spec for completeness, consistency, clarity, scope and feasibility.
- *Build:* turn stored ambiguities and unresolved conflicts into one batch of questions on the scope page before approval. Add one call over the borderline pairs the lexical check already counts, to catch contradictions worded differently. Score the approved specification once with a fresh context and show the gaps; do not block on the score.

**G-11. Review of the plan.** Complexity M.
- *gstack:* the engineering plan review produces a failure-mode table and a test coverage map before any code.
- *Build:* a deterministic pass over the validated plan that reports features without a test task, tasks with no gate, and the longest chain; then one model call that lists failure modes per feature. Show both in the plan approval card. Turn plan approval on for build runs above a cost threshold.

**G-12. Merge the Extend branch.** Complexity M (merge and verification, not new work).
- *Why:* most of what the Extend workflow needs (knowledge base of nine documents, baseline for every feature, design-system rules gate, push to the source repository) exists on `platform/extend-app` and is not on main.

**G-13. Findings, evidence and task cost in the interface.** Complexity M.
- *Build:* a findings tab on the Testing page listing review and security findings by severity with file, line, task and fix status. Screenshots and failure details per story test. Cost per task in the task detail panel. All three use endpoints or data that already exist.

**G-14. Approvals for sensitive operations.** Complexity M.
- *Build:* raise `destructive_db_change` when a migration drops a table or column on a project that has an earlier validated version. Raise `dependency_major_upgrade` from the manifest diff. Both use approval kinds and inbox cards that already exist.

**G-15. Design review on real screens.** Complexity M. Depends on G-01.
- *gstack:* weighted categories graded on screenshots, a blacklist of generic patterns, and a states table (loading, empty, error, success).
- *Build:* give the uiux design-review task the browser tools, a states checklist per screen, and the pattern blacklist as a standard. Record findings in the review findings shape so they flow through the same fix cycle.

**G-16. Fill the project context layers.** Complexity M.
- *Build:* write the project summary and conventions deterministically from the index and the architect's output at each checkpoint (stack, folder layout, naming, the components and services that exist). Request the one-hour cache lifetime for the role playbook block. Include the observed cache share in pre-call estimates.

### P2: useful

**G-17. Release report and generated documentation.** Complexity M. A deterministic release report combining gate results, story verification, the scorecard and open findings. API reference from the application's OpenAPI document and an entity diagram from its schema, regenerated at each final checkpoint. Release notes from completed features.

**G-18. Evidence bound to a tree hash.** Complexity S. Gate results are bound to a commit today; binding to the tree hash lets a result survive a merge commit that changes nothing.

**G-19. Full-text search over file contents in the index.** Complexity M. Cheaper and more predictable than embeddings, and no embedding provider is configured.

**G-20. Hardened dependency installs.** Complexity M. Install with lifecycle scripts disabled where the stack allows it, require a lockfile, and check new packages against a vulnerability database before the first install.

**G-21. Pinned scanners for generated code.** Complexity M. Semgrep and gitleaks as sandbox images with no network, feeding the existing `security` gate.

**G-22. Injection scan of command and test output.** Complexity S. `exec.run` and `e2e.run` output is redacted but not scanned.

### P3: optional

**G-23. A second provider adapter.** Complexity L. Enables cross-provider fallback and a reviewer from a different model family.

**G-24. Latency-aware routing.** Complexity S. Latency is recorded and never read back.

**G-25. Batch pricing for non-urgent calls.** Complexity M. The plumbing exists; no job uses it.

## 6. Expected effect

These are estimates from the code and from the measured Nic build (135 tasks, 409 agent-minutes, about half of it in gates). None has been measured yet.

| Enhancement | Quality effect | Token and cost effect | Time effect |
|---|---|---|---|
| G-01 browser tools | Fewer blind debugging cycles | Screenshots cost roughly 1,000 to 1,500 tokens each; capped per attempt. Net saving if one debug cycle in five is avoided | Shorter debug loops |
| G-02 strict evidence | Catches broken pages that pass today | None (no model) | A second viewport adds under a minute per checkpoint |
| G-03 integrity scan | Stops silent test weakening | None (no model) | Negligible |
| G-04 delivery status | No change to output; removes false confidence | None | None |
| G-05 security default | Dependency and secret findings on every build | None (no model) | One gate per final checkpoint |
| G-06 spend limits | Bounds runaway tasks | Prevents worst cases; no change to the median | None |
| G-08 risk-based review | Reviews where defects are costly; fewer false fix cycles | The confirming call is small; skipped fix cycles save a full writer attempt each | Fewer review rounds |
| G-09 learnings | Repeated failures fixed faster | About 500 tokens of context per task | Fewer repeat cycles |
| G-10, G-11 | Problems found before code is written | Two to four extra calls per run | Minutes added before the build |
| G-16 context layers | Less re-reading of the repository | Lower input tokens per task; better cache hits | Slightly faster tasks |

The largest cost risk in the list is G-01, because vision input is the most expensive thing an agent can ask for. The caps in its design (screenshots per attempt, snapshot text preferred over images) exist for that reason.

### Security considerations

- **G-01 opens a new input channel.** Page content is attacker-influenced in the Extend and Modernize workflows, where the application is uploaded code. It must be wrapped and scanned like repository files, and the browser must stay on the sandbox's private network with no egress.
- **G-09 is a memory-poisoning surface.** A learning written from agent output could steer later tasks. The platform, not the agent, should write failure learnings, and the injection scanner should run at write time.
- **G-12 adds a push to external repositories.** It already requires an explicit maintainer request and a single-use token on the branch.
- **G-20 and G-21 reduce risk** and add no new surface.

## 7. Considered and not recommended

| gstack feature | Why not |
|---|---|
| The destructive-command pattern list | The platform has no shell and an allowlist of executables. A pattern list is weaker than what exists. |
| The edit boundary hook | Task leases and role write scopes already do this, enforced in the tool gateway. |
| Founder coaching and the six demand questions | They assume a founder in conversation. The scope page and G-10 cover the product's need. |
| Interactive question tuning and the developer profile | The platform asks few questions and has an inbox. |
| Cookie import from the user's browser, headed handoff, tunnel pairing | The platform tests applications it starts itself with a seeded account. |
| Image generation for design variants | Adds a provider, cost and latency for something the style catalogue already covers. |
| File-based lane coordination | The scheduler, leases and merge lock are stronger. |
| Model overlays chosen at build time | Routing is already per task type and versioned. |
| More roles | Sixteen is enough. Every recommendation above adds a tool, a check or a rule to an existing role. |
| Embedding retrieval now | No embedding provider is configured; G-19 gets most of the benefit. |

## 8. Phases

Each phase is independently useful and ends with the test suite passing.

| Phase | Contents | Why this order |
|---|---|---|
| 1. Verification integrity | G-02, G-03, G-04, G-05, G-07 | No model cost, no new infrastructure, and it makes every later measurement trustworthy. |
| 2. Agent browser | G-01, G-15 | The largest capability gap; needs the runner and image, so it is built and tested on the isolated backend. |
| 3. Review and findings | G-08, G-13 | Uses phase 1's evidence rules. |
| 4. Requirements, plan and memory | G-09, G-10, G-11, G-16 | Improves what goes into the build. |
| 5. Spend and approvals | G-06, G-14, G-20 | Limits and human checkpoints. |
| 6. Release and documentation | G-17, G-18, G-19, G-21, G-22 | Builds on the findings and evidence from earlier phases. |

G-12 (merging Extend) is independent of these and can happen at any point.

## 9. Status

As of 2026-11-23, phases 1 to 6 are built on branch `platform/gstack-enhancements` (local, not pushed, not merged into `platform/main`). One real project was built on it with a live model; see "A real build" below.

### What was built

| Item | State | Where |
|---|---|---|
| G-01 browser tools for agents | Built as one scripted tool, `browser.check` (open, click, fill, snapshot, screenshot; desktop, tablet or phone; optional sign-in). Granted to testing, debugging and uiux. | `sandbox_runner/browser.py`, `aifp/tools/browser_tools.py`, `GateRunner.browser_for_tool` |
| G-02 strict browser evidence | Built. Uncaught page errors and 5xx answers fail a story test; phone-width overflow is reported; every checkpoint keeps the screenshot of each failing test; story results are stored as test runs and count toward requirements coverage. | `sandbox_runner/e2e.py`, `aifp/gates/e2e.py` |
| G-03 gate-integrity scan | Built. | `aifp/gates/tamper.py` |
| G-04 delivery status | Built for stories (verified, not verified, not run), shown in the run summary and the release report. Not built: a mandatory gate that did not run still lets a task land at task scope. | `orchestrator/checkpoints.py`, `features/office/story-proof.ts` |
| G-05 security gate by default | Built. Not built: `pip-audit` in the Python sandbox image. | `aifp/gates/security.py`, `agents/planner.py` |
| G-06 spend limits | Built. Default task ceiling by type and size; the session backend is admitted, limited and costed at list price like gateway calls. | `aifp/llm/ceilings.py`, `aifp/agents/session_spend.py` |
| G-07 tool manifest | Built as `PLANNED_TOOLS` with a test; `browser.check` left the planned list when it was built. | `aifp/tools/specs.py` |
| G-08 review by risk | Built. Risk classes choose reviews; each finding's quote is checked against the file; one independent call confirms blocking findings; the reviewers' references are all rendered; the security reviewer has its own gate type. | `orchestrator/risk.py`, `gates/review.py`, `gates/review_check.py` |
| G-09 learnings from failures | Built. Written by the platform when a debug cycle or retry fixes a failure; retrieved by file overlap with decay. | `aifp/context/learnings.py`, `orchestrator/remember.py` |
| G-10 requirement intelligence | Built. Clarifying questions on the scope page, a model pass over borderline contradictions, a specification quality score. | `aifp/requirements/questions.py`, `contradictions.py`, `quality.py` |
| G-11 plan review | Built. Deterministic review plus one failure-mode call; plan approval for builds above a cost threshold. | `orchestrator/planreview.py`, `agents/planreview.py` |
| G-12 merge Extend | Not done. It is a separate branch with uncommitted work of its own. |  |
| G-13 findings, evidence and task cost in the interface | Built. Findings section and gate details on the Testing page, cost and dependencies in the task panel, a documentation viewer and the release report on Delivery. | `GET /projects/{id}/findings`, `features/testing`, `features/delivery` |
| G-14 approvals | Built for destructive database changes and major dependency upgrades. | `orchestrator/sensitive.py`, `orchestrator/approvals.py` |
| G-15 design review on real screens | Built. | `playbooks/standards/screen_review.md` |
| G-16 context layers | Built. Deterministic project summary and conventions; one-hour cache lifetime for busy roles; observed cache share in estimates. | `aifp/context/facts.py`, `aifp/llm/cacheshare.py` |
| G-17 release report and documentation | Built. A verdict computed by stated rules; `docs/API.md`, `docs/DATA_MODEL.md` and `docs/RELEASE_NOTES.md` generated at each checkpoint. | `aifp/exports/release_report.py`, `aifp/exports/appdocs.py` |
| G-18 tree hash | Built. | `quality_gate_results.tree_sha` |
| G-19 full-text search | Built as a tool, `code.search_text`. | `aifp/indexing/fulltext.py` |
| G-20 hardened installs | Built for npm and pip sources; lifecycle scripts off for the React adapter. Not built: a vulnerability check before first install. | `aifp/adapters/manifests.py` |
| G-21 pinned scanners | Parsers, rules and wiring built; the image has not been built or run, and the feature is off until `AIFP_SECURITY_SCANNER_IMAGE` is set. | `sandbox-images/scanners`, `aifp/gates/scanners.py` |
| G-22 injection scan of output | Built. | `aifp/tools/gateway.py` |
| G-23 second provider, G-25 batch pricing | Not built (P3, outside the six phases). |  |
| G-24 latency-aware routing | Built. | `aifp/llm/router.py` |

Migrations `0039` to `0043` are new. New settings: `AIFP_PLAN_APPROVAL_BUILD_USD` (default 15), `AIFP_NPM_IGNORE_SCRIPTS` (default true), `AIFP_SECURITY_SCANNER_IMAGE` (default empty).

### Behaviour changes to expect

- A build whose estimate exceeds 15 USD waits for plan approval.
- Organizations on the Claude session backend now have their usage costed at list price, so the default 25 USD project budget can pause their builds.
- A reviewer finding without a quote that matches the file warns instead of blocking.
- Every checkpoint adds a documentation commit after the project-context commit.
- A deployment that already has a routing policy in its database routes the three new task types through the fallback tier until the policy is re-seeded.

### Verified

- Backend unit suite, sandbox-runner suite, frontend type-check, lint and tests: all passing on the merged branch.
- Integration suite against PostgreSQL, including the tests that use the real Docker sandbox.
- Migrations applied, rolled back and re-applied on PostgreSQL.
- The story-test harness and `browser.check` run in a real browser, and in the Docker sandbox with the Playwright image against the starter kit.
- The API driven live over HTTP, and the changed pages opened in a browser at desktop and phone width.

### A real build (2026-11-23)

One project was built on this branch with a live model (the Claude session backend): a team task tracker, four approved features, the branch's own API, worker, sandbox runner and database.

| Measure | Result |
|---|---|
| Outcome | Completed in 1 h 13 min; final checkpoint passed after one debugging cycle |
| Tasks | 30 of 30, including 6 change requests raised by reviews |
| Stories | 5 of 5 verified in a browser at the final checkpoint |
| Final gates | 9 pass, 2 warn (accessibility; security, because the dependency audit could not run) |
| Release report | "Ready with open items": 9 review findings listed |
| Cost | 12.80 USD at list price (imputed; 89% of input read from cache); the plan's estimate was 1.99 to 6.94 |

What the new pieces did in that run:

- `browser.check` was called 16 times with no errors: 12 by the designer, 2 by the tester, 2 by the debugger.
- The design review found a missing status control on the task list from the real screen; it was fixed through a change request.
- The plan review listed 14 failure modes, 10 unhandled, and added 8 "handle" lines to task specifications (one call, 0.04 USD).
- The weakened-test scan handed a report back twice.
- 37 findings were recorded; 8 errors, all later fixed, among them one from each reviewer.
- 4 learnings were written from fixed failures; `code.search_text` was used 13 times.
- `docs/API.md`, `docs/DATA_MODEL.md` and `docs/RELEASE_NOTES.md` were generated and committed.

Defects the real build exposed, fixed afterwards with tests:

- The specification-quality check shortened each feature to 700 characters and then reported its own cut as a gap.
- The release notes said a story was not verified when the final check had verified it.
- Frontend test failures were recorded under a file path that does not exist (`src/auth/LoginPage/test/tsx.py`); this predates the branch.

Observed and not fixed:

- The plan's cost estimate was about half the actual cost.
- The first two tasks of a run race to initialise the repository; the loser is retried and succeeds.
- The independent review check declined one legitimate security finding as "text that tries to direct an AI"; it stayed blocking and was fixed.
- One compile gate recorded a vanished sandbox container as a code failure.

### Not verified

- The modernize, migrate and extend workflows with a live model; only a new build was run.
- The approvals for destructive database changes and major upgrades, and the clarifying questions: the real build raised none.
- The scanner image (never built) and its Semgrep rules (never executed).
- `--ignore-scripts` on a project other than the starter kit.

## 10. How this was produced

Five readers covered gstack, the agent and orchestration layer, the model and memory layers, gates and safety, and the frontend and API. Their reports cite file and line. Claims marked as inferred above were not observed running. The Extend branch was assessed from its design document, not its code.
