# 05 — Database Design

> **Status:** Approved baseline for Phase 1–3 · **Owner:** Backend Lead · **Last updated:** 2026-11-03 (reconciled with 04, 06, 07, 08, 09, 14, 15)
> **Authoritative** for table names, columns, constraints and indexes. Entity names and enum values come from [03 §7](03_SYSTEM_ARCHITECTURE.md#7-canonical-domain-vocabulary-contract). Behavioural semantics are owned elsewhere and cited per table: orchestration (08), agents (04), routing and pricing (06), budgets and ledger (07), security controls (09), memory and index (14), migration (15). Other documents refer to tables by name and never redefine columns.

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Engine | PostgreSQL 16 with extensions `citext`, `pg_trgm`, `vector` (pgvector ≥ 0.8). One database `aifp`. One schema `public` for v1. |
| Naming | `snake_case`, plural table names, singular column names. FK columns are `<entity>_id`. Index names are `ix_<table>__<cols>`, unique `ux_…`, check `ck_…`. |
| Primary keys | `id uuid` holding **UUIDv7**, generated in the application (`uuid6` / `uuid_utils`). UUIDv7 is time-ordered, so `ORDER BY id` approximates creation order and keyset pagination can use `id` alone. Exceptions: high-volume append-only tables use `bigint GENERATED ALWAYS AS IDENTITY` (`run_events`, `agent_messages`, `test_results`, `code_edges`, `audit_logs`, `jobs`). Pure join tables use composite PKs. Public string refs embed the id with a prefix where documents quote them (`exec_<uuid>` → `sandbox_execs.id`, `artifact:<uuid>` → `task_artifacts.id`). |
| Timestamps | `timestamptz`, UTC, set by the DB: `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz NOT NULL DEFAULT now()` maintained by the trigger `set_updated_at()`. |
| Soft delete | `deleted_at timestamptz NULL` **only** on `organizations`, `users`, `projects`, `project_sources`, `project_documents`. Every other table is hard-deleted by the purge job (§11) or by cascade. Secret material is never soft-deleted (09 SC-17). Partial unique indexes include `WHERE deleted_at IS NULL`. |
| Enums | `text` + `CHECK (col IN (…))` with the canonical values from 03 §7.2 or the owning document. **Why not PG `ENUM`:** `ALTER TYPE … ADD VALUE` cannot run inside a transaction block on older versions, and values cannot be removed or renamed without recreating the type. `CHECK` constraints can be swapped with `ADD CONSTRAINT … NOT VALID` + `VALIDATE CONSTRAINT` without long locks. They map cleanly to Python `StrEnum`. The single source of truth is `aifp/core/enums.py`. The CI test `test_enum_checks_match_python` compares every `ck_*` constraint with the Python enum. Fast-moving registries (`jobs.job_type`) are validated in code instead (§4.9). |
| Money | `numeric(14,6)` in USD for ledger amounts; `numeric(12,6)` for per-MTok prices. Never `float`. The API serialises money as decimal strings. |
| Tokens | `bigint` for counters and aggregates, `integer` for a single call. |
| JSON | `jsonb` for flexible payloads. Every `jsonb` column has a documented shape (Pydantic model named in the column comment, e.g. `-- shape: RunPlan`). No business-critical filter may depend only on un-indexed jsonb keys. |
| Text search | `tsvector GENERATED ALWAYS AS (…) STORED` + GIN index. Config `simple` for code and identifiers, `english` for prose. |
| Large content | Payloads > 64 KiB (logs, full prompts, reports, archives) live in the object store (ADR-014). The row keeps `object_key` + `sha256` + `size_bytes`. |
| Sealed secrets | Columns of every sealed value follow 09 SC-14 exactly: `ciphertext`, `nonce`, `wrapped_dek`, `kek_id`, `fingerprint`. AES-256-GCM payload with a per-record DEK; DEK wrapped with RSA-3072 OAEP-SHA256; AAD = `"{organization_id}|{table}|{record_id}|{purpose}"`. `api` seals with the public key; only `worker` unseals. |

### 1.1 Shorthand used in the DDL below

To keep the DDL readable, four markers expand to fixed column sets. They are implemented as SQLAlchemy mixins (`TenantProjectMixin`, `TenantOrgMixin`, `TimestampsMixin`, `SealedMixin`), and Alembic autogenerate emits the full SQL.

```sql
-- TENANT(org)      expands to:
organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE

-- TENANT(project)  expands to:
organization_id uuid NOT NULL,
project_id      uuid NOT NULL,
FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id) ON DELETE CASCADE
--   The composite FK guarantees a child row can never point to a project of another organization.

-- TIMESTAMPS       expands to:
created_at timestamptz NOT NULL DEFAULT now(),
updated_at timestamptz NOT NULL DEFAULT now()
--   plus: CREATE TRIGGER trg_<table>_updated BEFORE UPDATE ON <table> FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- SEALED(<prefix>)  expands to (09 SC-14):
<prefix>ciphertext  bytea   NOT NULL,      -- AES-256-GCM(secret, DEK)
<prefix>nonce       bytea   NOT NULL,      -- 96-bit
<prefix>wrapped_dek bytea   NOT NULL,      -- RSA-3072-OAEP-SHA256(DEK, KEK public key)
<prefix>kek_id      integer NOT NULL,      -- KEK generation; re-wrap job targets old ids (SC-17)
<prefix>fingerprint text    NOT NULL       -- 'last4 + sha256 prefix', display only
--   aifp_app has NO SELECT privilege on <prefix>ciphertext / <prefix>nonce / <prefix>wrapped_dek (column grants);
--   only the worker's unseal path (aifp_system) reads them.
```

```sql
CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;
```

## 2. Tenancy and isolation

**Layer 1 — application scoping (primary).** Every repository method takes an `AuthContext(org_id, user_id, project_roles)`. Queries always filter by `organization_id` and, for project resources, by `project_id`. Project-level permission (maintainer/editor/viewer) is enforced in the policy layer `aifp/iam/policy.py` (see [13 §1.3](13_API_SPECIFICATION.md#13-authorisation-model) and 09), not in SQL.

**Layer 2 — PostgreSQL Row-Level Security (defence in depth).** Every table that has `organization_id` has RLS **enabled and forced**. The CI test `test_rls_enabled_on_all_tenant_tables` fails if a tenant table lacks a policy.

Database roles:

| Role | Used by | RLS |
|---|---|---|
| `aifp_owner` | Alembic migrations only | Owns tables (bypasses RLS as owner; never used at runtime) |
| `aifp_app` | `api`, `worker` request/job handling | **Subject to RLS**; no SELECT on sealed columns |
| `aifp_system` | Cross-tenant system jobs (job claiming, reaper, partition maintenance, usage rollups, purge) and the worker's unseal path | `BYPASSRLS`; separate small connection pool; every use is code-reviewed and audit-logged |

```sql
-- Example policy (repeated for every tenant table by a migration helper)
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE projects FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON projects
  USING      (organization_id = current_setting('app.org_id', true)::uuid)
  WITH CHECK (organization_id = current_setting('app.org_id', true)::uuid);
-- current_setting(..., true) returns NULL when unset → predicate is NULL → zero rows (fail closed).

-- Platform-level registry rows (organization_id IS NULL) are readable by every tenant:
CREATE POLICY platform_rows_read ON model_configurations FOR SELECT
  USING (organization_id IS NULL OR organization_id = current_setting('app.org_id', true)::uuid);
```

Session setup (SQLAlchemy `after_begin` event on every `aifp_app` transaction):

```sql
SELECT set_config('app.org_id', :org_id, true);      -- true = transaction-local (SET LOCAL semantics)
SELECT set_config('app.user_id', :user_id, true);    -- used by audit triggers only
```

A worker processing a job for organization X opens a transaction, sets `app.org_id = X`, and can never read rows of organization Y, even with a query bug.

**Implementation rules (verified by integration tests since P1):**
- **Policies read `NULLIF(current_setting('app.org_id', true), '')::uuid`**, not a bare cast. Once a session has used `set_config(…, true)`, the setting reads back as `''` (not NULL) in later transactions on that pooled connection, and `''::uuid` raises an error. With `NULLIF` the predicate stays NULL and fails closed. Helpers live in `platform/backend/migrations/sql.py`.
- **Project → organization resolution.** Project-scoped routes derive the org from the project (13 §1.4), but RLS hides the project until `app.org_id` is set. `aifp_project_org(project_id) RETURNS uuid` is a `SECURITY DEFINER` function owned by `aifp_system`. It returns only the owning organization id; the caller then sets `app.org_id`, checks membership and returns 404 to non-members (09 SC-08).
- **Own memberships.** `organization_members` has, besides `tenant_isolation`, a read-only policy `own_memberships_read USING (user_id = app.user_id)`, so `/auth/me` and `/orgs` can list a user's organizations before any org is selected. Writes stay org-scoped.
- **API token lookup.** `aifp_api_token_lookup(token_hash)` (SECURITY DEFINER, owned by `aifp_system`) finds a valid personal API token by its SHA-256 before the organization is known; the caller then sets `app.user_id`/`app.org_id` from the row. `api_tokens` also has `own_api_tokens_read`/`own_api_tokens_revoke` policies on `user_id = app.user_id` (§4.1).
- **Partition maintenance.** `aifp_ensure_run_event_partitions(months_ahead)` is a `SECURITY DEFINER` function owned by `aifp_owner` and executable only by `aifp_system`. It creates missing monthly `run_events` partitions with RLS forced and nothing else. The worker calls it at startup and every 6 hours under an advisory lock (§6).
- **Function grants are explicit.** The roles script grants no default `EXECUTE`. Each callable function is revoked from `PUBLIC` and granted to the intended role by the migration that creates it.
- **No `INSERT … RETURNING` where tenants cannot read the new row.** RETURNING requires the row to pass the table's SELECT policies. `audit_logs` rows with `organization_id IS NULL` (auth events) are insertable but intentionally unreadable, so the audit writer issues a plain INSERT. Tables that are **not** tenant-scoped are `users`, `user_sessions`, `user_tokens`, `jobs` (system), `agent_definitions` and `model_providers`/`model_configurations`/`routing_policies` rows with `organization_id IS NULL` (platform rows, read-only to tenants).

## 3. Entity-relationship overview

```mermaid
erDiagram
  organizations ||--o{ organization_members : has
  users ||--o{ organization_members : joins
  users ||--o{ user_sessions : has
  users ||--o{ api_tokens : owns
  organizations ||--o{ projects : owns
  projects ||--o{ project_members : grants
  projects ||--o{ project_sources : imports
  projects ||--o{ project_env_secrets : configures
  projects ||--o{ project_versions : checkpoints
  projects ||--o{ project_documents : references
  project_documents ||--o{ document_chunks : segments
  projects ||--o{ project_requirements : specifies
  project_requirements ||--o{ requirement_links : traces
  projects ||--o{ project_architectures : designs
  project_architectures ||--o{ project_modules : defines
  projects ||--o{ execution_runs : executes
  execution_runs ||--o{ execution_tasks : contains
  execution_tasks ||--o{ task_dependencies : depends
  execution_tasks ||--o{ agent_executions : attempts
  agent_executions ||--o{ agent_messages : logs
  agent_executions ||--o{ model_usage : calls
  agent_executions ||--o{ sandbox_execs : runs
  model_usage ||--o{ cost_records : prices
  execution_tasks ||--o{ task_artifacts : produces
  execution_runs ||--o{ quality_gate_results : gates
  execution_runs ||--o{ approvals : requests
  execution_tasks ||--o{ human_questions : asks
  execution_runs ||--o{ file_leases : locks
  projects ||--o{ run_events : streams
  projects ||--o{ project_memory : remembers
  projects ||--o{ codebase_indexes : indexes
  codebase_indexes ||--o{ code_files : lists
  code_files ||--o{ code_symbols : declares
  code_symbols ||--o{ code_edges : links
  projects ||--o{ embeddings : embeds
  model_providers ||--o{ provider_credentials : authenticates
  model_providers ||--o{ model_configurations : offers
  budgets ||--o{ cost_records : debits
  projects ||--o{ sandbox_environments : runs
  sandbox_environments ||--o{ sandbox_execs : executes
  sandbox_environments ||--o{ preview_sessions : exposes
  sandbox_execs ||--o{ test_runs : evidences
  test_runs ||--o{ test_results : contains
  projects ||--o{ migration_jobs : migrates
  migration_jobs ||--o{ migration_reports : reports
  projects ||--o{ export_jobs : exports
  projects ||--o{ deployment_jobs : deploys
```

## 4. Table definitions

### 4.1 Identity and tenancy [P1]

```sql
CREATE TABLE users (
  id                 uuid PRIMARY KEY,
  email              citext NOT NULL,
  display_name       text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
  password_hash      text NULL,                       -- argon2id PHC string; NULL for SSO-only users (Later)
  email_verified_at  timestamptz NULL,
  is_platform_admin  boolean NOT NULL DEFAULT false,
  failed_login_count integer NOT NULL DEFAULT 0,
  locked_until       timestamptz NULL,                -- brute-force lockout
  last_login_at      timestamptz NULL,
  default_organization_id uuid NULL,                  -- FK added after organizations exists
  settings           jsonb NOT NULL DEFAULT '{}',     -- shape: UserSettings {theme, timezone, editor}
  deleted_at         timestamptz NULL,
  TIMESTAMPS
);
CREATE UNIQUE INDEX ux_users__email ON users (email) WHERE deleted_at IS NULL;
```
Purpose: platform user accounts (not tenant-scoped).

```sql
CREATE TABLE organizations (
  id          uuid PRIMARY KEY,
  name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  slug        text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
  settings    jsonb NOT NULL DEFAULT '{}',  -- shape: OrgSettings {require_plan_approval, allowed_providers[], default_project_budget_usd,
                                            --   data_retention_days, sandbox_overrides, git_allowed_hosts[], external_side_effects_enabled}
  created_by  uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  deleted_at  timestamptz NULL,
  TIMESTAMPS
);
CREATE UNIQUE INDEX ux_organizations__slug ON organizations (slug) WHERE deleted_at IS NULL;
ALTER TABLE users ADD FOREIGN KEY (default_organization_id) REFERENCES organizations(id) ON DELETE SET NULL;
```
Purpose: tenant boundary. Every tenant row hangs off one organization.

```sql
CREATE TABLE organization_members (
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role            text NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
  invited_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  joined_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (organization_id, user_id)
);
CREATE INDEX ix_organization_members__user ON organization_members (user_id);
```
Purpose: org-level RBAC. The invariant "at least one owner per organization" is enforced in the service layer and by a deferred constraint trigger.

```sql
CREATE TABLE user_sessions (
  id            uuid PRIMARY KEY,
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash    bytea NOT NULL,              -- sha256(opaque 256-bit cookie value of __Host-aifp_session); raw value never stored
  ip            inet NULL,
  user_agent    text NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz NOT NULL DEFAULT now(),
  idle_expires_at     timestamptz NOT NULL,  -- now() + 12 h, sliding
  absolute_expires_at timestamptz NOT NULL,  -- created_at + 7 d
  revoked_at    timestamptz NULL
);
CREATE UNIQUE INDEX ux_user_sessions__token ON user_sessions (token_hash);
CREATE INDEX ix_user_sessions__user ON user_sessions (user_id) WHERE revoked_at IS NULL;
```
Purpose: server-side browser sessions (ADR-012). The CSRF token is `HMAC(server_secret, session.id)`, so no column is needed.

```sql
CREATE TABLE user_tokens (                     -- addition to 03 list: one-time tokens
  id          uuid PRIMARY KEY,
  user_id     uuid NULL REFERENCES users(id) ON DELETE CASCADE,  -- NULL for invites to not-yet-registered emails
  purpose     text NOT NULL CHECK (purpose IN ('email_verify','password_reset','org_invite')),
  token_hash  bytea NOT NULL,
  payload     jsonb NOT NULL DEFAULT '{}',     -- org_invite: {organization_id, role, email}
  expires_at  timestamptz NOT NULL,
  used_at     timestamptz NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_user_tokens__hash ON user_tokens (token_hash);
```
Purpose: email verification, password reset and organization invitations.

```sql
CREATE TABLE api_tokens (
  id            uuid PRIMARY KEY,
  TENANT(org),                                  -- a personal token is bound to one organization
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name          text NOT NULL,
  token_prefix  text NOT NULL,                  -- 'aifp_pat_' + first 6 chars, shown in UI
  token_hash    bytea NOT NULL,                 -- sha256 of full token
  scopes        text[] NOT NULL DEFAULT '{read}' CHECK (scopes <@ ARRAY['read','write','admin']),
  expires_at    timestamptz NOT NULL,           -- required, ≤ created_at + 90 days (09 SC-03)
  last_used_at  timestamptz NULL,
  last_used_ip  inet NULL,
  revoked_at    timestamptz NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_api_tokens__hash ON api_tokens (token_hash);
CREATE INDEX ix_api_tokens__user ON api_tokens (user_id) WHERE revoked_at IS NULL;
```
Purpose: programmatic access (`Authorization: Bearer aifp_pat_…`). A token's effective rights are the intersection of its scopes and the user's roles.

Created in `0002`; completed in `0006` with these additions:
- `last_used_ip`; `expires_at` is required. CHECKs: `created_at < expires_at ≤ created_at + 90 days`, 1–3 scopes, `name` 1–120 characters, `token_prefix ~ '^aifp_pat_[A-Za-z0-9_-]{6}$'`.
- **Column grants.** `token_hash` is not readable by `aifp_app`/`aifp_readonly`. `aifp_app` may update only `revoked_at`, `last_used_at` and `last_used_ip`, and may not delete: an issued token's organization, user, scopes and expiry cannot change, and revoked rows stay for the audit trail.
- **RLS.** Besides `tenant_isolation`, `own_api_tokens_read` (SELECT) and `own_api_tokens_revoke` (UPDATE) match `user_id = app.user_id`, so account settings list and revoke a user's tokens across organizations.
- **Lookup.** Bearer authentication must find a token before its organization is known. `aifp_api_token_lookup(token_hash bytea)` (SECURITY DEFINER, owned by `aifp_system`, EXECUTE for `aifp_app` only) returns a token only if it is unrevoked, unexpired, its user and organization are not deleted, and the user is still a member.
- Removing an organization member revokes their tokens for that organization.

### 4.2 Projects [P1; env secrets P4; remembered Git credentials P5]

```sql
CREATE TABLE projects (
  id               uuid PRIMARY KEY,
  TENANT(org),
  name             text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  slug             text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
  description      text NULL,
  mode             text NOT NULL CHECK (mode IN ('build','modernize','migrate')),
  status           text NOT NULL DEFAULT 'created' CHECK (status IN ('created','analyzing','planning','architecture_ready',
                     'developing','integrating','testing','debugging','reviewing','completed','failed','paused')),
  paused_from_status text NULL,                 -- status to restore on resume (08 §A4)
  app_type         text NULL CHECK (app_type IN ('web_app','api_service','fullstack','admin_dashboard','static_site','cli_tool','other')),
  tech_stack       jsonb NOT NULL DEFAULT '{}', -- shape: TechStack {frontend{framework,language}, backend{framework,language}, database{engine}, infra[], recommended:boolean}
  source_stack     jsonb NULL,                  -- migrate/modernize: detected source TechStack
  target_stack     jsonb NULL,                  -- migrate: requested target TechStack
  ai_mode          text NOT NULL DEFAULT 'balanced' CHECK (ai_mode IN ('economy','balanced','quality')),   -- routing preference
  autonomy         text NOT NULL DEFAULT 'supervised' CHECK (autonomy IN ('autonomous','supervised')),    -- approval checkpoints on/off
  visibility       text NOT NULL DEFAULT 'private' CHECK (visibility IN ('private','organization')),
  settings         jsonb NOT NULL DEFAULT '{}', -- shape: ProjectSettings {require_plan_approval, gate_overrides{}, sandbox_overrides{}, preview{},
                                                --   budget_enforced: bool, max_llm_calls_per_run, max_tokens_per_task,
                                                --   max_tokens_per_agent_role{role: tokens}}  (07 §7.2)
  workspace_path   text NULL,                   -- WORKSPACE_ROOT/{org}/{project}/repo, set on first workspace init
  current_version_id uuid NULL,                 -- FK added after project_versions
  last_activity_at timestamptz NOT NULL DEFAULT now(),
  created_by       uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  deleted_at       timestamptz NULL,
  TIMESTAMPS,
  UNIQUE (organization_id, id)                  -- target of TENANT(project) composite FKs
);
CREATE UNIQUE INDEX ux_projects__org_slug ON projects (organization_id, slug) WHERE deleted_at IS NULL;
CREATE INDEX ix_projects__org_status ON projects (organization_id, status) WHERE deleted_at IS NULL;
CREATE INDEX ix_projects__org_activity ON projects (organization_id, last_activity_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX ix_projects__name_trgm ON projects USING gin (name gin_trgm_ops);
```
Purpose: the unit of work, isolation and billing. `status` is derived from run phases as specified in 08 §A4.

```sql
CREATE TABLE project_members (
  TENANT(project),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role       text NOT NULL CHECK (role IN ('maintainer','editor','viewer')),
  added_by   uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, user_id)
);
CREATE INDEX ix_project_members__user ON project_members (user_id);
```
Purpose: explicit project grants. Effective role rules are in 13 §1.3. The permission matrix is in 09.

```sql
CREATE TABLE project_sources (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  kind                text NOT NULL CHECK (kind IN ('git','zip','upload','generated')),
  provider            text NULL CHECK (provider IN ('github','gitlab','bitbucket','generic_git')),
  repo_url            text NULL,                -- validated https URL WITHOUT credentials (09 SC-29)
  requested_ref       text NULL,                -- branch / tag / sha the user asked for
  resolved_commit_sha char(40) NULL,
  history_fetched     boolean NOT NULL DEFAULT false,   -- false = shallow clone (default depth, 09 SC-30)
  auth_kind           text NOT NULL DEFAULT 'none' CHECK (auth_kind IN ('none','token_transient','token_remembered')),  -- 09 SC-31
  -- Remembered Git credential ("remember for re-sync", 09 SC-31) [P5]; all NULL unless auth_kind = 'token_remembered'
  credential_kind        text NULL CHECK (credential_kind IN ('pat','project_token','app_password')),
  credential_ciphertext  bytea NULL,
  credential_nonce       bytea NULL,
  credential_wrapped_dek bytea NULL,
  credential_kek_id      integer NULL,
  credential_fingerprint text NULL,
  credential_rotated_at  timestamptz NULL,
  object_key          text NULL,                -- ZIP original in object store
  size_bytes          bigint NULL,
  file_count          integer NULL,
  status              text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','importing','imported','failed','rejected')),
  error               jsonb NULL,               -- shape: ProblemDetail
  import_report       jsonb NOT NULL DEFAULT '{}', -- shape: ImportReport {submodules[], lfs_detected, out_of_tree_symlinks[], instruction_files[], size_mb}
  baseline_version_id uuid NULL,                -- project_versions row (kind 'baseline') for the immutable baseline commit
  imported_at         timestamptz NULL,
  created_by          uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  deleted_at          timestamptz NULL,
  TIMESTAMPS,
  CHECK ((auth_kind = 'token_remembered') =
         (credential_ciphertext IS NOT NULL AND credential_nonce IS NOT NULL AND credential_wrapped_dek IS NOT NULL
          AND credential_kek_id IS NOT NULL AND credential_fingerprint IS NOT NULL AND credential_kind IS NOT NULL))
);
CREATE INDEX ix_project_sources__project ON project_sources (project_id) WHERE deleted_at IS NULL;
```
Purpose: where existing code came from (Mode B/C). The imported tree becomes the baseline commit (ADR-008). A transient token is passed to the import sandbox through a tmpfs file and **never stored** (`token_transient`). The sealed credential columns use AAD purpose `git_credential` and the same column grants as `SEALED(...)`. Deleting a source **hard-clears** the credential columns immediately (no soft delete for secret material).

```sql
CREATE TABLE project_env_secrets (            -- addition to 03 list (09 SC-19) [P4]
  id            uuid PRIMARY KEY,
  TENANT(project),
  name          text NOT NULL CHECK (name ~ '^[A-Z_][A-Z0-9_]{0,127}$'),     -- env var name, e.g. 'STRIPE_SECRET_KEY'
  description   text NULL,
  inject_into   text[] NOT NULL DEFAULT '{task,gate,preview}'
                  CHECK (inject_into <@ ARRAY['task','gate','preview','analysis']),  -- sandbox kinds that receive it; never 'import'
  SEALED(),                                     -- ciphertext, nonce, wrapped_dek, kek_id, fingerprint; AAD purpose 'project_env_secret'
  created_by    uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  rotated_at    timestamptz NULL,
  last_used_at  timestamptz NULL,               -- last injection into a sandbox exec (updated at most hourly)
  TIMESTAMPS,
  UNIQUE (project_id, name)
);
```
Purpose: user-supplied app secrets for the generated project (e.g. a Stripe **test** key). `worker` unseals the value only when building the env of an exec in a sandbox whose kind is in `inject_into`. The value is redacted from logs and never placed in LLM context: agents see `NAME=«secret: set»`. It is never exported; only the name appears in `.env.example`. Only `sandbox_execs.env_keys` records that it was passed. The table is excluded from every export path and from `project_config` exports. Hashes of values are **not** stored; the export scanner computes them in `worker` at scan time (09 SC-44).

```sql
CREATE TABLE project_versions (
  id                uuid PRIMARY KEY,
  TENANT(project),
  version_no        integer NOT NULL,
  kind              text NOT NULL CHECK (kind IN ('baseline','integration','run_final','manual','pre_restore')),   -- 08 §A16
  git_ref           text NOT NULL,              -- tag: 'aif/baseline', 'aif/cp/<run_no>/<name>', 'aif/cp/<run_no>/final',
                                                --      'aif/cp/manual/<seq>', 'aif/cp/pre-restore/<seq>'
  commit_sha        char(40) NOT NULL,
  parent_version_id uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
  run_id            uuid NULL,                  -- FK added after execution_runs
  label             text NULL,
  description       text NULL,
  stats             jsonb NOT NULL DEFAULT '{}', -- shape: VersionStats {files_changed, insertions, deletions, files_total}
  gate_summary      jsonb NOT NULL DEFAULT '{}', -- {gate_type: status} of the gates run at this checkpoint (08 §A16)
  memory_snapshot   jsonb NOT NULL DEFAULT '{}', -- {"<kind>/<scope_key>": project_memory.id} in effect at this commit (14 §11)
  bundle_object_key text NULL,                  -- `git bundle` snapshot in object store (workspace backup, see §10)
  created_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, version_no),
  UNIQUE (project_id, git_ref)
);
CREATE INDEX ix_project_versions__project ON project_versions (project_id, version_no DESC);
CREATE UNIQUE INDEX ux_project_versions__baseline ON project_versions (project_id) WHERE kind = 'baseline';
ALTER TABLE projects ADD FOREIGN KEY (current_version_id) REFERENCES project_versions(id) ON DELETE SET NULL;
```
Purpose: restorable checkpoints. **Restore** never rewrites history (08 §A15.5). It first creates a `pre_restore` checkpoint of the current head, then a new commit on `main` whose tree equals the chosen version. That commit is recorded as a `manual` version labelled `restored from v<n>`.

```sql
CREATE TABLE project_documents (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  filename            text NOT NULL,           -- sanitised display name (no path components)
  extension           text NULL,
  declared_media_type text NULL,               -- from the client; never trusted
  media_type          text NOT NULL,           -- sniffed from magic bytes
  doc_kind            text NOT NULL DEFAULT 'other' CHECK (doc_kind IN ('prd','srs','brd','tech_spec','api_spec','db_schema',
                        'design','screenshot','diagram','reference','source_archive','other')),
  size_bytes          bigint NOT NULL,
  sha256              bytea NOT NULL,
  object_key          text NOT NULL,           -- immutable original
  status              text NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded','validating','extracting','indexing',
                        'ingested','failed','rejected')),
  error               jsonb NULL,
  page_count          integer NULL,
  char_count          integer NULL,
  token_count         integer NULL,
  language            text NULL,               -- BCP-47, detected
  metadata            jsonb NOT NULL DEFAULT '{}', -- shape: DocumentMetadata {title, version, author, doc_date, openapi_version, sheet_names[], origin: upload|prompt}
  injection_scan      jsonb NULL,              -- summary of chunk scans: {verdict: clean|warning|critical, findings_count, rules[]}
  quarantined_chunks  integer NOT NULL DEFAULT 0,
  duplicate_of_id     uuid NULL REFERENCES project_documents(id) ON DELETE SET NULL,
  supersedes_id       uuid NULL REFERENCES project_documents(id) ON DELETE SET NULL,   -- newer version of a document
  uploaded_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  ingested_at         timestamptz NULL,
  deleted_at          timestamptz NULL,
  TIMESTAMPS
);
CREATE INDEX ix_project_documents__project ON project_documents (project_id, created_at DESC) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX ux_project_documents__sha ON project_documents (project_id, sha256) WHERE deleted_at IS NULL;
```
Purpose: uploaded references. The original is never modified. A byte-identical re-upload is rejected as a duplicate (409).

```sql
CREATE TABLE document_chunks (
  id               uuid PRIMARY KEY,
  TENANT(project),
  document_id      uuid NOT NULL REFERENCES project_documents(id) ON DELETE CASCADE,
  ordinal          integer NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('text','heading','table','code','image','api_operation','schema_entity')),
  heading_path     text[] NOT NULL DEFAULT '{}',  -- ['3 Functional Requirements','3.2 Cart']
  page_from        integer NULL,
  page_to          integer NULL,
  content          text NOT NULL,                 -- AFTER secret redaction (09 SC-38); the original stays in the object store
  content_tokens   integer NOT NULL,
  content_sha256   bytea NOT NULL,
  metadata         jsonb NOT NULL DEFAULT '{}',   -- api_operation: {method, path, operation_id}; table: {rows, cols}
  -- Injection / secret scanning (09 SC-38) [scanning P3]
  scan_verdict     text NOT NULL DEFAULT 'clean' CHECK (scan_verdict IN ('clean','warning','critical')),
  scan_findings    jsonb NOT NULL DEFAULT '[]',   -- shape: ScanFinding[] {rule_id, severity, excerpt_offset, in_code_block}
  redactions_count integer NOT NULL DEFAULT 0,
  quarantined      boolean NOT NULL DEFAULT false, -- CRITICAL on an uploaded chunk → excluded from agent context
  released_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,   -- project:release_quarantine (audited)
  released_at      timestamptz NULL,
  release_note     text NULL,
  tsv              tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (document_id, ordinal),
  CHECK (NOT quarantined OR scan_verdict = 'critical'),
  CHECK ((released_at IS NULL) = (released_by IS NULL))
);
CREATE INDEX ix_document_chunks__tsv ON document_chunks USING gin (tsv);
CREATE INDEX ix_document_chunks__project_sha ON document_chunks (project_id, content_sha256);  -- cross-document duplicate detection
CREATE INDEX ix_document_chunks__quarantine ON document_chunks (project_id) WHERE quarantined AND released_at IS NULL;
```
Purpose: retrieval units for requirement extraction and `doc.read_chunk`. Retrieval and `doc.read_chunk` filter `NOT quarantined OR released_at IS NOT NULL`. Warning-level chunks are included with their `scan` attribute (09 SC-37/38).

### 4.3 Requirements and architecture [P3]

```sql
CREATE TABLE project_requirements (
  id                uuid PRIMARY KEY,
  TENANT(project),
  req_key           text NOT NULL,             -- project-local stable key, e.g. 'REQ-0012', 'US-0003', 'AC-0003.2'
  kind              text NOT NULL CHECK (kind IN ('functional','non_functional','constraint','user_story','acceptance_criterion')),
  parent_id         uuid NULL REFERENCES project_requirements(id) ON DELETE CASCADE,  -- AC → story → requirement
  title             text NOT NULL,
  description       text NOT NULL,
  priority          text NOT NULL DEFAULT 'should' CHECK (priority IN ('must','should','could','wont')),
  module_key        text NULL,                 -- links to project_modules.module_key once architecture exists
  req_status        text NOT NULL DEFAULT 'draft' CHECK (req_status IN ('draft','confirmed','conflicting','duplicate','rejected','superseded')),
  impl_status       text NOT NULL DEFAULT 'not_implemented' CHECK (impl_status IN ('implemented','partial','not_implemented','blocked','needs_human_input')),
  impl_evidence     jsonb NOT NULL DEFAULT '{}', -- shape: ImplEvidence {gate_result_ids[], test_ids[], commit_sha, note}
  source_refs       jsonb NOT NULL DEFAULT '[]', -- shape: SourceRef[] {document_id, chunk_id, page, quote}
  conflict_group_id uuid NULL,                 -- requirements in the same conflict share this id
  ambiguity_notes   text NULL,
  version           integer NOT NULL DEFAULT 1,
  created_by_agent_execution_id uuid NULL,     -- FK added after agent_executions
  TIMESTAMPS,
  UNIQUE (project_id, req_key)
);
CREATE INDEX ix_project_requirements__project_kind ON project_requirements (project_id, kind, impl_status);
CREATE INDEX ix_project_requirements__conflict ON project_requirements (conflict_group_id) WHERE conflict_group_id IS NOT NULL;
```
Purpose: the unified specification as rows. `impl_status` is set only by the final-validation computation in 08 §B4 (see §5.5).

```sql
CREATE TABLE requirement_links (
  id             uuid PRIMARY KEY,
  TENANT(project),
  requirement_id uuid NOT NULL REFERENCES project_requirements(id) ON DELETE CASCADE,
  relation       text NOT NULL CHECK (relation IN ('derived_from','implemented_by','verified_by','conflicts_with','duplicates',
                   'supersedes','depends_on')),     -- 14 §6.2
  target_kind    text NOT NULL CHECK (target_kind IN ('task','file','symbol','test','gate','endpoint','document_chunk','requirement')),
  target_id      uuid NULL,                     -- when the target is a row (task, symbol, chunk, requirement, gate result)
  target_ref     text NULL,                     -- when the target is a path or identifier ('backend/app/cart.py@<sha>', 'tests/test_cart.py::test_add')
  confidence     numeric(3,2) NULL CHECK (confidence BETWEEN 0 AND 1),
  created_by     text NOT NULL CHECK (created_by IN ('agent','user','system')),
  agent_execution_id uuid NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (target_id IS NOT NULL OR target_ref IS NOT NULL)
);
CREATE INDEX ix_requirement_links__req ON requirement_links (requirement_id, relation);
CREATE INDEX ix_requirement_links__target ON requirement_links (project_id, target_kind, target_ref);
```
Purpose: the requirement traceability matrix (document → requirement → task → file → test → gate).

**Implemented in `0015` (P4 slice 5).** Additions: `project_requirements.created_by` (`agent`/`user`/`system`), a key-format `CHECK` (`REQ-`, `US-`, `AC-` with digits, `AC-0003.2` for criteria), size and jsonb-shape checks, indexes on `parent_id` and `requirement_links.target_id`, and the foreign keys to `agent_executions`, `task_artifacts` and `users`. Keys are allocated under a per-project advisory lock and never reused.

```sql
CREATE TABLE project_architectures (
  id            uuid PRIMARY KEY,
  TENANT(project),
  version       integer NOT NULL,
  status        text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','superseded')),
  summary       text NOT NULL,
  document_object_key text NULL,                -- full ARCHITECTURE.md
  stack         jsonb NOT NULL,                 -- shape: TechStack
  components    jsonb NOT NULL DEFAULT '[]',    -- shape: Component[] {key, kind, responsibilities, interfaces}
  api_contract_artifact_id uuid NULL,           -- OpenAPI document (task_artifacts.type = 'openapi_spec')
  data_model    jsonb NOT NULL DEFAULT '{}',    -- shape: DataModel {entities[], relations[]}
  decisions     jsonb NOT NULL DEFAULT '[]',    -- shape: Decision[] (mirrored to project_memory kind='decision')
  created_by_agent_execution_id uuid NULL,
  approved_by   uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  approved_at   timestamptz NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, version)
);
CREATE UNIQUE INDEX ux_project_architectures__approved ON project_architectures (project_id) WHERE status = 'approved';
```
Purpose: versioned architecture produced by the `architect` role (`architecture_spec`, 04 §11.2).

```sql
CREATE TABLE project_modules (
  id              uuid PRIMARY KEY,
  TENANT(project),
  architecture_id uuid NOT NULL REFERENCES project_architectures(id) ON DELETE CASCADE,
  module_key      text NOT NULL CHECK (module_key ~ '^[a-z0-9][a-z0-9_.-]{0,80}$'),
  name            text NOT NULL,
  kind            text NOT NULL CHECK (kind IN ('frontend','backend','database','shared','infra','docs','tests')),
  description     text NULL,
  paths           text[] NOT NULL DEFAULT '{}',  -- path globs owned by the module (code_files.module_path derives from these)
  depends_on      text[] NOT NULL DEFAULT '{}',  -- other module_keys
  owner_role      text NULL CHECK (owner_role IN ('orchestrator','requirements_analyst','research','architect','database','uiux',
                    'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review','devops','documentation','security')),
  status          text NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','in_progress','implemented','verified')),
  TIMESTAMPS,
  UNIQUE (architecture_id, module_key)
);
```
Purpose: module boundaries. They feed task ownership (`owned_paths`) and module-level context (L4, 14 §4).

### 4.4 Orchestration [P3]

Semantics for every table in this section (state machines, dispatch, recovery) are in [08 Part A](08_EXECUTION_ENGINE.md). Agent-attempt semantics are in [04 §7, §12](04_AGENT_ARCHITECTURE.md).

```sql
CREATE TABLE agent_definitions (
  id                uuid PRIMARY KEY,
  organization_id   uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,  -- NULL = built-in platform definition
  role              text NOT NULL CHECK (role IN ('orchestrator','requirements_analyst','research','architect','database','uiux',
                      'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review','devops','documentation','security')),
  version           integer NOT NULL,              -- definition_version (04 §5.1)
  manifest_version  text NOT NULL,                 -- playbooks/manifest.yaml version incl. skills commit SHA
  name              text NOT NULL,
  description       text NOT NULL,
  role_kind         text NOT NULL CHECK (role_kind IN ('planner','analyst','writer','judge')),   -- 04 §4.1
  default_tier      text NOT NULL CHECK (default_tier IN ('t1_light','t2_balanced','t3_reasoning')),
  default_effort    text NULL CHECK (default_effort IN ('low','medium','high','xhigh','max')),
  escalation        jsonb NOT NULL DEFAULT '{}',   -- {tier, effort} for attempt 3 (04 §4.1)
  allowed_tools     text[] NOT NULL,               -- canonical tool names (00 §3.3); matrix in 04 §4.2
  playbook_manifest jsonb NOT NULL,                -- shape: PlaybookManifest {skills_commit_sha, sources[{skill, include[], priority}], platform_playbook, token_budget}
  output_schema     jsonb NOT NULL,                -- JSON Schema of the role's task.report payload (04 §7.5, §11)
  max_tool_turns    integer NOT NULL DEFAULT 40,
  enabled           boolean NOT NULL DEFAULT true,
  created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_agent_definitions__scope_role_version
  ON agent_definitions (COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid), role, version);
```
Purpose: versioned role definitions loaded from `platform/playbooks/agents/*.yaml` (04 §5). Runs pin the definition versions they start with.

```sql
CREATE TABLE execution_runs (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  run_no              integer NOT NULL,
  kind                text NOT NULL CHECK (kind IN ('analyze','plan','build','feature','modernize','migrate','test','fix','export')),
  status              text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','paused','waiting_approval','completed',
                        'failed','cancelled','budget_exhausted')),
  phase               text NULL CHECK (phase IN ('analyzing','planning','architecture_ready','developing','integrating',
                        'testing','debugging','reviewing')),              -- 08 §A4; NULL once terminal
  failure_reason      text NULL CHECK (failure_reason IN ('planning_failed','all_blocked','mandatory_gate_failed',
                        'wall_clock_exceeded','baseline_unusable','internal_error')),  -- 08 §A2.2; only with status 'failed'
  cancel_reason       text NULL,                    -- 'user', 'plan_rejected', … (free text, shown in UI)
  trigger             text NOT NULL DEFAULT 'user' CHECK (trigger IN ('user','api','system','resume')),
  requested_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  params              jsonb NOT NULL DEFAULT '{}',  -- shape: RunParams (per kind: FeatureParams, ModernizeParams, MigrateParams …)
  plan                jsonb NULL,                   -- shape: RunPlan {version, tasks[], edges[], checkpoints[], validated_at}; snapshot of the validated DAG
  plan_version        integer NOT NULL DEFAULT 0,
  estimate            jsonb NULL,                   -- plan-time cost estimate range {p25_usd, p50_usd, p75_usd, basis} (07 §11.4)
  budget_id           uuid NULL,                    -- FK added after budgets
  checkpoint_start_id uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
  checkpoint_end_id   uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
  git_branch          text NULL,                    -- 'aif/run/<run_no>' (08 §A15.1)
  parent_run_id       uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,  -- continuation run (08 §A2.1)
  cancel_requested_at timestamptz NULL,             -- 08 §A10
  pause_requested_at  timestamptz NULL,             -- 08 §A11
  pause_mode          text NULL CHECK (pause_mode IN ('soft','now')),
  paused_reason       text NULL,                    -- 'user', 'budget', 'call_limit', 'invariant_violation' (07 §7.6-7.7, 08 §A6.3)
  llm_calls           integer NOT NULL DEFAULT 0,   -- guard: max_llm_calls_per_run (07 §7.7, default 3,000)
  error               jsonb NULL,                   -- shape: ProblemDetail + {task_id}
  summary             jsonb NOT NULL DEFAULT '{}',  -- shape: RunSummary {tasks{by_status}, gates{by_status}, cost_usd, tokens, duration_s}
  wall_clock_limit_s  integer NOT NULL DEFAULT 28800,
  idempotency_key     text NULL,
  started_at          timestamptz NULL,
  completed_at        timestamptz NULL,
  TIMESTAMPS,
  UNIQUE (project_id, run_no),
  CHECK ((failure_reason IS NULL) OR status = 'failed'),
  CHECK ((pause_mode IS NULL) = (pause_requested_at IS NULL))
);
CREATE UNIQUE INDEX ux_execution_runs__one_active ON execution_runs (project_id)
  WHERE status IN ('queued','running','paused','waiting_approval','budget_exhausted');   -- v1: one non-terminal run per project
CREATE INDEX ix_execution_runs__project ON execution_runs (project_id, run_no DESC);
CREATE INDEX ix_execution_runs__org_status ON execution_runs (organization_id, status);
ALTER TABLE project_versions ADD FOREIGN KEY (run_id) REFERENCES execution_runs(id) ON DELETE SET NULL;
```
Purpose: one orchestrated execution. `run_no` is allocated with `SELECT COALESCE(max(run_no),0)+1 … FOR UPDATE` on the project row. `waiting_approval`, `paused` and `budget_exhausted` are **suspended, resumable** states (08 §A2.1). They hold the one-active-run slot, so a new run cannot start until the suspended run resumes or is cancelled.

```sql
CREATE TABLE execution_tasks (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  run_id              uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_key            text NOT NULL CHECK (task_key ~ '^[a-z0-9][a-z0-9_.:-]{0,120}$'),   -- stable within a run, e.g. 'backend.orders.api'
  role                text NOT NULL CHECK (role IN ('orchestrator','requirements_analyst','research','architect','database','uiux',
                        'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review','devops','documentation','security')),
  task_type           text NOT NULL CHECK (task_type IN (
                        -- planner-emittable (03 §7.2)
                        'extract_requirements','research_stack','design_architecture','design_database','design_ui','scaffold',
                        'implement_backend','implement_frontend','implement_db_migration','integrate','generate_tests','debug_failure',
                        'review_code','security_review','generate_devops','generate_docs','extract_app_model','migrate_module','impact_analysis',
                        -- system-created only (03 §7.2)
                        'classify_input','extract_metadata','triage_files','summarize_document','summarize_module','unify_spec',
                        'generate_task_graph','analyze_repository','equivalence_triage','failure_triage','final_validation')),
  inserted_cause      text NOT NULL DEFAULT 'plan' CHECK (inserted_cause IN ('plan','replan','system','debug','change_request',
                        'conflict_resolution','dependency','final_validation')),     -- 08 §A5 dynamic insertion causes
  title               text NOT NULL,
  spec                jsonb NOT NULL,               -- shape: TaskSpec {goal, inputs, acceptance[], context_hints, difficulty}
  requirement_keys    text[] NOT NULL DEFAULT '{}', -- 'REQ-0012' … (04 §10.2)
  owned_paths         text[] NOT NULL DEFAULT '{}', -- write-ownership globs (file leases are taken from these)
  read_paths          text[] NOT NULL DEFAULT '{}', -- context hints, not enforced
  gates               text[] NOT NULL DEFAULT '{}' CHECK (gates <@ ARRAY['requirements_coverage','install','compile','db_migration',
                        'backend_start','frontend_start','unit_tests','api_tests','integration_tests','e2e_tests','regression_tests',
                        'security','code_review','build','runtime','equivalence']),
  condition           jsonb NULL,                   -- shape: TaskCondition (08 §A13); false → status 'skipped'
  priority            integer NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),   -- HIGHER is dispatched first (04 §10.2, 08 §A6.3)
  critical_path       integer NOT NULL DEFAULT 0,   -- precomputed from estimate.complexity (08 §A5)
  estimate            jsonb NULL,                   -- {complexity: s|m|l, est_tokens, est_cost_usd}
  complexity_score    smallint NULL CHECK (complexity_score BETWEEN 0 AND 100),   -- 06 §6.3
  complexity_features jsonb NOT NULL DEFAULT '{}',  -- feature breakdown of complexity_score (06 §6.3)
  is_mandatory        boolean NOT NULL DEFAULT true,
  status              text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','ready','running','waiting','retrying','completed',
                        'failed','blocked','cancelled','skipped')),
  wait_reason         text NULL CHECK (wait_reason IN ('human_input','approval','change_request','provider_unavailable')),
  blocked_reason      text NULL,                    -- 'dependency_failed:<key>', 'stagnation', 'retry_budget_exhausted', 'question_timeout' …
  attempt_count       integer NOT NULL DEFAULT 0,   -- COUNTED attempts only (continuations and infra retries excluded)
  max_attempts        integer NOT NULL DEFAULT 3,
  infra_retry_count   integer NOT NULL DEFAULT 0,   -- infra failures (≤ 5, 08 §A8)
  retry_at            timestamptz NULL,             -- backoff target while status = 'retrying'
  tier_hint           text NULL CHECK (tier_hint IN ('t1_light','t2_balanced','t3_reasoning')),
  current_agent_execution_id uuid NULL,             -- FK added after agent_executions
  worktree_ref        text NULL,                    -- 'worktrees/<task_id>-a<n>' / branch 'aif/run/<run_no>/<task_key>/a<n>'
  base_commit         char(40) NULL,                -- run-branch head at dispatch (08 §A15.2)
  merged_commit       char(40) NULL,                -- merge commit on the run branch; written BEFORE status = completed (08 §A14)
  result              jsonb NULL,                   -- validated task.report payload
  impl_status         text NULL CHECK (impl_status IN ('implemented','partial','not_implemented','blocked','needs_human_input')),
  error_fingerprint   text NULL,                    -- normalised hash of the last failure (08 §A8)
  last_error          jsonb NULL,
  budget_id           uuid NULL,
  timeout_s           integer NOT NULL DEFAULT 7200,   -- task total across attempts (08 §A9); a manual retry or re-plan raises it
  started_at          timestamptz NULL,
  completed_at        timestamptz NULL,
  TIMESTAMPS,
  UNIQUE (run_id, task_key),
  CHECK (attempt_count <= max_attempts + 1),        -- +1 tolerates a manual retry grant
  CHECK ((wait_reason IS NULL) OR status = 'waiting'),
  CHECK ((retry_at IS NULL) OR status = 'retrying'),
  CHECK (status <> 'completed' OR merged_commit IS NOT NULL OR owned_paths = '{}')   -- read-only tasks merge nothing
);
CREATE INDEX ix_execution_tasks__run_status ON execution_tasks (run_id, status);
CREATE INDEX ix_execution_tasks__ready ON execution_tasks (run_id, critical_path DESC, priority DESC, created_at) WHERE status = 'ready';
CREATE INDEX ix_execution_tasks__retry ON execution_tasks (retry_at) WHERE status = 'retrying';
```
Purpose: DAG nodes. Dispatch leases live on the `task_execute` **job** (08 §A7.1). The task row holds no worker lease. State transitions are validated by the orchestrator state machine (08 §A3); the SQL only constrains values and cross-field invariants.

```sql
CREATE TABLE task_dependencies (
  TENANT(project),
  run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id            uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  depends_on_task_id uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  kind               text NOT NULL DEFAULT 'hard' CHECK (kind IN ('hard','order','on_failure')),   -- 08 §A5
  PRIMARY KEY (task_id, depends_on_task_id),
  CHECK (task_id <> depends_on_task_id)
);
CREATE INDEX ix_task_dependencies__upstream ON task_dependencies (depends_on_task_id);
```
Purpose: DAG edges. `hard` is a planner dependency. `order` is a serialisation edge added by validator rule V4: it gates readiness, but predecessor failure does not block. `on_failure` makes the successor ready only if the predecessor failed (debug tasks). Acyclicity is validated in code at plan time (04 §10.3).

```sql
CREATE TABLE agent_executions (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  run_id              uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id             uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  execution_no        integer NOT NULL,           -- 1..n: every execution of the task, in order
  attempt_no          integer NOT NULL,           -- counted attempt this execution belongs to (1..max_attempts+1)
  attempt_kind        text NOT NULL DEFAULT 'initial' CHECK (attempt_kind IN ('initial','retry','continuation')),
  continues_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,   -- set for 'continuation'
  role                text NOT NULL,              -- same CHECK list as agent_role
  agent_definition_id uuid NOT NULL REFERENCES agent_definitions(id),
  definition_version  integer NOT NULL,           -- 04 §6.4 provenance
  manifest_version    text NOT NULL,
  status              text NOT NULL DEFAULT 'running' CHECK (status IN ('running','reported','needs_human_input','failed',
                        'cancelled','budget_denied','interrupted')),   -- 04 §7.1 AttemptOutcome + 'interrupted' (14 §12.2)
  error_class         text NULL CHECK (error_class IN ('provider_transient','provider_refusal','output_invalid','output_truncated',
                        'no_report','turn_limit','stagnation','tool_error','lease_conflict','sandbox_unavailable','budget_denied',
                        'worker_lost','cancelled','infra_exhausted','attempt_timeout','repetition','no_progress',
                        'context_full','context_overflow','task_timeout')),   -- 04 §12, 07 §5.6-5.7, §7.7, 08 §A8/§A9
  cancel_requested_at timestamptz NULL,           -- checked before every LLM and tool call (08 §A10)
  model_config_id     uuid NULL,                  -- primary model used (FK added after model_configurations)
  tier                text NULL CHECK (tier IN ('t1_light','t2_balanced','t3_reasoning')),
  effort              text NULL CHECK (effort IN ('low','medium','high','xhigh','max')),
  escalated           boolean NOT NULL DEFAULT false,
  route_decision      jsonb NULL,                 -- RouteDecision snapshot incl. reason_codes, fallback_chain (06 §6.1)
  routing_policy_id   uuid NULL,                  -- policy version routed under (06 §9); FK added after routing_policies
  playbook_sha256     bytea NOT NULL,             -- content-addressed rendered playbook (object store prompts/<sha>.txt)
  prompt_sha256       bytea NULL,                 -- stable prefix (tools + L1–L3) hash (06 §11)
  context_manifest    jsonb NOT NULL DEFAULT '{}',-- shape: ContextManifest {layers[{id, tokens, items[], truncated}], total_tokens} (07 §5.4)
  tool_turns          integer NOT NULL DEFAULT 0,
  tool_calls          integer NOT NULL DEFAULT 0,
  input_tokens        bigint NOT NULL DEFAULT 0,  -- denormalised sums of model_usage (updated at settle)
  output_tokens       bigint NOT NULL DEFAULT 0,
  cache_read_input_tokens  bigint NOT NULL DEFAULT 0,
  cache_write_input_tokens bigint NOT NULL DEFAULT 0,
  cost_usd            numeric(14,6) NOT NULL DEFAULT 0,
  output              jsonb NULL,                 -- validated task.report payload
  attempt_commit      char(40) NULL,              -- commit of the attempt branch before merge (08 §A15.2)
  wip_commit          char(40) NULL,              -- uncommitted work saved after interruption (14 §12.2)
  error               jsonb NULL,
  error_fingerprint   text NULL,
  worker_id           text NULL,
  started_at          timestamptz NOT NULL DEFAULT now(),
  completed_at        timestamptz NULL,
  UNIQUE (task_id, execution_no),
  CHECK ((attempt_kind = 'continuation') = (continues_agent_execution_id IS NOT NULL))
);
CREATE INDEX ix_agent_executions__task_attempt ON agent_executions (task_id, attempt_no);
CREATE INDEX ix_agent_executions__run ON agent_executions (run_id, started_at);
CREATE INDEX ix_agent_executions__project_role ON agent_executions (project_id, role, started_at DESC);
CREATE INDEX ix_agent_executions__running ON agent_executions (project_id) WHERE status = 'running';
CREATE UNIQUE INDEX ux_agent_executions__one_running ON agent_executions (task_id) WHERE status = 'running';   -- 08 §A6.3 invariant
ALTER TABLE execution_tasks ADD FOREIGN KEY (current_agent_execution_id) REFERENCES agent_executions(id) ON DELETE SET NULL;
ALTER TABLE project_requirements ADD FOREIGN KEY (created_by_agent_execution_id) REFERENCES agent_executions(id) ON DELETE SET NULL;
ALTER TABLE project_architectures ADD FOREIGN KEY (created_by_agent_execution_id) REFERENCES agent_executions(id) ON DELETE SET NULL;
```
Purpose: one execution of one role on one task. It is the source for the Agent Monitor. **Continuation semantics:** an attempt interrupted by a worker crash becomes `interrupted` with `error_class = 'worker_lost'`. 08 §A14 counts `worker_lost` against attempts only after 2 occurrences. A follow-up execution that resumes from its digest and `wip_commit` (14 §12.2), or that continues after an in-attempt history checkpoint (07 §5.7), gets `attempt_kind = 'continuation'` and keeps the **same `attempt_no`**. It consumes task budget but no retry slot. A checkpointed execution ends `interrupted` with `error_class = 'context_full'` and stays the task's current execution until its continuation starts; the third in one attempt fails the attempt as `context_overflow` (counted, rev `0013`).

```sql
CREATE TABLE agent_messages (
  id                 bigint GENERATED ALWAYS AS IDENTITY,
  TENANT(project),
  run_id             uuid NOT NULL,
  agent_execution_id uuid NOT NULL,
  seq                integer NOT NULL,           -- order within the execution
  type               text NOT NULL CHECK (type IN ('system','user','assistant','tool_call','tool_result','report',
                       'request_change','human_question','note')),   -- 04 §9.1
  tool_name          text NULL,                  -- canonical tool name for tool_call / tool_result
  tool_call_id       text NULL,
  content            jsonb NOT NULL,             -- normalised content blocks (redacted); > 64 KiB offloaded; 'system' stores refs + sha256 only
  content_object_key text NULL,
  content_tokens     integer NULL,
  is_error           boolean NOT NULL DEFAULT false,
  duration_ms        integer NULL,               -- tool_call / tool_result timing (04 §8.2 step 8)
  created_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX ix_agent_messages__exec ON agent_messages (agent_execution_id, seq);
```
Purpose: the full, replayable agent transcript (inspection, debugging, audit), persisted **per turn** for resumability (14 §12.1). Human answers are stored as `user` messages. No FK to `agent_executions` (partitioned, high volume); integrity is maintained by the writer and the purge job. Partitioned from day one (§6).

```sql
CREATE TABLE task_artifacts (
  id                 uuid PRIMARY KEY,
  TENANT(project),
  run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
  type               text NOT NULL CHECK (type IN (
                       -- role outputs (04 §4.4, §11)
                       'requirements_spec','ambiguity_list','task_graph','replan_diff','triage_report','research_notes',
                       'architecture_spec','adr','db_design','design_tokens','ui_inventory','task_report','integration_report',
                       'mapping_notes','equivalence_hints','test_plan','test_report','debug_report','review_findings',
                       'security_findings','failure_digest',
                       -- gate evidence and files (08 §B1–B2)
                       'openapi_spec','junit_report','coverage_report','scanner_report','requirements_coverage','screenshot',
                       'browser_trace','diff','log_excerpt',
                       -- migration and modernization (15 §4, §14–15, §17, §20)
                       'source_analysis','app_model','compatibility_matrix','migration_plan','golden_cases','equivalence_report',
                       'db_verification_report','feature_inventory','impact_report','change_report','dependency_inventory',
                       'api_inventory','db_inventory','architecture_report','tech_debt_report','security_report',
                       'code_quality_report','modernization_plan_draft',
                       -- delivery
                       'delivery_report','other')),
  name               text NOT NULL,
  media_type         text NOT NULL,
  revision           integer NOT NULL DEFAULT 1,  -- versioned artifacts (e.g. app_model revisions, 15 §6)
  parent_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,   -- previous revision
  inline_content     text NULL,                  -- ≤ 64 KiB
  object_key         text NULL,
  size_bytes         bigint NOT NULL,
  sha256             bytea NOT NULL,
  metadata           jsonb NOT NULL DEFAULT '{}',
  created_at         timestamptz NOT NULL DEFAULT now(),
  CHECK ((inline_content IS NULL) <> (object_key IS NULL))
);
CREATE INDEX ix_task_artifacts__run ON task_artifacts (run_id, type);
CREATE INDEX ix_task_artifacts__project_type ON task_artifacts (project_id, type, created_at DESC);
CREATE INDEX ix_task_artifacts__task ON task_artifacts (task_id);
```
Purpose: outputs of tasks other than workspace commits. **Report types** listed by the reports API (13 §2.24) are: `source_analysis`, `architecture_report`, `dependency_inventory`, `api_inventory`, `db_inventory`, `feature_inventory`, `tech_debt_report`, `security_report`, `code_quality_report`, `modernization_plan_draft`, `impact_report`, `change_report`, `equivalence_report`, `db_verification_report`, `test_report`, `delivery_report`, plus `migration_reports` rows.

```sql
CREATE TABLE run_events (
  id         bigint GENERATED ALWAYS AS IDENTITY,  -- global, monotonic → SSE Last-Event-ID
  TENANT(project),
  run_id     uuid NULL,
  task_id    uuid NULL,
  type       text NOT NULL CHECK (type ~ '^[a-z_]+\.[a-z_.]+$'),   -- '<namespace>.<name>'; catalogue in 13 §3
  payload    jsonb NOT NULL,                       -- minimal: ids, old/new status, short summary (08 §A17)
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX ix_run_events__project_id ON run_events (project_id, id);
CREATE INDEX ix_run_events__run ON run_events (run_id, id) WHERE run_id IS NOT NULL;
```
Purpose: the append-only event log. It is the SSE source and the activity timeline. Written in the same transaction as the state change it describes. The type pattern is deliberately generic; the event catalogue is owned by 13 §3.

```sql
CREATE TABLE approvals (
  id             uuid PRIMARY KEY,
  TENANT(project),
  run_id         uuid NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id        uuid NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  kind           text NOT NULL CHECK (kind IN ('plan','budget_overrun','destructive_db_change','deployment','external_side_effect',
                   'network_egress','dependency_major_upgrade')),
  status         text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','expired','cancelled')),
  title          text NOT NULL,
  details        jsonb NOT NULL,              -- exact payload shown to the approver (08 §A12): PlanApproval{plan_version, diff}, BudgetApproval{scope, spent, limit, estimate_to_complete, proposed_increase_usd}, DbChangeApproval{statements[]}, …
  payload_sha256 bytea NOT NULL,              -- hash of details as displayed; approving a changed payload is rejected
  required_role  text NOT NULL DEFAULT 'editor' CHECK (required_role IN ('maintainer','editor')),   -- per-kind mapping in 09 SC-40
  requested_by_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
  decided_by     uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  decided_at     timestamptz NULL,
  decision_note  text NULL,
  expires_at     timestamptz NOT NULL DEFAULT (now() + interval '7 days'),   -- expiry = rejection (08 §A9)
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_approvals__pending ON approvals (project_id, created_at) WHERE status = 'pending';
CREATE INDEX ix_approvals__expiry ON approvals (expires_at) WHERE status = 'pending';
```
Purpose: human approval checkpoints. While a run-level approval is pending, the run is `waiting_approval`. A task-level approval leaves the task `waiting` with `wait_reason = 'approval'`.

```sql
CREATE TABLE human_questions (                 -- addition to 03 list: backs the human.ask tool
  id                 uuid PRIMARY KEY,
  TENANT(project),
  run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id            uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
  question           text NOT NULL,
  options            jsonb NULL,               -- shape: QuestionOption[] {id, label, description}
  context            jsonb NOT NULL DEFAULT '{}',
  status             text NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered','expired','cancelled')),
  answer             jsonb NULL,               -- {option_id?, text?}
  answered_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  answered_at        timestamptz NULL,
  expires_at         timestamptz NOT NULL DEFAULT (now() + interval '72 hours'),   -- 08 §A9: timeout → task blocked
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_human_questions__open ON human_questions (project_id) WHERE status = 'open';
```
Purpose: open questions that put a task into `waiting` with `wait_reason = 'human_input'`. The task resumes (`ready`) when the question is answered.

```sql
CREATE TABLE file_leases (
  id          uuid PRIMARY KEY,
  TENANT(project),
  run_id      uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id     uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
  path_glob   text NOT NULL,
  granted_by  text NOT NULL DEFAULT 'owned_paths' CHECK (granted_by IN ('owned_paths','integrator_grant','debug_grant')),
  acquired_at timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL,            -- tracks the task_execute job lease (renewed by its heartbeat)
  released_at timestamptz NULL
);
CREATE INDEX ix_file_leases__active ON file_leases (project_id) WHERE released_at IS NULL;
CREATE INDEX ix_file_leases__task ON file_leases (task_id);
```
Purpose: exclusive task-level file ownership (08 §A7.2). Conservative glob-overlap checks run in the app under a per-project advisory lock (§5.2). The ToolGateway enforces leases on every write (04 §8.2).

Implemented in `0009` (P3 slice 1), with these additions:
- `CHECK`s on lengths, commit SHAs (40 lowercase hex characters), hash lengths and JSON shapes.
- `ux_execution_runs__idempotency (project_id, idempotency_key)`, `ix_execution_tasks__project_running`, `ix_task_dependencies__run`, `ix_human_questions__expiry`.
- `agent_definitions` uses the registry's platform-scoped policies: platform rows are readable by every tenant and written only by platform admins.
- `agent_messages` and `task_artifacts` are append-only for `aifp_app`.
- `agent_messages` keeps the standard tenant columns, including the project foreign key, so purges cascade. Its monthly partitions are created by `aifp_ensure_agent_message_partitions()`, which the worker's partition maintenance calls.
- Deferred foreign keys added here: `project_versions.run_id`, `project_memory.created_by_agent_execution_id`, and the `model_usage` run, task and execution ids (`ON DELETE SET NULL`). The requirements and architecture foreign keys come with `0010`.

### 4.5 Memory and code index [P2 memory, P3 basic index, P5 full index]

Layer semantics, writers and update triggers are in [14](14_PROJECT_CONTEXT_MANAGEMENT.md).

```sql
CREATE TABLE project_memory (
  id              uuid PRIMARY KEY,
  TENANT(project),
  kind            text NOT NULL CHECK (kind IN ('project_summary','architecture_summary','module_summary','convention','decision',
                    'known_issue','execution_summary','task_status','agent_note','glossary','unified_spec')),
  scope_key       text NOT NULL DEFAULT '',      -- 'project', module path, decision id 'D-0007', 'task:<id>', 'run:<id>', role, issue key …
  owner_role      text NULL CHECK (owner_role IN ('orchestrator','requirements_analyst','research','architect','database','uiux',
                    'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review','devops','documentation','security')),
  content         text NOT NULL,
  content_tokens  integer NOT NULL,
  content_sha256  bytea NOT NULL,
  source_refs     jsonb NOT NULL DEFAULT '[]',   -- shape: SourceRef[] (documents, files@sha, tasks, runs, baseline commit)
  version         integer NOT NULL,
  is_current      boolean NOT NULL DEFAULT true,
  checkpoint_id   uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,   -- back-filled at checkpoint time (the only in-place update)
  supersedes_id   uuid NULL REFERENCES project_memory(id) ON DELETE SET NULL,
  created_by_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, kind, scope_key, version)
);
CREATE UNIQUE INDEX ux_project_memory__current ON project_memory (project_id, kind, scope_key) WHERE is_current;
```
Purpose: versioned, layered project memory. An update inserts version n+1 and flips the previous row's `is_current` in the same transaction. Content is never mutated.

Implemented in `0008`, with these additions:
- `CHECK`s on version (≥ 1), tokens (≥ 0), content size (≤ 400,000 characters), the SHA-256 length (32 bytes), `scope_key` length and the `source_refs` array shape.
- `ix_project_memory__project_kind (project_id, kind) WHERE is_current`.
- Grants that make it append-only for `aifp_app`: no `DELETE`, and `UPDATE` only on `is_current` and `checkpoint_id`.
- `created_by_agent_execution_id` gets its foreign key with the orchestration revision.
- Writing content identical to the current version (same text and `source_refs`) creates no new version (`aifp/context/memory.py`).

```sql
CREATE TABLE maintenance_watermarks (       -- system-only, 0008
  name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]{0,62}$'),
  last_id     uuid NULL,                     -- e.g. the last model_usage.id the token_usage rollup processed
  updated_at  timestamptz NOT NULL DEFAULT now()
);
```
Purpose: progress markers for worker maintenance jobs. RLS is enabled with no policy and there are no grants for `aifp_app`/`aifp_readonly`, so only `aifp_system` reads or writes it.

```sql
CREATE TABLE codebase_indexes (
  id               uuid PRIMARY KEY,
  TENANT(project),
  ref_name         text NOT NULL,                -- 'main', 'aif/baseline', 'aif/run/12'
  head_commit_sha  char(40) NOT NULL,            -- commit the index currently reflects
  status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','indexing','ready','failed','stale')),
  languages        jsonb NOT NULL DEFAULT '{}',  -- {"python": 120, "typescript": 85}
  stats            jsonb NOT NULL DEFAULT '{}',  -- {files, indexed_files, symbols, edges, parse_errors, duration_ms}
  embedding_model  text NULL,                    -- NULL = embeddings disabled for this project
  last_full_build_at timestamptz NULL,
  error            jsonb NULL,
  TIMESTAMPS,
  UNIQUE (project_id, ref_name)
);
```
Purpose: one live, incrementally updated index per workspace ref (14 §7.1). Historic indexes are not retained; they are re-derivable from git. Running tasks see the run-branch index plus an in-memory worktree overlay (14 §7.3).

```sql
CREATE TABLE code_files (
  id                    uuid PRIMARY KEY,
  TENANT(project),
  index_id              uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
  path                  text NOT NULL,
  content_sha256        bytea NOT NULL,          -- change detection for incremental indexing
  language              text NULL,
  size_bytes            integer NOT NULL,
  line_count            integer NOT NULL,
  module_path           text NULL,               -- e.g. 'backend/app/orders' (14 §7.2 step 7)
  indexed               boolean NOT NULL DEFAULT true,    -- false for vendored/generated/binary files (still visible in the explorer)
  is_vendored           boolean NOT NULL DEFAULT false,
  is_generated          boolean NOT NULL DEFAULT false,   -- generated artifact (lockfile, bundle) or platform-written since baseline
  is_test               boolean NOT NULL DEFAULT false,
  is_instruction_file   boolean NOT NULL DEFAULT false,   -- AGENTS.md, CLAUDE.md, .cursorrules, … (09 SC-37); never loaded as instructions
  parse_status          text NOT NULL DEFAULT 'parsed' CHECK (parse_status IN ('parsed','skipped','error')),
  public_signature_hash bytea NULL,              -- hash of exported symbol signatures; drives summary staleness (14 §5, §7.3)
  summary               text NULL,
  summary_sha           bytea NULL,              -- content_sha256 the summary was produced from
  summary_state         text NOT NULL DEFAULT 'fresh' CHECK (summary_state IN ('fresh','stale_minor','stale','none')),
  summary_tokens        integer NULL,
  scan_verdict          text NULL CHECK (scan_verdict IN ('clean','warning','critical')),   -- 09 SC-38 on repo text files [P5]
  scan_findings         jsonb NOT NULL DEFAULT '[]',
  updated_at            timestamptz NOT NULL DEFAULT now(),
  UNIQUE (index_id, path)
);
CREATE INDEX ix_code_files__path_trgm ON code_files USING gin (path gin_trgm_ops);
CREATE INDEX ix_code_files__module ON code_files (index_id, module_path);
CREATE INDEX ix_code_files__scan ON code_files (project_id) WHERE scan_verdict = 'critical' OR is_instruction_file;
```
Purpose: per-file index rows. Repository files with a CRITICAL scan stay in context with a `scan="critical:…"` attribute and are listed in the security report (09 SC-38).

```sql
CREATE TABLE code_symbols (
  id               uuid PRIMARY KEY,
  TENANT(project),
  index_id         uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
  file_id          uuid NOT NULL REFERENCES code_files(id) ON DELETE CASCADE,
  kind             text NOT NULL CHECK (kind IN ('module','class','interface','type','function','method','component','hook',
                     'route','model','table','migration','test','config_key','constant')),   -- 14 §7.1 (+ constant)
  name             text NOT NULL,
  qualified_name   text NOT NULL,                -- 'app.orders.service.OrderService.create'
  signature        text NULL,
  docstring        text NULL,
  parent_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
  start_line       integer NOT NULL,
  end_line         integer NOT NULL,
  content_sha256   bytea NOT NULL,
  summary          text NULL,
  metadata         jsonb NOT NULL DEFAULT '{}',  -- route: {method, path, framework}; model: {table, fields[]}; test: {framework, node_id, req_keys[]}
  tsv              tsvector GENERATED ALWAYS AS (
                     to_tsvector('simple', coalesce(name,'') || ' ' || coalesce(qualified_name,'') || ' ' ||
                                           coalesce(signature,'') || ' ' || coalesce(docstring,'') || ' ' || coalesce(summary,''))) STORED,
  CHECK (end_line >= start_line)
);
CREATE INDEX ix_code_symbols__tsv ON code_symbols USING gin (tsv);
CREATE INDEX ix_code_symbols__qname ON code_symbols (index_id, qualified_name);
CREATE INDEX ix_code_symbols__kind_name ON code_symbols (index_id, kind, name);
CREATE INDEX ix_code_symbols__file ON code_symbols (file_id);
```

```sql
CREATE TABLE code_edges (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  TENANT(project),
  index_id      uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
  kind          text NOT NULL CHECK (kind IN ('imports','calls','extends','implements','references','renders','tests',
                  'routes_to','uses_model','depends_on_package')),   -- 14 §7.1
  src_file_id   uuid NOT NULL REFERENCES code_files(id) ON DELETE CASCADE,
  src_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
  dst_file_id   uuid NULL REFERENCES code_files(id) ON DELETE CASCADE,
  dst_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
  dst_ref       text NULL,                       -- unresolved qualified name / path, or package 'npm:lodash' for depends_on_package
  metadata      jsonb NOT NULL DEFAULT '{}',     -- depends_on_package: {declared_version, dev}
  CHECK (dst_file_id IS NOT NULL OR dst_symbol_id IS NOT NULL OR dst_ref IS NOT NULL)
);
CREATE INDEX ix_code_edges__src ON code_edges (index_id, src_file_id);
CREATE INDEX ix_code_edges__dst_file ON code_edges (index_id, dst_file_id);
CREATE INDEX ix_code_edges__dst_symbol ON code_edges (dst_symbol_id);
CREATE INDEX ix_code_edges__dst_ref ON code_edges (index_id, dst_ref) WHERE dst_ref IS NOT NULL;
```
Purpose: the dependency graph used by `code.related`, the dependency inventory and feature-impact analysis. When a file changes, its symbols and outgoing edges are deleted and re-inserted in one transaction. Incoming edges whose target symbol disappeared become `dst_ref` placeholders, re-resolved when the target is indexed.

```sql
CREATE TABLE embeddings (                       -- addition to 03 list: optional semantic vectors (14 §7.4)
  id              uuid PRIMARY KEY,
  TENANT(project),
  owner_kind      text NOT NULL CHECK (owner_kind IN ('code_symbol','code_file','document_chunk','memory')),
  owner_id        uuid NOT NULL,
  embedding_model text NOT NULL,
  dim             integer NOT NULL,
  content_sha256  bytea NOT NULL,                 -- re-embed only when content changes
  embedding       vector NOT NULL,                -- untyped dimension; see strategy below
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (owner_kind, owner_id, embedding_model),
  CHECK (vector_dims(embedding) = dim)
);
CREATE INDEX ix_embeddings__project_model ON embeddings (project_id, embedding_model, owner_kind);
-- Per enabled embedding model, a migration/admin command creates a partial ANN index with a fixed dimension:
-- CREATE INDEX ix_embeddings__hnsw_<model> ON embeddings
--   USING hnsw ((embedding::vector(1024)) vector_cosine_ops) WHERE embedding_model = '<model>';
```
**Dimension strategy.** Embeddings are optional (ADR-009) and the model is configurable, so vectors live in a separate table with an untyped `vector` column, a `dim` column and **per-model partial HNSW expression indexes**. Changing models never requires altering core tables. Queries always filter by `project_id` and `embedding_model`, so vectors of different models are never mixed. With pgvector ≥ 0.8, `SET hnsw.iterative_scan = relaxed_order` keeps filtered ANN recall high. Projects with fewer than ~50k vectors use an exact scan on the `(project_id, embedding_model)` index.

**Implemented in `0012` (P3 slice 20).** All five tables are tenant tables with the standard policy. Additions: `CHECK`s on the commit sha and hash lengths, `ix_code_symbols__name_trgm` (substring matches on symbol names, 14 §8 step 2) and `ix_code_symbols__parent` (members of a symbol).
- **One rolling run index.** The run branches of a project share one `codebase_indexes` row. A run without its own row takes over the previous run's (one active run per project) and updates it from that run's head, so a new run does not rebuild.
- **Edges (P3 slice 21):** `code_edges` holds file-level `imports` edges and naming-convention `tests` edges. Each `imports` edge keeps its import (`lang`, `target`, `names`, `line`) in `metadata`, so it can be resolved again. A changed file is updated in place, so edges into it stay valid; edges into a deleted file get `dst_file_id = NULL` and keep `dst_ref` (`py:<module>`, `path:<path>`, `npm:<package>`). `external` marks packages. Symbol-level edges (`calls`, `extends`, …) arrive with P5.
- **Not written yet:** `embeddings`, `module_path`, the summaries and the scan columns stay empty until their extractors arrive (P4, P5).
- **Files:** a secret file (`.env`, keys) is never read or recorded. A blob over 4 MiB is listed without being read; its `content_sha256` is derived from the git blob id instead.

### 4.6 LLM gateway [P1 providers & credentials, P2 registry, routing, ledger]

Routing, registry semantics and pricing rules are in [06](06_AI_MODEL_STRATEGY.md); budgets and the ledger in [07 §7](07_TOKEN_OPTIMIZATION.md).

```sql
CREATE TABLE model_providers (
  id              uuid PRIMARY KEY,
  organization_id uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,   -- NULL = platform provider
  kind            text NOT NULL CHECK (kind IN ('anthropic','openai','gemini','openai_compatible')),   -- adapter key
  name            text NOT NULL,                 -- 'Anthropic', 'Local Ollama'
  base_url        text NULL,                     -- required for openai_compatible; validated against SSRF rules (09 SC-29) unless marked internal (audited)
  is_internal_endpoint boolean NOT NULL DEFAULT false,
  status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','error')),
  config          jsonb NOT NULL DEFAULT '{}',   -- shape: ProviderConfig {api_version, default_headers{}, region, timeout_s}
  last_check_at   timestamptz NULL,
  last_error      jsonb NULL,
  TIMESTAMPS
);
CREATE UNIQUE INDEX ux_model_providers__scope_name
  ON model_providers (COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid), name);
```

```sql
CREATE TABLE provider_credentials (
  id              uuid PRIMARY KEY,
  organization_id uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,  -- NULL = platform-managed key
  provider_id     uuid NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
  label           text NOT NULL,
  SEALED(),                                     -- AAD purpose 'provider_credential' (09 SC-14)
  status          text NOT NULL DEFAULT 'untested' CHECK (status IN ('untested','valid','invalid')),
  last_tested_at  timestamptz NULL,             -- 09 SC-15
  last_error      jsonb NULL,
  created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  rotated_at      timestamptz NULL
);
CREATE UNIQUE INDEX ux_provider_credentials__one_per_scope
  ON provider_credentials (provider_id, COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid));
```
Purpose: sealed provider keys. Replace = new sealed values in place (`rotated_at`). Delete is a hard delete (09 SC-17). The API never returns sealed columns.

Implemented in `0005` with these additions:
- `last_latency_ms integer NULL`: latency of the last connection test (13 §2.22).
- Length checks on `model_providers.name`, `base_url` and `provider_credentials.label`; `nonce` must be 12 bytes; `kek_id >= 1`.
- `ix_provider_credentials__kek (kek_id)` for the SC-17 re-wrap job.
- `last_error` shape `CredentialTestError {outcome: invalid|unreachable, code, message, http_status}`. `status` changes only on `valid`/`invalid` verdicts; an `unreachable` test records the error and keeps the status.
- **RLS.** `model_providers` has `platform_rows_read` (platform rows readable by every tenant) plus tenant-only INSERT/UPDATE/DELETE policies, so tenants can never change platform rows. `provider_credentials` uses `tenant_isolation`; platform-managed keys (`organization_id IS NULL`) are invisible to tenants.
- **Scope trigger** `provider_credentials_scope()`: a credential may point only at a provider its organization can see (the platform's or its own). It runs as the invoker under RLS, because a foreign-key check alone would accept another tenant's provider id.
- **Column grants** (`sealed_column_grants()`): table-level SELECT is revoked from `aifp_app` and `aifp_readonly` and re-granted on every column except `ciphertext`, `nonce` and `wrapped_dek`. A later revision that adds a column to a sealed table must call the helper again. The app layer maps the table with SQLAlchemy Core and lists readable columns explicitly; only the worker's unseal query (as `aifp_system`) selects the sealed ones.

```sql
CREATE TABLE model_configurations (
  id                            uuid PRIMARY KEY,
  organization_id               uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,  -- NULL = platform registry entry
  provider_id                   uuid NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
  model_id                      text NOT NULL,     -- provider identifier, exact string, e.g. 'claude-sonnet-5-5'
  display_name                  text NOT NULL,
  tier_eligibility              text[] NOT NULL CHECK (cardinality(tier_eligibility) >= 1
                                  AND tier_eligibility <@ ARRAY['t1_light','t2_balanced','t3_reasoning']),
  max_input_tokens              integer NOT NULL,  -- refreshed from the provider models endpoint when available
  max_output_tokens             integer NOT NULL,
  pricing_kind                  text NOT NULL DEFAULT 'api' CHECK (pricing_kind IN ('api','self_hosted')),       -- 06 §8.1
  pricing_status                text NOT NULL DEFAULT 'unverified' CHECK (pricing_status IN ('verified','unverified','stale')),
  price_input_per_mtok          numeric(12,6) NULL,
  price_output_per_mtok         numeric(12,6) NULL,
  price_cache_read_per_mtok     numeric(12,6) NULL,
  price_cache_write_5m_per_mtok numeric(12,6) NULL,
  price_cache_write_1h_per_mtok numeric(12,6) NULL,
  price_derived                 text[] NOT NULL DEFAULT '{}',   -- names of price fields derived (not published), e.g. '{price_cache_write_5m_per_mtok}'
  price_tiers                   jsonb NOT NULL DEFAULT '[]',    -- shape: PriceTier[] {above_prompt_tokens, input_per_mtok, output_per_mtok, applies_to: whole_request|marginal}
  batch_discount                numeric(4,3) NULL CHECK (batch_discount BETWEEN 0 AND 1),   -- 0.5 = 50% off
  infra_cost_per_hour           numeric(12,6) NULL, -- self_hosted attribution (optional)
  infra_cost_per_mtok           numeric(12,6) NULL,
  pricing_source_url            text NULL,
  pricing_verified_at           timestamptz NULL,
  pricing_verified_by           uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  capabilities                  jsonb NOT NULL DEFAULT '{}',    -- serialized ProviderCapabilities (06 §3.2)
  effort_levels_allowed         text[] NOT NULL DEFAULT '{low,medium,high,xhigh,max}'
                                  CHECK (effort_levels_allowed <@ ARRAY['low','medium','high','xhigh','max']),
  requires_retention_days       integer NULL,      -- 30 for claude-fable-5-1; excluded when zdr_required (06 §11)
  availability_status           text NOT NULL DEFAULT 'available' CHECK (availability_status IN ('available','degraded','unavailable','disabled')),
  priority                      integer NOT NULL DEFAULT 100,   -- LOWER preferred within a tier (06 §5.1)
  enabled                       boolean NOT NULL DEFAULT false,
  TIMESTAMPS,
  UNIQUE (provider_id, model_id),
  CHECK (pricing_status = 'unverified' OR (pricing_verified_at IS NOT NULL AND pricing_source_url IS NOT NULL
         AND (pricing_kind = 'self_hosted' OR (price_input_per_mtok IS NOT NULL AND price_output_per_mtok IS NOT NULL))))
);
CREATE INDEX ix_model_configurations__enabled ON model_configurations USING gin (tier_eligibility) WHERE enabled;
```
Purpose: the model registry (06 §5). The CHECK makes "verified without source and prices" impossible. `stale` is set by a job 90 days after verification. Changing any price through the API resets `pricing_status` to `unverified` (13 §2.22). `unverified` models are excluded from budget-enforced routing.

Implemented in `0007` (with `routing_policies` and the ledger below), with these additions:
- **RLS.** `model_configurations` and `routing_policies` work like `model_providers`: platform rows are readable by every tenant, and tenants write only their own. Platform rows are written by the seed (as `aifp_system`) or by a platform admin through the api: `platform_admin_insert`/`platform_admin_update` policies require `organization_id IS NULL` and `app.platform_admin = 'on'`. The api sets that setting only after re-reading `users.is_platform_admin` (`aifp.core.db.set_platform_admin`).
- **Scope trigger** `model_configurations_scope()`: a configuration may reference only a provider its scope can see (a platform row → a platform provider; an org row → a platform or its own provider).
- Checks: lengths, ranges, non-negative prices, `jsonb` shapes. Also `ix_model_configurations__org`.
- `price_tiers[]` entries store prices as decimal strings with keys `{above_prompt_tokens, applies_to, input_per_mtok, output_per_mtok, cache_read_per_mtok?, cache_write_5m_per_mtok?, cache_write_1h_per_mtok?}`. `price_derived` holds full column names (the API shows short names such as `cache_write_5m`).
- `stale` is reported on read 90 days after verification; the job that persists it comes later.

```sql
CREATE TABLE routing_policies (
  id              uuid PRIMARY KEY,
  organization_id uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,  -- NULL = platform default
  project_id      uuid NULL REFERENCES projects(id) ON DELETE CASCADE,       -- project override
  name            text NOT NULL,
  version         integer NOT NULL,
  rules           jsonb NOT NULL,    -- shape: RoutingPolicy (06 §9): {allowed_providers[], zdr_required, local_only, max_effort,
                                     --   disabled_models[], task_overrides{task_type: {tier, effort, pinned}}, tier_models{},
                                     --   downgradable_task_types[]}; platform default also carries the §6.4 table
  is_active       boolean NOT NULL DEFAULT false,
  created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_routing_policies__active_scope ON routing_policies (
  COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid),
  COALESCE(project_id, '00000000-0000-0000-0000-000000000000'::uuid)) WHERE is_active;
ALTER TABLE agent_executions ADD FOREIGN KEY (routing_policy_id) REFERENCES routing_policies(id) ON DELETE SET NULL;
```
Purpose: admin-configurable routing, versioned and audit-logged. Resolution order: project → organization → platform.

Implemented in `0007`, plus a unique `(scope, version)` index and `CHECK (project_id IS NULL OR organization_id IS NOT NULL)`; `project_id` uses the composite `(organization_id, project_id)` FK. The `agent_executions` foreign keys are added by the orchestration revision that creates that table.

```sql
CREATE TABLE model_usage (
  id                          uuid PRIMARY KEY,
  organization_id             uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  project_id                  uuid NULL,          -- NULL for org-level calls (e.g. credential test, onboarding suite)
  run_id                      uuid NULL,
  task_id                     uuid NULL,
  agent_execution_id          uuid NULL,
  model_config_id             uuid NOT NULL REFERENCES model_configurations(id),
  provider                    text NOT NULL,      -- denormalised adapter key
  model                       text NOT NULL,      -- provider_model_id actually served (after any server-side fallback)
  tier                        text NOT NULL CHECK (tier IN ('t1_light','t2_balanced','t3_reasoning')),
  effort                      text NULL CHECK (effort IN ('low','medium','high','xhigh','max')),
  call_kind                   text NOT NULL DEFAULT 'generate' CHECK (call_kind IN ('generate','count_tokens','embed','batch','health_probe')),
  routing_reason              text NOT NULL DEFAULT 'default' CHECK (routing_reason IN ('default','escalation','fallback',
                                'budget_downgrade','policy_override')),          -- primary reason (06 §6.6–§7.3)
  reason_codes                text[] NOT NULL DEFAULT '{}', -- detailed RouteDecision.reason_codes, e.g. {'default:implement_backend','complexity:+1','fallback:overloaded'}
  routing_policy_id           uuid NULL REFERENCES routing_policies(id) ON DELETE SET NULL,
  served_by_fallback          boolean NOT NULL DEFAULT false,   -- provider-side refusal fallback (06 §7.4)
  retry_no                    smallint NOT NULL DEFAULT 0,      -- transport retry index (06 §7.1)
  input_tokens                integer NOT NULL DEFAULT 0,  -- uncached input
  output_tokens               integer NOT NULL DEFAULT 0,
  cache_read_input_tokens     integer NOT NULL DEFAULT 0,
  cache_write_5m_input_tokens integer NOT NULL DEFAULT 0,
  cache_write_1h_input_tokens integer NOT NULL DEFAULT 0,
  cache_write_input_tokens    integer GENERATED ALWAYS AS (cache_write_5m_input_tokens + cache_write_1h_input_tokens) STORED,
  reasoning_tokens            integer NULL,       -- only where the provider reports it separately
  prefix_tokens               integer NULL,       -- counted stable-prefix tokens (L1–L3) for this (prefix_sha256, model) (07 §6)
  cache_plan                  jsonb NULL,         -- CachePlanner decision, e.g. {"bp1":"1h","bp2":"5m","bp3":"5m","auto":"5m"} (07 §3.4)
  estimated_cost_usd          numeric(14,6) NOT NULL DEFAULT 0,   -- reservation estimate (upper bound)
  cost_usd                    numeric(14,6) NOT NULL DEFAULT 0,   -- actual: reported usage × verified price (06 §8.2)
  usage_source                text NOT NULL DEFAULT 'provider' CHECK (usage_source IN ('provider','estimated','unknown')),  -- 07 §7.4, 08 §A10
  settlement_status           text NOT NULL DEFAULT 'pending' CHECK (settlement_status IN ('pending','settled','settlement_missing')),
  latency_ms                  integer NULL,
  ttft_ms                     integer NULL,       -- time to first token
  status                      text NOT NULL CHECK (status IN ('success','retryable_error','fatal_error','cancelled')),   -- 06 §7.1
  error_code                  text NULL,          -- normalised: rate_limited, overloaded, invalid_request, auth, context_too_large, refusal …
  stop_reason                 text NULL,
  provider_request_id         text NULL,
  prompt_sha256               bytea NULL,         -- hash of the stable prefix (cache-key diagnostics, prefix churn)
  metadata                    jsonb NOT NULL DEFAULT '{}',   -- {refusal_category, fallback_from_model_config_id, redaction_hits}
  created_at                  timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id) ON DELETE CASCADE
);
CREATE INDEX ix_model_usage__project_time ON model_usage (project_id, created_at);
CREATE INDEX ix_model_usage__exec ON model_usage (agent_execution_id);
CREATE INDEX ix_model_usage__org_time ON model_usage (organization_id, created_at);
CREATE INDEX ix_model_usage__unsettled ON model_usage (created_at) WHERE settlement_status <> 'settled';
ALTER TABLE agent_executions ADD FOREIGN KEY (model_config_id) REFERENCES model_configurations(id);
```
Purpose: one row per **transport call**, including failed ones and each provider-fallback segment (06 §6.5). Failed-request cost is a tracked metric. Cost is computed in `Decimal` by the 06 §8.2 formula from the split cache-write counters.

```sql
CREATE TABLE token_usage (                     -- rollups for dashboards (07 §11.1)
  id                       uuid PRIMARY KEY,
  organization_id          uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  project_id               uuid NULL,
  run_id                   uuid NULL,
  day                      date NOT NULL,
  model_config_id          uuid NOT NULL REFERENCES model_configurations(id),
  agent_role               text NOT NULL DEFAULT '',   -- '' for non-agent calls
  tier                     text NOT NULL,
  calls                    integer NOT NULL DEFAULT 0,
  failed_calls             integer NOT NULL DEFAULT 0,
  input_tokens             bigint NOT NULL DEFAULT 0,
  output_tokens            bigint NOT NULL DEFAULT 0,
  cache_read_input_tokens  bigint NOT NULL DEFAULT 0,
  cache_write_input_tokens bigint NOT NULL DEFAULT 0,
  cost_usd                 numeric(14,6) NOT NULL DEFAULT 0,
  failed_cost_usd          numeric(14,6) NOT NULL DEFAULT 0,
  updated_at               timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_token_usage__key ON token_usage (organization_id,
  COALESCE(project_id, '00000000-0000-0000-0000-000000000000'::uuid),
  COALESCE(run_id, '00000000-0000-0000-0000-000000000000'::uuid), day, model_config_id, agent_role);
```
Purpose: cheap aggregates at grain `(organization, project, run, agent_role, model_config, day)`. The watermark job refreshes them every minute (`INSERT … ON CONFLICT … DO UPDATE` over `model_usage` rows since the last processed id).

How the rollup works (P2 slice 4, 07 §11.5):
- It recomputes every group touched by new rows, and by rows in a 5-minute overlap before the watermark, so a row that commits late is not missed and nothing is counted twice.
- `agent_role` is `model_usage.metadata->>'agent_role'` ('' when absent).
- `tier` is the highest tier the model served in the group.
- `day` is the UTC date.
- The watermark lives in `maintenance_watermarks` (`token_usage_rollup`).

```sql
CREATE TABLE budgets (
  id                 uuid PRIMARY KEY,
  TENANT(org),
  project_id         uuid NULL,                    -- denormalised for project/run/task scopes
  scope_type         text NOT NULL CHECK (scope_type IN ('organization','project','run','task')),   -- 07 §7.1 (attempts have no row)
  scope_id           uuid NOT NULL,                -- organizations.id / projects.id / execution_runs.id / execution_tasks.id
  scope_level        smallint GENERATED ALWAYS AS (CASE scope_type WHEN 'organization' THEN 1 WHEN 'project' THEN 2
                                                   WHEN 'run' THEN 3 ELSE 4 END) STORED,   -- fixed lock order (07 §7.3)
  parent_budget_id   uuid NULL REFERENCES budgets(id) ON DELETE CASCADE,   -- task → run → project → organization
  period             text NOT NULL DEFAULT 'lifetime' CHECK (period IN ('monthly','lifetime')),
  period_start       date NULL,                    -- first day of month for monthly
  limit_usd          numeric(14,6) NULL,           -- NULL = unlimited at this scope (parents still apply)
  limit_tokens       bigint NULL,
  policy             text NOT NULL DEFAULT 'pause_for_approval' CHECK (policy IN ('stop','pause_for_approval','downgrade_tier')),
  warn_threshold_pct smallint NOT NULL DEFAULT 80 CHECK (warn_threshold_pct BETWEEN 1 AND 100),
  last_warned_pct    smallint NULL,                -- last threshold crossed (80 / 90 / 100); warnings fire once per crossing
  reserved_usd       numeric(14,6) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
  spent_usd          numeric(14,6) NOT NULL DEFAULT 0 CHECK (spent_usd >= 0),
  reserved_tokens    bigint NOT NULL DEFAULT 0 CHECK (reserved_tokens >= 0),
  spent_tokens       bigint NOT NULL DEFAULT 0 CHECK (spent_tokens >= 0),
  retry_spent_usd    numeric(14,6) NOT NULL DEFAULT 0,   -- task scope: spend of attempts ≥ 2 (07 §7.5)
  retry_spent_tokens bigint NOT NULL DEFAULT 0,
  max_retry_budget_pct smallint NOT NULL DEFAULT 30 CHECK (max_retry_budget_pct BETWEEN 0 AND 100),
  exhausted_at       timestamptz NULL,
  TIMESTAMPS,
  FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX ux_budgets__scope ON budgets (scope_type, scope_id, period, COALESCE(period_start, '1970-01-01'));
ALTER TABLE execution_runs  ADD FOREIGN KEY (budget_id) REFERENCES budgets(id) ON DELETE SET NULL;
ALTER TABLE execution_tasks ADD FOREIGN KEY (budget_id) REFERENCES budgets(id) ON DELETE SET NULL;
```
Purpose: hierarchical budgets with reservation accounting (07 §7, SQL in §5.4). Defaults per 07 §7.1: org none / `stop`; project USD 25 / `pause_for_approval`; run inherits; task 400k tokens / `stop`; retry budget ≤ 30% of the task budget.

```sql
CREATE TABLE cost_records (                    -- append-only ledger (07 §7.3–§7.4, §11.1)
  id                 uuid PRIMARY KEY,
  TENANT(org),
  project_id         uuid NULL,
  run_id             uuid NULL,
  task_id            uuid NULL,
  agent_execution_id uuid NULL,
  model_usage_id     uuid NULL REFERENCES model_usage(id) ON DELETE SET NULL,
  budget_id          uuid NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,   -- innermost budget of the chain; parents via parent chain
  kind               text NOT NULL CHECK (kind IN ('reservation','settlement','release','adjustment')),
  reservation_id     uuid NULL REFERENCES cost_records(id) ON DELETE SET NULL,  -- settlement/release → its reservation
  amount_usd         numeric(14,6) NOT NULL,
  tokens             bigint NOT NULL DEFAULT 0,
  is_retry           boolean NOT NULL DEFAULT false,  -- attempt_no ≥ 2 (retry budget accounting)
  is_batch           boolean NOT NULL DEFAULT false,  -- reserved at the discounted rate (07 §10)
  expires_at         timestamptz NULL,                -- reservations only: now()+15 min (batch: +24 h); reaper releases after expiry
  usage_source       text NULL CHECK (usage_source IN ('provider','estimated','unknown')),   -- settlements
  note               text NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id) ON DELETE CASCADE,
  CHECK ((kind = 'reservation') = (expires_at IS NOT NULL)),
  CHECK (kind IN ('reservation','adjustment') OR reservation_id IS NOT NULL)
);
CREATE INDEX ix_cost_records__budget ON cost_records (budget_id, created_at);
CREATE INDEX ix_cost_records__open_reservations ON cost_records (expires_at) WHERE kind = 'reservation';
CREATE UNIQUE INDEX ux_cost_records__one_close ON cost_records (reservation_id) WHERE kind IN ('settlement','release');
```
Purpose: auditable money movement. `UPDATE` and `DELETE` are revoked from `aifp_app`. Each reservation is closed exactly once, by a settlement or a release (unique index). The reaper (every minute) closes expired, unclosed reservations. One whose call recorded `model_usage` rows is settled with their cost and tokens (since P8 slice 8). Otherwise it is released and the related rows are marked `settlement_missing`.

Ledger tables, implemented in `0007`:
- **Grants** (beyond the default DML): `aifp_app` may only INSERT and SELECT `cost_records`; may not DELETE `model_usage` or `budgets`; and only reads `token_usage`, which the system rollup job (`aifp_system`) writes.
- **Trigger** `model_config_visible()` on `model_usage` and `token_usage`: a row may only reference a model configuration visible to its organization (an FK check ignores RLS).
- **Additions to the DDL above:** `budgets` has `CHECK ((period = 'monthly') = (period_start IS NOT NULL))`, `CHECK (scope_type = 'organization' OR project_id IS NOT NULL)` and `ix_budgets__parent`; `cost_records.note` is limited to 500 characters.
- The foreign keys to `execution_runs`/`execution_tasks` (`budget_id`) and from `agent_executions` arrive with the orchestration revision.

### 4.7 Execution [P3 sandboxes/execs/tests/gates, P4–P7 preview]

Sandbox lifecycle, exec semantics and preview routing are in [08 Parts C–D](08_EXECUTION_ENGINE.md). Hardening flags are in 09 §7.9.

```sql
CREATE TABLE sandbox_environments (
  id                 uuid PRIMARY KEY,              -- = sandbox_id sent to sandbox-runner (client-generated, idempotent)
  TENANT(project),
  run_id             uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
  task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,        -- kind 'task'
  agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,     -- kind 'task'
  kind               text NOT NULL CHECK (kind IN ('task','gate','preview','analysis','import')),   -- 08 §C2–C3
  image              text NOT NULL,                 -- 'aifp/sbx-polyglot'
  image_digest       text NULL,                     -- sha256:… pinned from sandbox-images/lock.json
  runner_host        text NOT NULL,                 -- sandbox-runner instance id
  container_id       text NULL,
  status             text NOT NULL DEFAULT 'provisioning' CHECK (status IN ('provisioning','ready','running','stopped','failed','destroyed')),
  cpu_limit          numeric(4,2) NOT NULL DEFAULT 2,
  memory_mb          integer NOT NULL DEFAULT 4096,
  disk_mb            integer NOT NULL DEFAULT 10240,
  pids_limit         integer NOT NULL DEFAULT 512,
  network            text NOT NULL DEFAULT 'none' CHECK (network IN ('none','project')),   -- egress is attached per exec only (08 §C8)
  network_name       text NULL,                     -- 'aifp-p-<project_short_id>'
  workspace_path     text NOT NULL,                 -- worktree or repo path mounted at /workspace
  mount_mode         text NOT NULL DEFAULT 'rw' CHECK (mount_mode IN ('rw','ro')),
  services           jsonb NOT NULL DEFAULT '[]',   -- shape: SandboxService[] {service_id, name, image?, port, internal_host, status}
  ports              jsonb NOT NULL DEFAULT '[]',   -- shape: SandboxPort[] {name, container_port, protocol}
  labels             jsonb NOT NULL DEFAULT '{}',
  started_at         timestamptz NULL,
  stopped_at         timestamptz NULL,
  expires_at         timestamptz NOT NULL,          -- per kind TTL; ≤ created_at + 4 h
  destroyed_at       timestamptz NULL,
  last_error         jsonb NULL,
  TIMESTAMPS
);
CREATE INDEX ix_sandbox_environments__live ON sandbox_environments (project_id, status) WHERE status <> 'destroyed';
CREATE INDEX ix_sandbox_environments__expiry ON sandbox_environments (expires_at) WHERE status <> 'destroyed';
CREATE INDEX ix_sandbox_environments__task ON sandbox_environments (task_id) WHERE task_id IS NOT NULL;
```
Purpose: registry of sandboxes. `sandbox-runner` owns the container. This row mirrors its state and is reconciled by label on runner start and every 60 s (08 §A14, §C10). Limits default to 00 §3.5.

```sql
CREATE TABLE sandbox_execs (                    -- addition to 03 list: every exec_ref / evidence_ref points here (08 §C2)
  id                  uuid PRIMARY KEY,           -- = exec_id (client-generated UUIDv7, idempotent); quoted as 'exec_<uuid>'
  TENANT(project),
  sandbox_id          uuid NOT NULL REFERENCES sandbox_environments(id) ON DELETE CASCADE,
  run_id              uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
  task_id             uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
  agent_execution_id  uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
  step_no             integer NULL,               -- side-effect step within the agent execution (idempotency, 08 §A14)
  origin              text NOT NULL CHECK (origin IN ('agent_tool','gate','orchestrator','preview','import','terminal')),
  gate_type           text NULL CHECK (gate_type IN ('requirements_coverage','install','compile','db_migration','backend_start',
                        'frontend_start','unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',
                        'code_review','build','runtime','equivalence')),
  gate_scope          text NULL CHECK (gate_scope IN ('task','checkpoint','final')),
  argv                text[] NOT NULL,
  cwd                 text NOT NULL DEFAULT '.',  -- relative to /workspace
  env_keys            text[] NOT NULL DEFAULT '{}',  -- variable NAMES passed (incl. project env secret names); values never stored
  egress_profile      text NULL CHECK (egress_profile IN ('npm','pypi','composer','nuget','maven','git-import')),   -- 08 §C8
  tty                 boolean NOT NULL DEFAULT false,
  timeout_s           integer NOT NULL,
  status              text NOT NULL DEFAULT 'running' CHECK (status IN ('running','exited','timed_out','killed','lost')),
  exit_code           integer NULL,
  signal              text NULL,
  timed_out           boolean NOT NULL DEFAULT false,
  oom_killed          boolean NOT NULL DEFAULT false,
  output_truncated    boolean NOT NULL DEFAULT false,   -- archive exceeded 50 MiB cap (08 §C6)
  stdout_bytes        bigint NULL,
  stderr_bytes        bigint NULL,
  log_ref             text NULL,                  -- combined gzip archive key 'log:run_<id>/exec_<id>'
  stdout_object_key   text NULL,
  stderr_object_key   text NULL,
  reports             jsonb NOT NULL DEFAULT '[]',-- shape: ExecReport[] {path, artifact_id} collected from report_paths
  started_at          timestamptz NOT NULL DEFAULT now(),
  ended_at            timestamptz NULL,
  duration_ms         integer NULL,
  CHECK (status = 'running' OR ended_at IS NOT NULL),
  CHECK (status <> 'exited' OR exit_code IS NOT NULL),
  CHECK ((gate_type IS NULL) = (gate_scope IS NULL))
);
CREATE INDEX ix_sandbox_execs__agent_exec ON sandbox_execs (agent_execution_id, started_at) WHERE agent_execution_id IS NOT NULL;
CREATE INDEX ix_sandbox_execs__task ON sandbox_execs (task_id, started_at) WHERE task_id IS NOT NULL;
CREATE INDEX ix_sandbox_execs__run ON sandbox_execs (run_id, started_at) WHERE run_id IS NOT NULL;
CREATE INDEX ix_sandbox_execs__sandbox ON sandbox_execs (sandbox_id, started_at);
CREATE UNIQUE INDEX ux_sandbox_execs__step ON sandbox_execs (agent_execution_id, step_no) WHERE step_no IS NOT NULL;
```
Purpose: the evidence ledger for command execution. The worker writes the row at exec start and updates it once at exit; it is immutable afterwards. Report validation (04 §7.5) requires every `self_checks[].exec_ref` to belong to the same `agent_execution_id`, and reads `exit_code` from here, never from the report. Gate results and debug reports (`pre_fix_exec_ref`, `post_fix_exec_ref`) reference these ids.

```sql
CREATE TABLE preview_sessions (
  id               uuid PRIMARY KEY,
  TENANT(project),
  public_id        text NOT NULL CHECK (public_id ~ '^[a-z2-7]{26}$'),   -- 26-char base32, ≥ 128 random bits (08 §D3); used in the host name
  sandbox_id       uuid NOT NULL REFERENCES sandbox_environments(id) ON DELETE CASCADE,
  commit_sha       char(40) NOT NULL,
  source_ref       text NOT NULL CHECK (source_ref IN ('checkpoint','run_head','main')),
  routes           jsonb NOT NULL DEFAULT '[]',  -- ordered RouteEntry[] {path_prefix, service, upstream_host, upstream_port} (08 §D3)
  status           text NOT NULL DEFAULT 'starting' CHECK (status IN ('starting','ready','error','stopped','expired')),   -- 08 §D1
  stop_reason      text NULL CHECK (stop_reason IN ('user','idle','max_lifetime','project_deleted','revoked','error')),
  token_hash       bytea NOT NULL,               -- binds aifp_pv cookies; rotated on restart/revoke (09 SC-35)
  runtime_errors_count integer NOT NULL DEFAULT 0,
  idle_timeout_s   integer NOT NULL DEFAULT 1800,
  last_activity_at timestamptz NULL,             -- reported via runner callback (08 §D2–D3)
  expires_at       timestamptz NOT NULL,         -- ≤ created_at + 4 h
  stopped_at       timestamptz NULL,
  created_by       uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (public_id)
);
CREATE UNIQUE INDEX ux_preview_sessions__one_active ON preview_sessions (project_id) WHERE status IN ('starting','ready','error');  -- v1: one per project
CREATE INDEX ix_preview_sessions__org_active ON preview_sessions (organization_id) WHERE status IN ('starting','ready','error');
```
Purpose: preview session state. The gateway does **not** read this table. It resolves `public_id` through `sandbox-runner` `GET /internal/routes/{preview_id}`, and the worker registers and deregisters routes there (08 §D3). The per-organization limit of 3 is checked in the service layer using `ix_preview_sessions__org_active`.

```sql
CREATE TABLE test_runs (
  id                 uuid PRIMARY KEY,
  TENANT(project),
  run_id             uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
  task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
  sandbox_id         uuid NULL REFERENCES sandbox_environments(id) ON DELETE SET NULL,
  exec_id            uuid NULL REFERENCES sandbox_execs(id) ON DELETE SET NULL,   -- the command that produced the report
  suite_kind         text NOT NULL CHECK (suite_kind IN ('unit','api','integration','e2e','regression','equivalence','frontend')),
  is_baseline        boolean NOT NULL DEFAULT false,  -- run on the imported baseline; failures recorded as known (15 §14, 11)
  framework          text NOT NULL,             -- pytest, vitest, jest, playwright, phpunit, xunit, junit
  command            text[] NOT NULL,           -- argv actually executed
  commit_sha         char(40) NOT NULL,
  status             text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','passed','failed','error','cancelled','timed_out')),
  exit_code          integer NULL,
  tests_total        integer NULL,
  tests_passed       integer NULL,
  tests_failed       integer NULL,
  tests_skipped      integer NULL,
  tests_errored      integer NULL,
  coverage_line_pct  numeric(5,2) NULL,
  duration_ms        integer NULL,
  report_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,   -- JUnit XML / JSON report (type junit_report)
  log_ref            text NULL,
  started_at         timestamptz NULL,
  completed_at       timestamptz NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  CHECK (status NOT IN ('passed','failed') OR (exit_code IS NOT NULL AND exec_id IS NOT NULL)),   -- no "passed" without an executed command
  CHECK (status <> 'passed' OR (tests_total >= 1 AND tests_failed = 0 AND tests_errored = 0))      -- 08 §B3 rule 1
);
CREATE INDEX ix_test_runs__project ON test_runs (project_id, created_at DESC);
CREATE INDEX ix_test_runs__run ON test_runs (run_id);
CREATE INDEX ix_test_runs__baseline ON test_runs (project_id, suite_kind) WHERE is_baseline;
```

```sql
CREATE TABLE test_results (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  TENANT(project),
  test_run_id       uuid NOT NULL REFERENCES test_runs(id) ON DELETE CASCADE,
  test_id           text NOT NULL,              -- framework node id 'tests/test_cart.py::test_add_item'
  name              text NOT NULL,
  file_path         text NULL,
  status            text NOT NULL CHECK (status IN ('passed','failed','skipped','error')),
  flaky             boolean NOT NULL DEFAULT false,   -- failed, then passed on isolated re-run (08 §B3 rule 6)
  duration_ms       integer NULL,
  failure_message   text NULL,                  -- first 4 KiB, redacted
  failure_trace_ref text NULL,
  requirement_keys  text[] NOT NULL DEFAULT '{}' -- parsed from test markers, e.g. @pytest.mark.req("REQ-0012")
);
CREATE INDEX ix_test_results__run_status ON test_results (test_run_id, status);
CREATE INDEX ix_test_results__req ON test_results USING gin (requirement_keys);
```
Purpose: per-test outcomes parsed from machine-readable reports. Never parsed from LLM text (08 §B3 rule 8).

```sql
CREATE TABLE quality_gate_results (
  id                 uuid PRIMARY KEY,
  TENANT(project),
  run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
  gate_type          text NOT NULL CHECK (gate_type IN ('requirements_coverage','install','compile','db_migration','backend_start',
                       'frontend_start','unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',
                       'code_review','build','runtime','equivalence')),
  scope              text NOT NULL CHECK (scope IN ('task','checkpoint','final')),   -- 08 §B1
  checkpoint_name    text NULL,                 -- for scope 'checkpoint'
  status             text NOT NULL CHECK (status IN ('pass','warn','fail','not_run','error')),
  blocking           boolean NOT NULL,
  is_mandatory       boolean NOT NULL,          -- per mode policy (08 §B2); mandatory not_run blocks at final
  schema_version     smallint NOT NULL DEFAULT 2,
  result             jsonb NOT NULL,            -- full gate result v2 (00 §3.4)
  evidence_exec_ids  uuid[] NOT NULL DEFAULT '{}',   -- sandbox_execs rows behind this result
  evidence_exit_code integer NULL,
  test_run_id        uuid NULL REFERENCES test_runs(id) ON DELETE SET NULL,
  log_ref            text NULL,
  report_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
  commit_sha         char(40) NOT NULL,         -- results never carry over to other commits (08 §B6)
  attempt            integer NOT NULL DEFAULT 1,   -- debug cycle number for checkpoint/final scope
  created_at         timestamptz NOT NULL DEFAULT now(),
  CHECK ((scope = 'checkpoint') = (checkpoint_name IS NOT NULL)),
  CHECK (status IN ('not_run','error') OR gate_type IN ('requirements_coverage','code_review') OR cardinality(evidence_exec_ids) >= 1)
);
CREATE INDEX ix_quality_gate_results__run_gate ON quality_gate_results (run_id, gate_type, created_at DESC);
CREATE INDEX ix_quality_gate_results__commit ON quality_gate_results (project_id, commit_sha, gate_type);
```
Implemented in `0010` (P3 slice 5). It adds `sandbox_execs.output_excerpt`, the last 16 KiB of a command's output, until logs are archived to object storage. `aifp_app` cannot delete `sandbox_execs` rows or change `quality_gate_results` rows. The requirements tables moved to `0015` (after `0014_task_timeout_error_class`).

Purpose: evidence-backed gate outcomes. "Latest per gate type" uses `DISTINCT ON (gate_type) … ORDER BY gate_type, created_at DESC`. Except for the two computed gates, a `pass`/`warn`/`fail` row cannot exist without at least one exec record.

### 4.8 Migration and delivery [P6 migration, P4 basic export, P9 delivery]

```sql
CREATE TABLE migration_jobs (
  id                    uuid PRIMARY KEY,
  TENANT(project),
  run_id                uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
  source_stack          jsonb NOT NULL,          -- e.g. {"backend":"laravel@11","frontend":"blade","db":"mysql@8"} (15 §3)
  target_stack          jsonb NOT NULL,          -- e.g. {"backend":"fastapi","frontend":"react-ts","db":"postgresql@16"}
  source_database       text NULL,               -- denormalised from source_stack.db for filtering
  target_database       text NULL,
  strategy              text NOT NULL CHECK (strategy IN ('incremental','complete')),
  scope                 jsonb NOT NULL DEFAULT '"all"',   -- "all" | {modules[], endpoints[], screens[]}
  preservation          text NOT NULL DEFAULT 'strict' CHECK (preservation IN ('strict','contract','rewrite_ui')),
  data_migration        text NOT NULL DEFAULT 'none' CHECK (data_migration IN ('none','schema_only','schema_and_sample')),
  test_requirements     jsonb NOT NULL DEFAULT '{}', -- {golden_cases_min_per_endpoint: 2, critical_endpoints[], e2e_flows[], equivalence_threshold_pct}
  stage                 text NOT NULL DEFAULT 'analysis' CHECK (stage IN ('analysis','extraction','mapping','planning','scaffold',
                          'db_conversion','module_migration','test_generation','equivalence','fix_loop','reports','done')),   -- progress only; lifecycle = the run's run_status (15 §3)
  app_model_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,   -- current AppModel revision (task_artifacts.type = 'app_model')
  app_model_revision    integer NOT NULL DEFAULT 0,
  mapping_summary       jsonb NOT NULL DEFAULT '{}', -- {constructs_total, mapped, adapted, manual, unsupported}
  modules_total         integer NOT NULL DEFAULT 0,
  modules_done          integer NOT NULL DEFAULT 0,
  equivalence_summary   jsonb NOT NULL DEFAULT '{}', -- {cases_total, cases_passed, pass_pct, threshold_pct}
  created_by            uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  completed_at          timestamptz NULL,
  TIMESTAMPS,
  UNIQUE (run_id)
);
CREATE INDEX ix_migration_jobs__project ON migration_jobs (project_id, created_at DESC);
```
Purpose: migration job definition (15 §3). Its lifecycle status is the owning run's `run_status`, and stage progress events are in `run_events`.

```sql
CREATE TABLE migration_reports (
  id               uuid PRIMARY KEY,
  TENANT(project),
  migration_job_id uuid NOT NULL REFERENCES migration_jobs(id) ON DELETE CASCADE,
  kind             text NOT NULL CHECK (kind IN ('analysis','compatibility','progress','final','limitations')),
  format           text NOT NULL CHECK (format IN ('md','json','html')),
  object_key       text NOT NULL,
  summary          jsonb NOT NULL DEFAULT '{}',
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_migration_reports__job ON migration_reports (migration_job_id, kind);
```

```sql
CREATE TABLE deployment_jobs (
  id          uuid PRIMARY KEY,
  TENANT(project),
  run_id      uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
  target      text NOT NULL CHECK (target IN ('docker_compose_config','github_actions','kubernetes_manifests','external_deploy')),
  status      text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','waiting_approval','running','succeeded','failed','cancelled')),
  approval_id uuid NULL REFERENCES approvals(id) ON DELETE SET NULL,   -- mandatory for external_deploy
  config      jsonb NOT NULL DEFAULT '{}',
  output      jsonb NOT NULL DEFAULT '{}',   -- generated file paths, commit_sha; external: deployment URL
  created_by  uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  TIMESTAMPS,
  CHECK (target <> 'external_deploy' OR approval_id IS NOT NULL OR status IN ('draft','waiting_approval','cancelled'))
);
```
Purpose: v1 generates deployment configuration only. `external_deploy` is Later and always approval-gated.

```sql
CREATE TABLE export_jobs (
  id                  uuid PRIMARY KEY,
  TENANT(project),
  version_id          uuid NOT NULL REFERENCES project_versions(id) ON DELETE CASCADE,   -- checkpoint exported
  kind                text NOT NULL CHECK (kind IN ('source_zip','docs_zip','test_reports','migration_report','project_config','git_push')),
  status              text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','expired')),
  options             jsonb NOT NULL DEFAULT '{}',   -- shape: ExportOptions {include_ai_factory_context, include_reports, include_tests}
  object_key          text NULL,
  size_bytes          bigint NULL,
  sha256              bytea NULL,
  secret_scan         jsonb NULL,                    -- {findings_count, blocked: bool, hard_block: bool, excluded_paths[]} (09 SC-44)
  error               jsonb NULL,
  download_expires_at timestamptz NULL,              -- signed URL validity (24 h)
  requested_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  completed_at        timestamptz NULL,
  rebuild             jsonb NULL                     -- export-rebuild check of a source_zip (migration 0030, P9): {status queued|running|passed|failed|not_run, gates[{gate_type, status, reason}], reason, checked_at}
);
CREATE INDEX ix_export_jobs__project ON export_jobs (project_id, created_at DESC);
```
Purpose: delivery artifacts. No export path ever reads `project_env_secrets`, `provider_credentials`, the `credential_*` columns of `project_sources`, or the ledger tables (14 §10.2).

### 4.9 Platform [P1]

```sql
CREATE TABLE jobs (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  organization_id  uuid NULL,                     -- fairness and quotas; NULL for system jobs
  queue            text NOT NULL DEFAULT 'default' CHECK (queue IN ('default','orchestrator','agents','gates','ingestion',
                     'indexing','sandbox','export','llm_batch','maintenance')),
  job_type         text NOT NULL,                 -- registry below; validated in code (aifp/jobs/registry.py)
  payload          jsonb NOT NULL,
  dedupe_key       text NULL,                     -- e.g. task_execute: '<task_id>:<attempt_no>'
  priority         smallint NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),   -- HIGHER claimed first (08 §A6.1)
  status           text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled','dead')),
  run_after        timestamptz NOT NULL DEFAULT now(),
  attempts         integer NOT NULL DEFAULT 0,
  max_attempts     integer NOT NULL DEFAULT 5,
  locked_by        text NULL,                     -- worker id 'worker-3:pid:slot'
  lease_expires_at timestamptz NULL,              -- claim + 60 s; heartbeat every 15 s (08 §A7.1)
  heartbeat_at     timestamptz NULL,
  lost_count       integer NOT NULL DEFAULT 0,    -- lease expiries; the next claimer runs the recovery path (08 §A14)
  last_error       jsonb NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  finished_at      timestamptz NULL
);
CREATE UNIQUE INDEX ux_jobs__dedupe ON jobs (job_type, dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running');
CREATE INDEX ix_jobs__claim ON jobs (queue, priority DESC, run_after, id) WHERE status = 'queued';
CREATE INDEX ix_jobs__running_by_org ON jobs (organization_id, job_type) WHERE status = 'running';
CREATE INDEX ix_jobs__expired_leases ON jobs (lease_expires_at) WHERE status = 'running';
-- rev 0011: jobs whose deliveries ran out, found by the orchestrator tick (08 §A14)
CREATE INDEX ix_jobs__dead ON jobs (job_type, dedupe_key) WHERE status = 'dead' AND dedupe_key IS NOT NULL;
```
Purpose: the Postgres job queue (ADR-003). It is accessed only with `aifp_system`. Each job handler then opens a tenant transaction with `app.org_id`.

**Job type registry** (`job_type` → queue · creator · owning doc). A new type is a code change plus a row here:

| `job_type` | Queue | Created by | Owner |
|---|---|---|---|
| `run_orchestrate` | orchestrator | RunService (one per active run) | 08 §A6 |
| `task_execute` | agents | RunOrchestrator (one per attempt/continuation; dedupe `task_id:attempt_no`) | 08 §A6 |
| `gate_run` | gates | RunOrchestrator (checkpoint/final gates; dedupe `run_id:checkpoint:cycle`) | 08 §B |
| `run_plan` | agents | RunOrchestrator (a planning run without a plan; dedupe `plan:run_id`) | 04 §10.4 |
| `run_triage` | agents | RunOrchestrator (a triage round; dedupe `triage:run_id:round`) | 04 §10.5 |
| `ingest_document` | ingestion | api (per upload) | 03 §8.1, 14 §6 |
| `credential_test` | default | api (credential create/rotate, `POST …/test`; dedupe `credential_id:key version`) | 09 SC-15, 13 §2.22 |
| `index_codebase` | indexing | WorkspaceService (merge/import) | 14 §7 |
| `compute_embeddings` | indexing | indexer, when enabled | 14 §7.4 |
| `import_repository` | sandbox | api (`/repository`, `/repository/upload`) | 09 SC-29..31 |
| `preview_start`, `preview_stop` | sandbox | api | 08 §D |
| `export_project` | export | api (`/exports`) | 09 SC-44 |
| `batch_llm` | llm_batch | LLM gateway batcher | 07 §10 |
| `model_onboarding` | default | admin model enable / verify-pricing | 06 §8.3 |
| `refresh_models` | maintenance | daily cron | 06 §7.2 |
| `reap` | maintenance | worker cron (60 s, advisory-locked): expired job leases, sandboxes, previews, approvals/questions, reservations | 07 §7.4, 08 §A14, §C10 |
| `usage_rollup` | maintenance | cron (60 s watermark) | 07 §11.1 |
| `partition_maintenance` | maintenance | daily cron | §6 |
| `archive_events` | maintenance | daily cron | §6 |
| `rewrap_deks` | maintenance | KEK rotation | 09 SC-17 |
| `purge_project`, `purge_organization` | maintenance | deletion windows | §11 |
| `export_audit_logs` | export | `/orgs/{id}/audit-logs/export` | 13 §2.25 |

```sql
CREATE TABLE idempotency_keys (                -- addition to 03 list
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  key             text NOT NULL CHECK (length(key) BETWEEN 8 AND 128),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  method_path     text NOT NULL,                -- 'POST /api/v1/projects/{id}/execute'
  request_sha256  bytea NOT NULL,
  response_status integer NULL,                 -- NULL while in flight
  response_body   jsonb NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  expires_at      timestamptz NOT NULL,         -- created_at + 24 h
  PRIMARY KEY (user_id, key)
);
```
Purpose: `Idempotency-Key` support for job-creating POSTs (13 §1.7). Used since P8 slice 10 by `POST /exports`, `/versions` and `/versions/{id}/restore`: the row is claimed and its response stored in the endpoint's own transaction, so a request the api did not commit leaves no row. Run-starting POSTs keep the key on `execution_runs` instead. The worker's `idempotency_expiry` task deletes rows past `expires_at` hourly.

```sql
CREATE TABLE audit_logs (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  organization_id uuid NULL REFERENCES organizations(id) ON DELETE SET NULL,  -- kept after org purge (anonymised), see §9
  project_id      uuid NULL,
  actor_type      text NOT NULL CHECK (actor_type IN ('user','api_token','system','agent')),
  actor_id        text NULL,                      -- user id / token id / worker id / agent_execution id
  action          text NOT NULL CHECK (action ~ '^[a-z_]+(\.[a-z_]+)+$'),   -- 'project.delete', 'credential.create'
  target_type     text NULL,
  target_id       text NULL,
  outcome         text NOT NULL DEFAULT 'success' CHECK (outcome IN ('success','denied','failure')),
  ip              inet NULL,
  user_agent      text NULL,
  request_id      text NULL,
  details         jsonb NOT NULL DEFAULT '{}',    -- never contains secrets (redaction processor, 09)
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_logs__org_time ON audit_logs (organization_id, created_at DESC);
CREATE INDEX ix_audit_logs__project_time ON audit_logs (project_id, created_at DESC) WHERE project_id IS NOT NULL;
CREATE INDEX ix_audit_logs__action ON audit_logs (organization_id, action, created_at DESC);
```

## 5. Key SQL patterns

### 5.1 Job queue: claim, heartbeat, reap

```sql
-- Claim up to :n jobs (worker loop, aifp_system). Order (08 §A6.1): priority DESC, then least-active organization
-- (running task_execute jobs per org), then run_after.
WITH active AS (
  SELECT organization_id, count(*) AS n FROM jobs
  WHERE status = 'running' AND job_type = 'task_execute' GROUP BY organization_id
),
next AS (
  SELECT j.id FROM jobs j LEFT JOIN active a ON a.organization_id = j.organization_id
  WHERE j.status = 'queued' AND j.queue = ANY(:queues) AND j.run_after <= now()
  ORDER BY j.priority DESC, COALESCE(a.n, 0) ASC, j.run_after, j.id
  FOR UPDATE OF j SKIP LOCKED
  LIMIT :n
)
UPDATE jobs j
SET status = 'running', locked_by = :worker_id, lease_expires_at = now() + interval '60 seconds',
    heartbeat_at = now(), attempts = j.attempts + 1, updated_at = now()
FROM next WHERE j.id = next.id
RETURNING j.*;
-- Since P10 slice 1 (E10.1) the order after priority is each job's turn: its organization's running
-- task_execute jobs plus its place among that organization's ready jobs (1st, 2nd, ...), so one claim takes
-- every organization's first job before anyone's second. Only each organization's first :n ready jobs are
-- ranked, read in order from ix_jobs__queued_org (rev 0035):
--   (COALESCE(organization_id, nil), priority DESC, run_after, id) WHERE status = 'queued'
-- Measured on 20 000 queued jobs over 50 organizations: 30 ms median per claim of 8 (the previous order: 39 ms).

-- Heartbeat every 15 s while the handler runs. Zero rows = lease lost → handler aborts at the next safe point
UPDATE jobs SET lease_expires_at = now() + interval '60 seconds', heartbeat_at = now(), updated_at = now()
WHERE id = :id AND locked_by = :worker_id AND status = 'running';

-- Complete / fail with exponential backoff (2^attempts × 10 s, capped at 15 min, ±20% jitter in app)
UPDATE jobs SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
                run_after = now() + make_interval(secs => :backoff_s), locked_by = NULL, lease_expires_at = NULL,
                last_error = :error, updated_at = now()
WHERE id = :id AND locked_by = :worker_id;

-- Reaper (part of `reap`): reclaim jobs whose worker died; the next claimer runs the recovery path (08 §A14)
UPDATE jobs SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
                locked_by = NULL, lease_expires_at = NULL, lost_count = lost_count + 1, updated_at = now()
WHERE status = 'running' AND lease_expires_at < now();
```
Per-project and per-organization concurrency caps (08 §A6.2) are enforced by the orchestrator tick when it dispatches tasks, not by the claim query.

### 5.2 Task dispatch and file leases

```sql
-- Dispatch (inside the orchestrator tick, run row locked FOR UPDATE; 08 §A6.3)
BEGIN;
SELECT pg_advisory_xact_lock(hashtextextended(:project_id::text, 0));            -- serialise lease decisions per project
SELECT path_glob, task_id FROM file_leases
WHERE project_id = :project_id AND released_at IS NULL AND expires_at > now();
-- app: conservative glob intersection vs :owned_paths (08 §A7.2). On overlap: task stays 'ready', try next tick.
INSERT INTO file_leases (id, organization_id, project_id, run_id, task_id, path_glob, expires_at)
SELECT gen_id, :org_id, :project_id, :run_id, :task_id, g, now() + interval '60 seconds' FROM unnest(:owned_paths) g;
UPDATE execution_tasks SET status = 'running', started_at = COALESCE(started_at, now())
WHERE id = :task_id AND status = 'ready';
INSERT INTO jobs (organization_id, queue, job_type, payload, dedupe_key, priority)
VALUES (:org_id, 'agents', 'task_execute', :payload, :task_id || ':' || :attempt_no, :priority)
ON CONFLICT DO NOTHING;                                                           -- dedupe (ux_jobs__dedupe)
COMMIT;

-- The task_execute heartbeat also extends the task's leases
UPDATE file_leases SET expires_at = now() + interval '60 seconds'
WHERE task_id = :task_id AND released_at IS NULL;

-- Merge recording: merged_commit BEFORE the status change (two-step write, 08 §A14)
UPDATE execution_tasks SET merged_commit = :sha WHERE id = :task_id AND merged_commit IS NULL;
-- … then, in a second transaction:
UPDATE execution_tasks SET status = 'completed', completed_at = now() WHERE id = :task_id AND merged_commit = :sha;
UPDATE file_leases SET released_at = now() WHERE task_id = :task_id AND released_at IS NULL;
```

### 5.3 Events: insert + NOTIFY

```sql
CREATE FUNCTION notify_run_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- payload ≤ 8000 bytes: send ids only; subscribers fetch the row
  PERFORM pg_notify('project_events', NEW.project_id::text || ':' || NEW.id::text);
  RETURN NULL;
END $$;

CREATE TRIGGER trg_run_events_notify AFTER INSERT ON run_events
  FOR EACH ROW EXECUTE FUNCTION notify_run_event();
-- NOTIFY is delivered only on COMMIT, so subscribers never see events of rolled-back state changes.
-- The orchestrator additionally uses NOTIFY run_wakeup '<run_id>' on task completion, approvals, answers, cancel/pause (08 §A6.3).

-- SSE backfill (13 §3)
SELECT id, type, run_id, task_id, payload, created_at
FROM run_events WHERE project_id = :project_id AND id > :last_event_id
ORDER BY id LIMIT 1000;
```
Log lines are batched (≤ 10 lines or 250 ms) into one log event (03 §10).

### 5.4 Budget reservation, settlement, release

Budget rows of the whole scope chain (organization → project → run → task) are locked **in a fixed order (`scope_level`, then `id`)** to avoid deadlocks (07 §7.3).

```sql
-- RESERVE before an LLM call. :chain = ids of the existing org, project, run and task budgets
BEGIN;
SELECT id, scope_type, limit_usd, limit_tokens, reserved_usd, spent_usd, reserved_tokens, spent_tokens, policy,
       retry_spent_usd, retry_spent_tokens, max_retry_budget_pct
FROM budgets WHERE id = ANY(:chain) ORDER BY scope_level, id FOR UPDATE;
-- app, per row with a limit: available = limit − spent − reserved; require :reserve ≤ available.
-- app, task row when :is_retry: require retry_spent_tokens + :reserve_tokens ≤ max_retry_budget_pct/100 × limit_tokens
--      (else BudgetDenied(scope='retry') → task blocked 'retry_budget_exhausted', 07 §7.5)
-- on violation apply the policy of the innermost exhausted scope (07 §7.6):
--      stop → BudgetDenied; pause_for_approval → approvals(kind='budget_overrun'); downgrade_tier → router re-selects (06 §6.8)
UPDATE budgets SET reserved_usd = reserved_usd + :reserve_usd, reserved_tokens = reserved_tokens + :reserve_tokens
WHERE id = ANY(:chain);
INSERT INTO cost_records (id, organization_id, project_id, run_id, task_id, agent_execution_id, budget_id,
                          kind, amount_usd, tokens, is_retry, is_batch, expires_at)
VALUES (:reservation_id, :org, :project, :run, :task, :exec, :innermost_budget_id,
        'reservation', :reserve_usd, :reserve_tokens, :is_retry, :is_batch,
        now() + CASE WHEN :is_batch THEN interval '24 hours' ELSE interval '15 minutes' END);
COMMIT;

-- SETTLE after the call (success or failure: failed calls are billed for whatever the provider reports)
BEGIN;
SELECT id FROM budgets WHERE id = ANY(:chain) ORDER BY scope_level, id FOR UPDATE;
UPDATE budgets
SET reserved_usd       = GREATEST(reserved_usd - :reserve_usd, 0),
    reserved_tokens    = GREATEST(reserved_tokens - :reserve_tokens, 0),
    spent_usd          = spent_usd + :actual_usd,
    spent_tokens       = spent_tokens + :actual_tokens,
    retry_spent_usd    = retry_spent_usd    + CASE WHEN :is_retry AND scope_type = 'task' THEN :actual_usd ELSE 0 END,
    retry_spent_tokens = retry_spent_tokens + CASE WHEN :is_retry AND scope_type = 'task' THEN :actual_tokens ELSE 0 END,
    exhausted_at       = CASE WHEN exhausted_at IS NULL AND limit_usd IS NOT NULL AND spent_usd + :actual_usd >= limit_usd
                              THEN now() ELSE exhausted_at END
WHERE id = ANY(:chain)
RETURNING id, scope_type, limit_usd, spent_usd, last_warned_pct, exhausted_at;
-- app: for each row, compute pct = spent/limit; on crossing 80/90/100 above last_warned_pct → UPDATE last_warned_pct,
--      emit budget.warning / budget.exhausted (07 §7.4)
INSERT INTO cost_records (…, kind, reservation_id, amount_usd, tokens, usage_source, model_usage_id)
VALUES (…, 'settlement', :reservation_id, :actual_usd, :actual_tokens, :usage_source, :model_usage_id);
UPDATE model_usage SET settlement_status = 'settled' WHERE id = :model_usage_id;
COMMIT;

-- RELEASE expired reservations (reap, every minute): crashed calls never leak budget
WITH expired AS (
  SELECT r.* FROM cost_records r
  WHERE r.kind = 'reservation' AND r.expires_at < now()
    AND NOT EXISTS (SELECT 1 FROM cost_records c WHERE c.reservation_id = r.id)
  FOR UPDATE OF r SKIP LOCKED LIMIT 500
)
-- app, per row: lock its budget chain (same order), subtract reserved amounts, insert kind='release',
--      mark the related model_usage row settlement_missing for reconciliation
SELECT id, budget_id, amount_usd, tokens FROM expired;
```
The reservation is `est_input_uncached × p_in + est_cache_read × p_cache_read + est_cache_write × p_cache_write + max_tokens × p_out` (07 §7.3), so it is conservative and parallel agents cannot jointly overspend. Hot-row contention on the organization budget is acceptable at v1 concurrency (≤ ~50 concurrent calls). The P10 mitigation is to pre-allocate run budgets from the project in chunks.

*Implemented* in `aifp/llm/budget.py` (P2 slice 3) as written above. Model usage rows of a call carry `metadata.reservation_id`. Since P8 slice 8 the reaper uses it to find what the call recorded. With rows, it settles the reservation with their cost and tokens (cache reads at a tenth, as the gateway counts them) and emits the budget events crossed; without, it releases the reservation and marks any rows `settlement_missing`. It walks `parent_budget_id` from the reservation's budget to find the chain, and `ensure_chain` keeps a project's parent pointing at the current month's organization row.

### 5.5 Requirement coverage

```sql
-- Inputs for the requirements_coverage gate (08 §B4); impl_status is then written by code
WITH reqs AS (
  SELECT id, req_key, priority FROM project_requirements
  WHERE project_id = :project_id AND kind IN ('functional','acceptance_criterion')
    AND req_status IN ('confirmed','draft') AND priority <> 'wont'
),
impl AS (
  SELECT DISTINCT l.requirement_id FROM requirement_links l
  JOIN execution_tasks t ON t.id = l.target_id AND l.target_kind = 'task'
  WHERE l.relation = 'implemented_by' AND t.run_id = :run_id AND t.status = 'completed'
),
tests AS (
  SELECT l.requirement_id,
         count(*)                                   AS linked,
         count(*) FILTER (WHERE tr.status = 'passed') AS passed
  FROM requirement_links l
  JOIN test_results tr ON tr.test_id = l.target_ref AND tr.project_id = l.project_id
  JOIN test_runs r ON r.id = tr.test_run_id AND r.commit_sha = :final_commit_sha AND NOT r.is_baseline
  WHERE l.relation = 'verified_by' AND l.target_kind = 'test'
  GROUP BY l.requirement_id
)
SELECT q.id, q.req_key, q.priority,
       (q.id IN (SELECT requirement_id FROM impl))          AS has_impl,
       COALESCE(t.linked, 0) AS tests_linked, COALESCE(t.passed, 0) AS tests_passed
FROM reqs q LEFT JOIN tests t ON t.requirement_id = q.id;
-- code (08 §B4): blocked/needs_human_input if a linked task is blocked or waiting(human_input);
--   implemented ⇔ has_impl ∧ tests_linked ≥ 1 ∧ tests_passed = tests_linked; partial ⇔ has_impl; else not_implemented
```
Agents propose `impl_status` in reports. Only this computation writes it (04 §7.5, 08 §B4).

### 5.6 Cursor (keyset) pagination

```sql
-- Default ordering: newest first by UUIDv7 id (time-ordered). Cursor = base64url({"id": "<last id>"})
SELECT * FROM projects
WHERE organization_id = :org_id AND deleted_at IS NULL
  AND (:cursor_id IS NULL OR id < :cursor_id)
ORDER BY id DESC
LIMIT :limit + 1;                 -- the extra row tells the API whether next_cursor is set

-- Custom sort (e.g. last_activity_at): composite cursor {"v": "<sort value>", "id": "<id>"}
SELECT * FROM projects
WHERE organization_id = :org_id AND deleted_at IS NULL
  AND (:v IS NULL OR (last_activity_at, id) < (:v, :cursor_id))
ORDER BY last_activity_at DESC, id DESC
LIMIT :limit + 1;
```
`OFFSET` pagination is not used anywhere. Event streams paginate by `bigint id`.

## 6. Partitioning and retention

| Table | Partitioning | Hot retention | Then |
|---|---|---|---|
| `run_events` | Monthly `RANGE (created_at)` **from P1** | 30 days | Archived per run to `objects/{org}/{project}/logs/{run_id}.jsonl.gz` (03 §9). Partitions older than 60 days are detached and dropped once every run in them is archived. |
| `agent_messages` | Monthly from P3 | 90 days (org-configurable `data_retention_days`) | Archived per agent execution to object store; the transcript view falls back to the archive. |
| `sandbox_execs` | Plain; revisit in P10 | Rows 180 days; stdout/stderr archives 90 days (configurable) | `log_ref` resolves to "archived/expired" after deletion; gate results keep exit codes in `result`. |
| `model_usage` | Plain table until ~50M rows (P10), then monthly | 13 months | Rolled up in `token_usage` (kept indefinitely). |
| `test_results`, `audit_logs`, `code_edges` | Plain; revisit in P10 | `test_results` 180 days; `audit_logs` 1 year (configurable) | Audit logs are exported to the object store before deletion. |

Partitions are created **two months ahead** by `partition_maintenance` (no `pg_partman` dependency). Partitioned tables need the partition key in the PK, hence `PRIMARY KEY (id, created_at)`. The identity sequence keeps `id` globally monotonic for `Last-Event-ID`.

## 7. Alembic migration plan

Migrations are linear (no branches) and live in `platform/backend/migrations/versions/`. Each revision enables RLS and creates `tenant_isolation` policies for the tables it creates. Each revision has a tested downgrade, except partition maintenance.

| Rev | Name | Contents | Phase |
|---|---|---|---|
| 0001 | `extensions_helpers` | `citext`, `pg_trgm`, `vector`; `set_updated_at()`. DB roles come from `platform/deploy/postgres/init/01-roles.sql` (12 §10.1); the sealed-column grant helper ships with 0005, the first revision with sealed columns | P1 ✅ |
| 0002 | `iam` | `users`, `organizations`, `organization_members` (+ `own_memberships_read`, deferred keep-one-owner trigger), `user_sessions`, `user_tokens`, `api_tokens` | P1 ✅ |
| 0003 | `projects_documents` | `projects`, `project_members`, `project_sources` (without credential columns), `project_versions`, `project_documents`, `document_chunks` (incl. scan/quarantine columns; populated from P3); `aifp_project_org()` (§2) | P1 ✅ |
| 0004 | `platform_core` | `jobs` (tenant enqueue/read; claim as `aifp_system`), `audit_logs` (tenant read, insert with own or NULL org), `idempotency_keys`, `run_events` (partitioned: current month + 2) + `notify_run_event` trigger | P1 ✅ |
| 0005 | `providers_credentials` | `model_providers`, `provider_credentials` (sealed columns + grants, provider-scope trigger); `migrations/sql.py::sealed_column_grants` | P1 ✅ |
| 0006 | `api_tokens` | `api_tokens` completed for 09 SC-03: `last_used_ip`, required expiry ≤ 90 days, scope/name/prefix checks, column grants (hash unreadable; the app updates only revocation/last-use columns), `own_api_tokens_read`/`own_api_tokens_revoke`, `aifp_api_token_lookup()` (§4.1) | P1 ✅ |
| 0007 | `llm_registry_ledger` | `model_configurations`, `routing_policies`, `model_usage`, `token_usage`, `budgets`, `cost_records`; platform-admin write policies, scope/visibility triggers, ledger grants (§4.6) | P2 ✅ |
| 0008 | `memory` | `project_memory` (append-only grants for `aifp_app`), `maintenance_watermarks` (system-only progress markers for worker maintenance jobs) (§4.5) | P2 ✅ |
| 0009 | `orchestration` | `agent_definitions`, `execution_runs`, `execution_tasks`, `task_dependencies`, `agent_executions`, `agent_messages` (partitioned), `task_artifacts`, `approvals`, `human_questions`, `file_leases`; deferred FKs to runs, budgets, model configs, routing policies (§4.4) | P3 ✅ |
| 0010 | `execution_quality` | `sandbox_environments`, `sandbox_execs` (plus `output_excerpt`), `test_runs`, `test_results`, `quality_gate_results`; `aifp_app` cannot delete execs or change gate results (§4.7) | P3 ✅ |
| 0011 | `job_recovery` | `ix_jobs__dead`: a partial index on `jobs (job_type, dedupe_key) WHERE status = 'dead'`, so the orchestrator finds jobs whose deliveries ran out (08 §A14) | P3 ✅ |
| 0012 | `code_index` | `codebase_indexes`, `code_files` (incl. scan columns, populated P5), `code_symbols` (plus `ix_code_symbols__name_trgm`), `code_edges`, `embeddings` (ANN indexes created on demand). Moved before the requirements tables, which P3 does not need | P3 ✅ (basic index; full extractors P5) |
| 0013 | `context_error_classes` | `agent_executions.error_class` gains `context_full` (a history checkpoint) and `context_overflow` (07 §5.6-5.7) | P3 ✅ |
| 0014 | `task_timeout_error_class` | `agent_executions.error_class` gains `task_timeout`: the task's total across attempts ran out (08 §A9) | P3 ✅ |
| 0015 | `requirements_architecture` | `project_requirements`, `requirement_links`, `project_architectures`, `project_modules`. Moved after the execution tables, which P3 needs first | P4 ✅ |
| 0016 | `preview_export_secrets` | `preview_sessions`, `export_jobs`, `project_env_secrets` | P4 |
| 0017 | `source_credentials` | `project_sources`: `history_fetched`, `credential_*` columns + grants, `import_report`, `auth_kind` CHECK extended to `token_remembered` | P5 |
| 0018 | `migration` | `migration_jobs`, `migration_reports` | P6 |
| 0019 | `delivery` | `deployment_jobs`; export kinds extended | P9 |
| 0020 | `scale` | `model_usage` partitioning, `sandbox_execs` partitioning if needed, covering indexes from production query plans | P10 |

Rules: no destructive change without a two-step migration (expand → migrate → contract across releases). Large backfills run as `maintenance` jobs, not inside Alembic. CI runs `alembic upgrade head`, then `downgrade -1`, then `upgrade head` against a fresh database, and asserts RLS on every tenant table and the sealed-column grants.

## 8. Seed data

Seeds are idempotent (`INSERT … ON CONFLICT DO NOTHING`), run by `aifp seed` after migrations, and never overwrite admin-edited rows.

| Seed | Source of truth | Notes |
|---|---|---|
| `agent_definitions` (16 built-in roles, `organization_id = NULL`, `version = 1`) | `platform/playbooks/agents/*.yaml` + `manifest.yaml` (04 §5) | `role_kind`, default tier/effort and escalation per 04 §4.1; `allowed_tools` per 04 §4.2; `output_schema` per 04 §7.5/§11 |
| `model_providers`, `model_configurations` (platform scope) | `platform/backend/aifp/llm/seed/models.yaml` (06 §5.2) | Rows are inserted with `pricing_status = 'unverified'` until an admin completes verification (06 §8.3). Seeded prices are the reference list prices from 00 §3.6; derived cache prices are listed in `price_derived`. `claude-fable-5-1` is inserted `enabled = false`. OpenAI, Gemini and OpenAI-compatible providers are seeded `status = 'disabled'` without models. |
| `routing_policies` (platform default, `is_active = true`) | `platform/backend/aifp/llm/seed/routing.yaml` (06 §6.4, §9) | Holds the default `task_type` table |
| `budgets` | Created on demand from defaults in 07 §7.1 | Org: no limit, `stop`. Project: USD 25 lifetime, `pause_for_approval`, warn 80% (overridable via `organizations.settings.default_project_budget_usd`). Run: created at run start, inherits. Task: created at plan insertion, `limit_tokens = 400000`, `stop`, `max_retry_budget_pct = 30` |

## 9. Audit logging

**Writers.** The `audit` service (`aifp/iam/audit.py`) is called explicitly by services. A DB trigger additionally guards immutability:

```sql
CREATE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END $$;
CREATE TRIGGER trg_audit_logs_immutable BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION audit_logs_immutable();
REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM aifp_app;
-- retention deletion runs as aifp_owner via a maintenance job that disables the trigger in a dedicated transaction after export
```

**One exception to append-only (migration `0031`, P9 slice 9).** The organization purge (§11 step 4) anonymises the organization's entries in place. The trigger lets an `UPDATE` through only in a transaction that set `aifp.audit_anonymise = 'on'`, only when `organization_id`, `ip` and `user_agent` become NULL, and only when every other column except `details` is unchanged. `aifp_app` still has no `UPDATE` on the table, so in practice only the purge job (`aifp_system`) can do it. Deletes stay blocked.

**Hash chain (migration `0032`, P8 slice 12; 09 SC-43).** Every entry is linked to the one before it in its chain:
- **Columns:**
  - `chain_key`: the organization's id, or the nil UUID for entries without one. It is kept when the entry is anonymised.
  - `chain_seq`: 1, 2, 3, … within the chain.
  - `prev_hash`, and `hash = sha256(prev_hash || audit_entry_content(entry))`.
- **Content hashed:** `audit_entry_content` is a canonical JSON array of the columns. The time goes in as epoch microseconds, so no time zone enters it.
- **Linking:** a `SECURITY DEFINER` insert trigger links each entry through `audit_chain_heads (chain_key, seq, hash)`. It locks the chain's head row until the writing transaction ends, so concurrent writers link in commit order; `aifp_app` has no access to the heads.
- **Unique index:** `(chain_key, chain_seq)`.
- **Anonymising:** the update may not change the chain columns.
- **Existing entries** were chained by the migration in id order per chain.
- **Checking:** `python -m aifp.manage audit-verify` (`aifp/iam/audit_chain.py`) reports, per chain:
  - numbers missing;
  - broken links;
  - altered content (not checked for anonymised entries, whose links still are);
  - a head that does not name the last entry.
- **The purge's anchor:** the organization purge records the purged chain's head in `org.purge` (`audit_chain: {seq, hash}`), in the nil chain.

**Retention (migration `0034`, P8 slice 14; 09 SC-43).**
- **Chain base:** `audit_chain_heads` gains `base_seq` and `base_hash`, the last entry removed (0 and NULL until then). A pruned chain starts at `base_seq + 1`, linked to `base_hash`, and the verifier starts there. `aifp_system` may update only these two columns.
- **The delete exception:** the immutability trigger allows a `DELETE` only in a transaction that set `aifp.audit_retention = 'on'`, and only for entries older than 30 days.
- **The job:** the worker's `audit_retention` task, every 6 hours, up to 20 000 entries per run. It exports, then deletes the prefix of each chain older than `AIFP_AUDIT_RETENTION_DAYS` (09 SC-43).

**Audited actions (minimum set; the full event list is in 09):** `auth.login`, `auth.login_failed`, `auth.logout`, `auth.password_reset`, `user.update`, `org.create`, `org.update`, `org.member.add|update|remove`, `org.invite.create|accept`, `api_token.create|revoke`, `project.create|update|delete|restore|purge`, `project.member.add|update|remove`, `env_secret.create|replace|delete`, `document.upload|delete|download|quarantined|released`, `source.import`, `source.credential_remembered|cleared`, `run.start|cancel|pause|resume`, `task.retry|skip`, `approval.approve|reject`, `question.answer`, `provider.create|update|delete`, `credential.create|rotate|delete|test`, `model_config.create|update|verify_pricing`, `routing_policy.update`, `budget.update`, `checkpoint.create|restore`, `preview.start|stop`, `terminal.open|close`, `export.create|download|blocked`, `admin.*` (every platform-admin action), and every `aifp_system` cross-tenant operation except the routine claim/reap loop. Authorisation denials on sensitive endpoints are logged with `outcome = 'denied'`.

## 10. Backup and restore

The full procedures are in [12](12_DEPLOYMENT_ARCHITECTURE.md). Database-relevant facts:

- PostgreSQL: nightly base backup plus continuous WAL archiving to object storage. This gives point-in-time recovery.
- **Workspaces are data, not cache.** Agent commits exist only in the workspace git repository until exported. Every checkpoint (`project_versions`) therefore uploads a `git bundle` (`bundle_object_key`). A workspace can be rebuilt from its latest bundle; RPO = last checkpoint (14 §12.2).
- Object storage: versioning enabled on the bucket. Documents and exports are immutable keys.
- Sealed values are backed up as ciphertext only. Restores require the KEK private keys (`AIFP_MASTER_KEY` generations) held outside the database backup (09 SC-14/17).
- Restore drill: quarterly. Restore DB to PITR → restore workspaces from bundles → reconcile `sandbox_environments` (mark all `destroyed`) → resume interrupted runs through the normal recovery path (08 §A14).

## 11. Data lifecycle: project deletion

1. `DELETE /api/v1/projects/{id}` (maintainer): set `projects.deleted_at`, cancel the active run (08 §A10), stop sandboxes and preview sessions (`stop_reason = 'project_deleted'`), release leases, write the audit entry. Returns `202`. **Secret material is cleared immediately:** `project_env_secrets` rows are deleted and `project_sources.credential_*` columns set to NULL.
2. **7-day restore window:** `POST /api/v1/projects/{id}/restore` clears `deleted_at`. Restored projects come back `paused` if a run was cancelled; env secrets must be re-entered.
3. **Purge job** (`purge_project`, `aifp_system`, after 7 days):
   1. Delete object-store prefixes `objects/{org}/{project}/` (documents, logs, exec archives, exports, bundles, prompts that only this project referenced).
   2. Destroy remaining sandboxes and delete `WORKSPACE_ROOT/{org}/{project}`.
   3. Delete high-volume children in batches of 10k (`run_events`, `agent_messages`, `sandbox_execs`, `test_results`, `code_edges`, `embeddings`, `model_usage`) to avoid long transactions.
   4. `DELETE FROM projects WHERE id = :id`; remaining children cascade.
   5. `token_usage` and `cost_records` aggregates for the organization's billing history keep `project_id`, but the project name is dropped. Audit logs are retained with `target_id` only.
4. Organization deletion follows the same pattern with a 30-day window. It then purges all projects and anonymises audit logs (`organization_id` set NULL, `details` scrubbed of names).

**Implementation notes (P9 slices 2 and 3, `aifp/orchestrator/lifecycle.py`).**

- **At deletion (step 1, slice 3):** in the deleting transaction the project's active run is asked to cancel (`cancel_reason = 'project_deleted'`; the orchestrator stops its tasks and sandboxes and releases its leases as for any cancel) and its preview is stopped (`stop_reason = 'project_deleted'`, cleanup queued). `create_run` refuses a deleted project (`404`), so nothing starts a run during the restore window, not even the platform (a readiness round, a resume). A restored project does not resume the cancelled run: a person starts a new one, and the project's status is the one the cancelled run left. There are no env secrets or stored source credentials to clear yet (`project_env_secrets` does not exist; Git import tokens are not kept).

- **Queueing:** a worker maintenance task (`project_purge`, hourly, one worker at a time) queues one `purge_project` job per project deleted more than 7 days ago (`maintenance` queue, deduplicated per project, up to 100 per pass).
- **The job** (`aifp_system`) checks again that the project is still deleted and past its window, then removes, in this order, so a retry finishes a failure part-way: its objects (`ObjectStore.delete_project`: the whole `objects/{org}/{project}/` prefix, batched deletes on S3), what the sandbox runner still holds for its open sandboxes, its repository and worktrees (`WorkspaceService.delete_project`), its `run_events`, `agent_messages`, `sandbox_execs`, `test_results`, `code_edges`, `embeddings` and `model_usage` in batches of 10 000 (one transaction each), and last the project row under a row lock, whose other children cascade. The last step and the `project.purge` audit entry (actor `system`; the counts of objects, rows and released sandboxes) are one transaction. A project restored before the job runs, or already purged, is skipped.
- **Usage history (step 3.5):** in that last transaction the project's `token_usage` rows are folded into the organization's rows without a project (summed per run, day, model and role), so the organization's usage and cost totals stay; a purged project has had no usage for the whole window, so the rollup never recomputes those days. **Difference from the text above:** `cost_records` are not kept. Each belongs to its innermost budget (the project's, run's or task's), which goes with the project; the organization budget keeps its `spent_usd` and `spent_tokens`.
- **Coming back paused (P10 slice 10):** when the orchestrator completes a cancel whose reason is `project_deleted` or `organization_deleted`, it sets the project `paused`, with `paused_from_status` the run's phase, instead of `completed`/`created`. So a restored project shows what was interrupted, and its run can be continued (`continue_run`) or a new one started; either moves the status on.
  - **At restore:** if the project's latest build run was cancelled by the deletion and the project is not paused yet (a cancel completed before this rule), it is paused then. The `project.restore` audit entry records `paused`.
- **Not done yet:** clearing env secrets at deletion, when they exist; object lifecycle rules in the bucket.

**Implementation notes (P9 slice 9: organization deletion, step 4, `aifp/orchestrator/lifecycle.py`).**

- **Deleting** (`DELETE /orgs/{id}`, owner, browser session only, `202`): in one transaction the organization row and its live projects are locked, every active run is asked to cancel and every preview stopped (`organization_deleted`, migration `0031` adds that stop reason), `organizations.deleted_at` is set and `org.delete` is audited with the counts. The projects themselves are not marked deleted, so the 7-day project purge never runs early and a restore brings them all back. From then on membership checks, API-token lookup and invitation acceptance no longer find the organization (`404`), and `create_run` refuses its projects: it reads the organization in its own statement after taking the project lock, so a deletion that held the lock is seen.
- **Restoring** (`POST /admin/orgs/{id}/restore`, platform admin, within 30 days; `GET /admin/orgs/deleted` lists what can be): clears `deleted_at`, gives a new slug if another organization took it, and records `admin.org_restore`. Runs cancelled by the deletion stay cancelled. Past the window it is `404`.
- **Purging:** the hourly `project_purge` maintenance task also queues one `purge_organization` job per organization deleted more than 30 days ago (deduplicated per organization). The job (`aifp_system`) checks the organization is still due, then:
  1. Purges every project of the organization, deleted or not, with the project purge's steps (objects, sandboxes, repository, batched high-volume rows, then the project row with its `project.purge` entry), each only while the organization is still due. The usage fold is skipped, as the organization's usage goes too.
  2. Anonymises its audit entries in batches of 10 000: `organization_id`, `ip` and `user_agent` set NULL, and `details` keeping only numbers, booleans, nulls and identifiers (UUIDs), plus `anonymised: true`. Every other string goes, names among them, without guessing which are safe.
  3. In the last transaction, under the organization row lock: anonymises any entries written since, deletes the organization's jobs except itself and running ones and its pending invitations (`user_tokens` that name it in their payload, with the invited address), deletes the organization row (members, API tokens, providers, credentials, models, routing policies, budgets, cost records and usage cascade), and writes `org.purge` (actor `system`, no organization, the organization's id as the target, the counts).
  4. Then removes what is left of `WORKSPACE_ROOT/{org}`.
- **What stays:** the people (`users`), with `default_organization_id` cleared; their other organizations; the anonymised audit entries. Nothing of the organization's usage is kept: there is no one left to bill.

---
**Related:** [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [06 Model Strategy](06_AI_MODEL_STRATEGY.md) · [07 Token Optimization](07_TOKEN_OPTIMIZATION.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [13 API](13_API_SPECIFICATION.md) · [14 Context Management](14_PROJECT_CONTEXT_MANAGEMENT.md) · [15 Migration Engine](15_MIGRATION_ENGINE.md) · [12 Deployment](12_DEPLOYMENT_ARCHITECTURE.md)
