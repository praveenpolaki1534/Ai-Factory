# aifp backend

Python 3.12 package `aifp`, shared by the `api` service and the `worker` (03 §5–6). Overview and quick start: [`../README.md`](../README.md).

```bash
uv sync                                    # create .venv from uv.lock
uv run uvicorn aifp.main_api:create_app --factory --reload   # needs AIFP_DATABASE_URL, AIFP_SESSION_SECRET
uv run pytest -m unit                      # unit tests (no I/O)
uv run pytest -m integration               # needs AIFP_TEST_DATABASE_URL + AIFP_TEST_DATABASE_MIGRATION_URL
                                           # (or `just test-integration-local` from platform/)
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports
uv run alembic upgrade head                # needs AIFP_DATABASE_MIGRATION_URL (aifp_owner role)
uv run python scripts/export_openapi.py    # refresh openapi.json after API changes
```

| Module | Responsibility |
|---|---|
| `aifp/main_api.py` | App factory: settings, logging, middleware, error handlers, `/api/v1` routers |
| `aifp/core/` | Framework-free building blocks: settings (`AIFP_*`, `*_FILE` secrets), structlog with redaction, RFC 9457 problems, UUIDv7, engine and tenant transactions, readiness, credentials (argon2id, tokens, CSRF), rate limiting, cursors, envelope encryption (`sealing.py`, 09 SC-14), outbound URL checks (`netguard.py`, SC-29) |
| `aifp/iam/` | Users, sessions, organizations, members; the SC-07 policy (`policy.py`); the audit writer (`audit.py`); one-time tokens (`tokens.py`), password reset and email verification (`recovery.py`), invitations (`invitations.py`), personal API tokens (`api_tokens.py`) and the per-request token grant that binds a token to one organization and caps roles by scope (`grants.py`) |
| `aifp/projects/` | Projects and project members: visibility-aware listing, soft delete and restore |
| `aifp/requirements/` | The requirements store (05 §4.3): stable keys, traceability links, user edits and conflict resolution (`service.py`) |
| `aifp/security/` | Scanning of untrusted content (09 SC-38): prompt-injection rules shared with the CLI scanner (`injection_scan.py`, `patterns.json`) and secret redaction |
| `aifp/documents/` | Uploads: SC-24/25 type and archive checks (`sniff.py`), storage, quotas, duplicates, edit/delete/download; text extraction and chunking (`extract.py`) |
| `aifp/jobs/` | PostgreSQL job queue (`queue.py`) and worker runtime (`worker.py`): claim, leases, retries, reaper, partition maintenance |
| `aifp/events/` | `run_events` writer (`service.py`) and the `LISTEN/NOTIFY` broker (`broker.py`): it feeds SSE in the api (`project_events`) and wakes run orchestrators in the worker (`run_wakeup`) |
| `aifp/llm/` | Model providers and sealed credentials (`service.py`), the connection probe (`probe.py`) and the worker's `credential_test` handler (`tasks.py`), the only unseal path. The LLM gateway core (06): normalized types and errors (`types.py`), the provider protocol (`provider.py`), the Anthropic adapter on the official SDK (`adapters/anthropic.py`), retries (`retry.py`), the circuit breaker (`health.py`), the cost engine (`pricing.py`), the token heuristic (`tokens.py`) and the retry → breaker → fallback caller (`resilient.py`). The registry (`registry.py`), routing rules and policies (`routing_rules.py`, `policies.py`) and their seed (`seed/models.yaml`, `seed/routing.yaml`, `seed/loader.py`). The router (`router.py`), budget manager (`budget.py`), usage ledger (`ledger.py`), the gateway that ties them together (`gateway.py`) and the worker's credential-backed provider factory (`providers.py`). The CachePlanner that fits cache breakpoints to each model (`caching.py`). Deterministic doubles for tests in `testing/` (replay/record, scripted, fault injection, canonicaliser) |
| `aifp/context/` | The `ingest_document` job (`ingest.py`). Versioned project memory (`memory.py`) and its deterministic writers: execution summaries, decisions, role notes and known issues (`writers.py`), the ContextBuilder: budgets, layer selection, cache layout and the context manifest (`builder.py`), and the worker's `classify_document` job through the gateway (`classify.py`) |
| `aifp/analytics/` | The `token_usage` rollup run by the worker every minute (`rollup.py`) and the usage and cost reports (`usage.py`) |
| `aifp/agents/` | Agents (04): definitions from `platform/playbooks/agents.yaml` (`definitions.py`), the `PlaybookLoader` (`playbooks.py`), the agent runtime loop (`runtime.py`), the code it puts in an attempt's context (`codecontext.py`), its history management (`history.py`) and its loop guards (`guards.py`), transcript and audit persistence (`store.py`), the `task_execute` executor with lost-worker continuations, landing receipts and fencing (`executor.py`), the planner job (`planner.py`), the run triage job (`triage.py`) and the requirements analyst job (`analyst.py`) |
| `aifp/workspace/` | Git workspaces (08 §A15): `WorkspaceService` (repository, run branches, attempt worktrees, commits, merges, tags), the path policy and lease globs (`paths.py`), and bounded file operations with `fs.apply_patch` (`files.py`), structured diffs parsed from `git diff` text (`patches.py`), and the `.ai-factory/` projection renderer (`projection.py`) |
| `aifp/sandbox/` | Where commands run (08 Part C): the `SandboxClient` interface and the development-only local backend (`client.py`), the hardened sandbox-runner client (`runner.py`), the execution evidence (`service.py`), and the agent command policy (`policy.py`) |
| `aifp/adapters/` | Technology adapters (08 Part E): the protocol and the JUnit parser (`base.py`), and the FastAPI adapter (`fastapi.py`) |
| `aifp/gates/` | The gate runner (08 Part B): evidence-only gate results v2, test runs and test results (`runner.py`) |
| `aifp/tools/` | Agent tools (04 §8): tool definitions (`specs.py`), the `ToolGateway` enforcement pipeline (`gateway.py`), project-memory tools (`context_tools.py`), symbol lookup (`code_tools.py`) and the isolated-only `exec.*` tools (`exec_tools.py`) |
| `aifp/indexing/` | The code index (14 §7): Python and TS/JS symbol extractors (`extract.py`, `pysymbols.py`, `scripts.py`), import resolution and dependency edges (`graph.py`), incremental index updates and the `index_codebase` job (`index.py`, `jobs.py`), and lookups with the worktree overlay (`lookup.py`, `related.py`) |
| `aifp/orchestrator/` | The orchestration engine (08 Part A): debug-task grants from gate evidence and the import graph (`grants.py`), run and task state machines (`states.py`), plan validation and critical paths (`plan.py`), the pure scheduler (`scheduler.py`), glob leases (`globs.py`), error fingerprints (`fingerprint.py`), run and task operations (`service.py`), the orchestrator tick (`tick.py`), checkpoints and self-correction with the `gate_run` job (`checkpoints.py`), change-request and merge-conflict follow-up tasks (`followups.py`), triage triggers and re-plan diffs (`replan.py`), the recovery of work whose job died (`recovery.py`), human questions (`questions.py`), approvals (`approvals.py`), budget refusals and used-up budgets during a run (`budgets.py`), the run's model-call limit and each agent role's tokens per run (`guards.py`), the task total across attempts (`tasktime.py`), the inputs and writing of the `.ai-factory/` projection (`projection.py`) and the `run_orchestrate` job (`jobs.py`) |
| `aifp/manage.py` | Operator commands, as `aifp_system`: `python -m aifp.manage seed` (registry and routing seed, idempotent) and `platform-admin <email> [--revoke]`, both audited |
| `aifp/main_worker.py` | Worker entrypoint: `python -m aifp.main_worker` (`healthcheck` for containers). Registers `credential_test` when `AIFP_MASTER_KEY` is set; `ingest_document` waits for P4. Disables core dumps at startup |
| `aifp/api/` | HTTP layer: request-ID middleware, problem mapping, auth/CSRF/Origin dependencies, ETags, routers under `api/v1/` |
| `migrations/` | Alembic (async), with SQL written by hand to match 05. `sql.py` holds the shared RLS helpers |

**Tenancy.** Every request transaction runs in `core.db.tenant_transaction`, which sets `app.user_id` and `app.org_id` transaction-locally. Requests authenticate with the session cookie or a personal API token (`Authorization: Bearer aifp_pat_…`, 13 §1.2). A token's grant is attached to the request's DB session, so `org_role`, project access and audit apply its organization binding and scope cap without each route passing it along. Every table with `organization_id` has forced RLS (05 §2), verified by `tests/integration/test_tenancy.py`. Unknown or inaccessible resources answer 404; visible ones with an insufficient role answer 403.

**Import rules** (import-linter, `pyproject.toml`): `main_api`/`main_worker` → `api` → `documents`/`llm` → `projects` → `iam` → `events`/`jobs` → `core`. Domains, the worker and `core` never import FastAPI or Starlette.

**Sealed secrets.** `aifp_app` has no SELECT on `ciphertext`/`nonce`/`wrapped_dek` (05 §1.1), so `provider_credentials` is a Core table read through `CREDENTIAL_READABLE`; never map it as an ORM entity or `SELECT *` it. The api gets only `AIFP_MASTER_PUBLIC_KEY`; the worker gets `AIFP_MASTER_KEY`.

**Tests** are marked by directory (`tests/unit` → `unit`, `tests/integration` → `integration`). Integration tests skip without database URLs; CI sets `AIFP_REQUIRE_INTEGRATION=1` to turn that skip into a failure. Coverage traces greenlets (`concurrency = ["greenlet", "thread"]`), which SQLAlchemy's async layer needs.
