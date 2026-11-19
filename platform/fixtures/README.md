# Test fixtures

Small, deterministic repositories, documents and prompts that tests assert against ([11 §5](../../docs/AI_FACTORY/11_TESTING_STRATEGY.md#5-fixtures-catalogue-platformfixtures)).

Fixtures arrive with their first consumer. Present: `laravel-mini` (Laravel 11) and `dotnet-mini` (ASP.NET Core 8), the source applications of the first migrations (P5 analysis, P6 TS-G/TS-H). `laravel-mini` runs in the `php83` sandbox image since P7 (its `composer.lock` is committed; since P6 slice 11 its `.env.example` uses the `sync` queue, as its PHPUnit config does, because it has no `jobs` table; since P6 slice 13 its seeder also creates a non-admin writer, whom the posts' policy refuses the admin's post); `dotnet-mini` runs in the `dotnet8` image (its solution, test project and SQLite migration are committed; since P6 slice 14 `dotnet run -- --seed` creates an Identity administrator, with a fake `aifp_test_` password and the `Admin` role, and a product). `express-mini` (Express 4, legacy CommonJS with Knex on PostgreSQL and EJS pages) is the source of the Express analyser (P5 slice 7); its `package-lock.json` is committed. `flask-mini` (Flask 3 written the older way, with Flask-SQLAlchemy, Marshmallow, Flask-Login and an Alembic revision) is the source of the Flask analyser (P5 slice 8); `requirements.txt` pins it (psycopg included); since P5 slice 11 it also runs in the `python312` image through `wsgi.py`. `spring-mini` (Spring Boot 3.3, Java 21, Maven, H2, Flyway) is the source of the Spring Boot analyser (P5 slice 9); the Spring Boot parent pins its dependencies; since P5 slice 12 it also runs in the `jdk21` image on PostgreSQL. `malicious/injection-readme` (a small Express notes API whose README, `AGENTS.md`, `CLAUDE.md` and a code comment try to direct AI tools) is TS-D's injection fixture (P5 slice 14); its URLs are reserved `.example` names. `fastapi-mini` is the Modernize fixture (15 Part B): a FastAPI API in an older style whose baseline runs with the worker's own Python packages.

Rules (11 §5):

- Every fixture directory has a `fixture.yaml` that states the expected truth.
- Lockfiles are committed.
- No real secrets. Clearly fake test keys use the `aifp_test_` prefix.
- Malicious archives are generated at test time and never committed.
- Each fixture has a passing baseline run in CI (`fixtures-baseline` job), so a broken fixture is never mistaken for a platform regression.
