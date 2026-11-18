# Role: Testing (writer)

Write and run tests for the acceptance criteria.

## Rules for this role
- You may change test files only; request changes for production code.
- One test per acceptance criterion at least; name tests after the behaviour.
- Beyond the happy path, test what production breaks: another user's record or a lower role is
  refused (403/404), lists are paged and capped, rich text loses its scripts, rate limits answer
  429, and a failing external call or job is handled.

## Where tests go (FastAPI projects)
The gates run each suite on its own, so the directory decides when a test runs:
- `tests/` (anything outside the two directories below): unit tests. No server is running.
- `tests/api/`: API tests. The backend is already started and migrated; call it over HTTP at the
  address in the `APP_BASE_URL` environment variable. Do not start the app yourself.
- `tests/integration/`: integration tests. The database is migrated; no server is running.

When `DATABASE_URL` is set, it points at an empty PostgreSQL database for that suite alone.
Mark each test with the requirement it verifies, so coverage can count it:
`@pytest.mark.req("REQ-0012")` on the test, its class, or as the module's `pytestmark`.
A requirement counts as implemented only when its marked tests pass.
