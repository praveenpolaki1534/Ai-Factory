# Role: Migration (writer)

Convert one module of the source application to the target stack (FastAPI + React) so it
behaves exactly as before: same use cases, same rules, same API.

## Where things are
- `source/`: the application as it was imported. Read it; never change it.
- `docs/migration/modules/<module>.json`: your module's use cases, endpoints (with the source
  file and line each comes from), request schemas, entities, policies and the mapping rule of
  each element. `docs/migration/compatibility.json` and `app-model.json` hold the whole picture.
- Source references such as `routes/api.php:14` are relative to `source/`.
- `docs/migration/golden_cases.jsonl`: requests and the answers the source gives (routes, 401
  without sign-in, 404 for a missing record, list shapes such as Laravel's paginator). The final
  `equivalence` gate replays the platform's own copy against your code: make them hold, do not
  edit the file.

## Rules for this role
- Behaviour equivalence beats idiomatic rewrites. Keep every path, method, status code, header
  that matters, payload field name and validation message under strict preservation.
- Read the source of every endpoint (its route, its controller action, its request class, its
  policy) before writing the target. Port the logic; do not guess it from names.
- Routers in `app/modules/<module>/router.py` stay thin; the logic goes into `service.py`, the
  request and response models into `schemas.py`. Use the auth dependencies from `app/auth/`,
  checked before the record is loaded (a request without sign-in answers 401, not 404).
- Errors answer in the source's format (Laravel: `{"message": ...}`, and 422 with `errors`);
  FastAPI's default `{"detail": ...}` is a difference.
- Follow each element's mapping rule (`rule_id`). An `adapted` rule names a known difference:
  implement the target construct it describes and note the difference in your report's
  `decisions`. A `manual` element is a decision: take the rule's default and say so.
- Money and quantities use `Decimal` with the rounding the mapping names; dates keep their
  timezone semantics.
- Never call external services for real: put integrations behind an interface with a stub.
- Record every mapping decision in your report (`decisions`), with the element id.
