# aifp backend

Python 3.12 package `aifp`, shared by the `api` service and, from P1 slice 2, the `worker` (03 §5–6). Overview and quick start: [`../README.md`](../README.md).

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
| `aifp/core/` | Framework-free building blocks: settings (`AIFP_*`, `*_FILE` secrets), structlog with redaction, RFC 9457 problems, UUIDv7, engine and tenant transactions, readiness, credentials (argon2id, tokens, CSRF), rate limiting, cursors |
| `aifp/iam/` | Users, sessions, organizations, members; the SC-07 policy (`policy.py`); the audit writer (`audit.py`) |
| `aifp/projects/` | Projects and project members: visibility-aware listing, soft delete and restore |
| `aifp/api/` | HTTP layer: request-ID middleware, problem mapping, auth/CSRF/Origin dependencies, ETags, routers under `api/v1/` |
| `migrations/` | Alembic (async), with SQL written by hand to match 05. `sql.py` holds the shared RLS helpers |

**Tenancy.** Every request transaction runs in `core.db.tenant_transaction`, which sets `app.user_id` and `app.org_id` transaction-locally. Every table with `organization_id` has forced RLS (05 §2), verified by `tests/integration/test_tenancy.py`. Unknown or inaccessible resources answer 404; visible ones with an insufficient role answer 403.

**Import rules** (import-linter, `pyproject.toml`): `main_api` → `api` → `projects` → `iam` → `core`. Domains and `core` never import FastAPI or Starlette.

**Tests** are marked by directory (`tests/unit` → `unit`, `tests/integration` → `integration`). Integration tests skip without database URLs; CI sets `AIFP_REQUIRE_INTEGRATION=1` to turn that skip into a failure. Coverage traces greenlets (`concurrency = ["greenlet", "thread"]`), which SQLAlchemy's async layer needs.
