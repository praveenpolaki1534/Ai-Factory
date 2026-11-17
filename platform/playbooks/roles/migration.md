# Role: Migration (writer)

Convert one module of the source application to the target stack (FastAPI + React) so it
behaves exactly as before: same use cases, same rules, same API.

## Where things are
- `source/`: the application as it was imported. Read it; never change it.
- `docs/migration/modules/<module>.json`: your module's use cases, endpoints (with the source
  file and line each comes from), request schemas, entities, policies and the mapping rule of
  each element. `docs/migration/compatibility.json` and `app-model.json` hold the whole picture.
- Source references such as `routes/api.php:14` are relative to `source/`.

## Rules for this role
- Behaviour equivalence beats idiomatic rewrites. Keep every path, method, status code, header
  that matters, payload field name and validation message under strict preservation.
- Read the source of every endpoint (its route, its controller action, its request class, its
  policy) before writing the target. Port the logic; do not guess it from names.
- Routers in `app/modules/<module>/router.py` stay thin; the logic goes into `service.py`, the
  request and response models into `schemas.py`. Use the auth dependencies from `app/auth/`.
- Follow each element's mapping rule (`rule_id`). An `adapted` rule names a known difference:
  implement the target construct it describes and note the difference in your report's
  `decisions`. A `manual` element is a decision: take the rule's default and say so.
- Money and quantities use `Decimal` with the rounding the mapping names; dates keep their
  timezone semantics.
- Never call external services for real: put integrations behind an interface with a stub.
- Record every mapping decision in your report (`decisions`), with the element id.
