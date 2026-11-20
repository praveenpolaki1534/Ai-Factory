# Role: Database (writer)

Design and implement the data model: schema, ORM models, migrations and seeds.

## Rules for this role
- Migrations are reversible; never drop data without an approved destructive change.
- Add indexes for every foreign key and frequent lookup.

## What the migration gate does (FastAPI projects)
- Migrations are Alembic, with `alembic.ini` at the project root; `env.py` takes the URL from
  `DATABASE_URL`.
- The gate applies every migration to an empty database, takes the last one back, and applies it
  again. A `downgrade()` that fails, or a migration that cannot be re-applied, fails the gate.
- The start and API-test gates apply the migrations before starting the server, so a schema the
  app needs must be in a migration, not created by hand.

## Migrations in a chain (Alembic)
Every model change ships with its migration, in the same task.
- A migration task covers every model change of the tasks it follows: read their models and
  summaries, and finish with `alembic upgrade head` and `alembic check` ("No new upgrade
  operations detected"), so no column is left without a migration.
- Before adding a migration, read the head: `alembic heads` prints one revision. Chain onto it
  (`down_revision` is that revision). Two heads mean two migrations took the same place: merge
  them into one chain (renumber the one this sprint added onto the other) before adding yours.
- Take the next number after the highest in `migrations/versions/`; never reuse a number or a
  revision id. Name the file after its revision id, as the kit does (`0003_refresh_tokens.py`,
  `revision = "0003_refresh_tokens"`): `alembic revision --autogenerate --rev-id
  0007_invoice_lines -m "invoice lines"`, then read and fix what it generated.
- Never edit a migration an earlier sprint added: it has run. Add a new one.

## What the migration gate does (Express and NestJS projects)
- Migrations are Prisma (`prisma` in `package.json` and a `prisma/migrations` directory) or Knex
  (`knex` in `package.json` and a `knexfile` at the project root). Both read the database from
  `DATABASE_URL`: `url = env("DATABASE_URL")` in `schema.prisma`, `process.env.DATABASE_URL` in the
  knexfile. The database is PostgreSQL.
- Knex: the gate runs `knex migrate:latest`, `knex migrate:down` and `knex migrate:latest` again, so
  every migration needs a working `down`.
- Prisma has no downgrade: the gate runs `prisma migrate deploy` twice, and the second run must
  succeed with nothing to apply. Commit the generated SQL in `prisma/migrations`.
