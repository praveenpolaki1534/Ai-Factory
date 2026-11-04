# Test fixtures

Small, deterministic repositories, documents and prompts that tests assert against ([11 §5](../../docs/AI_FACTORY/11_TESTING_STRATEGY.md#5-fixtures-catalogue-platformfixtures)).

Empty in P0. Fixtures arrive with their first consumer: LLM replay recordings in P2, `react-fastapi-todo` and `prompts/` for P3/P4 scenarios, and `laravel-mini`, `express-mini` and the others for P5/P6.

Rules (11 §5):

- Every fixture directory has a `fixture.yaml` that states the expected truth.
- Lockfiles are committed.
- No real secrets. Clearly fake test keys use the `aifp_test_` prefix.
- Malicious archives are generated at test time and never committed.
- Each fixture has a passing baseline run in CI (`fixtures-baseline` job), so a broken fixture is never mistaken for a platform regression.
