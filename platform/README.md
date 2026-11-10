# AI Factory Platform

The hosted, multi-agent software factory specified in [`docs/AI_FACTORY/`](../docs/AI_FACTORY/00_INDEX.md). It lives beside the existing `ai-factory` CLI, which stays unchanged ([ADR-001](../docs/AI_FACTORY/03_SYSTEM_ARCHITECTURE.md#3-architecture-decision-records-summary)).

**Current phase: P3, Agent orchestration + Sandbox MVP** ([roadmap](../docs/AI_FACTORY/10_IMPLEMENTATION_ROADMAP.md#p3--agent-orchestration--sandbox-mvp--w7w10--exit-m1)). P0 is complete, P1's exit criteria are met, and P2 is built (two P2 exit criteria wait on a human: verified pricing dates and the live cache smoke). The LLM gateway is in place: the Anthropic adapter, retries, circuit breaker, cost engine, deterministic test providers, the model registry, the router, budgets, prompt-cache planning, versioned project memory, the context builder, usage analytics, and a first gateway job (document classification). P3 is under way: runs, task graphs, the scheduler, the runs/tasks API, git workspaces, the agent tool gateway, agent definitions and playbooks, the agent runtime with its task executor, the planner with `POST /plan` and `/execute`, the FastAPI adapter, quality gates, checkpoints with tags and versions, the self-correction loop, the CLI-compatible `.ai-factory/` projection, the `context.*` tools, `exec.*` tools that are offered only on isolated sandboxes, project memory kept current from task reports (summaries, decisions, role notes, known issues), the continuation of attempts whose worker was lost (including during the merge) and of work whose job died, follow-up tasks for change requests and merge conflicts, the triage and re-planning of failing runs, the project inbox (agent questions with answers, defaults and timeouts, and plan approval, including approval of triage re-plans), budgets enforced during runs (a used-up budget suspends the run for a maintainer's increase or ends it `budget_exhausted`), loop guards (repeated calls, turns without progress, failing commands, the attempt wall clock and a per-run model-call limit), the run timeline, task diffs and artifacts and the maintainer's skip, run options with run-level budgets, event-driven orchestrator wake-ups, and a basic code index with `code.search_symbols`, `code.get_symbol` and `code.related` for agents, the code each attempt starts with, history management inside attempts (old tool results cleared, checkpoints continued), debugging tasks scoped to the files a failing gate names and their neighbours, and the 2-hour task total with token limits per task and per agent role are in place; the hardened container sandbox runner is built (its Docker checks still need a host with Docker). P4 has started with text document ingestion. The API serves accounts, sessions, personal API tokens, organizations, members, projects, document uploads and model providers under `/api/v1`, with PostgreSQL row-level security and audit logging. Provider API keys are sealed with envelope encryption: the api can store them but never read them, and only the worker can unseal them to test the connection. A worker runs the PostgreSQL job queue, and project events stream live over SSE. The web UI covers sign-in, the dashboard, projects with document uploads and live status, model providers, members and invitations, and API tokens.

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 0.12+ | Installs Python 3.12 per project (`.python-version`); no system Python needed |
| Node.js | 22 LTS (24 works) | npm is the package manager; lockfiles are committed |
| Docker | Engine 26+ (Docker Desktop with the WSL2 backend on Windows) | Needed for `just dev`; unit tests run without it |
| Git | 2.48+ | Worktrees with relative paths are used from P3 |
| just | 1.x | `uv tool install rust-just` |
| pre-commit | 4.x | `uv tool install pre-commit`, then `pre-commit install` at the repo root |

On Windows, keep the clone outside OneDrive and read [12 §16](../docs/AI_FACTORY/12_DEPLOYMENT_ARCHITECTURE.md#16-windows-developer-notes).

## Quick start

Run from this directory (`platform/`):

```bash
just setup     # install Python and Node dependencies for every package
just dev-secrets  # local secrets + credential key pair in deploy/ (git-ignored; `just dev` runs it)
just test      # unit tests, no Docker needed
just lint      # ruff, mypy --strict, import-linter, eslint, tsc, prettier + contract checks
just dev       # build and start the stack in Docker
just status    # probe every health endpoint (the M0 smoke check)
just platform-admin you@example.com  # let your account verify model prices (after signing up)
```

| URL | Service |
|---|---|
| http://localhost:5173 | `web`: React UI. Proxies `/api`, `/healthz` and `/readyz` to the API |
| http://localhost:8000/healthz · `/readyz` · `/api/v1/docs` | `api`: liveness, readiness (database + migrations), OpenAPI UI (local/ci only) |
| http://localhost:8200/healthz | `preview-gateway` (health only until P4) |
| http://localhost:9001 | MinIO console (`aifp` / `aifp-dev-secret`) |
| `localhost:5432` | PostgreSQL 16 + pgvector (`aifp_owner` / `aifp_owner_dev`) |

`sandbox-runner` is internal only and is never published to the host. Run `just` to list every recipe, including `test-integration`, `migrate`, `openapi`, `logs` and `cli-check`.

### Without Docker

Some managed Windows machines cannot start Docker Desktop's VM (`ERROR_LOGON_TYPE_NOT_GRANTED`, see [01 §7](../docs/AI_FACTORY/01_EXISTING_SYSTEM_AUDIT.md#7-environment-findings-local-workstation)). The backend still runs against a native PostgreSQL 16 + pgvector:

```bash
just db-local-setup          # once: micromamba + conda-forge postgresql=16 + pgvector into platform/.local
just test-integration-local  # start it on 127.0.0.1:54329, bootstrap roles, run the integration suite
just db-local                # start only, and print AIFP_DATABASE_URL / AIFP_DATABASE_MIGRATION_URL
```

It uses local `trust` authentication and is for development and tests only.

## Layout

| Path | What it is | Spec |
|---|---|---|
| [`backend/`](backend/) | Python package `aifp`, shared by `api` (`aifp.main_api`) and `worker` (`aifp.main_worker`): FastAPI, SQLAlchemy 2 async, Alembic | 03 §6, 05, 13 |
| [`frontend/`](frontend/) | React + TypeScript + Vite SPA: TanStack Query, Tailwind v4, shadcn/ui | 02 §8, 13 |
| [`sandbox-runner/`](sandbox-runner/) | Internal service that will own sandboxes (P3); the only Docker API client | 08, 09 |
| [`preview-gateway/`](preview-gateway/) | Node TS reverse proxy for previews (P4/P7) | ADR-006, 08 |
| [`playbooks/`](playbooks/) | `manifest.yaml`: the CLI skill sections each agent role may use, pinned by commit and sha256 | 04 §4.3, §6 |
| [`deploy/`](deploy/) | Dev compose stack, Postgres roles, `.env.example`, helper scripts | 12 |
| [`sandbox-images/`](sandbox-images/) | Base images for sandboxes (P3+) | 08, 12 |
| [`fixtures/`](fixtures/) | Deterministic test repositories and documents (P2+) | 11 §5 |

## Rules for every change

1. **Docs move with code.** A PR that changes architecture, schema, API or agent behaviour updates `docs/AI_FACTORY/` in the same PR (00 §3.8).
2. **No fake functionality.** No hardcoded statuses or simulated success. Unbuilt capabilities say so honestly, as the gateway's `501 not_implemented` does (FR-UI-12).
3. **Evidence decides status.** Gates and tests pass only on recorded exit codes and parsed reports (03 §2).
4. **Leave the CLI alone.** `src/`, `skills/`, `subagents/` and `bin/` are upstream code. Skills reach the platform only through `playbooks/manifest.yaml` (ADR-001).
5. **Canonical names.** Enums, entities and tool names come from 03 §7 and 00 §3.3, verbatim.

## Checks and CI

[`platform-ci.yml`](../.github/workflows/platform-ci.yml) runs on changes under `platform/` and `docs/AI_FACTORY/`. It covers every package's lint, types and tests; backend integration against PostgreSQL 16 + pgvector (migrations up, down one step, up); the contract checks; gitleaks and Trivy; a full `docker compose` start with health probes; and a guard that the CLI still builds and lints. The CLI's own `ci.yml` is unchanged.

Contract checks (`just check`):

- `playbooks/check_manifest.py`: every `agent_role` is mapped, every referenced skill file and section exists, and file hashes match the pinned revision. After an upstream skills update, review the diff and run it with `--update`.
- `deploy/scripts/check_env_example.py`: `deploy/.env.example` lists exactly the keys the code reads.
- `backend/scripts/export_openapi.py --check`: `backend/openapi.json` is current. The frontend's `npm run gen:api` builds its typed client from that file.
