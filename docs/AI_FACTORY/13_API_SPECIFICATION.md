# 13 — API Specification

> **Status:** Approved baseline for Phase 1–4 · **Owner:** Backend Lead · **Last updated:** 2026-11-03
> **Authoritative** for public HTTP endpoints, SSE events and the terminal WebSocket protocol. Resource names and enums follow [03 §7](03_SYSTEM_ARCHITECTURE.md#7-canonical-domain-vocabulary-contract). Table columns are in [05](05_DATABASE_DESIGN.md). The internal `sandbox-runner` API is specified in [08](08_EXECUTION_ENGINE.md).

---

## 1. Conventions

### 1.1 Base, formats, identifiers

| Item | Rule |
|---|---|
| Base URL | `https://<APP_DOMAIN>/api/v1`. Health/metrics live outside the version prefix (§1.13). |
| Media type | `application/json; charset=utf-8` for requests and responses. Uploads use `multipart/form-data`. Errors use `application/problem+json`. |
| IDs | UUIDv7 strings. Clients treat them as opaque. |
| Timestamps | RFC 3339 UTC with `Z`, millisecond precision: `"2026-11-03T10:15:30.123Z"`. |
| Money | Decimal **strings** with up to 6 fractional digits (`"12.345600"`), currency always USD. Never floats. |
| Tokens / counts | JSON integers. |
| Enums | Exactly the canonical values (03 §7.2). Clients **must tolerate unknown enum values and unknown fields** (forward compatibility, §6). |
| Field naming | `snake_case`. |
| Nulls | Absent optional values are `null`, not omitted, in responses. |

### 1.2 Authentication

| Mechanism | Used by | Details |
|---|---|---|
| Session cookie | Browser SPA | `__Host-aifp_session` (host-only, 09) = opaque 256-bit random value; `HttpOnly; Secure; SameSite=Lax; Path=/`. Server stores `sha256(value)` (05 `user_sessions`). Idle expiry 12 h (sliding), absolute 7 d. Rotated on login and privilege change. |
| CSRF token | Browser SPA, unsafe methods | `GET /api/v1/auth/csrf` returns `{ "csrf_token": "…" }` and sets the non-HttpOnly cookie `aifp_csrf`. Every `POST/PUT/PATCH/DELETE` with session auth must send `X-CSRF-Token` equal to the cookie and to `HMAC(secret, session_id)`. Mismatch → `403 csrf_failed`. |
| Personal API token | CLI, CI, integrations | `Authorization: Bearer aifp_pat_<40 chars>`. Bound to one organization. Scopes `read` / `write` / `admin`. CSRF not required. Bearer tokens are rejected on the terminal WebSocket and on `/auth/*` session endpoints. |

Unauthenticated requests to protected endpoints → `401 unauthenticated`. The SPA reacts by redirecting to login.

### 1.3 Authorisation model

**Organization roles:** `owner` > `admin` > `member` > `viewer`.
**Project roles:** `maintainer` > `editor` > `viewer`.

Effective project role (computed per request by `aifp/iam/policy.py`):

1. Org `owner` / `admin` → `maintainer` on every project in the org.
2. Else an explicit `project_members` row → that role, **capped at `viewer` if the org role is `viewer`**.
3. Else, if `projects.visibility = 'organization'` and the user is an org `member`/`viewer` → `viewer`.
4. Else no access → respond **`404 not_found`** (never 403) to avoid revealing project existence.

API token scopes cap the effective role: `read` → at most `viewer`; `write` → at most `editor`; `admin` → no cap.

Notation used in the endpoint tables:

| Notation | Meaning |
|---|---|
| `public` | No auth |
| `user` | Any authenticated user |
| `org:viewer` / `org:member` / `org:admin` / `org:owner` | Minimum org role in the path's (or body's) organization |
| `proj:viewer` / `proj:editor` / `proj:maintainer` | Minimum effective project role |
| `platform` | `users.is_platform_admin = true` |

Actions that spend AI budget (starting runs, retrying tasks) require `proj:editor`. Actions that change money limits, delete data, restore checkpoints or approve high-risk approvals require `proj:maintainer`.

### 1.4 Organization context

- **Project-scoped routes** (`/projects/{project_id}/…`) derive the organization from the project. No org header is needed.
- **Org-scoped routes** use the path: `/orgs/{org_id}/…` (members, budgets, usage, models, routing, audit logs, dashboard).
- **Project collection:** `GET /projects?org_id=…` and `POST /projects` with `organization_id` in the body. If omitted, the user's `default_organization_id` is used. Users with no default org get `422 validation_failed`.
- Personal API tokens are bound to one org. Requests to another org return `404`.

### 1.5 Errors (RFC 9457)

```json
{
  "type": "urn:aifp:error:run_already_active",
  "title": "Another run is active for this project",
  "status": 409,
  "detail": "Run #12 (build) is running. Cancel or wait for it before starting a new run.",
  "instance": "/api/v1/projects/0192f…/execute",
  "code": "run_already_active",
  "request_id": "req_01JC…",
  "errors": null,
  "context": { "active_run_id": "0192f…", "active_run_no": 12 }
}
```

`code` is the stable machine identifier; `type` = `urn:aifp:error:<code>`. Validation errors carry `errors: [{ "loc": ["body","name"], "msg": "…", "type": "string_too_short" }]`.

| `code` | HTTP | Meaning |
|---|---|---|
| `unauthenticated` | 401 | Missing/expired session or token |
| `csrf_failed` | 403 | Missing or invalid `X-CSRF-Token` |
| `forbidden` | 403 | Authenticated, visible resource, insufficient role |
| `not_found` | 404 | Unknown resource **or no access** |
| `method_not_allowed` | 405 | — |
| `validation_failed` | 422 | Body/query invalid |
| `conflict` | 409 | Uniqueness / state conflict (generic) |
| `invalid_state_transition` | 409 | e.g. resume a completed run |
| `run_already_active` | 409 | One active run per project (v1) |
| `sandbox_busy` | 409 | Sandbox owned by a running task |
| `idempotency_conflict` | 409 | Same `Idempotency-Key`, different request body |
| `precondition_failed` | 412 | `If-Match` ETag mismatch |
| `payload_too_large` | 413 | Upload or body over limit |
| `unsupported_media_type` | 415 | File type not accepted |
| `upload_rejected` | 422 | Failed validation (archive bomb, symlink, path traversal, malware signature, injection `blocked`) |
| `duplicate_document` | 409 | Byte-identical document already in the project |
| `git_url_rejected` | 422 | URL fails SSRF/allowlist rules (09) |
| `git_clone_failed` | 422 | Clone failed (auth, not found, size limit) |
| `budget_exhausted` | 402 | Budget policy `stop` reached; no approval path |
| `approval_required` | 409 | Action needs an approval first (`context.approval_id`) |
| `pricing_unverified` | 409 | Using a model with `pricing_status ≠ verified` for budget-enforced routing |
| `provider_unavailable` | 503 | All candidate providers down (rare for sync endpoints) |
| `provider_credentials_invalid` | 422 | Credential test failed |
| `preview_not_running` | 409 | — |
| `export_not_ready` | 409 | Export job not `succeeded` |
| `export_blocked_secrets` | 422 | Secret scan found secrets in exportable files (`context.paths`) |
| `gone` | 410 | Expired signed download / exchange token |
| `rate_limited` | 429 | See §1.9; includes `Retry-After` |
| `quota_exceeded` | 429 | Org quota (concurrent runs, sandboxes, storage) |
| `internal_error` | 500 | Unexpected; `request_id` for support |
| `not_implemented` | 501 | The route exists but its capability has not shipped yet (for example, the `preview-gateway` stub before P4). Never used to hide a failure |
| `service_unavailable` | 503 | Dependency down / maintenance |

### 1.6 Pagination, filtering, sorting

- **Cursor pagination only:** `?limit=50&cursor=<opaque>`; `limit` default 50, max 200. Response: `{ "items": [...], "next_cursor": "eyJpZCI6…" | null }`. Cursors are base64url JSON (05 §5.6). They are opaque and valid for 24 h.
- **Filtering:** explicit query params per endpoint (`status=running&status=failed` for multi-value). Free-text `q` where documented.
- **Sorting:** `sort=<field>` or `sort=-<field>` (descending), from a per-endpoint allowlist. Default is `-created_at`.
- Collections never return total counts by default (expensive). Where needed, `?include=count` returns `"total": n`.

### 1.7 Idempotency

`Idempotency-Key: <8–128 chars>` is **accepted on all POSTs and required by the SPA** on run-starting and job-creating endpoints: `/analyze`, `/plan`, `/execute`, `/features`, `/modernize`, `/migrate`, `/tests/run`, `/repository`, `/exports`, `/preview/start`, `/versions/{id}/restore`.
- First request: processed; response stored for 24 h (05 `idempotency_keys`).
- Same key + same body hash → the stored response is replayed with header `Idempotent-Replayed: true`.
- Same key + different body → `409 idempotency_conflict`.
- A key whose first request is still in flight → `409 conflict` with `Retry-After: 1`.

### 1.8 Concurrency control and caching

- Mutable singletons (`project`, `budget`, `routing-policy`, `org settings`) return `ETag`. `PATCH`/`PUT` on them **should** send `If-Match`. A mismatch → `412 precondition_failed`.
- File content responses carry `ETag: "<git blob sha>"` and are cacheable (`Cache-Control: private, max-age=0, must-revalidate`). They support `If-None-Match` → `304`.
- All other API responses: `Cache-Control: no-store`.

### 1.9 Rate limits

Headers on every response: `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` (seconds). `429` responses include `Retry-After`.

| Bucket | Limit |
|---|---|
| `POST /auth/login`, `/auth/register`, password reset | 10 / min per IP. Account lockout after 5 failures in 15 min (15 min lock, `users.locked_until`) |
| Authenticated default | 600 / min per user (or token) |
| Run-starting endpoints | 30 / hour per project |
| Document uploads | 200 files / hour per project |
| SSE connections | 10 concurrent per user |
| Terminal sessions | 2 concurrent per user, 1 per sandbox per user |
| Org quotas (defaults) | 3 concurrent active runs per org, 10 live sandboxes per org, 20 GiB object storage per org |

v1 implements per-instance token buckets in the `api` process, plus Postgres for login lockout. With N `api` instances, the effective limit can reach N× the nominal limit. That is accepted for v1. Redis-backed limits are a P10 item (ADR-003 trigger).

### 1.10 Uploads

| Limit | Value |
|---|---|
| Single document | 50 MiB (images 20 MiB, ≤ 50 megapixels) — normative in 09 SC-24 |
| Per request | 20 files, 500 MiB total |
| Per project (documents) | 2 GiB; org storage quota 5 GiB (09) |
| Source ZIP (`/repository/upload`) | 200 MiB compressed; ≤ 2 GiB uncompressed; ≤ 50,000 entries; per-entry compression ratio ≤ 100:1; no symlinks, absolute paths, `..` segments or device files; nested archives stored, not extracted |
| Accepted document types | `pdf`, `docx`, `xlsx`, `csv`, `txt`, `md`, `json`, `yaml`/`yml` (incl. OpenAPI 3.x / Swagger 2.0), `png`, `jpg`/`jpeg`, `webp`, `svg` (stored and served only as an attachment; rasterised for vision models), source files (any UTF-8 text ≤ 5 MiB), `zip` |

Types are decided by **magic-byte sniffing**. The client `Content-Type` and extension are advisory only. Bodies stream to the object store; the API never buffers whole files in memory. The validation pipeline is defined in [09](09_SECURITY_ARCHITECTURE.md).

### 1.11 Asynchronous operations

Long work never blocks a request. The endpoint creates a resource (run, job, export, preview) and returns **`202 Accepted`** with the resource body and a `Location` header. Progress arrives through SSE (§3). Polling the resource is supported as a fallback.

### 1.12 OpenAPI and contract tests

FastAPI generates `GET /api/v1/openapi.json` from the Pydantic schemas (the single source of truth). CI runs **Schemathesis** against a seeded test instance (all operations, negative tests, status-code conformance), plus a snapshot diff of `openapi.json` that flags breaking changes (`oasdiff breaking`). In production, `/api/v1/docs` (Swagger UI) is served only to authenticated platform admins.

### 1.13 Health and operational endpoints (outside `/api/v1`)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/healthz` | public | Liveness: process up |
| GET | `/readyz` | public | Readiness: DB reachable, migrations at head, object store reachable |
| GET | `/metrics` | internal network only | Prometheus metrics |

---

## 2. Endpoint catalogue

### 2.0 Common resource representations

**Project**
```json
{
  "id": "0192f3a4-…", "organization_id": "0192f0…", "name": "Shopfront", "slug": "shopfront",
  "description": "E-commerce app", "mode": "build", "status": "developing", "app_type": "fullstack",
  "tech_stack": { "frontend": { "framework": "react", "language": "typescript" },
                  "backend": { "framework": "fastapi", "language": "python" },
                  "database": { "engine": "postgresql" }, "infra": ["docker_compose"], "recommended": true },
  "source_stack": null, "target_stack": null,
  "ai_mode": "balanced", "autonomy": "supervised", "visibility": "private",
  "settings": { "require_plan_approval": true },
  "current_version": { "id": "0192…", "version_no": 7, "git_ref": "aifp/v7" },
  "active_run": { "id": "0192…", "run_no": 3, "kind": "build", "status": "running", "phase": "developing" },
  "my_role": "maintainer",
  "stats": { "documents": 6, "requirements": 84, "runs": 3, "cost_usd": "7.812300", "budget_limit_usd": "25.000000" },
  "last_activity_at": "2026-11-03T10:15:30.123Z", "created_at": "…", "updated_at": "…"
}
```

**Run**
```json
{
  "id": "0192…", "project_id": "0192…", "run_no": 3, "kind": "build", "status": "running", "phase": "developing",
  "trigger": "user", "requested_by": { "id": "…", "display_name": "Priya" },
  "params": {}, "plan_version": 2, "git_branch": "aif/run/3", "failure_reason": null,
  "checkpoint_start": { "id": "…", "version_no": 6 }, "checkpoint_end": null, "parent_run_id": null,
  "summary": { "tasks": { "completed": 14, "running": 2, "ready": 3, "pending": 9, "failed": 0, "blocked": 0 },
               "gates": { "pass": 5, "fail": 1 }, "cost_usd": "4.112000", "tokens": 1840221, "duration_s": 2711 },
  "budget": { "limit_usd": null, "spent_usd": "4.112000", "inherits_from": "project" },
  "error": null, "started_at": "…", "completed_at": null, "created_at": "…"
}
```

**Task**
```json
{
  "id": "0192…", "run_id": "0192…", "task_key": "backend.orders.api", "role": "backend_dev",
  "task_type": "implement_backend", "title": "Orders API (create, list, get, cancel)",
  "status": "running", "wait_reason": null, "retry_at": null, "priority": 50, "is_mandatory": true,
  "complexity_score": 34, "base_commit": "91ac…", "merged_commit": null,
  "attempt_count": 1, "max_attempts": 3, "tier_hint": null,
  "owned_paths": ["backend/app/orders/**", "backend/tests/test_orders*.py"],
  "gates": ["compile", "unit_tests"], "depends_on": ["db.schema", "backend.auth"],
  "impl_status": null, "result": null, "last_error": null,
  "current_agent_execution": { "id": "…", "model": "claude-sonnet-5-5", "tier": "t2_balanced", "cost_usd": "0.412000" },
  "started_at": "…", "completed_at": null
}
```

**AgentExecution**
```json
{
  "id": "0192…", "task_id": "0192…", "run_id": "0192…", "role": "backend_dev", "attempt_no": 1,
  "status": "running", "model": "claude-sonnet-5-5", "provider": "anthropic", "tier": "t2_balanced", "effort": "medium",
  "escalated": false, "tool_turns": 17,
  "usage": { "input_tokens": 182330, "output_tokens": 21877, "cache_read_input_tokens": 141020,
             "cache_write_input_tokens": 18200, "cost_usd": "0.412000" },
  "context_manifest": { "total_tokens": 23110, "layers": [{ "id": "L3", "tokens": 3120, "truncated": false }] },
  "started_at": "…", "completed_at": null, "error": null
}
```

**Document**
```json
{
  "id": "0192…", "filename": "PRD_v3.pdf", "media_type": "application/pdf", "doc_kind": "prd",
  "size_bytes": 1830221, "status": "ingested", "page_count": 42, "token_count": 31877, "language": "en",
  "metadata": { "title": "Shopfront PRD", "version": "3.0" },
  "injection_scan": { "verdict": "warnings", "findings_count": 1 },
  "duplicate_of_id": null, "supersedes_id": null, "error": null,
  "uploaded_by": { "id": "…", "display_name": "Priya" }, "created_at": "…", "ingested_at": "…"
}
```

**Approval**
```json
{
  "id": "0192…", "run_id": "0192…", "task_id": null, "kind": "budget_overrun", "status": "pending",
  "title": "Project budget 80% → 100% reached", "required_role": "maintainer",
  "details": { "scope": "project", "limit_usd": "25.000000", "spent_usd": "25.031200", "suggested_increase_usd": "10.000000" },
  "expires_at": null, "created_at": "…"
}
```

### 2.1 Auth [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/auth/register` | public | Create user + first organization (if `AIFP_ALLOW_SIGNUP=true`, or with a valid invite token) |
| POST | `/auth/login` | public | Email + password → session cookie |
| POST | `/auth/logout` | user | Revoke current session |
| GET | `/auth/me` | user | Current user, orgs and roles |
| PATCH | `/auth/me` | user | Update display name and settings |
| GET | `/auth/csrf` | user | Issue CSRF token (§1.2) |
| GET | `/auth/sessions` | user | List own active sessions |
| DELETE | `/auth/sessions/{session_id}` | user | Revoke a session |
| POST | `/auth/password/change` | user | `{current_password, new_password}`; revokes other sessions |
| POST | `/auth/password/forgot` | public | `{email}`; always `204` (no account enumeration) [P1 if SMTP configured] |
| POST | `/auth/password/reset` | public | `{token, new_password}` |
| POST | `/auth/email/verify` | public | `{token}` |

```http
POST /api/v1/auth/register
{ "email": "priya@techraq.com", "password": "correct horse battery staple", "display_name": "Priya",
  "organization_name": "Techraq", "invite_token": null }
→ 201 { "user": { "id": "…", "email": "…", "display_name": "Priya" },
        "organization": { "id": "…", "name": "Techraq", "slug": "techraq", "role": "owner" } }   + Set-Cookie: aifp_session=…

POST /api/v1/auth/login   { "email": "…", "password": "…" }
→ 200 { "user": {…}, "organizations": [{ "id": "…", "name": "Techraq", "role": "owner" }] }    + Set-Cookie
   401 unauthenticated (generic "invalid credentials") · 429 rate_limited / account locked
```
Password policy: ≥ 12 characters, checked against a local breached-password list (top 100k). Hashing is argon2id (09).

Implementation notes (P1):
- `register`, `login` and `POST /auth/password/change` also return `"csrf_token"` in the body (the same value as the CSRF cookie), so the SPA needs no extra `GET /auth/csrf` round trip.
- Cookie names are `__Host-aifp_session` and `__Host-aifp_csrf` when `AIFP_COOKIE_SECURE=true`. With `false` (allowed only in `local`/`ci` over plain http) they are `aifp_session` and `aifp_csrf`, because browsers reject `__Host-` cookies without `Secure`.
- Failed logins answer `401` with the generic detail "Invalid email or password" for unknown and known accounts alike. After 5 consecutive failures the account is locked for 15 minutes, and attempts answer `429` with `Retry-After`. Failure counters and audit rows are committed even though the response is an error.
- `invite_token` is rejected with `422` until invitations ship. `POST /projects` does not yet accept `budget_usd`: budgets arrive with migration 0006 (P2), and unknown fields are rejected rather than ignored.

### 2.2 Organizations and members [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs` | user | Organizations of the caller |
| POST | `/orgs` | user | Create organization (caller becomes owner) |
| GET | `/orgs/{org_id}` | org:viewer | Details + settings (ETag) |
| PATCH | `/orgs/{org_id}` | org:admin | Name and settings (`require_plan_approval`, `allowed_providers`, `default_project_budget_usd`, `data_retention_days`) |
| DELETE | `/orgs/{org_id}` | org:owner | Soft delete (30-day window) |
| GET | `/orgs/{org_id}/members` | org:viewer | List members |
| POST | `/orgs/{org_id}/invitations` | org:admin | `{email, role}` → invite email (token in `user_tokens`) |
| GET | `/orgs/{org_id}/invitations` | org:admin | Pending invitations |
| DELETE | `/orgs/{org_id}/invitations/{invitation_id}` | org:admin | Revoke invitation |
| POST | `/invitations/accept` | user | `{token}` → membership |
| PATCH | `/orgs/{org_id}/members/{user_id}` | org:admin (owner to grant/revoke `owner`) | `{role}` |
| DELETE | `/orgs/{org_id}/members/{user_id}` | org:admin, or self | Remove; the last owner cannot be removed (`409 conflict`) |

### 2.3 Personal API tokens [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/auth/tokens` | user | List (prefix, scopes, org, last used) |
| POST | `/auth/tokens` | user (session only) | `{name, organization_id, scopes: ["read","write"], expires_in_days: 90}` → `201 {…, "token": "aifp_pat_…"}`. **The token is shown once.** |
| DELETE | `/auth/tokens/{token_id}` | user | Revoke |

### 2.4 Dashboard and activity [P1 skeleton, P4 complete]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/dashboard` | org:viewer | KPIs for the main dashboard |
| GET | `/orgs/{org_id}/activity` | org:viewer | Recent activity across visible projects (paginated subset of `run_events`) |
| GET | `/orgs/{org_id}/events` | org:viewer | SSE: org-level summary events (§3.4) [P4] |

```json
GET /api/v1/orgs/{org_id}/dashboard?window=30d
{
  "projects": { "total": 18, "active": 4, "completed": 11, "failed": 1, "paused": 2 },
  "agents": { "running": 6 },
  "executions": { "failed": 3, "window": "30d" },
  "tokens": { "input": 48211003, "output": 3922810, "cache_read": 31000221, "window": "30d" },
  "cost": { "window_usd": "142.210000", "month_to_date_usd": "61.800000", "org_budget_limit_usd": "500.000000" },
  "success_rate": { "value": 0.86, "definition": "completed runs / finished runs (completed+failed+budget_exhausted)", "window": "30d" },
  "recent_activity": [{ "id": 18234, "type": "run.completed", "project": { "id": "…", "name": "Shopfront" }, "summary": "Build run #3 completed", "created_at": "…" }],
  "recent_projects": [{ "id": "…", "name": "Shopfront", "mode": "build", "status": "completed", "last_activity_at": "…" }]
}
```
Only projects visible to the caller contribute. The values are computed from rows, never synthesised.

### 2.5 Projects [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects` | org:member | Create project (creator becomes maintainer). Creates the project budget (default USD 25) |
| GET | `/projects` | org:viewer | List visible projects. Filters: `org_id`, `status`, `mode`, `q`; sort `-last_activity_at` (default), `name`, `-created_at` |
| GET | `/projects/{project_id}` | proj:viewer | Project (ETag) |
| PATCH | `/projects/{project_id}` | proj:maintainer | `name`, `description`, `tech_stack`, `ai_mode`, `autonomy`, `visibility`, `settings` (If-Match) |
| DELETE | `/projects/{project_id}` | proj:maintainer | Soft delete → `202` (05 §11) |
| POST | `/projects/{project_id}/restore` | org:admin | Undo soft delete within 7 days |
| POST | `/projects/{project_id}/pause` | proj:editor | Pause the active run (cooperative). Project status → `paused` |
| POST | `/projects/{project_id}/resume` | proj:editor | Resume from the last checkpoint (08). Creates a `resume` child run if the previous run was interrupted |
| GET | `/projects/{project_id}/lifecycle` | proj:viewer | Status history (from `run_events` type `project.status_changed`) |

```http
POST /api/v1/projects
Idempotency-Key: 7c1d…
{
  "organization_id": "0192f0…",
  "name": "Shopfront",
  "mode": "build",                       // build | modernize | migrate
  "app_type": "fullstack",
  "description": "E-commerce with cart, orders, payments, admin",
  "tech_stack": { "recommend": true },   // or an explicit TechStack
  "source_stack": null, "target_stack": null,
  "ai_mode": "balanced",                 // economy | balanced | quality
  "autonomy": "supervised",              // supervised = approval checkpoints on
  "visibility": "private",
  "budget_usd": "25.00",
  "settings": { "require_plan_approval": true }
}
→ 201 Project
   422 validation_failed · 403 forbidden (org:viewer) · 429 quota_exceeded
```

### 2.6 Project members [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/members` | proj:viewer | Explicit members + implicit (org admins) flagged `implicit: true` |
| PUT | `/projects/{project_id}/members/{user_id}` | proj:maintainer | `{role}`; the user must be an org member |
| DELETE | `/projects/{project_id}/members/{user_id}` | proj:maintainer | Remove explicit grant |

**Project environment secrets [P4]** (09 SC-19; table `project_env_secrets`, 05 §4.2). All endpoints require `proj:maintainer` (`project:manage_env_secrets`) and are audit-logged. Values are **write-only**: no endpoint, event, log line or export returns them.

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/env-secrets` | proj:maintainer | Names and metadata only: `name`, `description`, `inject_into[]`, `fingerprint`, `created_by`, `rotated_at`, `last_used_at` |
| PUT | `/projects/{project_id}/env-secrets/{name}` | proj:maintainer | Create or replace: `{value, description?, inject_into?: ["task","gate","preview"]}`. `name` must match `^[A-Z_][A-Z0-9_]{0,127}$`. `api` seals the value with the KEK public key (09 SC-14) and returns `200` metadata (`201` on create). The value is never echoed |
| DELETE | `/projects/{project_id}/env-secrets/{name}` | proj:maintainer | Hard delete (no soft delete for secret material) → `204` |

Agents and LLM context only ever see `NAME=«secret: set»`. Exports include the name in `.env.example` only.

### 2.7 Documents [P1 upload & storage, P1–P4 ingestion]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/documents` | proj:editor | Multipart upload: `files[]` (≤ 20) + optional `doc_kind[]` hints (same order). Returns `202 {items: [Document]}`. Per file: `status: uploaded` → events |
| GET | `/projects/{project_id}/documents` | proj:viewer | Filters: `status`, `doc_kind`, `q` (filename) |
| GET | `/projects/{project_id}/documents/{document_id}` | proj:viewer | Document |
| PATCH | `/projects/{project_id}/documents/{document_id}` | proj:editor | `{doc_kind, supersedes_id}` (mark as a newer version of another document) |
| GET | `/projects/{project_id}/documents/{document_id}/download` | proj:viewer | `302` to a signed object-store URL (5 min), `Content-Disposition: attachment` |
| GET | `/projects/{project_id}/documents/{document_id}/chunks` | proj:viewer | Extracted segments (paginated): `ordinal`, `kind`, `heading_path`, `page_from`, `content` |
| POST | `/projects/{project_id}/documents/{document_id}/reprocess` | proj:editor | Re-run ingestion (e.g. after a parser upgrade) → `202` |
| DELETE | `/projects/{project_id}/documents/{document_id}` | proj:editor | Soft delete. Requirements derived from it are flagged `source_removed` on the next analysis |

Per-file rejections inside a multi-file upload don't fail the request. The affected item is returned with `status: "rejected"` and `error` (problem detail).

### 2.8 Sources and repository import [P1 ZIP upload, P5 Git]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/repository` | proj:editor | Connect a Git repository and import it → `202 Source` |
| POST | `/projects/{project_id}/repository/upload` | proj:editor | Multipart `file` (ZIP) → `202 Source` |
| GET | `/projects/{project_id}/sources` | proj:viewer | List sources |
| GET | `/projects/{project_id}/sources/{source_id}` | proj:viewer | Source with import status, `resolved_commit_sha`, `baseline_version` |

```http
POST /api/v1/projects/{project_id}/repository
Idempotency-Key: …
{ "url": "https://github.com/acme/legacy-shop.git", "ref": "main",
  "auth": { "kind": "token_transient", "token": "ghp_…" } }   // used for this clone only, never stored (09 SC-31);
                                                               // "token_remembered" seals it on the source for re-sync [P5]
→ 202 { "id": "…", "kind": "git", "provider": "github", "repo_url": "https://github.com/acme/legacy-shop.git",
        "requested_ref": "main", "status": "importing", "auth_kind": "token_transient" }
   422 git_url_rejected (non-https, credentials in URL, private IP after DNS resolution, disallowed host)
   409 conflict (the project already has an imported baseline — create a new project or use /features)
```
Import runs **inside an `import` sandbox** with the `git-import` egress profile (08 §C8, 09 SC-30). Limits follow 09 SC-30: shallow clone `--depth 50` by default (full history opt-in, still size-capped), repository ≤ 2,048 MB, clone wall-clock 600 s, submodules and Git LFS off by default. On success, a `baseline` version is created and indexing starts (P5).

### 2.9 Starting runs: analyze, plan, execute [P3 analyze/plan, P4 execute]

All return `202 Run` and require `Idempotency-Key` from the SPA. Common errors: `409 run_already_active`, `402 budget_exhausted`, `409 approval_required`, `422 validation_failed`, `429 quota_exceeded`.

| Method | Path | Role | Creates run `kind` | Description |
|---|---|---|---|---|
| POST | `/projects/{project_id}/analyze` | proj:editor | `analyze` | Requirements extraction, unified spec, ambiguity/conflict report. Repository analysis for Mode B/C |
| POST | `/projects/{project_id}/plan` | proj:editor | `plan` | Architecture + database design + validated task DAG. Ends with a `plan` approval if required |
| POST | `/projects/{project_id}/execute` | proj:editor | `build` | Executes an approved plan, or runs analyze → plan → build end-to-end |

```http
POST /api/v1/projects/{project_id}/analyze
{ "prompt": "Build an e-commerce application with React, FastAPI, PostgreSQL, authentication, products, cart, orders, payments, and admin dashboard.",
  "document_ids": null,                  // null = all ingested documents
  "include_repository": false }
→ 202 Run { "kind": "analyze", "status": "queued", … }
```
A `prompt` is stored as a project document (`doc_kind: "prd"`, `metadata.origin: "prompt"`, filename `prompt-<n>.md`). Every requirement therefore traces to a stored input.

```http
POST /api/v1/projects/{project_id}/execute
{ "plan_run_id": "0192…",                // optional; latest approved plan if null
  "prompt": null, "document_ids": null,  // used only when no plan exists (end-to-end mode)
  "options": { "skip_plan_approval": false, "max_parallel_tasks": 4 },
  "budget_usd": null }                   // optional run-level cap (≤ remaining project budget)
→ 202 Run { "kind": "build", "status": "queued", "git_branch": "aif/run/4", … }
```

### 2.10 Runs [P3]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/runs` | proj:viewer | Filters: `kind`, `status`; sort `-run_no` |
| GET | `/projects/{project_id}/runs/{run_id}` | proj:viewer | Run |
| GET | `/projects/{project_id}/runs/{run_id}/plan` | proj:viewer | DAG for the graph view: `{plan_version, nodes:[Task summary], edges:[{from, to, kind}]}` |
| GET | `/projects/{project_id}/runs/{run_id}/timeline` | proj:viewer | Paginated `run_events` for this run (non-log types) |
| POST | `/projects/{project_id}/runs/{run_id}/cancel` | proj:editor | `{reason}` → `202`. Cooperative stop, then hard-kill of sandboxes after 30 s (08) |
| POST | `/projects/{project_id}/runs/{run_id}/pause` | proj:editor | → `202`. Running tasks finish their current step and checkpoint; no new tasks start |
| POST | `/projects/{project_id}/runs/{run_id}/resume` | proj:editor | → `202`. `409 invalid_state_transition` unless `paused` / `budget_exhausted` (after budget raise) / `failed` with resumable tasks |

### 2.11 Tasks [P3]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/tasks` | proj:viewer | Filters: `run_id` (default: active or latest run), `status`, `role`; sort `priority`, `-started_at` |
| GET | `/projects/{project_id}/tasks/{task_id}` | proj:viewer | Task + attempts (agent execution summaries) + gate results |
| GET | `/projects/{project_id}/tasks/{task_id}/diff` | proj:viewer | Changes by this task (`base_commit..merged_commit`, or live worktree diff while running). Same format as §2.15 diff |
| GET | `/projects/{project_id}/tasks/{task_id}/artifacts` | proj:viewer | `task_artifacts` list; `GET …/artifacts/{artifact_id}` returns inline content or `302` download |
| POST | `/projects/{project_id}/tasks/{task_id}/retry` | proj:editor | Only from `failed` / `blocked`. Grants one extra attempt (`max_attempts + 1` cap, 05). Optional `{tier_hint, note}` passed to the agent → `202` |
| POST | `/projects/{project_id}/tasks/{task_id}/skip` | proj:maintainer | Only non-mandatory tasks, or mandatory ones with `{force: true, reason}`. Marks `skipped`, records the impact on requirement coverage |

### 2.12 Agents and agent executions [P3]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/agents` | proj:viewer | **Agent Monitor:** one row per role active or used in the selected run |
| GET | `/projects/{project_id}/agent-executions` | proj:viewer | Filters: `run_id`, `task_id`, `role`, `status` |
| GET | `/projects/{project_id}/agent-executions/{execution_id}` | proj:viewer | AgentExecution (incl. `context_manifest`) |
| GET | `/projects/{project_id}/agent-executions/{execution_id}/messages` | proj:viewer | Transcript (paginated by `seq`): kinds `assistant`, `tool_call`, `tool_result`, `agent_note`, … Large contents return `content_url` |
| GET | `/projects/{project_id}/agent-executions/{execution_id}/usage` | proj:viewer | Per-call `model_usage` rows |
| GET | `/projects/{project_id}/agent-executions/{execution_id}/playbook` | proj:maintainer | Rendered playbook text by `playbook_sha256` (prompt provenance) |
| GET | `/agents/definitions` | user | Built-in role catalogue: role, description, default tier, tools (read-only) |

```json
GET /api/v1/projects/{project_id}/agents?run_id=…
{ "items": [
  { "role": "backend_dev", "responsibility": "Build APIs and business logic",
    "current_task": { "id": "…", "title": "Orders API", "task_key": "backend.orders.api" },
    "status": "running",                // pending | running | waiting | completed | failed | retrying | cancelled
    "model": "claude-sonnet-5-5", "tier": "t2_balanced",
    "tokens": { "input": 182330, "output": 21877, "cache_read": 141020 }, "cost_usd": "0.412000",
    "started_at": "…", "completed_at": null, "retry_count": 0,
    "executions": 3 } ],
  "next_cursor": null }
```
The `status` column is derived from the role's current task (`task_status` → UI label; `retrying` when the task is in `retrying`). It is never set independently.

### 2.13 Approvals and human questions [P3]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/approvals` | proj:viewer | Filters `status`, `kind` |
| GET | `/projects/{project_id}/approvals/{approval_id}` | proj:viewer | Approval with `details` |
| POST | `/projects/{project_id}/approvals/{approval_id}/approve` | `required_role` of the approval (`editor` for `plan`; `maintainer` for `budget_overrun`, `destructive_db_change`, `deployment`, `external_side_effect`, `network_egress`, `dependency_major_upgrade`) | `{note, increase_usd?}`. `increase_usd` is required for `budget_overrun` and raises the exhausted budget |
| POST | `/projects/{project_id}/approvals/{approval_id}/reject` | same as approve | `{note}`. The run continues without the action, or the task becomes `blocked` |
| GET | `/projects/{project_id}/questions` | proj:viewer | Open/answered `human_questions` |
| POST | `/projects/{project_id}/questions/{question_id}/answer` | proj:editor | `{option_id?, text?}` → the task resumes |

All decisions are audit-logged and emit `approval.decided` / `question.answered`.

### 2.14 Requirements, specification, traceability, architecture [P3–P4]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/requirements` | proj:viewer | Filters: `kind`, `req_status`, `impl_status`, `priority`, `module_key`, `q` |
| GET | `/projects/{project_id}/requirements/{requirement_id}` | proj:viewer | Requirement + children (stories/AC) + links + source quotes |
| PATCH | `/projects/{project_id}/requirements/{requirement_id}` | proj:editor | User edits: `title`, `description`, `priority`, `req_status` (`confirmed`/`rejected`), `conflict_resolution: {keep_id}`. Increments `version`. **`impl_status` is not writable** |
| POST | `/projects/{project_id}/requirements` | proj:editor | Add a requirement manually (`created_by: user`) |
| GET | `/projects/{project_id}/spec` | proj:viewer | Unified specification: `{markdown, version, requirements_count, conflicts:[…], ambiguities:[…], sources:[document refs]}` |
| GET | `/projects/{project_id}/traceability` | proj:viewer | Matrix rows: `req_key → sources → tasks → files → tests (latest status) → gates`, plus coverage totals (05 §5.5). `?format=csv` for export |
| GET | `/projects/{project_id}/architecture` | proj:viewer | Current approved (or latest draft) architecture + markdown URL |
| GET | `/projects/{project_id}/architecture/versions` | proj:viewer | History |
| GET | `/projects/{project_id}/modules` | proj:viewer | Modules with paths, owner role, status |

### 2.15 Files, search, diffs, commits [P3 tree/content, P4 diff/search]

**Ref grammar** (query param `ref`, default `head`): `head` (project main branch), `baseline`, `v<version_no>` (checkpoint), `run:<run_no>` (run branch head), `task:<task_id>` (task worktree branch), or a 40-hex commit SHA. Unknown ref → `404 not_found`.

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/files` | proj:viewer | Tree. `?ref=&path=&depth=1` (max depth 5, max 5,000 entries; `truncated` flag) |
| GET | `/projects/{project_id}/files/content` | proj:viewer | `?path=&ref=` → text content (≤ 2 MiB, else `truncated: true` + `download_url`). ETag = blob SHA |
| GET | `/projects/{project_id}/files/raw` | proj:viewer | Raw bytes as `attachment` with `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`. Never rendered inline on the app domain |
| GET | `/projects/{project_id}/files/search` | proj:viewer | `?q=&mode=text|regex|path|symbol&ref=&path_prefix=&limit=` |
| GET | `/projects/{project_id}/files/diff` | proj:viewer | `?from=&to=&path=&format=structured|unified&context=3` |
| GET | `/projects/{project_id}/files/status` | proj:viewer | Per-path indicators for the explorer, `?ref=` vs `baseline` (Mode B/C) or vs previous checkpoint (Mode A) |
| GET | `/projects/{project_id}/commits` | proj:viewer | `?ref=&path=` history: sha, message, author kind, `task_id`/`run_id` trailers, stats |

```json
GET /api/v1/projects/{project_id}/files?ref=head&path=backend/app&depth=1
{ "ref": "head", "commit_sha": "4be1…", "path": "backend/app",
  "entries": [
    { "path": "backend/app/orders", "type": "dir" },
    { "path": "backend/app/main.py", "type": "file", "size": 2210, "language": "python",
      "flags": { "generated": true, "modified": false, "added": true, "deleted": false } } ],
  "truncated": false }

GET /api/v1/projects/{project_id}/files/diff?from=v6&to=head&format=structured
{ "from": { "ref": "v6", "commit_sha": "91ac…" }, "to": { "ref": "head", "commit_sha": "4be1…" },
  "stats": { "files_changed": 12, "insertions": 840, "deletions": 33 },
  "files": [{ "path": "backend/app/orders/router.py", "status": "added", "old_path": null, "additions": 120, "deletions": 0,
              "binary": false,
              "hunks": [{ "old_start": 0, "old_lines": 0, "new_start": 1, "new_lines": 120,
                          "lines": [{ "op": "+", "text": "from fastapi import APIRouter" }] }] }],
  "truncated": false }
```
Limits: ≤ 300 files and ≤ 1 MiB of patch text per response (`truncated: true` beyond; request per `path`). Search uses `git grep` on the workspace (fixed-string by default; `regex` runs with a 5 s timeout) and the symbol index for `mode=symbol` (P5).

Agent commits follow 08 §A15.2: message `"[<role>] <title>"` with trailers `Task: <task_id>`, `Attempt: <n>`, `Agent-Execution: <agent_execution_id>`, author `AI Factory <role> <agents@aifactory.invalid>`. Branches and tags follow 08 §A15.1 (`aif/run/<run_no>`, `aif/baseline`, `aif/cp/…`). User-triggered restores use the user's display name.

### 2.16 Versions and checkpoints [P3 automatic checkpoints, P9 compare/restore UI]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/versions` | proj:viewer | Checkpoints (newest first) |
| POST | `/projects/{project_id}/versions` | proj:editor | Manual checkpoint `{label, description}` (no active run writing, else `409 run_already_active`) |
| GET | `/projects/{project_id}/versions/{version_id}` | proj:viewer | Version + stats |
| GET | `/projects/{project_id}/versions/compare` | proj:viewer | `?from=&to=` (refs or version ids) → stats + changed file list (no hunks; use `/files/diff` per file) |
| POST | `/projects/{project_id}/versions/{version_id}/restore` | proj:maintainer | → `202`. First creates a `pre_restore` checkpoint of the current head, then a **new commit** on `main` whose tree equals the version, recorded as a `manual` version labelled `restored from v<n>` (08 §A15.5). History is never rewritten; `baseline` is never modified. Requires no active run |

### 2.17 Features, modernization, migration [P6]

All return `202 Run`, require `proj:editor` and `Idempotency-Key`, and share the §2.9 errors. Each starts with an analysis/impact phase and pauses for plan approval when `autonomy = supervised`.

| Method | Path | Run `kind` | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/features` | `feature` | Add a feature to the existing codebase with impact analysis and regression validation |
| POST | `/projects/{project_id}/modernize` | `modernize` | Selected modernization operations |
| POST | `/projects/{project_id}/migrate` | `migrate` | Stack migration; also creates a `migration_jobs` row |

```http
POST /api/v1/projects/{project_id}/features
{ "description": "Add subscription management with monthly/annual plans and Stripe billing portal",
  "document_ids": ["0192…"], "constraints": ["Do not change the public /api/v1/orders contract"],
  "regression": { "suites": ["unit", "api"], "require_baseline_pass": true } }

POST /api/v1/projects/{project_id}/modernize
{ "operations": ["code_refactoring", "framework_upgrade", "dependency_upgrade", "performance_optimization",
                 "ui_modernization", "backend_modernization", "database_optimization", "security_improvements",
                 "architecture_improvements", "add_features", "implement_missing", "improve_testing", "generate_docs"],
  "scope_paths": ["src/**"],
  "options": { "framework_upgrade": { "target": "laravel@11" }, "dependency_upgrade": { "allow_major": false },
               "improve_testing": { "target_line_coverage_pct": 70 } } }
// `operations` values are an allowlist (NEW enum modernize_operation, 15 §B). Major upgrades raise a `dependency_major_upgrade` approval.

POST /api/v1/projects/{project_id}/migrate
{ "source": { "backend": { "framework": "laravel", "language": "php" }, "frontend": { "framework": "blade" } },
  "target": { "backend": { "framework": "fastapi", "language": "python" }, "frontend": { "framework": "react", "language": "typescript" } },
  "source_database": "mysql", "target_database": "postgresql",
  "strategy": "incremental",                     // incremental | complete (15 §3)
  "scope": "all",                                // "all" | {modules[], endpoints[], screens[]}
  "preservation": "strict",                      // strict | contract | rewrite_ui
  "data_migration": "schema_only",               // none | schema_only | schema_and_sample
  "test_requirements": { "golden_cases_min_per_endpoint": 2, "critical_endpoints": ["POST /api/orders"],
                         "e2e_flows": [], "equivalence_threshold_pct": 95 },
  "modules": null }                              // incremental: optional ordered module keys
→ 202 Run { "kind": "migrate", … , "migration_job_id": "0192…" }
   422 validation_failed with code-specific detail when the pair is not in the supported matrix (15)
```

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/migrations` | proj:viewer | Migration jobs |
| GET | `/projects/{project_id}/migrations/{migration_job_id}` | proj:viewer | Status, modules progress, equivalence summary, AppModel version |
| GET | `/projects/{project_id}/migrations/{migration_job_id}/app-model` | proj:viewer | AppModel IR JSON (15) |
| GET | `/migration/support-matrix` | user | Supported source → target pairs with release status |

### 2.18 Preview [P4 basic, P7 complete]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/preview` | proj:viewer | Current preview sessions + sandbox status |
| POST | `/projects/{project_id}/preview/start` | proj:editor | `{ref: "head", services: null}` (`null` = all services the stack adapter declares) → `202` |
| POST | `/projects/{project_id}/preview/stop` | proj:editor | Stop all preview services → `202` |
| POST | `/projects/{project_id}/preview/restart` | proj:editor | `{service: "backend"}` (or all) → `202` |
| POST | `/projects/{project_id}/preview/{preview_id}/url` | proj:viewer | Issue a fresh **exchange URL** (single-use Ed25519 JWS, ≤ 15 min, 09 SC-35) |

```json
POST /api/v1/projects/{project_id}/preview/start   →  202
{ "sandbox": { "id": "…", "status": "provisioning", "image": "aifp/sandbox-polyglot:1.4.0" },
  "sessions": [
    { "id": "pv_0192…", "service_name": "frontend", "status": "starting", "container_port": 5173, "url": null },
    { "id": "pv_0193…", "service_name": "backend",  "status": "starting", "container_port": 8000, "url": null } ] }

POST /api/v1/projects/{project_id}/preview/pv_0192…/url  →  200
{ "url": "https://pv-0192abcd.preview.example-preview.app/?aifp_pt=eyJhbGciOi…", "expires_in": 300 }
```
The gateway exchanges the token at `/__aifp/auth?t=…` (signed, single-use, bound to user + preview) for the `aifp_pv` HttpOnly cookie scoped to that preview host, then redirects to strip the token (ADR-006, 09). Device-frame sizes (desktop/tablet/mobile) are client-side only.

### 2.19 Sandboxes and logs [P3 build/test sandboxes, P7 terminal/preview]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/sandboxes` | proj:viewer | Filters `status`, `kind` (`task`/`gate`/`preview`/`analysis`/`import`) |
| GET | `/projects/{project_id}/sandboxes/{sandbox_id}` | proj:viewer | Sandbox (kind, limits, ports, services, image digest, status) |
| GET | `/projects/{project_id}/sandboxes/{sandbox_id}/execs` | proj:viewer | Commands executed in this sandbox (same item shape as `/execs` below) |
| GET | `/projects/{project_id}/sandboxes/{sandbox_id}/logs` | proj:viewer | `?exec_id=&stream=stdout|stderr&after_seq=&limit=` |
| POST | `/projects/{project_id}/sandboxes/{sandbox_id}/stop` | proj:editor | Stop (task/gate sandboxes owned by a running task → `409 sandbox_busy`) |
| POST | `/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket` | proj:editor | One-time WebSocket ticket (§4). Only for the project's **`preview`** sandbox; there is no separate terminal sandbox kind |

**Sandbox execs (evidence) [P3]** — table `sandbox_execs` (05 §4.7). Every `exec_ref` / `evidence_ref` in reports and gate results (`exec_<uuid>`) resolves here.

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/execs` | proj:viewer | Filters `run_id`, `task_id`, `agent_execution_id`, `gate_type`, `origin` (`agent_tool`/`gate`/`orchestrator`/`preview`/`import`/`terminal`), `status`; sort `-started_at` |
| GET | `/projects/{project_id}/execs/{exec_id}` | proj:viewer | Exec record: `argv`, `cwd`, `env_keys` (names only), `egress_profile`, `status`, `exit_code`, `signal`, `timed_out`, `oom_killed`, `duration_ms`, `stdout_bytes`, `stderr_bytes`, `output_truncated`, `log_ref`, `reports[]` (artifact ids), links to sandbox / task / agent execution / gate results that cite it |
| GET | `/projects/{project_id}/execs/{exec_id}/log` | proj:viewer | `?stream=combined|stdout|stderr&range=bytes=0-65535` → `text/plain` (redacted) from the archive. `410 gone` after log retention (05 §6) |
| GET | `/projects/{project_id}/runs/{run_id}/execs` · `/projects/{project_id}/tasks/{task_id}/execs` | proj:viewer | Convenience aliases of `/execs?run_id=` / `?task_id=` |
| GET | `/projects/{project_id}/logs` | proj:viewer | Unified log view: `?run_id=&task_id=&source=sandbox|agent|run&level=&after_id=&limit=` (live from `log.lines` events, older from archives) |

### 2.20 Tests and quality gates [P3 basic, P4 complete]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/tests` | proj:viewer | Test runs. Filters `run_id`, `suite_kind`, `status` |
| GET | `/projects/{project_id}/tests/{test_run_id}` | proj:viewer | Test run (totals, coverage, command, exit code, commit) |
| GET | `/projects/{project_id}/tests/{test_run_id}/results` | proj:viewer | Per-test results; `?status=failed` |
| GET | `/projects/{project_id}/tests/{test_run_id}/report` | proj:viewer | `302` to the raw JUnit/JSON report |
| POST | `/projects/{project_id}/tests/run` | proj:editor | `{suites: ["unit","api","frontend","e2e"], ref: "head"}` → `202 Run` (`kind: test`) |
| GET | `/projects/{project_id}/gates` | proj:viewer | Latest result per `gate_type` for `run_id` (default: latest run); `?history=true` for all |
| GET | `/projects/{project_id}/gates/{gate_result_id}` | proj:viewer | Full gate result v2 (00 §3.4) + links to logs and report |

### 2.21 Usage, cost, budgets [P2]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/usage` | proj:viewer | `?from=&to=&group_by=model|agent_role|task|tier|day&run_id=` |
| GET | `/projects/{project_id}/cost` | proj:viewer | Cost dashboard summary |
| GET | `/projects/{project_id}/budget` | proj:viewer | Project budget (ETag) |
| PUT | `/projects/{project_id}/budget` | proj:maintainer | `{limit_usd, limit_tokens, policy, warn_threshold_pct}` (If-Match). Cannot be set below `spent_usd` |
| GET | `/orgs/{org_id}/usage` | org:viewer | Org-level usage, same `group_by` + `project` |
| GET | `/orgs/{org_id}/budget` | org:viewer | Org monthly budget |
| PUT | `/orgs/{org_id}/budget` | org:owner | `{limit_usd, policy, warn_threshold_pct}` |

```json
GET /api/v1/projects/{project_id}/cost
{ "spent_usd": "18.402100", "reserved_usd": "0.880000",
  "budget": { "limit_usd": "25.000000", "remaining_usd": "5.717900", "policy": "pause_for_approval", "warn_threshold_pct": 80, "warned_at": "…" },
  "estimate": { "plan_estimated_usd": "21.500000", "actual_vs_estimate_pct": 85.6 },
  "tokens": { "input": 9120332, "output": 803221, "cache_read": 6620110, "cache_write": 510220 },
  "cache": { "hit_ratio": 0.42, "estimated_savings_usd": "11.204000" },
  "failed_requests": { "calls": 14, "cost_usd": "0.312000" },
  "by_agent_role": [{ "agent_role": "backend_dev", "cost_usd": "6.110000", "tokens": 3011022 }],
  "by_model": [{ "model": "claude-sonnet-5-5", "tier": "t2_balanced", "cost_usd": "12.400000" }],
  "per_unit": { "cost_per_completed_task_usd": "0.418000", "cost_per_implemented_requirement_usd": "0.287000" },
  "trend": [{ "day": "2026-11-01", "cost_usd": "6.100000" }] }
```
`cache.hit_ratio` = `cache_read_input_tokens / (input_tokens + cache_read_input_tokens + cache_write_input_tokens)`. `estimated_savings_usd` = Σ cache_read tokens × (input price − cache read price). Both formulas are defined in 07.

### 2.22 Models: providers, credentials, registry, routing [P1 providers/credentials, P2 registry/routing]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/models/providers` | org:viewer | Org providers + platform providers (`scope: platform|organization`), connection status |
| POST | `/orgs/{org_id}/models/providers` | org:admin | `{kind, name, base_url?, config}`. `base_url` is validated against SSRF rules; private addresses only when `AIFP_ALLOW_PRIVATE_PROVIDER_URLS=true` (self-hosted Ollama) |
| PATCH | `/orgs/{org_id}/models/providers/{provider_id}` | org:admin | `name`, `base_url`, `status`, `config` |
| DELETE | `/orgs/{org_id}/models/providers/{provider_id}` | org:admin | Delete (models disabled; usage history retained) |
| GET | `/orgs/{org_id}/models/providers/{provider_id}/credentials` | org:admin | Metadata only: `label`, `fingerprint`, `status`, `last_tested_at` (09 SC-15) |
| POST | `/orgs/{org_id}/models/providers/{provider_id}/credentials` | org:admin | `{label, api_key}` → `201` (write-only secret; never returned) |
| POST | `/orgs/{org_id}/models/credentials/{credential_id}/test` | org:admin | Minimal non-generative call where possible (model list / token count) → `{status: "valid"|"invalid", latency_ms, error}` |
| POST | `/orgs/{org_id}/models/credentials/{credential_id}/rotate` | org:admin | `{api_key}` |
| DELETE | `/orgs/{org_id}/models/credentials/{credential_id}` | org:admin | Revoke |
| GET | `/orgs/{org_id}/models` | org:viewer | Registry (org + platform rows): `tier_eligibility`, `max_input_tokens`, prices, `pricing_kind` (`api`/`self_hosted`), `pricing_status` (`verified`/`unverified`/`stale`), `pricing_verified_at`, capabilities, availability, enabled |
| POST | `/orgs/{org_id}/models` | org:admin | Add an org model configuration (starts `pricing_status: unverified`, disabled) |
| PATCH | `/orgs/{org_id}/models/{model_config_id}` | org:admin | `enabled`, `tier_eligibility`, `priority`, `effort_levels_allowed`, prices. **Changing a price resets `pricing_status` to `unverified`** unless done via verify-pricing |
| POST | `/orgs/{org_id}/models/{model_config_id}/verify-pricing` | org:admin | `{source_url, prices: {input, output, cache_read, cache_write_5m, cache_write_1h, tiers[]}, confirm: true}` → `pricing_status: verified` and triggers the onboarding suite (06 §8.3). An unverified model is excluded from budget-enforced routing; enabling it for such routing → `409 pricing_unverified` |
| GET | `/orgs/{org_id}/routing-policy` | org:viewer | Active policy (resolved with platform defaults; ETag) |
| PUT | `/orgs/{org_id}/routing-policy` | org:admin | New version of `rules` (shape in 06); validated (unknown model ids, unverified models → `422`) |
| GET | `/orgs/{org_id}/routing-policy/versions` | org:admin | History |
| POST | `/orgs/{org_id}/routing-policy/simulate` | org:viewer | `{task_type, role, context_tokens, requires: {vision: false}, budget_remaining_usd}` → selected `(model, tier, effort)` + every candidate with eligibility reasons |
| GET / PUT | `/projects/{project_id}/routing-policy` | proj:viewer / proj:maintainer | Project override (subset of rules, e.g. `max_tier`, `ai_mode`) |
| GET | `/orgs/{org_id}/models/usage` | org:viewer | Usage grouped by model (alias of `/orgs/{org_id}/usage?group_by=model`) |

### 2.23 Export [P4 basic `source_zip`, P9 all kinds]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/exports` | proj:editor | `{kind: "source_zip", version_id: null, options: {include_ai_factory_context: true, include_reports: true, include_tests: true}}` → `202 ExportJob`. `version_id: null` = checkpoint the current head first |
| GET | `/projects/{project_id}/exports` | proj:viewer | Export jobs |
| GET | `/projects/{project_id}/exports/{export_id}` | proj:viewer | Status, size, sha256, `secret_scan` summary (paths only, never values), `excluded_paths` |
| GET | `/projects/{project_id}/exports/{export_id}/download` | proj:viewer | `302` to a signed URL (valid ≤ 24 h, `download_expires_at`); audit-logged. `410 gone` after expiry; `409 export_not_ready` |
| GET | `/projects/{project_id}/export` | proj:viewer | **Alias (master prompt §20):** latest succeeded `source_zip` export → same body as the GET above, or `404` |

Export kinds: `source_zip`, `docs_zip`, `test_reports`, `migration_report`, `project_config` (P9), `git_push` (Later; requires a stored push credential and an `external_side_effect` approval). A blocking secret finding → job `failed` with `export_blocked_secrets` and the affected paths.

### 2.24 Reports [P6/P9]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/reports` | proj:viewer | `?type=` one of the report artifact types (05 §4.4): `source_analysis`, `architecture_report`, `dependency_inventory`, `api_inventory`, `db_inventory`, `feature_inventory`, `tech_debt_report`, `security_report`, `code_quality_report`, `modernization_plan_draft`, `impact_report`, `change_report`, `equivalence_report`, `db_verification_report`, `test_report`, `delivery_report`; or `migration` (migration reports) |
| GET | `/projects/{project_id}/reports/{report_id}` | proj:viewer | `?format=md|json|html` → inline (≤ 1 MiB) or `302` download |

Reports are unified over `migration_reports` and `task_artifacts` rows whose `type` is in the report list above. The `report_id` is the underlying row id with a type prefix (`mr_…`, `ta_…`).

### 2.25 Audit logs [P1 writing, P8 UI]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/audit-logs` | org:admin | Filters `actor_id`, `action` (prefix match), `project_id`, `outcome`, `from`, `to` |
| GET | `/projects/{project_id}/audit-logs` | proj:maintainer | Project-scoped subset |
| GET | `/orgs/{org_id}/audit-logs/export` | org:owner | `?from=&to=` → `202` export job producing JSONL |

### 2.26 Platform administration [P1 minimal, P8–P10 extended]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/admin/health` | platform | Dependency checks: DB, object store, sandbox-runners (each), preview-gateway, LLM providers (circuit-breaker state) |
| GET | `/admin/organizations` | platform | All orgs with usage summary |
| GET | `/admin/users` | platform | Users; `PATCH /admin/users/{id}` (lock/unlock, platform admin flag) |
| GET | `/admin/jobs` | platform | `?status=dead|running|queued&queue=` |
| POST | `/admin/jobs/{job_id}/retry` | platform | Requeue a dead job |
| GET | `/admin/sandboxes` | platform | All live sandboxes by runner host |
| POST | `/admin/sandboxes/{sandbox_id}/destroy` | platform | Force destroy |
| GET/POST/PATCH | `/admin/models/providers`, `/admin/models`, `/admin/models/{id}/verify-pricing` | platform | Platform-scope registry (same shapes as §2.22) |
| GET/PUT | `/admin/routing-policy` | platform | Platform default routing policy |
| GET | `/admin/usage` | platform | Cross-org usage and cost |

### 2.27 Internal endpoints (not public, not in the public OpenAPI)

Served on the internal listener (`AIFP_INTERNAL_BIND`, internal network only) and authenticated with HMAC-SHA256 request signing (`X-AIFP-Signature`, `X-AIFP-Timestamp`, 60 s skew):

| Method | Path | Caller | Description |
|---|---|---|---|
| POST | `/internal/v1/sandbox-events` | sandbox-runner | Container lifecycle callbacks (exit, OOM-kill, health) and batched preview activity (`last_accessed_at`) relayed from the gateway |

`preview-gateway` has **no** route to `api`. Preview route lookups are served by `sandbox-runner` (`GET /internal/routes/{preview_id}`) over the `sandbox_internal` network (08 D3, 09, 12).

The `sandbox-runner` API itself (`/sandboxes`, `/exec`, …) is defined in [08](08_EXECUTION_ENGINE.md).

### 2.28 Master-prompt §20 path mapping

| Master prompt | This API |
|---|---|
| `POST /api/projects` · `GET /api/projects` · `GET/DELETE /api/projects/{id}` | `/api/v1/projects…` (§2.5) |
| `POST /api/projects/{id}/documents` | same under `/api/v1` (§2.7) |
| `POST /api/projects/{id}/repository` | same (§2.8) + `/repository/upload` for ZIP |
| `POST …/analyze`, `…/plan`, `…/execute` | same (§2.9) |
| `GET …/tasks`, `…/agents`, `…/files`, `…/versions` | same (§2.11, §2.12, §2.15, §2.16) |
| `POST …/features`, `…/modernize`, `…/migrate` | same (§2.17) |
| `GET …/preview`, `POST …/preview/start`, `POST …/preview/stop` | same (§2.18) + `/restart`, `/{preview_id}/url` |
| `GET …/logs`, `GET …/usage`, `GET …/cost` | same (§2.19, §2.21) |
| `GET …/tests`, `POST …/tests/run` | same (§2.20) |
| `GET …/export` | alias kept (§2.23); creation is `POST …/exports` (a GET must not have side effects) |
| `POST /api/models/providers` | `POST /api/v1/orgs/{org_id}/models/providers` (§2.22) |
| `GET /api/models` | `GET /api/v1/orgs/{org_id}/models` |
| `GET /api/models/usage` | `GET /api/v1/orgs/{org_id}/models/usage` |

Model endpoints are org-scoped because providers, credentials and prices are tenant data. For convenience, `GET /api/v1/models`, `/api/v1/models/providers` and `/api/v1/models/usage` are **aliases** that resolve the org from the `org_id` query parameter or the token's org (`422` if ambiguous).

---

## 3. Server-Sent Events

### 3.1 Endpoint

`GET /api/v1/projects/{project_id}/events` — role `proj:viewer`. Session cookie (EventSource sends cookies) or bearer token.

| Query / header | Meaning |
|---|---|
| `Last-Event-ID` header (auto on reconnect) or `?after=<id>` | Resume after this event id (backfill from `run_events`, ≤ 1000 events, then live) |
| `?types=run.,task.,agent.` | Optional type-prefix filter (comma-separated) |
| `?run_id=` | Only events of one run (plus project-level events) |
| `?logs=0` | Exclude `log.lines` (default `1` in the workspace, `0` elsewhere) |

Wire format:
```
retry: 3000

id: 18234
event: task.status_changed
data: {"type":"task.status_changed","ts":"2026-11-03T10:15:30.123Z","project_id":"0192…","run_id":"0192…","task_id":"0192…","data":{"from":"running","to":"completed","attempt":1,"impl_status":"implemented"}}

: keep-alive
```
- Heartbeat comment every 15 s. Proxies must not buffer (`X-Accel-Buffering: no`).
- If `Last-Event-ID` is older than the hot retention window (archived), the server sends `event: reset` with `data: {"reason":"history_archived"}`. The client then refetches resource state with REST and continues live.
- Authorisation is checked at connect time and re-checked every 5 minutes. On revocation the stream ends with `event: reset` `{"reason":"access_revoked"}`.
- Ordering: events are delivered in `id` order. Ids are globally monotonic, so gaps are normal (other projects).

### 3.2 Envelope

```json
{ "type": "<namespace>.<name>", "ts": "<RFC 3339>", "project_id": "<uuid>", "run_id": "<uuid|null>", "task_id": "<uuid|null>", "data": { } }
```

### 3.3 Event catalogue

| Type | `data` fields |
|---|---|
| `project.status_changed` | `from`, `to`, `reason` |
| `project.updated` | `fields[]` (names of changed fields) |
| `project.checkpoint_created` | `version_id`, `version_no`, `git_ref`, `commit_sha`, `kind` |
| `document.uploaded` | `document_id`, `filename`, `size_bytes` |
| `document.status_changed` | `document_id`, `from`, `to`, `error` (problem detail or null) |
| `document.ingested` | `document_id`, `chunks`, `token_count`, `page_count`, `injection_verdict` |
| `run.created` | `run_id`, `run_no`, `kind` |
| `run.status_changed` | `from`, `to`, `reason` |
| `run.phase_changed` | `from`, `to` (`analyzing`/`planning`/`architecture_ready`/`developing`/`integrating`/`testing`/`debugging`/`reviewing`, 08 §A4) |
| `run.plan_ready` | `plan_version`, `tasks_total`, `estimated_cost_usd`, `approval_id` (null if auto-approved) |
| `run.completed` | `status`, `summary` (Run.summary) |
| `task.created` | `tasks[]`: `{id, task_key, role, title, status, depends_on[]}` (batched at plan time) |
| `task.status_changed` | `from`, `to`, `attempt`, `wait_reason`, `blocked_reason`, `impl_status` |
| `task.committed` | `commit_sha`, `paths[]` (≤ 100; `paths_truncated`), `insertions`, `deletions` |
| `task.lease_lost` | `worker_id` |
| `agent.started` | `agent_execution_id`, `role`, `attempt_no`, `model`, `tier`, `effort`, `escalated` |
| `agent.step` | `agent_execution_id`, `turn`, `stop_reason` |
| `agent.tool_call` | `agent_execution_id`, `tool`, `summary` (redacted argument summary, e.g. `fs.apply_patch backend/app/cart.py (+12 −3)`), `status` (`started`/`ok`/`error`), `duration_ms` |
| `agent.message` | `agent_execution_id`, `kind` (`agent_note`/`request_change`/`orchestrator_directive`), `preview` (≤ 280 chars) |
| `agent.completed` | `agent_execution_id`, `status`, `tool_turns`, `cost_usd`, `error_code` |
| `llm.usage` | `agent_execution_id`, `model`, `tier`, `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_write_input_tokens`, `cost_usd`, `status` |
| `gate.started` | `gate_type`, `attempt` |
| `gate.completed` | `gate_result_id`, `gate_type`, `status`, `blocking`, `blockers_count` |
| `test.run_started` | `test_run_id`, `suite_kind`, `framework` |
| `test.run_completed` | `test_run_id`, `status`, `exit_code`, `tests_total`, `tests_failed`, `coverage_line_pct` |
| `sandbox.status_changed` | `sandbox_id`, `kind`, `from`, `to`, `reason` (e.g. `oom_killed`, `expired`) |
| `preview.status_changed` | `preview_id`, `service_name`, `from`, `to` |
| `preview.runtime_error` | `preview_id`, `source` (`server_log`/`browser_console`/`http_5xx`), `message` (≤ 1 KiB), `count` |
| `log.lines` | `source` (`sandbox`/`agent`/`run`), `sandbox_id`, `exec_id`, `stream` (`stdout`/`stderr`), `first_seq`, `lines[]` (≤ 10), `truncated` |
| `approval.requested` | `approval_id`, `kind`, `title`, `required_role` |
| `approval.decided` | `approval_id`, `kind`, `status`, `decided_by` |
| `question.asked` | `question_id`, `question`, `options[]` |
| `question.answered` | `question_id`, `answered_by` |
| `budget.warning` | `scope_type`, `scope_id`, `spent_usd`, `limit_usd`, `pct` |
| `budget.exhausted` | `scope_type`, `scope_id`, `policy`, `approval_id` (if `pause_for_approval`) |
| `export.status_changed` | `export_id`, `kind`, `from`, `to`, `size_bytes` |

Namespaces `export.*` and `question.*` and the events `project.checkpoint_created`, `run.plan_ready` and `task.committed` extend the 03 §10 list. JSON Schemas for every event are published at `GET /api/v1/events/schema.json` (generated from the Pydantic event models).

### 3.4 Org-level stream [P4]

`GET /api/v1/orgs/{org_id}/events` (org:viewer) carries only `project.status_changed`, `run.created`, `run.status_changed`, `run.completed`, `budget.warning`, `budget.exhausted` and `approval.requested`, for projects the caller can see. It powers the live dashboard.

---

## 4. WebSocket terminal [P7]

### 4.1 Handshake

1. The client requests a ticket: `POST /api/v1/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket` (proj:editor, CSRF) → `{ "ticket": "tkt_…", "expires_in": 30 }`. The ticket is single-use and bound to user, sandbox and session.
2. The client connects: `GET wss://<APP_DOMAIN>/api/v1/projects/{project_id}/sandboxes/{sandbox_id}/terminal?ticket=tkt_…`.
3. The server verifies the session cookie, the ticket, and that `Origin` equals the app origin (else `403`). It then checks that the sandbox `kind` is `preview` (no other kind accepts terminals) and that it is not owned by a running task (else close `4409 sandbox_busy`). The PTY is opened through sandbox-runner `POST /v1/sandboxes/{id}/tty` (08 §C2), and the session's commands are recorded as `sandbox_execs` rows with `origin = 'terminal'`.
4. The server opens a PTY via sandbox-runner (`exec` with `tty: true`, user `app`, cwd `/workspace`) and relays frames.

### 4.2 Frames (JSON text frames)

| Direction | Frame | Meaning |
|---|---|---|
| client → server | `{"t":"in","d":"ls -la\r"}` | stdin (UTF-8) |
| client → server | `{"t":"resize","cols":120,"rows":32}` | PTY resize |
| client → server | `{"t":"ping"}` | keep-alive (every 20 s) |
| server → client | `{"t":"out","d":"…"}` | stdout/stderr merged (PTY) |
| server → client | `{"t":"exit","code":0}` | Shell exited; the server closes with 1000 |
| server → client | `{"t":"err","code":"idle_timeout","msg":"…"}` | Error before close |
| server → client | `{"t":"pong"}` | — |

Close codes: `1000` normal, `4401` unauthenticated/ticket invalid, `4403` forbidden, `4408` idle timeout, `4409` sandbox busy, `4413` input rate exceeded, `4429` too many sessions, `4500` sandbox error.

### 4.3 Limits and audit

- Input ≤ 4 KiB per frame and ≤ 64 KiB/s. Output coalesced every 30 ms, ≤ 1 MiB/s; excess is dropped with a `[output truncated]` marker.
- Idle timeout 15 min. Maximum session 60 min. Limits per §1.9. The sandbox's own limits apply (00 §3.5: network `none`, CPU/memory/PIDs caps).
- The full transcript (input and output, timestamps) is stored in the object store. `terminal.open` / `terminal.close` audit entries reference it. A visible banner in the terminal states that sessions are recorded.

---

## 5. Webhooks [Later]

Planned for after GA: `POST /orgs/{org_id}/webhooks {url, events[], secret}`. Deliveries are signed with `AIFP-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, t.body)>`, retried with exponential backoff for up to 24 h, and sent through the SSRF-safe egress client (09). Payloads reuse the SSE envelope (§3.2).

## 6. Versioning and deprecation policy

- **URL major version** (`/api/v1`). Additive changes are non-breaking: new endpoints, optional request fields, response fields and enum values. Clients must ignore unknown fields and handle unknown enum values gracefully, for example showing the raw value.
- **Breaking changes** (removing or renaming fields, changing types or semantics, tightening validation) require `/api/v2`. Before GA (M5), breaking changes inside v1 are allowed if they are listed in the release notes and the SPA is updated in the same release. After GA, v1 and v2 overlap for at least 6 months.
- Deprecated endpoints send `Deprecation: @<unix-ts>` and `Sunset: <HTTP-date>` headers and appear in `CHANGELOG.md` under *API*.
- `oasdiff breaking` runs in CI against the last released `openapi.json`. Unexpected breaking diffs fail the build.

## 7. Frontend client generation

- `platform/frontend/src/api/schema.d.ts` is generated with **`openapi-typescript`** from `/api/v1/openapi.json` (exported at build time with `python -m aifp.tools.export_openapi`, no running server needed). Requests use the thin typed client **`openapi-fetch`** wrapped by TanStack Query hooks (`useProject`, `useRuns`, …).
- SSE event types are generated from `/api/v1/events/schema.json` with `json-schema-to-typescript` into a discriminated union on `type`. The `useProjectEvents(projectId)` hook dispatches events into the TanStack Query cache, so live updates and refetches share one source of truth.
- CI regenerates both files and fails if the committed versions differ (`git diff --exit-code`).
- The CSRF header and `Idempotency-Key` (UUIDv4 per user action, reused on retry of the same action) are added centrally by the client wrapper.

---
**Related:** [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [11 Testing](11_TESTING_STRATEGY.md) · [15 Migration Engine](15_MIGRATION_ENGINE.md)
