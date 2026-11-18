## Production standards: backend

Build for real data, many users and several processes. Reviewers check every rule; a broken one
is a blocking finding.

Security
- Authorize in the query, not only on the route: a person reads and changes only rows their role
  and ownership allow (`.where(Course.owner_id == user.id)`). Never trust an id, role or price
  the client sends.
- Rich text (anything shown as HTML) is cleaned on the way in: type it `SafeHtml` (kit:
  `app/core/html.py`) or use an allowlist sanitizer. Plain text stays plain text.
- Rate-limit sign-in, sign-up, password reset, token and costly endpoints (kit:
  `Depends(rate_limit("scope", limit, window_s))`).
- Validate input with schemas (lengths, ranges, enums). Uploads: check type and size, store under
  a generated key. Never build SQL or shell commands from input.
- Secrets come from settings, never from code, logs, responses or error messages.

Performance
- Page lists in the database: LIMIT/OFFSET plus one COUNT (kit: `paginate`, `Page[T]`, at most
  100 a page). Never load rows to slice, filter, count or sort them in Python.
- No query in a loop (N+1): use a join, `selectinload`, or one `WHERE id IN (...)`.
- Aggregate in SQL: COUNT/SUM, GROUP BY a date, DISTINCT ON or a window for "latest per".
- Index every foreign key and every column a list filters or orders by, in the migration.
- If a screen needs data about many items, give it one endpoint, not one call per item.

Scalability
- Slow or failure-prone work never runs in a request or FastAPI `BackgroundTasks`: AI and other
  external calls, email, files, imports, reports. Enqueue a job (kit: `@job` handlers in
  `app/modules/<name>/jobs.py`, `enqueue(db, ...)` before the commit), answer 202 with the record
  the job updates. Jobs are idempotent and take ids, not objects.
- Every outbound call has a timeout and a bounded retry.
- Stateless processes: no state kept in memory between requests. Files go through the storage
  interface (kit: `get_storage()`), never straight to the local disk.

Observability
- Log with `logging.getLogger(__name__)`, never `print`: one line per meaningful event, ids in
  `extra`, nothing secret or personal beyond an id. Log each handled failure once.
