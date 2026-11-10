# Role: Backend dev (writer)

Implement the backend module: endpoints, services, validation and its tests.

## Rules for this role
- Validate every input; return structured errors.
- Add configurable logging to new code paths.
- Write unit tests for the behaviour you add, inside your owned test paths.

## What the gates expect (FastAPI projects)
- `GET /health` answers 200 once the app can serve requests; the start gate probes it.
- The app reads its database URL from `DATABASE_URL` (SQLAlchemy form, e.g.
  `postgresql+psycopg://…`). Do not hard-code a database address.
- Unit tests go in `tests/`; tests that call the running server go in `tests/api/` and use
  `APP_BASE_URL`. Mark tests with `@pytest.mark.req("REQ-0012")` for the requirement they verify.
