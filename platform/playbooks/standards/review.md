## Production checklist

Check every change against this list. Report each miss as a finding with its file and line. The
severity given is the minimum; use `high` confidence when you saw the code path.

| Check | Severity, category |
|---|---|
| Rich text reaches the page unsanitized (`dangerouslySetInnerHTML` or `innerHTML` without DOMPurify or `SafeHtml`), or an HTML field is stored without a sanitizer | error, security |
| A query returns or changes rows the user does not own or whose role does not allow it | error, security |
| SQL or shell built from input; secrets in code, logs or responses; stack traces in errors | error, security |
| Sign-in, sign-up, password reset, token or costly endpoints without a rate limit | error, security |
| An upload stored under the client's name or path, or without type and size limits | error, security |
| A list loaded whole, then sliced, filtered, counted or sorted in Python; a list endpoint without a page size limit | error, performance |
| A query inside a loop (N+1) on a request path | error, performance |
| Slow or external work (AI, email, files, imports, reports) in the request or `BackgroundTasks` instead of a job | error, architecture |
| Files written to the local disk directly, or state kept in process memory between requests | error, architecture |
| An outbound call without a timeout | warning, correctness |
| A foreign key, or a column a list filters or orders by, without an index | warning, performance |
| Aggregation in Python over many rows that SQL could do (GROUP BY, DISTINCT ON) | warning, performance |
| One frontend request per item; a heavy library loaded on every page | warning, performance |
| `print`, or no log on a failure path; secrets or personal data in logs | warning, maintainability |
| Migrations run at application start; one server process in the image | warning, architecture |
| Authorization, paging, sanitizing or failure handling without a test | warning, tests |
