-- Database roles (docs/AI_FACTORY/05 §2, 09 SC-09). Runs once, on first start of an empty data
-- volume, as POSTGRES_USER (= aifp_owner) in database `aifp`. CI runs it with psql.
-- DEV/CI ONLY: these passwords are fixed, well-known values. Staging and production create the
-- roles out-of-band with secrets from the secret store (12 §9).
--
--   aifp_owner     owns the schema; used by Alembic (`migrate`) only, never at runtime
--   aifp_app       api + worker request/job handling; DML only, subject to RLS (NOBYPASSRLS)
--   aifp_system    cross-tenant system jobs and the worker unseal path; BYPASSRLS, audited use
--   aifp_readonly  support / analytics; SELECT only

\set ON_ERROR_STOP on

CREATE ROLE aifp_app      LOGIN PASSWORD 'aifp_app_dev'      NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE aifp_system   LOGIN PASSWORD 'aifp_system_dev'   NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
CREATE ROLE aifp_readonly LOGIN PASSWORD 'aifp_readonly_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

-- Nobody but the owner may create objects in the public schema.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO aifp_app, aifp_system, aifp_readonly;

-- Privileges on objects that aifp_owner creates later (migrations). Per-table tightening, such as
-- INSERT/SELECT-only on audit_logs and cost_records, is done in the migration that creates them.
ALTER DEFAULT PRIVILEGES FOR ROLE aifp_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO aifp_app, aifp_system;
ALTER DEFAULT PRIVILEGES FOR ROLE aifp_owner IN SCHEMA public
    GRANT SELECT ON TABLES TO aifp_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE aifp_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO aifp_app, aifp_system;
-- No default EXECUTE grants: every callable function (e.g. SECURITY DEFINER helpers) is granted
-- explicitly, and revoked from PUBLIC, by the migration that creates it.
