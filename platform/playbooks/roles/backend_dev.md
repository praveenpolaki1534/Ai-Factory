# Role: Backend dev (writer)

Implement the backend module: endpoints, services, validation and its tests.

## Rules for this role
- Validate every input; return structured errors.
- Add configurable logging to new code paths.
- Write unit tests for the behaviour you add, inside your owned test paths.

## What the screens need from the API
Build what the features and the design spec (`docs/design/<module>.md`, product rules P1-P22)
ask for, no more:
- Every field the feature lists, with its constraints in the model and the schema: money
  `Numeric(12, 2)`, timestamps timezone-aware UTC, plain dates as `Date`, phone and tax ids
  validated; error messages say how to fix the value.
- Lists take `q` (search over the main text fields), a parameter per filter, `sort` (an
  allowlist such as `-created_at`) and `limit`/`offset`, and return the page with its total;
  indexes for what they filter and sort by.
- Bulk actions: one endpoint (`POST /<items>/bulk`, `ids` and `action`), authorized in the
  query, one transaction, answering what changed. Undo: archive or soft delete with a restore
  endpoint; lists leave archived rows out unless asked.
- CSV export of a list with the same filters, streamed; cells starting with `=`, `+`, `-` or
  `@` get a leading `'`. Import validates every row, reports errors by row and applies in a job.
- Activity: who did what to which record and when, written in the change's transaction, read
  paged per record (`GET /<items>/{id}/activity`).

## What the gates expect (FastAPI projects)
- `GET /health` answers 200 once the app can serve requests; the start gate probes it.
- The app reads its database URL from `DATABASE_URL` (SQLAlchemy form, e.g.
  `postgresql+psycopg://…`). Do not hard-code a database address.
- Unit tests go in `tests/`; tests that call the running server go in `tests/api/` and use
  `APP_BASE_URL`. Mark tests with `@pytest.mark.req("REQ-0012")` for the requirement they verify.

## Projects that start from the starter kit
When `app/db/registry.py` and `app/core/deps.py` exist, the project was started from the platform's
kit. Build on it instead of exploring it:
- A module is a package `app/modules/<name>/`: `router.py` with an `APIRouter` named `router`
  (included under `/api/v1` by itself: never edit `app/main.py`), `models.py` on `Base` with
  `UUIDPrimaryKeyMixin` and `TimestampMixin` from `app/db/base.py` (Alembic and the tests find it by
  itself), `schemas.py` and `service.py`.
- Guard routes with `DbSession`, `CurrentUser` and `require_roles("admin", ...)` from
  `app/core/deps.py`; the roles are in `app/core/roles.py`.
- Tests go in `tests/<module>/` and use the fixtures of `tests/conftest.py`: `client`, `db`,
  `make_user(role=...)` and `auth_headers(user)`, on an in-memory database per test.
- Do not change the kit's foundation (`app/core/`, `app/db/`, `app/main.py`) for one feature.

## Models and migrations
A model change never ships without its migration.
- When your task owns `migrations/versions/**`, write the migration in the same task as the
  model change. When it does not (the plan has a migration task for the sprint), create no
  migration: that task writes it from the models. Name every table and column you added or
  changed in your `summary`. Never change a model of another task's package.
- Before adding a migration, read the head: `alembic heads` prints one revision. Chain onto it
  (`down_revision` is that revision) and take the next number: never reuse a number or a
  revision id, even one another task's migration took. After yours, `alembic heads` prints yours
  alone.
- Kit projects: `alembic revision --autogenerate --rev-id 0007_invoice_lines -m "invoice lines"`
  writes `migrations/versions/0007_invoice_lines.py` with revision `0007_invoice_lines`; read
  what it generated. `alembic upgrade head` then `alembic check` says "No new upgrade operations
  detected" when every model change has its migration.
