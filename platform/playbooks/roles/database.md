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
