# 01 — Existing System Audit

> **Status:** Complete · **Audited revision:** `f91c705` on branch `2.x` (2026-11-03) · **Auditor:** Platform architecture team
> **Scope:** the entire `ai-factory/` repository as cloned into `Desktop/Ai Factory/`.

---

## 1. Executive summary

The repository is **not an AI software factory platform yet**. It is the open-source **`ai-factory` CLI** (npm package `ai-factory` v2.21.0, MIT licence, upstream `https://github.com/lee-to/ai-factory`, 706 commits). The CLI installs *prompt skills* and *subagent definitions* into third-party AI coding agents (Claude Code, Codex CLI, Cursor, Gemini CLI and 12 others) and configures MCP servers for them.

All "intelligence" in the current system runs inside the host coding agent the user already has. The repository itself contains:

- **no** web application, REST API, database, authentication or multi-tenancy;
- **no** LLM SDK or provider integration (zero LLM dependencies in `package.json`);
- **no** agent runtime, orchestration engine, job queue or persistence of execution state;
- **no** sandbox, code execution, preview, document ingestion, code indexing or migration engine.

What it *does* contain is high-value, battle-tested **content and contracts**: 34 workflow playbooks (~28.5k lines), multi-runtime subagent role definitions, a machine-readable quality-gate schema, a bounded iteration ("reflex loop") protocol, a plan-file format, a prompt-injection scanner and a safe command-discovery module. These are reused as described in [03 §11](03_SYSTEM_ARCHITECTURE.md#11-reuse-map-existing-repo--platform).

**Conclusion:** keep the CLI intact and build the platform as a new `platform/` workspace (ADR-001). About 15–20% of the target functionality can be *derived* from existing assets (prompts, contracts, policies). Roughly 80% of the target functionality — everything runtime — must be newly developed.

## 2. Repository inventory

| Area | Path | Size | Notes |
|---|---|---|---|
| CLI source (TypeScript, ESM, Node ≥ 18) | `src/` | 32 files, 12,445 LOC | `commander`, `inquirer`, `fs-extra`, `yaml`, `semver`, `chalk` |
| CLI entry | `bin/ai-factory.js` | — | Commands: `init`, `update`, `upgrade`, `extension`, `commands`, `instructions`, `audit-artifacts` |
| Built-in skills | `skills/aif-*/` | 34 skills, ~28.5k lines `.md` + scripts | `SKILL.md` + `references/`, `examples/`, `scripts/`, `templates/`, `tests/` |
| Subagents | `subagents/{claude,codex,antigravity}/` | 20 Claude, 10 Codex, 10 Antigravity agent files | Planning, implementation coordinator/worker, review/security/rules/docs sidecars, loop roles |
| JSON schemas | `schemas/` | 2 | `extension.schema.json`, `instruction-manifest.schema.json` |
| MCP templates | `mcp/templates/` | 5 | chrome-devtools, filesystem, github, playwright, postgres |
| Tests | `scripts/test-*.{sh,mjs,py}` + `skills/**/tests` | 39 scripts, 93 skill test files | Bash/Node scripts; no unit-test framework |
| CI | `.github/workflows/` | `ci.yml`, `publish.yml`, `ai-review.yml` | CI: Node 18, build, lint, skills validation, smoke tests |
| User docs | `docs/*.md` | 14 pages, ~6,000 lines | Strong conventions (nav headers, See Also); `AGENTS.md` = developer guide |
| Examples | `examples/extensions/aif-ext-hello` | 1 extension | Reference for the extension system |
| Art | `art/` | 5 images | README imagery |

### 2.1 Source modules (largest first)

| Module | LOC | Responsibility |
|---|---|---|
| `src/core/installer.ts` | 2,100 | Copy/render skills per agent, receipts, ownership |
| `src/core/extensions.ts` | 1,195 | Extension manifest loading, composition |
| `src/core/extension-ops.ts` | 1,067 | Install/update/remove extensions |
| `src/core/skills-migration.ts` | 789 | Journaled skill directory migration/recovery |
| `src/cli/commands/upgrade.ts` | 776 | v1 → v2 migration |
| `src/core/instruction-manifest.ts` | 752 | Content-addressed instruction snapshots |
| `src/cli/commands/update.ts` | 668 | Re-install/refresh |
| `src/core/transformers/antigravity.ts` | 565 | Antigravity format adapter |
| `src/cli/commands/init.ts` | 515 | Interactive wizard |
| `src/cli/commands/audit-artifacts.ts` | 499 | Artifact ownership audit |
| `src/core/config.ts` | 405 | `.ai-factory.json` config |
| `src/core/mcp.ts` (+ `mcp-toml.ts`) | 495 | MCP config writers (JSON/TOML) |
| `src/core/agents.ts` | 346 | Registry of 16 agent runtimes |
| `src/core/tool-permissions.ts` | 288 | Per-skill tool permission grants |
| `src/core/command-catalog.ts` | 216 | Read-only npm/Composer script discovery with safe-argv filtering |

### 2.2 Skill catalogue (playbooks)

| Group | Skills | Platform role that will reuse it |
|---|---|---|
| Context & setup | `aif`, `aif-warmup`, `aif-architecture`, `aif-rules`, `aif-roadmap`, `aif-roadmap-next` | architect, orchestrator (planning context) |
| Discovery | `aif-explore` (regular/ultra research, C4/ADR), `aif-grounded` (evidence gate), `aif-reference`, `aif-distillation` | requirements_analyst, research |
| Planning | `aif-plan` (1,244 lines; fast/full/ultra), `aif-improve`, `aif-plan-overview` | orchestrator planner |
| Implementation | `aif-implement`, `aif-fix`, `aif-loop`, `aif-best-practices`, `aif-commit` | frontend_dev, backend_dev, debugging |
| Quality gates | `aif-verify`, `aif-review` (+coupling, API-compatibility lenses), `aif-rules-check`, `aif-security-checklist` (OWASP), `aif-qa`, `aif-qa-check`, `aif-quality-setup` | code_review, security, testing |
| Delivery | `aif-docs`, `aif-dockerize`, `aif-ci`, `aif-build-automation` | documentation, devops |
| Self-improvement | `aif-evolve`, `aif-transfer`, `aif-skills-audit`, `aif-skill-generator`, `aif-archive` | Later: platform learning loop (Phase 10) |

## 3. Architecture of the current system

```
user ──▶ ai-factory CLI (Node) ──writes──▶ <user project>/.claude/skills, .codex/agents, .mcp.json, .ai-factory/
                                              │
user ──▶ host coding agent (Claude Code, Codex, …) ──reads skills──▶ performs work with ITS OWN model, tools, shell
```

- **Execution model:** none of its own. Skills are instructions; the host agent executes them with the user's local permissions.
- **State:** Markdown/JSON files under `.ai-factory/` in the user's project (plans, loop `run.json`/`history.jsonl`, QA artifacts, evolution logs, patches).
- **Contracts worth keeping:**
  - `aif-gate-result` v1 (`docs/quality-gates.md`): `{schema_version, gate, status: pass|warn|fail, blocking, blockers[], affected_files[], suggested_next}`.
  - Reflex loop stop precedence (`docs/loop.md`): `threshold_reached → no_major_issues → user_stop → stagnation (≥2) → budget_exceeded → iteration_limit (default 4)`.
  - Artifact ownership table (`AGENTS.md`): one writer command per artifact. This maps directly to the platform's task-level file ownership.
  - Plan formats with an immutable `## Original Request`, dependency annotations `(depends on X, Y)` and commit checkpoints.
  - Implementation coordinator algorithm: dependency graph → ready layer → parallel isolated workers (worktrees) → merge → next layer.

## 4. Reusable components

| # | Component | Reuse type | Effort to adapt |
|---|---|---|---|
| R1 | Skills as agent playbooks | Content (rendered prompts, selected sections) | M — needs section-level loading, token measurement, template variable rendering, role manifests |
| R2 | Subagent role definitions | Design reference | S |
| R3 | `aif-gate-result` schema | Contract (extend to v2) | S |
| R4 | Reflex loop stop policy | Algorithm spec | S |
| R5 | Plan-file format and `.ai-factory/` layout | File format (ADR-015) | S |
| R6 | `security-scan.py` (662 lines, ~66 patterns: injection, exfiltration, stealth, destructive commands, encoded payloads, hidden HTML) | Library — invoked from Python workers on untrusted text | S — wrap as importable module; current CLI uses it on skills only |
| R7 | `command-catalog.ts` | Executable inside sandbox images; port `safeArgv` rules | S |
| R8 | `instruction-manifest.ts` | Concept (content-addressed prompt provenance) | S |
| R9 | Extension schema + tool permissions | Design reference for plugins | M (Phase 10) |
| R10 | Recorded-response test approach | Test pattern | S |
| R11 | `aif-dockerize` templates, `aif-ci` references | Content for the DevOps agent | S |
| R12 | `aif-build-automation` stack-detection order | Spec for `TechnologyAdapter.detect()` | S |
| R13 | MCP templates (playwright, github, postgres) | Future tool integrations | M |

## 5. Gaps against the target product

| Capability (from PRD) | Exists? | Gap |
|---|---|---|
| Web UI (dashboard, workspace, monitor, explorer, cost) | ❌ | Entire frontend |
| REST API, SSE, auth, RBAC, multi-tenancy | ❌ | Entire backend |
| Database & migrations | ❌ | Full schema (05) |
| LLM provider adapters, registry, routing, caching, budgets, usage ledger | ❌ | Entire LLM gateway (06, 07) |
| Multi-agent runtime, orchestrator, durable execution state | ⚠️ Prompt-level only (`implement-coordinator`, loop roles) | Runtime implementation (04, 08) |
| Document ingestion (PDF/DOCX/XLSX/OpenAPI/images/ZIP) | ❌ (`aif-distillation` prepares material for skills only) | Ingestion pipeline |
| Repository import (Git/ZIP), indexing, dependency graph | ⚠️ `aif-build-automation` *describes* detection; `command-catalog` discovers scripts | Indexer, importer, analysers |
| Sandboxed execution, preview, terminal | ❌ | sandbox-runner, preview-gateway |
| Quality gates with real execution | ⚠️ Contract exists; execution delegated to host agent | Gate runners bound to sandbox exec results |
| Migration engine | ❌ | Application-model IR, mappings, equivalence testing (15) |
| Versioning, checkpoints, diff, rollback | ⚠️ Relies on user's git | Workspace service (git-backed) |
| ZIP export with secret scrubbing | ❌ | Delivery module |

## 6. Issues found

### 6.1 Bugs, inconsistencies and technical debt

| ID | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| A-01 | Low | Version drift between manifests | `package.json` 2.21.0 vs `apm.yml` 2.19.0 | Sync in upstream release process. The platform does not depend on `apm.yml`. |
| A-02 | Medium (maintainability) | Very large modules | `installer.ts` 2,100 LOC, `extensions.ts` 1,195 LOC | No action for the platform (CLI untouched). Note for upstream. |
| A-03 | Medium (token cost) | Playbooks are large; loading them whole would be expensive | `aif-plan/SKILL.md` 1,244 lines; total ~28.5k lines | Platform loads sections selectively, measured by `scripts/measure-skill-entrypoints.mjs`-style accounting. Per-role playbook budget ≤ 6k tokens (07). |
| A-04 | Low | No unit-test framework; tests are shell/Node scripts | `scripts/test-*.sh/.mjs` | Fine for the CLI. The platform uses pytest + Vitest + Playwright (11). |
| A-05 | Info | Playbooks assume interactive host-agent tooling (TaskCreate, AskUserQuestion, `Bash`) and the user's local permissions | Skill frontmatter `allowed-tools`, coordinator `permissionMode: acceptEdits` | The platform's `ToolGateway` provides equivalent tools with sandboxed, permissioned semantics. Host-specific instructions are stripped by `PlaybookLoader` rules. |
| A-06 | Info | Upstream is actively developed (frequent merges) | 706 commits; last commit 2026-11-03 | Keep `platform/` and `docs/AI_FACTORY/` isolated. Pin a skills revision per platform release (`playbooks/manifest.yaml` records the commit SHA). |

### 6.2 Security observations

| ID | Severity | Finding | Recommendation |
|---|---|---|---|
| S-01 | Medium (if reused) | `apm.yml` defaults `permission_mode: bypassPermissions` | Never adopt for the platform. Agents receive explicit per-role tool allowlists (09). |
| S-02 | Info | The external skill scanner is pattern-based plus LLM review. That is good, but it only covers skills. | Extend use to uploaded documents and repository instruction files (prompt injection via `AGENTS.md`/`CLAUDE.md`/README in imported repos). |
| S-03 | Info | `ai-review.yml` relies on an HMAC-signed webhook, a trusted-user allowlist and a long-lived PAT | Acceptable for the upstream project. The platform's own CI must use OIDC or short-lived tokens where possible. |
| S-04 | Info | No secrets found in tracked files by the audit grep. The CLI has no runtime credentials. | Run gitleaks in platform CI (12). |

### 6.3 Unnecessary dependencies

None of significance. The CLI has 6 runtime dependencies, all justified. `@modelcontextprotocol/sdk` appears only as an `overrides` entry for a transitive dev dependency (`@cutcode/ai-tester`). No change is required.

### 6.4 Performance bottlenecks

Not applicable at runtime (the CLI is a short-lived installer). The only reuse-relevant cost is **prompt size** (A-03).

## 7. Environment findings (local workstation)

| Tool | Found | Required for platform dev | Action |
|---|---|---|---|
| Node.js | v24.18.0, npm 11.16.0 | Node ≥ 22 LTS for frontend/preview-gateway | OK |
| Git | 2.55.0 | Required | OK |
| Docker | 29.6.1 installed; **engine not running** (API returned 500) | Required (sandboxes, Postgres) | Start Docker Desktop; enable the WSL2 backend |
| Python | **3.14.6 reachable only via the `py` launcher.** `python`/`python3` on PATH are Microsoft Store alias stubs. | Python 3.12 (ADR-002) + `uv` | Disable the Store aliases (Settings → Apps → Advanced app settings → App execution aliases); install `uv` and pin the platform interpreter with `uv python install 3.12` (project-local, no system change) |
| PostgreSQL | Not installed locally | Run via Docker Compose | Covered by `deploy/docker-compose.dev.yml` |
| Repository build state | `node_modules/` and `dist/` absent before the audit; created by the audit run | — | See §8 |
| Repository location | Inside a OneDrive-synced folder | — | **Risk:** OneDrive sync conflicts with `node_modules`, `.venv`, git worktrees and Docker bind mounts. Move the working copy outside OneDrive (e.g. `C:\dev\ai-factory`) before Phase 1. |

**P0 re-check (2026-11-04, E0.1).** The working copy is now at `C:\Users\ppolaki\Desktop\ai-factory`, outside the OneDrive folder. Python 3.12.13 is available through `uv` (`.python-version` in each Python package); the Store aliases are still present but unused. `just` 1.59 and `pre-commit` 4.7 are installed with `uv tool install`. `git config core.longpaths` is `true`, and `.gitattributes` already enforces `eol=lf` for every text file. **Still open:** the Docker Desktop engine returns `500 Internal Server Error` on `docker info`, so `just dev` and the integration tests cannot run on this workstation yet. Restart Docker Desktop with the WSL2 backend, then verify `volume-subpath` support (12 §5.2).

## 8. Verification of the existing CLI

Executed on the audit workstation (Windows 11, Node 24.18, npm 11.16) on 2026-11-03:

| Step | Result | Notes |
|---|---|---|
| `npm ci` | ✅ 208 packages installed | ~2 min |
| `npm run build` (`tsc`) | ✅ exit 0 | |
| `npm run lint` (`tsc --noUnused*` + `knip`) | ✅ no findings | |
| `npm audit --omit=dev` | ✅ 0 vulnerabilities | Runtime dependencies only |
| `npm test` | ⚠️ **Incomplete: stopped by the 25-minute audit timeout** (exit 124) while running "Init command smoke tests" | 159 checks passed, **0 failed** before the timeout. Covered: skill validation, negative validator tests, codebase integrity, plan/loop/review contracts, security-scanner regression tests, internal security self-scan (0 critical, 18 warnings, 35 allowlisted), config-helper and update smoke tests. Not reached: init smoke tests and later suites. |

**Interpretation:** the CLI builds and lints cleanly. Every check that ran passed. The full suite is slow on this machine, most likely because of the OneDrive-synced path and Windows process start-up cost for the many bash/node subprocesses. **Action (P0, E0.2):** re-run `npm test` from a non-OneDrive path without a timeout, and record the full result here before Phase 1 starts. CI (`ubuntu-latest`) remains the reference environment.

Side effects of the audit run: `node_modules/` and `dist/` were created (both gitignored). A `__pycache__/` folder created by the scanner tests was removed. No tracked file changed.

### 8.1 P0 baseline re-run (E0.2, 2026-11-04)

Run on a clean `git archive` export of `f91c705` outside OneDrive, without a timeout (Windows 11, Node 24.18, npm 11.16):

| Step | Result | Duration |
|---|---|---|
| `npm ci` | ✅ exit 0 | 126 s |
| `npm run build` | ✅ exit 0 | 16 s |
| `npm run lint` | ✅ exit 0 | 39 s |
| `npm audit --omit=dev` | ✅ 0 vulnerabilities | 14 s |
| `npm test` | ⚠️ **176 of 179 passed, 3 failed**, 11 warnings | 22 min |

All three failures are caused by the Windows workstation, not by CLI code:

| Failing group | Cause |
|---|---|
| plan advisors, formatter or config preservation | `py -3 -I -B …/test_file_tree.py` cannot start Python: `ModuleNotFoundError: No module named 'encodings'` from the test harness's environment |
| project command catalog or discovery boundaries | `EPERM` creating a symlink: Windows needs Developer Mode or admin rights for symlinks |
| extension tool permission ownership or lifecycle | Same `EPERM` symlink restriction |

A second full run on the working tree with `platform/` present (2026-11-04) gave 175/179. It had the same three failures plus a **timeout** (`spawnSync node.exe ETIMEDOUT`) in "shared skill-context installation or CLI lifecycle", while the machine was under heavy load from parallel installs. Re-run alone, that group passed (17/17). The platform files do not affect the CLI suite.

CI on `ubuntu-latest` remains the reference environment for the CLI. The platform adds one shared-file change: `"platform/**"` in the root `package.json` `knip.ignore` list (ADR-001). With it, `npm run lint` passes on the working tree that contains `platform/`.

## 9. Decisions resulting from the audit

1. Keep the CLI untouched; build `platform/` (ADR-001).
2. Choose Python FastAPI for the platform backend. This doesn't conflict with existing code: the TypeScript modules are CLI-specific and reused as content, subprocesses or ported rules (ADR-002).
3. Treat skills as versioned playbook *content*, pinned per platform release (A-06).
4. Make the `.ai-factory/` folder the hand-off format of generated projects (ADR-015).
5. Phase 0 must fix the workstation prerequisites in §7 before any implementation.

---
**Next:** [02 Product Requirements](02_PRODUCT_REQUIREMENTS.md) · [03 System Architecture](03_SYSTEM_ARCHITECTURE.md) · [10 Implementation Roadmap](10_IMPLEMENTATION_ROADMAP.md)
