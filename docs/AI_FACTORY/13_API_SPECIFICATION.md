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
| `quota_exceeded` | 429 | Org quota (concurrent runs, sandboxes, storage); run starts per project per hour. With `Retry-After` and `context: {quota, limit, ...}` (`concurrent_runs`, `run_starts_per_hour` since P8 slice 2) |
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

**Implementation notes (P8 slice 10, E8.4).** These endpoints take the key (`aifp/iam/idempotency.py`): `POST /exports`, `POST /versions` and `POST /versions/{id}/restore`. The run-starting endpoints keep theirs on the run (`execution_runs.idempotency_key`: the same run is returned).
- The key is claimed, and the response stored, in the endpoint's own transaction. So an api that dies before committing leaves no key, and the repeat is processed as new. One that dies after committing has its answer replayed with `Idempotent-Replayed: true`, and an export's `Location` too.
- A second request with a key whose first is still in flight waits for it and then gets its answer, rather than `409`.
- Keys are per user: another person may use the same string. A key the same user used in another organization is `409 idempotency_conflict`. A key outside 8–128 characters is `422`.
- A failed request stores nothing, so repeating it tries again.
- Keys live 24 hours. An expired key is new again, and the worker's `idempotency_expiry` task removes them hourly.
- Since P10 slice 2 also on `POST /repository`. Its request hash covers the URL, ref and username and only whether a token was given, never the token. `/preview/start` takes no key, as it returns the running preview anyway.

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
- `POST /projects` accepts `budget_usd` (≥ 0) since P2 slice 3 and creates the project budget with it. The default is the organization's `default_project_budget_usd`, else USD 25.

Implementation notes (P1 slice 5: email, reset, verification):
- **Emailed links** put the one-time token in the URL fragment (`/reset-password#token=…`, `/verify-email#token=…`, `/invite#token=…`), so it never reaches a server log or `Referer` header. The SPA posts it in the request body. Only `sha256(token)` is stored (`user_tokens`).
- **`POST /auth/password/forgot`.**
  - Always answers `204`, whether or not the account exists. Mail is sent after the response.
  - A new link invalidates the previous one.
  - At most 5 emails per address per hour; further requests still answer `204` but send nothing.
  - `503 service_unavailable` when no mail backend is configured (`AIFP_MAIL_BACKEND`).
- **`POST /auth/password/reset`.**
  - `{token, new_password}` → `204`.
  - The password policy is checked before the token is used, so a rejected password does not burn the link.
  - Success revokes every session, clears a lockout and marks the email verified.
  - An invalid, used or expired token (30 min) returns `422` on `body.token`.
- **Email verification.**
  - `register` (without an invitation) sends a verification link valid for 24 h.
  - `POST /auth/email/verify {token}` → `204`.
  - **Addition:** `POST /auth/email/verify/send` (user) sends a new link; older links stop working, and it is a no-op if the email is already verified (5/hour, `429`).
  - Unverified accounts are not restricted in P1; the UI shows a banner.
- **`POST /auth/register` with `invite_token`.**
  - Works even when `AIFP_ALLOW_SIGNUP=false`.
  - The `email` must equal the invited address (`422` on `body.email`).
  - The account is created with a verified email, joins the inviting organization with the invited role, and gets no personal organization. `organization` in the response is the inviting one.

### 2.2 Organizations and members [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs` | user | Organizations of the caller |
| POST | `/orgs` | user | Create organization (caller becomes owner) |
| GET | `/orgs/{org_id}` | org:viewer | Details + settings (ETag) |
| PATCH | `/orgs/{org_id}` | org:admin | Name and settings (`require_plan_approval`, `allowed_providers`, `default_project_budget_usd`, `data_retention_days`) |
| DELETE | `/orgs/{org_id}` | org:owner (session only) | Soft delete (30-day window); `202` |
| GET | `/orgs/{org_id}/members` | org:viewer | List members |
| POST | `/orgs/{org_id}/invitations` | org:admin | `{email, role}` → invite email (token in `user_tokens`) |
| GET | `/orgs/{org_id}/invitations` | org:admin | Pending invitations |
| DELETE | `/orgs/{org_id}/invitations/{invitation_id}` | org:admin | Revoke invitation |
| POST | `/invitations/accept` | user | `{token}` → membership |
| PATCH | `/orgs/{org_id}/members/{user_id}` | org:admin (owner to grant/revoke `owner`) | `{role}` |
| DELETE | `/orgs/{org_id}/members/{user_id}` | org:admin, or self | Remove; the last owner cannot be removed (`409 conflict`) |

Implementation notes (P1 slice 5: invitations):
- **Who may invite whom.** Invitations follow the role-change rule (09 SC-07): admins invite `member`/`viewer`, only owners invite `owner`/`admin` (`403`).
- **Creating.**
  - An existing member's address returns `409`.
  - A new invitation for the same address replaces the pending one; the old link stops working.
  - At most 5 invitation emails per address per org per hour (`429`).
  - `503` when no mail backend is configured.
- **Shape.** `InvitationOut = {id, email, role, invited_by, expires_at, created_at}`. Emails are stored lower-cased. `GET` lists pending (unused, unexpired) invitations only; `DELETE` removes one.
- **Accepting.**
  - `POST /invitations/accept` requires the signed-in account's email to equal the invited address (`403` otherwise; the link stays valid for its owner).
  - Joins with the invited role, marks the email verified, and returns `OrgWithRole`.
  - Accepting again when already a member just uses up the link.
- **Addition:** `POST /invitations/lookup {token}` (public, auth rate limit) returns `{organization_name, email, role, expires_at}` for the accept/sign-up screen and changes nothing. Invalid, used, revoked or expired tokens return `422` on `body.token`.

Implementation notes (P9 slice 9: deleting an organization, 05 §11 step 4):
- **`DELETE /orgs/{org_id}`** is for the owner with a browser session (a bearer token is `401`, as for every session-only route), a member who is not the owner gets `403`, a non-member `404`. It returns `202` with `OrgDeletedOut = {id, deleted_at, restorable_until, projects, runs_cancelled, previews_stopped}`: the live projects' active runs were asked to cancel and their previews stopped (`organization_deleted`).
- From then on the organization, its projects, its API tokens and its invitations answer `404` to everyone, and no run starts in it.
- A platform admin can restore it until `restorable_until` (§2.26). After that it is purged: projects, rows, objects and repositories go; the audit entries stay, anonymised.
- Since P10 slice 2 every member, the owner included, is emailed after the response: who deleted it, and until when it can be restored. Without a mail backend nobody is emailed, and the deletion still happens.

### 2.2a Organization playbooks [P10]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/playbooks` | org:viewer | Every version, newest first per `(role, name)`; `?role=` |
| POST | `/orgs/{org_id}/playbooks` | org:admin | `{role, name, content}` → `201`: a new version, scanned at once |
| POST | `/orgs/{org_id}/playbooks/{playbook_id}/activate` | org:admin | `{acknowledge_warnings}`: given to the role's agents; retires the previous one |
| POST | `/orgs/{org_id}/playbooks/{playbook_id}/retire` | org:admin | Switched off |

Implementation notes (P10 slice 3, FR-PLG-05; 04 §6.5):
- **The playbook:** `PlaybookOut = {id, role, name, version, content, sha256, status, scan, created_by, created_at, activated_by, activated_at, retired_at}`.
- **Statuses:**
  - `blocked`: a critical scan finding; activating it is `409`;
  - `scanned`: ready to activate;
  - `active`: at most one per `(role, name)`;
  - `retired`.
- **The scan:** `{verdict: clean|warning|critical, findings: [{severity, description, line, match}], scanned_at}`.
- **Fields:**
  - `role` must be one of the platform's agent roles (`422 unknown_role`);
  - `name` is lowercase with dashes;
  - `content` is 1 to 8,000 characters.
- **Errors on activation:** `422` for a version with warnings and no `acknowledge_warnings`; `409` for a retired version, as a change is a new version.
- **Audit:** `org.playbook_create`, `org.playbook_activate` and `org.playbook_retire`.

### 2.2b Organization plugins [P10]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/plugins` | org:viewer | Every installed version, newest first per plugin |
| POST | `/orgs/{org_id}/plugins` | org:admin | `{manifest, token? \| oauth_grant_id?}` → `201`: validated, endpoints checked, texts scanned |
| POST | `/orgs/{org_id}/plugins/discover` | org:admin | `{url, token?, timeout_s}`: what a remote MCP server offers, each tool checked and scanned; nothing stored (P10 slice 26) |
| POST | `/orgs/{org_id}/plugins/oauth` | org:admin | `{url, client_id?, client_secret?, scope?}` → `201 {grant_id, authorize_url, redirect_uri}`: a sign-in to a server that asks for one (P10 slice 27) |
| GET | `/orgs/{org_id}/plugins/oauth/{grant_id}` | org:admin | The sign-in: `started`, `exchanging`, `connected` (with `discovery`) or `failed` |
| GET | `/plugins/oauth/callback` | signed-in user | Where the service sends the person back (not in the schema) |
| POST | `/orgs/{org_id}/plugins/{plugin_id}/activate` | org:admin | `{acknowledge_warnings}`: its tools become available to their roles |
| POST | `/orgs/{org_id}/plugins/{plugin_id}/retire` | org:admin | Switched off |

Implementation notes (P10 slice 4, FR-PLG-03; `aifp/agents/org_plugins.py`):
- **The manifest,** modelled on the CLI's `schemas/extension.schema.json`. Unknown keys are refused.
  - `{name, version, description, tools: [...]}`, with 1 to 20 tools.
  - Each tool: `{name, description, input_schema, endpoint, roles, timeout_s (1-60, default 15), max_result_bytes (1-64 KiB, default 16 KiB)}`.
  - An agent calls it `plugin.<plugin>.<tool>`.
- **Validated before anything is stored** (`422` with the field):
  - each `input_schema` is a valid JSON Schema (Draft 2020-12) of type `object`, at most 8 KiB;
  - each role is a platform agent role;
  - each `endpoint` passes the outbound rules (`aifp.core.netguard`, SC-29): https, a DNS name, no credentials, query or fragment, and no private, loopback or reserved address unless `AIFP_ALLOW_PRIVATE_PLUGIN_URLS`.
- **Scanned:** every text a model reads (descriptions and schemas) gets a strict injection scan. A critical finding stores the version `blocked`, and activating it is `409`. A version with warnings needs `acknowledge_warnings`.
- **`token`** is the endpoint's bearer token. It is sealed like a provider key (`token_*` columns, unreadable by the api), and only `has_token` and `token_fingerprint` are returned. Without sealing configured it is `422`.
- **`PluginOut`** = `{id, name, version, manifest, sha256, hosts, status, scan, has_token, token_fingerprint, oauth, tools, created_by, created_at, activated_by, activated_at, retired_at}`.
- **Versions:** activating one retires the plugin's active version, and versions are never edited.
- **Audit:** `org.plugin_install`, `org.plugin_activate` and `org.plugin_retire`.
- **Calling the tools from agents** (P10 slice 5, 04 §8.7): the role's agents are offered them as `plugin.<plugin>.<tool>`. Each call POSTs `{tool, input, context}` to the endpoint with the token, after validating the input and checking the endpoint again. The answer is scanned and withheld from the model when the scan finds an injection.
- **A remote MCP server** (P10 slice 6, FR-PLG-04): a manifest may have `mcp: {url, roles, tools?, timeout_s, max_result_bytes}` instead of, or next to, `tools`.
  - **At install** the server's tools are discovered over streamable HTTP with the token. They are cut to the `tools` allowlist when given, and each is validated like a declared tool: a name of letters, digits, `_` or `-`, and a valid object schema. At most 20 are kept.
  - **The snapshot** is stored as `manifest.mcp.discovered` and scanned with the rest. Agents are only offered the snapshot.
  - **Refused at install:** an allowlisted tool the server lacks (`unknown_tool`) and a server that does not answer (`mcp_unavailable`).
  - **A call** is an MCP `tools/call` with the token. Its text and structured content are the result, and an MCP tool error is `plugin_error`.
  - **Not supported:** local (`stdio`) servers.
- **Looking before installing** (P10 slice 26, `POST …/plugins/discover`): the connect wizard's Discover step.
  - The URL passes the outbound rules, and the server's tools are listed with the given token.
  - Each tool is checked as an install checks it and scanned on its own: `verdict`, `findings`, `offerable` and `problem`.
  - The answer also has the server's `name`, `title` and `version`, the agent `roles` and `max_tools`. Nothing is stored; the call is audited (`org.plugin_discover`).
  - A server that answers `401`/`403` is `422` on `url` with type `auth_required`: "asks for sign-in", or "rejected the token" when one was given. The client probes once with a plain `initialize`, because the MCP client hides the status.
- **Signing in with OAuth** (P10 slice 27, `aifp/agents/plugin_sign_in.py`, `aifp/agents/mcp_oauth.py`, the MCP authorization spec):
  - **Start:** the server is asked without a token. Its `WWW-Authenticate` challenge, or its well-known path, gives its protected resource metadata (RFC 9728), which names the authorization server. That server's metadata (RFC 8414, or OpenID discovery) gives the endpoints; a server without resource metadata is its own authorization server (the 2025-03-26 revision).
  - **The client:** the platform registers itself by dynamic client registration (RFC 7591) as a public client. A service without registration (Slack, GitHub) is `422` on `client_id` with type `client_required` and the redirect URL. The organization then gives its own app's `client_id` (and `client_secret`, sealed).
  - **The person** is sent to `authorize_url`: the code flow with PKCE (S256), a one-use state (`<org>.<grant>.<secret>`, hashed, 10 minutes) and `resource` = the server (RFC 8707). PKCE is required: a server whose metadata omits S256 is refused.
  - **The callback** checks the state (the person's own, unused, not expired), seals the code at once and queues `plugin_oauth_exchange`. It then redirects to `/settings/plugins/oauth?grant=<id>` (or `?error=signed_out|invalid`), which tells the wizard and closes the popup.
  - **The worker** exchanges the code (with `resource`; the secret by POST, or Basic where that is all the server takes). With the new token still in hand it lists the server's tools and keeps that as `discovery`, then seals the tokens (`token_*`, a JSON object). The api never reads a code, a secret or a token back.
  - **Install** with `oauth_grant_id` instead of `token`: the sign-in must be `connected`, for the same server, and have looked at it within the hour; its discovery is the version's snapshot. `PluginOut.oauth` says a version signs in.
  - **At each call** the worker unseals the access token and refreshes it under a row lock when it expires within 2 minutes (keeping the refresh token when the service does not rotate it). A refresh the service refuses marks the sign-in `failed`, and the call is `plugin_unavailable`: "sign in again".
  - **Audit:** `org.plugin_sign_in_started` and `org.plugin_sign_in_returned`.

### 2.3 Personal API tokens [P1]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/auth/tokens` | user | List (prefix, scopes, org, last used) |
| POST | `/auth/tokens` | user (session only) | `{name, organization_id, scopes: ["read","write"], expires_in_days: 90}` → `201 {…, "token": "aifp_pat_…"}`. **The token is shown once.** |
| DELETE | `/auth/tokens/{token_id}` | user | Revoke |

Implementation notes (P1 slice 6):
- **Shape.** `ApiTokenOut = {id, name, token_prefix, scopes, organization: {id, name, slug}, expires_at, expired, last_used_at, last_used_ip, created_at}`. `POST` returns the same plus `token`, with `Cache-Control: no-store`. The token is `aifp_pat_` + 43 base64url characters; `token_prefix` is its first 15 characters.
- **Creating.** `expires_in_days` is 1–90 and defaults to 30. `scopes` has 1–3 entries; duplicates are dropped and the broadest one applies. The caller must be a member of `organization_id` (`404` otherwise). At most 50 active tokens per user and organization (`409`).
- **Listing and revoking.** `GET` lists unrevoked tokens, expired ones included (`expired: true`), newest first. With a session it covers every organization; with a token, only that token's organization. `DELETE` also accepts a token, which may revoke itself (CI clean-up); another user's, another organization's or an already revoked token is `404`. Revoked rows are kept, never deleted.
- **Using a token.**
  - Send it as `Authorization: Bearer …`; there is no CSRF or `Origin` check. A malformed header, or an unknown, expired or revoked token, answers `401` with `WWW-Authenticate: Bearer`. A request with a bad bearer token never falls back to the session cookie.
  - A `read` token on `POST/PUT/PATCH/DELETE` answers `403`.
  - Organization role caps are `read` → viewer, `write` → member, `admin` → none. Project roles derive from the uncapped membership and are then capped (an org admin's `write` token is `editor` on every project). Responses such as `my_role` and `GET /orgs` show the capped role.
  - Without `organization_id`/`org_id`, `POST /projects` and `GET /projects` use the token's organization instead of the user's default.
  - Tokens are rejected with `403` on `/auth/*` session endpoints (`me`, `sessions`, `csrf`, `logout`, password and email routes), on `POST /auth/tokens`, `POST /orgs` and `POST /invitations/accept`.
- **Audit.** `api_token.create` and `api_token.revoke`. Every audited action taken with a token records `actor_type = 'api_token'`, `actor_id` = token id and `details.user_id`.

### 2.4 Dashboard and activity [P1 skeleton, P4 complete]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/dashboard` | org:viewer | KPIs for the main dashboard |
| GET | `/orgs/{org_id}/gate-stats` | org:viewer | Gate pass rates (P8 slice 6, E8.5): `?window=7d\|30d\|90d` (30d), `project_id?`. Over the projects the caller can see (as the dashboard), or one of them (`404` when it is not visible): `{window, projects, ran, pass_rate, first_try_pass_rate, gates: [{gate_type, ran, passed, warned, failed, errored, not_run, pass_rate, first_try_ran, first_try_pass_rate}], daily: [{day, ran, passed, pass_rate}], false_passes}`. `ran` counts `pass`, `warn`, `fail` and `error` (`not_run` apart); a pass rate is (pass + warn) / ran, null with nothing behind it; first try means attempt 1 (a task's first attempt, a checkpoint before any debugging cycle; 11 §11). `false_passes` is SM-07 from the false-pass audit over the same projects and window |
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

Implementation notes (P4 slice 26):
- **Served.** `window` is `7d`, `30d` (default) or `90d`.
- **Additions:** `build_success_rate` (compile and build gates that passed / those that passed or failed) and `test_pass_rate` (tests passed / tests run), both with the shape of `success_rate`. Every rate also has `sample`, the number of rows behind it, and `value: null` when that is 0.
- **Costs:** `tokens` and `cost` are `null` for callers without `org:view_costs` (members and viewers).
- **Definitions:** `agents.running` counts attempts in status `running` now; `executions.failed` counts attempts that ended `failed` in the window; `projects.active` counts projects in a working status (`analyzing` … `reviewing`).
- **`recent_activity`** holds the latest 12 events of types `run.created`, `run.status_changed`, `run.plan_ready`, `approval.requested`, `question.asked`, `project.checkpoint_created`, `document.uploaded` and `export.status_changed`; there is no `run.completed` event. `recent_projects` holds the 6 most recently active.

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

**Project settings** (05 §4.2). Unknown keys are `422`. A PATCH merges the given keys into the stored settings.

| Key | Values | Effect |
|---|---|---|
| `require_plan_approval` | boolean | Runs wait for plan approval (08 §A12) |
| `budget_enforced` | boolean | Stored; not read yet (budgets are always enforced) |
| `max_llm_calls_per_run` | 1–100,000 (default 3,000) | The run's model-call limit (07 §7.7a) |
| `max_tokens_per_task` | 10,000–100,000,000 (default 400,000) | The token limit of each new task budget (07 §7.7b, P3 slice 24) |
| `max_tokens_per_agent_role` | `{role: tokens}`, roles that run tasks, 10,000–1,000,000,000 each | Each listed role's tokens in one run; no limit by default. The map is replaced as a whole and `{}` removes every limit (07 §7.7b, P3 slice 24) |

**Configuration export and import (P9 slice 4, FR-DEL-06).**

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/configuration` | proj:editor (`project:export`) | The project's configuration as a JSON attachment (`<slug>-configuration.json`) |
| POST | `/projects/import` | org:member (`create_project`) | `{organization_id?, name?, configuration}` → `201 Project`: a new project made from an exported configuration; the importer is its maintainer |

- **The document** (`ProjectConfiguration`): `{schema: "aifp.project-configuration", version: 1, exported_at, project, requirements, brand}`. `project` holds `name`, `description`, `mode`, `app_type`, `tech_stack`, `source_stack`, `target_stack`, `ai_mode`, `autonomy` and `settings` (only the known keys: the five of `ProjectSettings` and `readiness`, normalised). `requirements` (at most 5000) holds each unified requirement's `key`, `kind`, `parent` (a key), `title`, `description`, `priority`, `module_key`, `status` and `release_no`; implementation status, evidence and source references are left out (they name this project's documents and code). `brand` holds `app_name`, `tagline`, `theme_key`, `colors`, `highlights` and `logo` (`{media_type, data}` in base64), or is null.
- **Import** creates the project and its budget chain as `POST /projects` does, then the requirements with their keys and parents (`not_implemented`, `created_by: user`) and the brand through the brand service, so the theme, colours, highlights and logo are checked as when a person sets them (an SVG is rebuilt from its drawing; a script is refused). Any refusal answers `422` and nothing is created. Both directions write an audit entry (`project.configuration_export`, `project.configuration_import`).
- **Difference from §2.23:** the configuration is a small document a person is waiting for, so it is served directly rather than as a `project_config` export job.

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
| GET | `/projects/{project_id}/documents/{document_id}/chunks` | proj:viewer | Extracted segments (paginated): `ordinal`, `kind`, `heading_path`, `page_from`, `content`, plus `scan_verdict`, `scan_findings`, `quarantined` and the release fields. Filter: `quarantined` |
| POST | `/projects/{project_id}/documents/{document_id}/chunks/{chunk_id}/release` | proj:maintainer | `{note}`: release a quarantined chunk to agents (09 SC-38). `409` if it is not quarantined |
| POST | `/projects/{project_id}/documents/{document_id}/reprocess` | proj:editor | Re-run ingestion (e.g. after a parser upgrade) → `202` |
| DELETE | `/projects/{project_id}/documents/{document_id}` | proj:editor | Soft delete. Requirements derived from it are flagged `source_removed` on the next analysis |

Per-file rejections inside a multi-file upload don't fail the request. The affected item is returned with `status: "rejected"` and `error` (problem detail).

Implementation notes (P1):
- **Rejected items** have the shape `{"id": null, "filename", "size_bytes", "status": "rejected", "error": <problem>}` and are not stored. Codes: `unsupported_media_type` (unknown type, or extension disagreeing with content), `payload_too_large`, `upload_rejected` with `context.reason` (`polyglot`, `archive_unsafe`, `not_utf8`, `binary_text`, `corrupt`, `empty`), `duplicate_document` with `context.duplicate_of_id`, `quota_exceeded`, `rate_limited`. Whole-request errors stay errors: not multipart → `415`; no file, more than 20 files or an unknown `doc_kind` hint → `422`; body over 500 MiB → `413`.
- **Allowed types** follow 09 SC-24, which is normative: GIF is accepted, and **SVG is not accepted** in v1 even though §1.10 lists it. Each accepted file is stored, its `document.uploaded` event is committed, and an `ingest_document` job is queued in the same per-file transaction.
- **Ingestion (P4 slices 1-4).** Text documents, PDF, DOCX and XLSX are ingested. Images and legacy Office files stay `uploaded` with `metadata.ingestion.reason = needs_extractor`. A file that cannot be extracted is `failed` with `error.code` (`corrupt`, `encrypted`, `too_large`, `extraction_timeout`, `extraction_failed`).
  - `/chunks` pages by ordinal: `cursor` is the last ordinal of the previous page.
  - `/chunks/{chunk_id}/release` records who released the chunk, when and why, writes a `document.released` audit row and emits `document.chunk_released` (`document_id`, `chunk_id`, `ordinal`, `quarantined_chunks`). The chunk's `scan_verdict` stays `critical`.
  - `/reprocess` answers `202 {document_id, status: "uploaded"}` for a document that is `uploaded`, `ingested` or `failed` (`409` while it is being processed). Releases survive for chunks whose content is unchanged.
- **Download** returns `302` to a presigned URL (≤ 5 min) when the object store can sign (S3, R2, MinIO). With the local store (dev/CI) the API streams the file itself. Both force `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, and each download writes a `document.download` audit row.

### 2.8 Sources and repository import [P1 ZIP upload, P5 Git]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/repository` | proj:editor | Connect a Git repository and import it → `202 Source` |
| POST | `/orgs/{org_id}/git/branches` | org:create_project | `{url, token?}` → `{provider, default_branch, branches, truncated}`: a GitHub, GitLab or Bitbucket repository's branches (at most 100, the default first), for the import form (17 E6). The host's REST API is called through the outbound rules with the token, which is used for that request only. `422 git_url_rejected` for a URL that is not allowed, another host, or a repository that cannot be read; `429` past 20 lists a minute per person |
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

**Implementation notes (P4 slice 41).**

- **Served:** `POST /repository/upload`, `GET /sources` and `GET /sources/{source_id}`; `POST /repository` (Git import, P5) and `POST /orgs/{org_id}/git/branches` where the worker clones through the sandbox-runner with egress (`AIFP_SANDBOX_BACKEND=runner`, `AIFP_SANDBOX_EGRESS=true`), and nowhere else.
- **Git import (P5):** `{url, ref?, auth?: {kind: "token_transient", token, username?}}` → `202` with the source (`kind git`, `provider`, `repo_url` normalised, `requested_ref`, `auth_kind`). `422 git_url_rejected` for a non-https URL, credentials in the URL, a query, a non-443 port, an IP literal, a host outside `AIFP_GIT_ALLOWED_HOSTS` (default `github.com`, `gitlab.com`, `bitbucket.org`), a path that names no repository, an invalid ref, or a token where credential sealing is not configured. The token is sealed for the worker (only it holds the private key) into the import job and deleted from the job once used: it is never stored on the source, in an audit record or in a log. The worker resolves the host and refuses private or reserved addresses, then clones in a one-off `import` sandbox through the egress proxy's git port: shallow (`AIFP_GIT_CLONE_DEPTH`, 50), `AIFP_GIT_CLONE_TIMEOUT_S` (600 s), stopped beyond `AIFP_GIT_MAX_REPO_MB` (2,048), no hooks, redirects, submodules, LFS or system config; the token reaches git through a one-shot `GIT_ASKPASS` helper reading a file in the sandbox's tmpfs, from stdin. The clone without `.git/`, `.ai-factory/` and symbolic links (counted as skipped; SC-30 keeps links as git objects, this import does not yet) becomes the baseline; `resolved_commit_sha` is the upstream commit. A missing repository or a token that cannot read it ends `rejected` ("The repository was not found, or it is private and the token cannot read it"), a missing branch `rejected`, a timeout or proxy failure `failed`.
- **Upload:** one ZIP as the multipart part `file`, at most `AIFP_ARCHIVE_MAX_MB`. It needs `project:manage_sources`. `202` returns the source as `importing` with a `Location` header. `409 conflict` when the project already has a source that is importing or imported, any run, or a checkpoint; `413` beyond the size limit; `422 upload_rejected` for anything that fails the archive checks of §1.10 or is not a ZIP.
- **Import (worker job `source_import`):** the archive is unpacked into the project's empty repository, committed as `Import sources`, tagged `aif/baseline` and recorded as version 1 of kind `baseline`, which becomes the project's current version. A single top-level folder is unwrapped. The archive's `.git/` and `.ai-factory/` are left out, and files the repository's own `.gitignore` excludes are not committed. The unpacked size is counted while writing. The code index is queued.
- **Source body:** `id`, `kind`, `provider`, `repo_url`, `requested_ref`, `resolved_commit_sha`, `auth_kind`, `size_bytes`, `file_count`, `status` (`importing`, `imported`, `failed`, `rejected`), `error` (`{message}`), `baseline_version_id`, `imported_at`, `created_by`, `created_at`.
- **Events:** `project.source_importing`, `project.source_imported` (`files`, `skipped`), `project.source_import_failed`.
- **Secret scan (slice 42):** the baseline is scanned with the export's credential rules. The source's `secret_scan` (also in the baseline version's `stats.secret_scan`) has `scanner`, `files_scanned`, `findings_count`, `findings` (`{path, rules}`, at most 200), `secret_files` (files that are secrets by name, such as `.env`) and `not_scanned_count`: paths and rule names, never values. Findings do not stop the import; `project.source_imported` carries `secret_findings` and `secret_files` counts. An export of the same files is still blocked (§2.23).
- **Not done on import:** no dependency or licence check of the imported code.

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

**Implementation notes (P3 slice 4).**
- **Implemented:** `POST /plan` and `POST /execute`, both `202 Run` with `project:start_run` (editors and maintainers).
- **Idempotency.** `Idempotency-Key` is optional; a repeated key returns the same run.
- **`/plan`.** Body `{prompt?, document_ids?}`. It creates a `plan` run; the planner stores a validated graph and the run completes.
- **`/execute`.** Body `{plan_run_id?, prompt?, document_ids?}`. It creates a `build` run:
  - with `plan_run_id`, from that completed plan run (re-validated and inserted at once);
  - with a prompt or documents, end to end, with the planner as its first step;
  - with neither, from the latest completed plan run, else `422` (`loc ["body","prompt"]`, type `missing_plan_or_prompt`).
  - A run that has no completed plan is `409 invalid_state_transition`.
- **`/analyze` (P4 slice 10).** Body `{prompt?, document_ids?, include_repository?}`, `project:start_run`, `202 Run` with `kind: "analyze"`.
  - Without a prompt and without a usable document it is `422` (`loc ["body","prompt"]`, type `missing_input`).
  - `include_repository: true` (P5) reads the project's current commit into the AppModel (15 §6) with the static Laravel and ASP.NET Core extractors and stores it as the run's `source_analysis` report (§2.24); documents and a prompt are then optional. Without an imported source it is `422` (`loc ["body","include_repository"]`, type `missing_input`). The outcome is `summary.analysis.repository`: `{status: completed|unsupported|failed, stack, source_stack, commit, files, detected, coverage, modules, artifact_id}` or a `problem`; a stack without an extractor ends the run `failed` when nothing else was analysed. Since P5 slice 5 the summary also has `introspection`: `{status: "checked", tool, routes, covered, missing, static_only, complete}` (counts) when the framework's own route listing ran in the source's sandbox, else `{status: "not_checked", reason}`; the report body holds the lists (`missing[{method, path, action, name}]`, `static_only[{endpoint_id, method, path}]`). Since P6 UI slice 2 the summary has `screenshots: {status: taken|not_taken, taken}` and the report body `screenshots: {status, reason?, pages[{key, path, status, title, error, console_errors, artifact_id}]}`: the source's pages a browser can open as they are (a screen whose endpoint is a GET without path parameters), photographed while the source runs. `GET /projects/{project_id}/screenshots/ta_<artifact_id>` (`project:view`) returns one as `image/png`; anything but a stored screenshot of that project is `404`. Since P5 slice 13 the summary has `reports: {<type>: <artifact id>}` for the analysis reports of 15 §15 that need no model (`feature_inventory`, `api_inventory`, `db_inventory`, `dependency_inventory`, `architecture_report`, `security_report`, `tech_debt_report`, `code_quality_report`), each a report of its type (§2.24) whose content is `{report_type, summary, not_checked[{what, why}], ...sections}`; the extractors also read Express, Flask and Spring Boot sources.
  - The run stores the prompt as a document, ingests the selected documents (all when `document_ids` is null), extracts and unifies requirements, and completes. The project is `analyzing` meanwhile.
  - The outcome is `summary.analysis`: `{status, documents, analysed, prompt_document_id, created, linked, failures: [{document_id, error}], unify, requirements, open_conflicts, ambiguities, problems}`. The event `run.analysis_ready` carries `status`, `requirements`, `open_conflicts` and `ambiguities`.
  - It fails (`failure_reason: internal_error`, `summary.analysis.problems`) only when nothing could be analysed.
- **Not yet:** `/plan` and `/execute` storing their prompt as a project document; it stays in the run's `params`. (`options` and `budget_usd` arrived in P3 slice 17, below.)
- **Options and run budget (P3 slice 17).** `/execute` takes `options` and `budget_usd`; both are kept in the run's `params`.
  - `options.skip_plan_approval` skips the plan approval that applies by default (feature, modernize and migrate, 08 §A12). When the project or organization settings set `require_plan_approval: true`, it is `409 approval_required`.
  - `options.max_parallel_tasks` (1–16) caps the run's running tasks, below the project limit of 4 (08 §A6.2).
  - `budget_usd` (> 0) creates a run-level budget under the project's, with the project's policy (07 §7.1). It must not exceed what the project has left, else `422` (`loc ["body","budget_usd"]`, type `exceeds_project_budget`).
  - Its exhaustion is handled at run scope like the project's: a `budget_overrun` approval names the run budget, and approving raises it (07 §7.6b).
  - Every Run carries `budget`: `{limit_usd, spent_usd, inherits_from}`. `limit_usd` is the run's cap, or `null` with `inherits_from: "project"`; `spent_usd` is the run's settled spend.
- **Errors.**
  - `409 run_already_active` while another run is active.
  - `402 budget_exhausted` (since P3 slice 14) when the organization or project budget is used up with no approval path: policy `stop`, or the organization's budget. A used-up project budget whose policy asks for approval lets the run start; it then waits on a `budget_overrun` approval (07 §7.6b).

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

**Implementation notes (P3 slice 1).**
- **Implemented:** `GET /runs` (filters `kind`, `status`; newest first; `limit` ≤ 100), `GET /runs/{id}`, `GET /runs/{id}/plan`, `POST …/cancel`, `…/pause` (`{"mode": "soft"|"now"}`), `…/resume`, `GET /tasks` (filters `run_id`, `status`, `role`), `GET /tasks/{id}` and `POST /tasks/{id}/retry`.
- **Not yet:** `/timeline`, task `diff`, `artifacts` and `skip` (they arrived in P3 slice 16, below). Runs are started by the planner slice (E3.10).
- **Responses.**
  - Control endpoints return `202` with the current resource. The orchestrator applies the request on its next tick.
  - Plan edges are `{from, to, kind}`, plan nodes come in plan order, and `checkpoints`/`notes` come from the validated plan.
  - Task detail lists `depends_on` task ids; `attempts` stays empty until agent executions exist.
- **Retry.** It is only allowed from `failed`/`blocked` while the run is not terminal. It grants one more attempt when none are left (at most 10), clears the stagnation fingerprint, stores `note` in the task spec (`retry_note`) and reopens dependents that were blocked by this task. Since P3 slice 24 it also gives the task at least 45 minutes beyond the time it used, so a task that failed with `task_timeout` (08 §A9) can run again.
- **Resume.** It is allowed from `paused` and `budget_exhausted`; resuming a `failed` run comes later.
  - Resuming a `budget_exhausted` run while a budget it spends from is still used up is `402 budget_exhausted` (P3 slice 14): raise the budget first.
  - Resuming a run that has made its model calls is `409 invalid_state_transition` (P3 slice 15): raise the project's `max_llm_calls_per_run` first (07 §7.7a).
  - Resuming a run paused at a role's tokens is `409 invalid_state_transition` (P3 slice 24) until `max_tokens_per_agent_role.<role>` is at least the `needed_tokens` in `summary.paused_limit` (07 §7.7b).
- **Run fields** (P3 slice 15): `paused_reason` (`user`, `budget`, `call_limit`, `role_token_limit` since slice 24, or `null`) and `llm_calls`, the model calls made for the run so far. A run paused at a limit says which in `summary.paused_limit`: `{"reason": "call_limit"}`, or `{"reason": "role_token_limit", "role", "limit_tokens", "needed_tokens"}`. A resume removes it.

**Implementation notes (P3 slice 16).**
- **Timeline.** `GET /runs/{run_id}/timeline` lists the run's events oldest first, without `log.*`.
  - Filters: `task_id`, and `type` as a prefix (`task.`, `approval.requested`).
  - Pages: `limit` ≤ 500 (default 100), then `next_cursor`.
  - Items carry the SSE envelope's fields (§3.2) and the event `id`.
- **Task diff.** `GET /tasks/{task_id}/diff` (`project:view_code`) serves the landed attempt's own changes, from attempt base to attempt commit, as stored when the attempt landed (08 §A14).
  - Formats: `format=structured` (default) gives `stats` and `files` with hunks in the §2.15 shape; `format=unified` gives `patch`. `path` keeps one file.
  - The response also carries `source` (`landed_attempt`, or `none` before anything landed), `agent_execution_id`, `base_commit`, `attempt_commit` and `merged_commit`.
  - The stored diff is at most 64 KiB; beyond that `truncated` is true.
  - **Not yet:** the live worktree diff of a running attempt. The api has no access to the workspaces (12 §3); it arrives with the §2.15 file endpoints.
- **Artifacts.**
  - `GET /tasks/{task_id}/artifacts` lists them newest first, without content (`type` filter, `limit` ≤ 200). Each has its `sha256` (hex) and `stored` (`inline`/`object`).
  - `GET …/artifacts/{artifact_id}` returns one with `content` when stored inline. Otherwise it answers `302` to a 5-minute download URL, or streams from a local store, as an attachment with `nosniff`. An artifact of another task is `404`.
- **Skip.** `POST /tasks/{task_id}/skip` takes `{force?, reason?}` and needs `project:skip_task` (maintainers, 09). It answers `200` with the task detail.
  - Allowed from `pending`, `ready`, `retrying`, `waiting`, `failed` and `blocked` while the run is not terminal. A running task is `409`.
  - A mandatory task without `force` and a reason is `422` (`loc ["body","force"]`, type `force_required`).
  - Dependents blocked by the task reopen, and its open questions and pending task approvals are cancelled. The skip is kept in the task's `result.skipped` and audited as `task.skip`.
  - Requirement-coverage impact arrives with the P4 requirements.
- **Errors.** `409 invalid_state_transition` for a disallowed control action; `409 run_already_active` from run creation.
- **Permissions.** Reads need `project:view`. Control actions need `project:control_run` (editor or maintainer).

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

Implementation notes (P4 slice 20):
- **Served:** every route above except `/playbook`.
- **`GET /agents`** answers `{run_id, items}` (no cursor: at most one row per role). Rows add `name`, `tokens.cache_write`, `tasks_total` and `tasks_completed`. The current task is the one being worked on, else one that needs attention (`blocked`, `failed`), else the next to start, else the last finished; `blocked` shows as `failed`, `ready` as `pending`, `skipped` as `cancelled`.
- **Attempts** are newest first. Items are `{id, run_id, task_id, task_key, task_title, role, execution_no, attempt_no, attempt_kind, status, error_class, model, provider, tier, effort, escalated, tool_turns, tool_calls, usage, started_at, completed_at, error}`; the detail adds `continues_agent_execution_id`, `definition_version`, `manifest_version`, `route_decision`, `context_manifest`, `output` and `attempt_commit`.
- **Messages** are `{seq, type, tool_name, tool_call_id, content, content_tokens, is_error, duration_ms, created_at}` with `type` as stored (`system`, `user`, `assistant`, `tool_call`, `tool_result`, `report`, `request_change`, `human_question`, `note`). Contents are inline: each is stored after redaction and bounded to 64 KiB (a longer one is `{truncated, sha256, head}`), so there is no `content_url`.
- **Permissions:** the monitor and attempts need `project:view`, the transcript `project:view_code`, the calls `project:view_costs`.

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

**Implementation notes (P3 slice 13).**
- **Implemented:** all six endpoints.
- **Lists.**
  - `GET /approvals` filters `status`, `kind` and `run_id`; `GET /questions` filters `status` and `run_id`.
  - Pending or open items come first, then newest; `limit` ≤ 200.
  - Questions carry `task_key`, `options`, `default_option`, `impact`, `blocking_requirements` and `answer {option_id, text, by_default}`.
- **Approval.** Approve takes `{note?, payload_sha256?}`, where `payload_sha256` is the hex hash from the approval as displayed. A different hash is `409 invalid_state_transition`, as is deciding an approval that is no longer pending.
- **Which approvals can be decided.** `plan` and, since P3 slice 14, `budget_overrun` approvals. Deciding another kind is `409` until the feature that raises it.
- **Re-plan** (P3 slice 18, 04 §10.5).
  - A `plan` approval with `details.replan = true` holds a triage re-plan. Its details are `round`, `plan_version`, `summary`, `diagnosis`, `diff {add, modify, remove}` and `report`.
  - Approve applies it, or is `409` when the diff no longer fits the run.
  - Reject lets the run continue without it.
- **Budget overrun** (07 §7.6b).
  - `details`: `scope`, `scope_id`, `budget_id`, `policy`, `limit_usd`, `spent_usd`, `reserved_usd`, `run_spent_usd`, `tasks {completed, remaining}`, `estimate_to_completion_usd` (or `null`) and `suggested_increase_usd`.
  - Approve requires `increase_usd` (≥ 0, decimal; `0` when the limit was already raised with `PUT /budget`). It raises that budget's limit, audited as `budget.update`.
  - The raised limit must be above the spend, else `422` (`loc ["body","increase_usd"]`, type `invalid_increase`). A missing `increase_usd`, or one sent for another kind, is the same `422`.
  - Reject leaves the run `budget_exhausted`.
- **Impact** (P6 slice 7, 15 §17): the `plan` approval of a modernize or feature run has `details.impact`. It is `{available, index_commit, index_ready, existing_total, existing, new_places, dependents_total, dependents, tests_total, tests, database, sensitive, risk {level, factors}, by_task}`, read from the project's code index, or `{available: false, reason}` when the code is not indexed yet. Lists hold at most 100 paths.
- **Equivalence evidence** (P7 slice 3, 15 §5.8): the `plan` approval of a migration has `details.equivalence = {origin, cases, recording}`. `origin` is `static`, `recorded` or `mixed`; `recording` is `{status: "recorded", recorded, unanswered[], disagreed[{case_id, statement, static_status, recorded_status}], snapshot_id}` or `{status: "not_recorded", reason}`. The Inbox asks the approver to accept unproven runtime equivalence only when nothing was recorded (15 §13).
- **Answer.** `{option_id?, text?}`. An unknown option or an empty answer is `422`; a question that is no longer open is `409`. It needs `project:control_run`.
- **Responses** are `200` with the updated approval or question.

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

Implementation notes (P4 slice 5):
- **Served:** the four `/requirements` routes and, since slice 6, `/spec` and `/traceability`; since slice 11, `/architecture`, `/architecture/versions` and `/modules`.
- **Architecture (slice 11).**
  - `GET /architecture` answers `{id, version, status, summary, stack, components, data_model, decisions, markdown, created_at, approved_at}`, or `404` until an architect task has completed. `markdown` is rendered inline; there is no separate document URL yet.
  - `components` holds the modules (`type: "module"`, with `key`, `name`, `responsibility`, `requirements`, `depends_on`, `backend_paths`, `frontend_paths`) and the integrations (`type: "integration"`). `decisions` holds entries of type `nfr`, `adr`, `auth` and `api_contract`.
  - `GET /architecture/versions` answers `{items}` newest first, without the large fields.
  - `GET /modules` answers `{items}` for the current architecture: `module_key`, `name`, `kind`, `description`, `paths`, `depends_on`, `owner_role`, `status` and the `requirements` keys assigned to the module.
  - A version is `approved` when the architect's task completes; the previous one becomes `superseded`. The event is `architecture.recorded` (`architecture_id`, `version`, `modules`).
- **`POST /requirements/extract`** (since slice 7, `project:start_run`): body `{document_ids?, force?}`. It queues the requirements analyst for the project's ingested documents that have readable, non-quarantined text (or only the given ones) and answers `202 {queued: [document_id], skipped: [document_id]}`. Documents already extracted are skipped unless `force`. Each document's result is on the document: `metadata.requirements = {status: extracted|failed|skipped, created, linked, batches, model, cost_usd}`. `/analyze` will wrap this in a run later (§2.9).
- **`POST /requirements/unify`** (since slice 9, `project:manage_sources`): no body and no model call. It merges duplicate requirements, groups contradicting ones and resolves a conflict that has a single winner by document precedence (14 §6.1 steps 5, 7, 8), then answers `200 {compared, duplicates, superseded, conflict_groups, borderline}`. `conflict_groups` counts the groups still waiting for a person. The same pass is queued as the `unify_requirements` job after an extraction that added requirements. It emits `requirements.unified` with the same counts and the affected keys when it changed something.
- **`/spec`:** `markdown` groups the requirements by kind, with children under their parents; rejected, duplicate and superseded requirements are left out. `version` is the sum of the requirements' versions, so it grows with every addition and edit. `conflicts` lists each open conflict group, `ambiguities` the requirements with notes, `sources` the documents requirements were derived from.
- **`/traceability`:** `rows` carry `sources`, `tasks`, `files`, `endpoints`, `tests` and `gates` per requirement. `totals` count requirements with an implementation link (task or file), with a verification link (test or gate), and with `impl_status = implemented`. `?format=csv` downloads the same rows; cells that start with `=`, `+`, `-` or `@` are prefixed with `'` (spreadsheet formula injection).
- **Keys:** `REQ-0001` (functional, non-functional, constraint), `US-0001` (user story), `AC-0003.2` (the second criterion of `US-0003` or `REQ-0003`; `AC-0001` without a parent). A criterion cannot have children (`422`).
- **List:** ordered by key; `cursor` is the last key of the previous page. `kind`, `req_status`, `impl_status` and `priority` may repeat.
- **Detail:** the requirement with `children` and `links` (`relation`, `target_kind`, `target_id` or `target_ref`, `confidence`, `created_by`).
- **PATCH:** `req_status` accepts only `confirmed` and `rejected`. `conflict_resolution.keep_id` must be the edited requirement (`422` otherwise; `409` when it is in no conflict): it becomes `confirmed` and the others of its group `rejected`. An edit that changes nothing keeps the version. Unknown fields, `impl_status` included, are `422`.
- **Events:** `requirement.created` (`requirement_id`, `req_key`, `kind`) and `requirement.updated` (`requirement_id`, `req_key`, `changed`, `rejected`). Edits are audited as `requirement.create` and `requirement.update`.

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
Implementation notes (P4 slice 27):
- **Served** (`AIFP_API_WORKSPACE_ACCESS`): every route above. In local development and CI the api reads the workspaces itself. In staging and production it hands each read to a worker (slice 34): the response is the same, the read runs in the worker's express slots and is started by a notification (slice 35), `/files/raw` is limited to 8 MiB (`413` beyond), and a read no worker answers in 20 seconds is `503`. With `none` the routes are absent from the OpenAPI document.
- **Refs:** `head`, `baseline`, `v<version_no>`, `run:<run_no>` and a 40-hex SHA. `task:<task_id>` is not resolved yet. A project without a repository answers `404`. `empty` (no files at all, slice 36) is accepted only as what is compared with: `from` of `/files/diff` and `base` of `/files/status`; everywhere else it is `404`. `/files/status` without `base` and without an earlier checkpoint compares with nothing and returns `base_ref: null`.
- **Tree** entries are `{path, type, size, language}`; the `flags` come from `/files/status`, which answers `{ref, commit_sha, base_ref, base_commit_sha, items: [{path, status}], truncated}`. Without `base` it compares with the checkpoint before the latest one, or with an empty tree when there is none.
- **Content** is `{path, ref, commit_sha, blob_sha, size, language, binary, content, truncated}`; a binary file has `content: null`. There is no `download_url`: use `/files/raw`.
- **Search** supports `mode=text` (fixed string, case-insensitive) and `mode=path`; items are `{path, line, preview}`.
- **Diff** adds `format` and `patch` (for `format=unified`); `context` is not supported.
- **Commits** are `{sha, message, author_kind, author_name, task_id, agent_execution_id, created_at}`, with `author_kind` one of `agent`, `platform`, `user`. There are no per-commit stats or `run_id`.
- **Paths** must be repository-relative without `.`, `..` or `.git` segments, else `422`.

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

**Implementation notes (P4 slice 37).**

- **Served:** `GET /versions`, `GET /versions/{version_id}` and `GET /versions/compare`; since P9 slice 1 also `POST /versions` and `POST /versions/{version_id}/restore` (below).
- **Version body:** `id`, `version_no`, `kind`, `label`, `description`, `git_ref`, `commit_sha`, `run_id`, `run_no`, `parent_version_id`, `is_current` (the checkpoint the project points at, which an export without `version_id` takes), `stats`, `gate_summary`, `created_by`, `created_at`. `GET /versions` returns `{items}` with up to `limit` (default 100, at most 200) checkpoints.
- **Compare:** `from` and `to` are both required; each is a version id or a ref of §2.15 (`empty` only as `from`). The body is `{from, to, stats: {files_changed, insertions, deletions}, files: [{path, status, additions, deletions}], truncated}`; a binary file has null line counts. It needs `project:view_code` and is served where the file endpoints are (`AIFP_API_WORKSPACE_ACCESS`).

**Redelivery (P8 slice 7).** A version recorded by a checkpoint or restore job carries `stats.job_id`, the job that made it. A job delivered again after a lost worker does nothing twice (08 §A14).

**Implementation notes (P9 slice 10: memory in compare).** The compare body adds `memory`: `{added, removed, changed, unchanged, changes: [{kind, scope_key, status: added|removed|changed, before, after}], truncated}`, each side `{id, version, content, content_truncated}` or null, in key order. Entries are compared by content, so an entry a restore wrote again with the same text is unchanged. Each side's text is cut at 4,000 characters and the list at 200 changes; the counts are always complete. A side's memory is known for `v<n>` (the snapshot the checkpoint kept), `head` (the memory now, which during a run may already hold what the run has learned) and `empty` (none). For any other ref (`baseline`, `run:<n>`, a commit) `memory` is null: unknown, not empty.

**Implementation notes (P9 slice 1).**

- **Checkpoint:** `POST /versions` takes `{label (1–120), description (≤ 2000, optional)}` and needs `project:edit_code` (editors and maintainers). **Restore** needs `project:restore` (maintainers). Both answer `202 {status: "queued", restoring_version_no}` (`null` for a checkpoint), `409 run_already_active` while a run of the project is active, and a restore `404` for an unknown version and `409` while another restore of the project is queued. The request is in the audit log (`project.checkpoint_request`, `project.restore_request`).
- **The worker does the git work** (the repository is the worker's, 12 §3), under the project row lock that `create_run` also takes, checking again for an active run. A checkpoint tags `main` `aif/cp/manual/<version_no>` and records a `manual` version whose parent is the current one. A restore first tags `main` `aif/cp/pre-restore/<version_no>` (a `pre_restore` version labelled `before restoring v<n>`), then adds a commit on `main` whose tree is the version's, authored by the person's display name with the message `Restore v<n>`, and records it as a `manual` version labelled `restored from v<n>`. That version becomes the project's current one (what exports and the scorecard take); its parent is the version restored, whose gate summary it keeps, and `stats` names the restored and the `pre_restore` versions. The code index is queued for the new `main`.
- **Results** arrive as `project.checkpoint_created` for each version recorded, or as `project.checkpoint_failed` (`action`, `version_id`, `reason`) when the worker cannot carry it out (a run started in between, the project deleted, git failing on the last attempt).
- **Memory (since P9 slice 8, FR-MEM-05):** the restore brings the project's memory back with the files: each entry of the version's `memory_snapshot` whose current version differs gets a new version with the snapshot's content, entries added since are retired, and `stats.memory` of the restored version counts them (`restored`, `retired`, `unchanged`). Memory history is appended to, never rewritten.
- **Not yet:** memory differences in `compare`; the compare and restore screens (E9.4 UI).

### 2.17 Features, modernization, migration [P6]

All return `202 Run`, require `proj:editor` and `Idempotency-Key`, and share the §2.9 errors. Each starts with an analysis/impact phase and pauses for plan approval when `autonomy = supervised`.

Implementation notes (P4 slice 25):
- **Served:** `POST /features`; `POST /migrate`, `GET /migrations`, `GET /migrations/{migration_job_id}` and `GET /migrations/{migration_job_id}/app-model` (P6 slice 2); `GET /migrations/{migration_job_id}/golden-cases` (P6 slice 3); `GET /migrations/{migration_job_id}/report` and `GET /migrations/{migration_job_id}/reports/{report_id}` (P6 slice 4); `POST /modernize` (P6 slice 5). `GET /migration/support-matrix` is not served yet.
- **Body:** `description` (required), `document_ids`, `constraints` (up to 20), `regression.suites` (`unit`, `api`, `integration`; default `["unit"]`), `regression.require_baseline_pass` (17 §5.2). When it is unset it follows the project: true for an `extend` project, false otherwise. With a baseline, the run records the untouched code's gates and tests before planning, exactly as a modernize run does. Its plan's test gates run as `regression_tests`, the final checkpoint runs the gates the untouched code passed plus `regression_tests`, and the plan approval carries `details.feature: {constraints, baseline, stories}`. An extend feature of two layers or more is planned in sprints (each task's `sprint`, a `sprint-<n>` checkpoint after each sprint but the last), named in `details.sprint_names` (`{"1": "Data and APIs", ...}`); one that builds screens gets a `design-review` task (17 E6). (Until E1 of 17, `true` answered `422`.) `external_item_ids` (at most 20, E5 of 17) names items pulled from the project's bound project-management tool (§2.17b): each must be pulled into the binding and not held, else `422`. They are stored as `params.external_items`, their requirements are the run's stories, and their status follows the run.
- **Precondition:** the project has a checkpoint: a validated build or an imported repository. Otherwise `409 invalid_state_transition` ("import its repository or ZIP first" on an extend project).
- **Run parameters:** `{prompt, document_ids, constraints, regression: {suites, baseline?}, base_version_id}`; `baseline: true` only when the run records one.
- **Plan:** the planner's graph must contain an `impact_analysis` task that every implementation task depends on (rule V10). The final checkpoint's gates always include the regression suites.
- **Migrate (P6 slice 2):** the project needs an imported source (else `409`). The target is FastAPI + React + PostgreSQL; `strategy` must be `complete`, `preservation` `strict` or `contract`, `data_migration` `none` or `schema_only`, `scope` `"all"`: anything else is `422` with type `unsupported` and the field. The response is the run with `migration_job_id`. Planning reads the source into the AppModel, maps it (stage 3 must leave nothing unclassified, else the run fails with the unmapped elements), writes a confirmed requirement per element, moves the application to `source/` on the run branch with the migration's documents under `docs/migration/`, and plans the migration; the plan always waits for approval. A job: `id`, `run_id`, `run_no`, `run_status`, `source_stack` (`backend`, as read), `target_stack`, `strategy`, `preservation`, `data_migration`, `stage`, `mapping_summary`, `modules_total`, `modules_done`, `app_model_report_id` (`ta_…`, a `source_analysis` report), `equivalence_summary` (P6 slice 3: `golden` with the cases planned, then the latest `equivalence` result: `status`, `reason`, `cases_total`, `equal`, `different`, `unverified`, `critical_total`, `critical_equal`, `runtime_cases`, `by_kind`), `error` (`problems` when planning failed), `created_at`, `completed_at` (set when the run completed). `stage` follows the run: `planning` until a task starts, then `scaffold`, `db_conversion`, `module_migration`, `test_generation`, `reports`, `equivalence` (final checkpoint), `fix_loop` (its debugging), `done`; `modules_done` counts the completed module migrations.
- **Modernize (P6 slice 5):** body `{operations (1 to 13 values of the allowlist), scope_paths (up to 20 relative path patterns, no `..`), options: {framework_upgrade: {target}, dependency_upgrade: {allow_major}, improve_testing: {target_line_coverage_pct}}, notes (up to 20 000 characters), document_ids}`; `409` when the project has no code (no checkpoint: import a repository or build it first). The run's request (`params.prompt`) names the operations, then the notes. Before planning, the run records the untouched code's baseline: its gates under the checkpoint `baseline` (`GET /gates`) and its tests as baseline test runs (`GET /tests`, `is_baseline: true`); code the platform cannot build or test fails planning with the reason. The final checkpoint runs what the untouched code passed plus `regression_tests` (every test that passed still passes, none removed, new tests pass); the plan approval's `details.modernize` is `{operations, scope_paths, baseline}`.

| Method | Path | Run `kind` | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/features` | `feature` | Add a feature to the existing codebase with impact analysis and regression validation |
| POST | `/projects/{project_id}/modernize` | `modernize` | Selected modernization operations |
| POST | `/projects/{project_id}/migrate` | `migrate` | Stack migration; also creates a `migration_jobs` row. Since P6 UI slice 1 the body takes `ui: {mode: "same"} \| {mode: "modernize", layout}` (`422 invalid_value` for an unknown layout, or `preservation: rewrite_ui` without one); modernize stores `preservation = rewrite_ui`. The job (`GET …/migrations`) returns `ui`. `GET /migration/ui-layouts` (any signed-in user) lists `{id, name, summary}` |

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
| GET | `/projects/{project_id}/migrations/{migration_job_id}/golden-cases` | proj:viewer | The golden cases (15 §5.8) with the latest replay's verdict per case: `{summary, replay: {status, reason, commit_sha, checked_at} \| null, items: [{case_id, endpoint_id, kind, class, origin, module, statement, request, expected, source_refs, verdict: {equal, status, difference} \| null}]}`; since P7 slice 3 `origin` is `static` or `recorded`, a recorded case also carries `snapshot_id` and `static_expected`, and `summary` has `by_origin` and `recording`; `409` before the migration planned them |
| GET | `/projects/{project_id}/migrations/{migration_job_id}/report` | proj:viewer | The migration report (15 §12) built from what the run recorded: `{kind: progress \| final, generated_at, body (sections 1-12), markdown, stored: [{id, kind, format, created_at}]}` |
| GET | `/projects/{project_id}/migrations/{migration_job_id}/reports/{report_id}` | proj:viewer | A stored report snapshot (`migration_reports`) as a file: `text/markdown` or `application/json`, `Content-Disposition: attachment`. The final report is stored once when the run completes |
| GET | `/migration/support-matrix` | user | Supported source → target pairs with release status |

### 2.17a Application knowledge base [17 E2]

The knowledge base of the code of the project's current version ([17 §4](17_EXTEND_EXISTING_APPLICATION.md#4-application-input-and-analysis)): nine Markdown documents built by the worker job `knowledge_build` once per commit and generator version. The builder calls no model and executes nothing, and it stores the documents in the object store (`knowledge/v<N>/<commit>.json`). Both endpoints need `project:view_code`.

| Method | Path | Description |
|---|---|---|
| GET | `/projects/{project_id}/knowledge` | `{status: ready | pending | failed | unavailable, reason, retry_at, commit_sha,\| pending \| unavailable, reason, commit_sha, version_no, generated_at, documents: [{name, title, bytes}], summary}`. `pending` queues the build (deduplicated); `failed` when the last build ran out of deliveries, with `reason` and `retry_at` (nothing is queued until then, so a polling page does not rebuild a failing build forever); `unavailable` before the project has code. `summary`: `stack`, `languages`, `kind`, `files`, `modules`, `endpoints`, `tables`, `components`, `tokens`, `databases`, `services`, `detailed_model`; since E3 also `workflows`, `frontend_calls`, `changes` (`{kind: {added, removed}}` against the previous version's knowledge base, or null) and `changes_since` (that version's commit) |
| GET | `/projects/{project_id}/knowledge/{name}` | One document as `text/markdown`. `name` is one of `PROJECT_OVERVIEW.md`, `BUSINESS_LOGIC.md`, `SYSTEM_ARCHITECTURE.md`, `FRONTEND_COMPONENTS.md`, `API_DOCUMENTATION.md`, `DATABASE_SCHEMA.md`, `DESIGN_SYSTEM.md`, `MODULE_DEPENDENCIES.md`, `DEVELOPMENT_GUIDELINES.md` (else `404`); `409` while the build is pending or failed, or the project has no code |

An extend project's feature run also builds or reuses the knowledge base before planning. It commits the documents to `.ai-factory/knowledge/` on the run branch and records `run.summary.knowledge` (`{status, commit, version, documents, summary, branch_commit}`), with the event `run.knowledge_ready`.

After planning (E3), the run records how the plan fits into the application, and its plan approval carries the same object as `details.fit`. It holds `modules` (`[{module, paths}]` changed), `new_places`, the `endpoints`, `tables` and `workflows` the request and tasks talk about, `roles`, and `reuse` (`[{name, path, used_by, props, why}]`, only when the plan builds screens or names matching components). It also holds `navigation` (`[{name, path, kind: layout | routes}]`), `risks` and `builds_screens`. When an extend project's final checkpoint records a new current version, that commit's knowledge base is queued.

Feature delivery (E4, [17 §5.3–5.4](17_EXTEND_EXISTING_APPLICATION.md#53-extend-rules-the-planners-brief)):

- **Stories:** before planning, an extend feature run's request is kept as a project document (`prompt-<n>.md`). The requirements analyst then extracts it into the project's requirements (§2.6). `run.summary.stories` is `{status: ready | failed | unavailable, reason?, document_id, items: [{key, kind, title, priority, criteria: [{key, title}]}]}`, and `details.feature.stories` carries the items.
- **Gate `extend_rules`:** the last gate of an extend feature run's final checkpoint. It checks the run's change against the baseline commit and runs no command, so it carries no evidence, like `code_review`. `metrics` holds `changed_files`, `migrations_edited`, `new_ui_libraries`, `major_upgrades`, `removed_endpoints` and `hardcoded_colours`. The change report (§2.24) adds `extend_rules`, `remaining` (`[{task, title, status}]`), `push` and `extend` to its body.

| Method | Path | Description |
|---|---|---|
| POST | `/projects/{project_id}/runs/{run_id}/push` | `project:approve_deployment`. Push a completed feature run's result to a new branch of the Git repository the project was imported from. Body `{branch?, username?, token, include_context?, onto?}`: `branch` defaults to `ai-factory/feature-<run_no>`; `token` must be able to write and is sealed into the job, never stored elsewhere (09 SC-31); `include_context` also pushes `.ai-factory/`; `onto` (`imported`, the default, or `latest`, E10) is the commit the branch starts from: the latest commit of the imported branch, with the change applied three-way. `202` with the push status. `409` when the project was not imported from Git, the run is not a completed feature run, or a push of it is under way; `422` for a missing token or an invalid branch, or when credential sealing is not configured |
| GET | `/projects/{project_id}/runs/{run_id}/push` | `project:view`. `{status: none \| queued \| pushing \| pushed \| failed, branch, repository, commit, compare_url, error, include_context, requested_at, finished_at}` (`run.summary.push`). `compare_url` opens a pull or merge request on GitHub, GitLab or Bitbucket; `404` for an unknown run |

The `source_push` job (queue `ingestion`) applies the diff from the platform's baseline commit to the run's final checkpoint onto the imported upstream commit, in an import sandbox, as one commit on the new branch. An existing branch is refused (`failed`: "a branch of that name already exists"), and nothing is force-pushed. The token is deleted from the job once used. A run built from items of the project's tool then queues `integration_status` with the event `pushed`, which comments the branch and the pull request's link on each item (E10). The event `project.source_pushed` carries `run_id`, `status`, `branch`, `commit` and `error`; the audit entry `source.push` carries the repository and branch only.

### 2.17b Project-management integrations [17 E5]

Jira Cloud, Azure DevOps, Linear, Trello and GitHub Projects ([17 §6](17_EXTEND_EXISTING_APPLICATION.md#6-project-management-integrations-e5)). The api validates input, seals tokens and queues worker jobs; only the worker calls a provider.

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/orgs/{org_id}/integrations` | org:view | `{items: [Connection]}`. A Connection is `{id, provider, name, base_url, username, status: checking \| connected \| failed, error, account, resources: [{id, name, key, kind}], token_fingerprint, created_by, created_at, checked_at}`; the token is never returned |
| POST | `/orgs/{org_id}/integrations` | org:manage_settings | `{provider: jira \| jira_dc \| azure_devops \| linear \| trello \| github_projects, name?, base_url?, username?, token}` (`jira_dc`, E11: Jira Data Center's base URL and a personal access token; a private address only with `AIFP_ALLOW_PRIVATE_INTEGRATION_URLS`) → `201` Connection, `status: checking`. `base_url` is required for Jira (the site) and Azure DevOps (the organization); `username` for Jira (the account e-mail) and Trello (the API key). The token is sealed (purpose `integration_token`), and `integration_check` is queued |
| POST | `/orgs/{org_id}/integrations/{connection_id}/check` | org:manage_settings | Check again and refresh the resources |
| DELETE | `/orgs/{org_id}/integrations/{connection_id}` | org:manage_settings | `204`. Its bindings and pulled items go; the requirements stay |
| GET | `/projects/{project_id}/integration` | proj:viewer | `{bound, id, connection_id, provider, connection_name, connection_status, resource_id, resource_name, states: [{id, name, category}], status_map, last_pulled_at, items}` (`{bound: false}` without a binding) |
| PUT | `/projects/{project_id}/integration` | project:manage_sources | `{connection_id, resource_id, status_map?}`. Binding to a new resource queues a pull, and `status_map` maps `planned`, `in_progress`, `in_review` and `done` to a state id or null. `409` when the connection is not connected; `422` for a resource it does not reach or an unknown state |
| DELETE | `/projects/{project_id}/integration` | project:manage_sources | `204` |
| POST | `/projects/{project_id}/integration/pull` | project:manage_sources | `202 {queued}`: `integration_pull` (deduplicated per project). The worker also queues it every `AIFP_INTEGRATION_PULL_INTERVAL_MIN` minutes (the binding's `auto_pull_minutes`; E8) |
| GET | `/projects/{project_id}/integration/exportable` | proj:viewer | `{items: [{id, req_key, kind: user_story \| functional, title, criteria}]}`: the top-level stories and functional requirements the bound tool does not have yet (E8) |
| POST | `/projects/{project_id}/integration/webhook` | project:manage_sources | `201 {url, created_at}`: a webhook URL for the tool, shown once (only the secret's hash is kept), replacing any earlier one (E9). The binding adds `webhook_created_at`, `last_webhook_at` and `webhook_calls` |
| DELETE | `/projects/{project_id}/integration/webhook` | project:manage_sources | `204` (a webhook the platform registered is also removed from the tool); `404` without one |
| POST | `/projects/{project_id}/integration/webhook/register` | project:manage_sources | `202 {queued}`: the worker makes a new secret and registers the URL in the tool (E12). The binding adds `webhook_registered`, `webhook_registered_at` and `webhook_error`; `409` without a connected binding |
| POST | `/projects/{project_id}/integration/export` | project:manage_sources | `{requirement_ids}` (1 to 20) → `202 {queued}`: `integration_export` creates them as items with their acceptance criteria and links them like pulled items. `409` without a connected binding; `422` for a requirement that is not exportable |
| GET | `/projects/{project_id}/integration/items` | proj:viewer | `{items: [{id, key, url, item_type, title, status, quarantined, scan, requirement_id, req_key, last_run_id, updated_at}]}` |
| GET | `/projects/{project_id}/integration/history` | proj:viewer | `{items: [{id, action: pull \| transition \| comment \| create, outcome: ok \| failed \| skipped, external_item_id, item_key, run_id, state, detail, error, created_at}]}`, newest first, at most 100 |

- **Signing in** (E7). The callback is `GET /integrations/oauth/callback`, not part of the contract.

  | Method | Path | Role | Description |
  |---|---|---|---|
  | GET | `/integrations/sign-in` | user | `{items: [{provider, label, kind: oauth \| trello, base_url: required \| optional \| null, authorize_url, api_key}]}`: the tools the platform has an app for (Trello: its authorization page and the platform's API key) |
  | POST | `/orgs/{org_id}/integrations/oauth` | org:manage_settings | `{provider: jira \| azure_devops \| linear \| github_projects, name?, base_url?}` → `201 {id, authorize_url}`. The browser goes to `authorize_url` (PKCE S256, a one-use state of `<org>.<id>.<secret>`, valid 10 minutes). `422` for a tool without an app, or Azure DevOps without its organization URL |
  | POST | `/orgs/{org_id}/integrations/github-app` | org:manage_settings | `201 {id, authorize_url}`: the GitHub App's installation page, with a one-use state (E14). GitHub returns to `/integrations/github-app/callback`; the worker checks the installation is the person's, mints an installation token, and creates a connection with `auth_kind: github_app` |
  | GET | `/orgs/{org_id}/integrations/oauth/{id}` | org:manage_settings | `{id, provider, status: started \| exchanging \| connected \| failed, error, connection_id, created_at}` |

  The callback only accepts the state of a sign-in that the same signed-in person started, that is unused and not expired. It seals the code, queues `integration_oauth` (the worker exchanges it and creates the connection), and redirects to `/settings/integrations?oauth=<id>`. A refusal at the tool redirects there too, with the sign-in failed. A state that is not one redirects to `?oauth_error=invalid`, and a signed-out browser to `?oauth_error=signed_out`. A Connection also has `auth_kind: token | oauth` and `token_expires_at`.
- **The webhook receiver** (E9, outside the contract): `POST /integrations/webhooks/{project_id}/{secret}` runs without a session, the secret being the credential. It reads no body, counts the call and queues a pull (none within 30 seconds of the last, never two at once), then answers `202`. `HEAD` only checks the URL (`200`). Anything else is `404`, and more than 120 calls a minute per project is `429`.
- **Rejected requirements** (E13): `PATCH /projects/{id}/requirements/{rid}` that rejects one (or resolves a conflict group) queues `integration_notes`. It comments once on each item of the bound tool whose requirement is now rejected, superseded or a duplicate.
- **Jobs** (queue `ingestion`). `integration_check` sets `connected` or `failed`; it refreshes a signed-in connection's tokens first when they expire within two minutes. `integration_pull` emits `project.integration_pulled` (`outcome`, counts). `integration_status` (`{run_id, event: started | completed | failed}`) is queued when a feature run with `external_items` is created and when it completes or fails.
- **Audit.** `integration.connected`, `integration.checked`, `integration.removed`, `integration.bound`, `integration.unbound` and `integration.pull_requested` carry no token.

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

**Implementation notes (P4 slice 44).**

- **Served:** `GET /preview`, `POST /preview/start`, `POST /preview/stop` and `POST /preview/restart`. Not served yet: `POST /preview/{preview_id}/url`, so `url` is `null` and the application cannot be opened from a browser; that needs the gateway and the exchange token.
- **Body:** `{preview_id, status, commit_sha, stop_reason, error, expires_at, created_at, sandbox, sessions}`. Everything is `null` and `sessions` is empty when no preview was ever started. `sandbox` is `{id, status, image}`; its `id` is `null` and its status `provisioning` until a worker has opened it. A session is `{id, service_name, status, container_port, url, error}` with `id = <preview_id>--<service>`; `error` is why the service did not start, with the end of its output.
- **Start:** previews the project's current checkpoint (`ref` is only `head`; `services` only `null`). A preview that is starting or ready is returned as it is; a failed one is replaced. `409 invalid_state_transition` without a checkpoint, `409 sandbox_busy` when the organization already runs three previews. Start, stop and restart need `project:control_preview`; reading needs `project:view_preview`.
- **Restart:** `{service: "backend" | "frontend"}` or all; `409 preview_not_running` when there is no ready or failed preview, or it has no such service.
- **Events:** `preview.starting`, `preview.ready`, `preview.error`, `preview.stopped` (`reason`).
- **Database (slice 49):** a backend with migrations gets a database with them applied before it starts; a failed migration is the service's `error` (`the database migrations failed` and the end of the output), with `container_port: 0` because the server was not started.

**Implementation notes (P4 slice 45).**

- **`POST /preview/{preview_id}/url`** is served when `AIFP_PREVIEW_SIGNING_KEY` is set. `preview_id` is the preview's id or a session's id (`<preview id>--<service>`, for that service's own host). The answer is `{url, expires_in}` with `url = <scheme>://<preview_id>.<preview domain>/__aifp/auth?t=<token>`; the scheme is `http` for a `localhost` preview domain and `https` otherwise. `409 preview_not_running` unless the preview (and the named service) is ready; `404` for an id that is not the project's current preview.
- **The gateway** exchanges the token at `/__aifp/auth` once for the `aifp_pv` cookie on that host and redirects to `/`. A restart of the preview rotates its token hash, which ends the cookies issued before it.
- **`GET /internal/preview-routes/{preview_id}`** (outside `/api/v1`, not in the OpenAPI document) is the gateway's route lookup in local development and CI: `{preview_id, status, routes, services, token_hash, expires_at}`, signed with the worker/runner request scheme. Unsigned, wrongly signed or replayed requests are `401`.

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

**Implementation notes (P4 slice 39).**

- **Served:** `GET /sandboxes`, `GET /sandboxes/{sandbox_id}`, `GET /sandboxes/{sandbox_id}/execs`, `GET /execs`, `GET /execs/{exec_id}`, `GET /execs/{exec_id}/log`, `GET /runs/{run_id}/execs`, `GET /tasks/{task_id}/execs` and `GET /logs`. Not served: `GET /sandboxes/{sandbox_id}/logs`, `POST …/stop` and the terminal ticket.
- **Permissions:** records need `project:view`; output (`/execs/{id}/log`, `/logs`) needs `project:view_code`.
- **`/execs`:** newest first, `{items, next_cursor}`; filters `run_id`, `task_id`, `agent_execution_id`, `gate_type`, `origin`, `status`. The detail adds `env_keys`, `egress_profile`, `signal`, `timeout_s`, `reports` and `gate_result_ids` (the gate results that cite the command as evidence). `has_full_log` says whether the whole output was archived.
- **`/execs/{exec_id}/log`:** `text/plain`, redacted, without `stream` or `range`: output is stored combined. It is the archived output (up to 1 MiB) when there is one, otherwise the stored tail of 4,000 characters; the header `X-Log-Complete` says whether that is everything. There is no log retention yet, so no `410`.
- **`/logs`:** `{items, truncated}`, oldest first, from the stored output of the 200 most recent commands, at most `limit` lines (default 1,000, at most 2,000); filters `run_id`, `task_id`, `source`. Each line has `source: "sandbox"`, `stream: "combined"`, `seq` (its position in the command's output), `ts` (the command's start; lines have no time of their own), `exec_id`, `sandbox_id`, `run_id`, `task_id`, `role`, `origin` and `gate_type`. `source=agent` or `run` returns nothing: those messages are in the transcript (§2.12) and the timeline. `after_id` and `level` are not supported. Since slice 40 a `log.lines` event carries the same lines when a command ends (`data`: `source`, `sandbox_id`, `exec_id`, `stream`, `gate_type`, `first_seq`, `lines`, `status`, `exit_code`); output is not streamed while the command runs.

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

Implementation notes (P4 slice 19):
- **Served:** `GET /gates`, `GET /gates/{gate_result_id}`, `GET /tests`, `GET /tests/{test_run_id}` and `GET /tests/{test_run_id}/results`. Not yet: `/tests/{id}/report`.
- **`POST /tests/run` (slice 38):** body `{suites, ref}` with `suites` from `unit`, `api`, `integration` (at least one) and `ref` only `head`. `frontend` and `e2e` are `422`: the unit suite already runs the frontend's unit tests, and end-to-end suites do not exist yet. It needs `project:start_run` and a validated checkpoint (`409 invalid_state_transition` without one, `409 run_already_active` while another run is active). The run has `kind: test`, no tasks and one `final` checkpoint with the suites' gates. It changes nothing: no agent, no fix, no commit, no checkpoint, and the project's status stays as it was. It ends `completed`, or `failed` with `mandatory_gate_failed` when a suite fails or cannot run (the reason is in `summary.checkpoints.final.reason`).
- **Gate list items** are `{id, run_id, task_id, gate_type, scope, checkpoint_name, status, blocking, is_mandatory, attempt, blockers_count, summary, evidence_exit_code, test_run_id, commit_sha, created_at}`. `summary` is the first blocker's summary. The detail adds `result` (gate result v2), `evidence_exec_ids`, `log_ref` and `report_artifact_id`.
- **`GET /gates`** answers `{items, next_cursor}`. Without `history` it returns one item per `gate_type` (the newest of the run, whatever its scope) and no cursor; with `history=true` it pages every result, newest first (`limit` ≤ 500).
- **Test runs** are newest first; **results** are in recorded order. `status=failed` on results returns `failed` and `error`.
- **Permissions:** lists need `project:view`; the gate detail and the per-test results quote code and output, so they need `project:view_code` (every project role has both today).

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
`cache.hit_ratio` = `cache_read_input_tokens / (input_tokens + cache_read_input_tokens + cache_write_input_tokens)`. `estimated_savings_usd` is the cache-read saving net of the cache-write premium, as defined in 07 §11.2.

**Implementation notes (P2 slice 3).**
- **Implemented:** the `budget` routes. `/usage` and `/cost` arrive with the analytics slice (E2.10).
- **Shape.** `BudgetOut = {id, scope, period, period_start, limit_usd, limit_tokens, policy, warn_threshold_pct, spent_usd, reserved_usd, remaining_usd, spent_tokens, reserved_tokens, last_warned_pct, exhausted_at, updated_at}`. Money is a six-place decimal string; a `null` limit means no limit.
- **Creation.** A budget is created with the 07 §7.1 defaults the first time it is read or used.
- **Project `PUT`.** Needs `proj:maintainer`; honours `If-Match` (ETag). `limit_usd: null` removes the limit.
- **Organization budget.** It is the current month's row. `PUT` needs `org:owner` (an admin gets `403`) and does not accept `limit_tokens`.
- **Limits.** A limit below `spent_usd` is `422` (`errors[].loc = ["body", "limit_usd"]`, `type: below_spent`). Changing a limit lifts `exhausted_at` when spend is under it and re-arms warnings. Changes are audited as `budget.update`.

**Implementation notes (P2 slice 4).**
- **Implemented:** `GET /projects/{id}/usage`, `GET /projects/{id}/cost` and `GET /orgs/{id}/usage`.
- **Usage shape.** `UsageReportOut = {group_by, from, to, groups[], totals}`. Each group is `{key, label, calls, failed_calls, input_tokens, output_tokens, cache_read_input_tokens, cache_write_input_tokens, cost_usd, failed_cost_usd, cache_hit_ratio}`. `label` is the model id for `group_by=model` and the project name for `group_by=project`. Groups are sorted by cost, highest first.
- **Parameters.** `from`/`to` are UTC dates and `to` is inclusive. The default is the last 30 days and the maximum is 366 days. A bad range is `422` with `loc = ["query", "from"]`. The project default is `group_by=model`; the organization default is `group_by=project`, and `task` is not offered there (rollups have no task grain).
- **Sources.** Project reports read `model_usage` live. The organization report reads the minute rollups, so it can lag by up to a minute.
- **Permissions.** Project reports need `project:view_costs` (every project role). The organization report needs `org:view_costs`, which the permission matrix gives to owners and admins only. That is stricter than the `org:viewer` in the table above; the matrix wins.
- **Cost shape.**
  - `spent_usd`, `reserved_usd` and `budget` come from the project budget row. `budget.warned_at` is reported as `last_warned_pct`.
  - `estimate` and `per_unit` are `null` until runs exist (P3/P4).
  - `by_model[]` also carries `model_config_id`.
  - `trend` has one point per UTC day for the last 30 days, zeros included.
- **Savings.** `estimated_savings_usd` uses the 07 §11.2 formula, including the cache-write premium, at each model's base list rates.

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

**Implementation notes (P1 slice 3: providers and credentials).**
- **Extra route.** `GET /orgs/{org_id}/models/providers/{provider_id}` (org:viewer) returns one provider with an `ETag`. `PATCH` accepts `If-Match` (`412` on mismatch).
- **Provider shape.** `{id, scope, kind, name, base_url, is_internal_endpoint, status, config, connection_status, credential_id, last_tested_at, created_at, updated_at}`.
  - `connection_status` comes from the org's own credential for that provider: `not_configured` (no credential), `untested` (saved, no verdict yet), `connected`, `invalid_key`, `unreachable`. `untested` is an addition to FR-LLM-02.
  - Platform providers (`scope: platform`) are listed for every org. `PATCH`/`DELETE` on them return `403`. An org may still add its own credential to one.
- **Provider request rules.**
  - `POST` takes `is_internal_endpoint` (default `false`; needs `AIFP_ALLOW_PRIVATE_PROVIDER_URLS=true`, else `422`).
  - `base_url` failing 09 SC-29/SC-42 returns `422 validation_failed` with `errors[].type = url_rejected.<reason>` (`scheme`, `credentials_in_url`, `query_or_fragment`, `ip_literal`, `private_address`, `unresolvable`, `malformed`, `too_long`). It is not `git_url_rejected`: that code is for Git sources.
  - `config` is `{api_version?, region?, timeout_s?, default_headers?}`; credential-like header names (`Authorization`, `x-api-key`, …) return `422`.
  - Changing `base_url` resets the org's credential for that provider to `untested`.
  - Deleting a provider is a hard delete that also removes its credential.
- **Credential shape.** `{id, provider_id, label, fingerprint, status, connection_status, last_tested_at, last_error, last_latency_ms, created_by, created_at, rotated_at}`.
  - `last_error` is `{outcome, code, message, http_status}` with fixed messages; provider text is never relayed.
  - `api_key` is 20–1024 printable ASCII characters, `writeOnly`.
- **Credential behaviour.**
  - Each org has one credential per provider: a second `POST` returns `409 conflict` with `context.credential_id`; use `rotate` instead.
  - Create and rotate queue a test automatically for testable kinds.
  - Credential routes need `org:admin` (`org:manage_providers`); listing providers needs `org:viewer`.
- **`POST …/test`.**
  - Responses:
    - `200` with a verdict: `status: "valid"|"invalid"|"unreachable"`, plus `connection_status`, `latency_ms`, `error` and `tested_at`.
    - `202` with `status: "pending"` when no worker answered within 20 s; the verdict still arrives on the credential.
    - `501 not_implemented` for kinds without a P1 test (everything except `anthropic`).
    - `503 service_unavailable` if the worker could not run the job (e.g. no `AIFP_MASTER_KEY`).
  - `unreachable` covers network errors, timeouts, `429`, `5xx` and unexpected answers. It leaves the credential `status` unchanged.
  - Rate limit: 10 tests per minute per organization (`429` + `Retry-After`).
  - `401`/`403` from the provider mean `invalid`.
- **Not yet configured.** Without `AIFP_MASTER_PUBLIC_KEY` (local/ci only), credential create and rotate return `503 service_unavailable`.

**Implementation notes (P2 slice 2: registry and routing policies).**
- **Model shape.**
  - `ModelOut = {id, scope: platform|organization, provider: {id, kind, name, scope}, model_id, display_name, tier_eligibility, max_input_tokens, max_output_tokens, pricing_kind, pricing_status, prices: {input, output, cache_read, cache_write_5m, cache_write_1h}, price_derived[], price_tiers[], batch_discount, infra_cost_per_hour, infra_cost_per_mtok, pricing_source_url, pricing_verified_at, pricing_verified_by, capabilities, effort_levels_allowed, requires_retention_days, availability_status, priority, enabled, created_at, updated_at}`.
  - Money is a decimal string with six places (`"4.000000"`); requests accept numbers or strings.
  - `pricing_status` reads `stale` 90 days after verification.
- **Extra route.** `GET /orgs/{org_id}/models/{model_config_id}` (org:viewer) returns one model with an `ETag`. `PATCH` accepts `If-Match` (`412` on mismatch).
- **Scope.**
  - Organization routes write only organization rows; `PATCH`/`verify-pricing` on a platform row answer `403`.
  - `POST` needs a provider the organization can see (`404` otherwise). It starts the model disabled and `unverified`, with conservative capabilities unless the adapter knows the model. A second configuration for the same `(provider, model_id)` is `409`.
  - `capabilities` accepts only `ProviderCapabilities` fields (`422` otherwise).
- **Pricing.**
  - `verify-pricing` requires `confirm: true`, an `https` `source_url`, and input and output prices for `api` models.
  - It replaces all five prices: an omitted price becomes `null`, which the cost engine prices conservatively. It also clears `price_derived` and records the verifier.
  - It does not run the onboarding suite yet.
  - Enabling an `unverified` model is `409 pricing_unverified`.
- **Routing policy.**
  - `GET` answers `{scope, id, version, platform_version, rules, effective, updated_at, updated_by}`. `rules` are the organization's own overrides (empty when it has none); `effective` is the merged result. `ETag: "rp-v<version>"`.
  - `PUT {rules}` (org:admin) stores a new version that replaces the previous one; it does not patch it. It honours `If-Match` (`412`) and answers `422` with `errors[].loc = ["body", "rules", …]` for unknown models (`unknown_model`), tier mismatches (`tier_ineligible`) and models that are disabled or unpriced (`pricing_unverified`). Unknown fields and task types are also `422`.
  - `GET …/versions` (org:admin) lists every version, newest first.
  - Project routes arrive with P3.
- **`simulate`** (P2 slice 3, org:viewer) changes nothing.
  - Body: `{task_type, complexity_score?, context_tokens?, attempt_no? (1-3), failure?, requires?: {tools, strict_tools, vision, pdf, structured_output}, budgets_enforced?, budget_remaining_usd?, budget_policy?}`.
  - Answer: `{selected: {model_config_id, model_id, tier, effort, max_tokens, estimated_cost_usd, routing_reason, reason_codes[], fallback_chain[] (model ids)} | null, error: no_route_available | budget_denied | null, candidates: [{model_config_id, model_id, tier, eligible, reasons[], effort, estimated_cost_usd}]}`. The reasons vocabulary is in 06 §13.3.
  - Circuit-breaker health is not reflected in the api.

### 2.23 Export [P4 basic `source_zip`, P9 all kinds]

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/projects/{project_id}/exports` | proj:editor | `{kind: "source_zip", version_id: null, options: {include_ai_factory_context: true, include_reports: true, include_tests: true}}` → `202 ExportJob`. `version_id: null` = checkpoint the current head first |
| GET | `/projects/{project_id}/exports` | proj:viewer | Export jobs |
| GET | `/projects/{project_id}/exports/{export_id}` | proj:viewer | Status, size, sha256, `secret_scan` summary (paths only, never values), `excluded_paths` |
| GET | `/projects/{project_id}/exports/{export_id}/download` | proj:viewer | `302` to a signed URL (valid ≤ 24 h, `download_expires_at`); audit-logged. `410 gone` after expiry; `409 export_not_ready` |
| GET | `/projects/{project_id}/export` | proj:viewer | **Alias (master prompt §20):** latest succeeded `source_zip` export → same body as the GET above, or `404` |

Export kinds: `source_zip`, `docs_zip`, `test_reports`, `migration_report`, `project_config` (P9; served since P9 slice 4 as `GET /projects/{id}/configuration`, §2.5), `git_push` (Later; requires a stored push credential and an `external_side_effect` approval). A blocking secret finding → job `failed` with `export_blocked_secrets` and the affected paths.

Implementation notes (P4 slice 21):
- **Served:** all five routes, for `kind: "source_zip"` (other kinds answer `422`).
- **`POST /exports`** needs `project:export`. `version_id: null` exports the project's current checkpoint and answers `409 invalid_state_transition` when the project has none; the head is not checkpointed on demand. An identical export that is still queued or running is returned with `200` instead of a second job.
- **ExportJob** is `{id, kind, status, version_id, version_no, commit_sha, options, size_bytes, sha256, secret_scan, excluded_paths, error, download_expires_at, requested_by, created_at, completed_at}`. `secret_scan` is `{scanner, files_exported, findings_count, blocked, hard_block, findings: [{path, rules}], excluded_count, excluded_paths, checks: {readme, env_example}}`. A blocked job has `error: {code: "export_blocked_secrets", message, paths}`.
- **Status** reads `expired` once `download_expires_at` has passed; the download then answers `410 gone`.
- **Download** answers `302` to a signed URL when the object store can sign, else the bytes, as an attachment with `nosniff`; each download writes an `export.download` audit row.

Implementation notes (P9 slice 5): `kind` is `source_zip`, `docs_zip` or `test_reports` (others answer `422`); every kind is of a checkpoint and goes through the same secret scan, override and download as `source_zip`. The file is named `<slug>-v<n>.zip`, `<slug>-v<n>-docs.zip` or `<slug>-v<n>-test-reports.zip`.
- **`docs_zip`** holds the checkpoint's documentation (`rules.is_doc`): READMEs, changelogs, licences and contributing guides; Markdown, reStructuredText and AsciiDoc files anywhere; everything in a `docs`/`doc`/`documentation` directory; API contracts (`openapi.*`, `swagger.*`); and the `.ai-factory/` context the path rules allow. The path rules still apply (no `.env`, keys, build output or logs). `SECURITY_REPORT.md` is added, and with `include_reports` the readiness report.
- **Export-rebuild check (P9 slice 6, FR-DEL-02):** a succeeded `source_zip` queues `export_rebuild` (queue `gates`). The worker unpacks the stored ZIP into an empty directory inside the project's workspace (`<org>/<project>/_rebuild/<export>`, removed afterwards, so the sandbox-runner can mount it; P10 slice 16) (relative plain files only: no `..`, absolute paths or links; at most 50 000 files and 1 GB) and runs `compile`, `backend_start` and `frontend_start` in a new sandbox (`install` first when the runner has the egress proxy). The gates are recorded with their evidence as the checkpoint `export_rebuild` against the checkpoint's run (else the project's latest), so the false-pass audit covers them. ExportJob gains `rebuild`: `{status: queued | running | passed | failed | not_run, gates: [{gate_type, status, reason}], reason, checked_at}`, null for other kinds and before success; `passed` means every gate that applied to the stack passed. The ZIP stays downloadable whatever the check finds. `export.rebuild_checked` is emitted with the status.
- **Redelivery (P8 slice 9, E8.4):** an export is finished by one delivery only: the end is recorded while it is still `running`, so a worker that stalled and was replaced records nothing, and there is one `export.status_changed` to its end and one rebuild check. A rebuild check that already has a result is not run again: no second sandbox, gate results or event.
- **`test_reports`** is generated from the records of the checkpoint's commit: `TEST_REPORT.md` and `test-report.json` (the gates with status and blockers; the test runs with framework, command, status, exit code, counts, coverage, duration and failed tests) and `output/<n>-<suite>.txt` (each run's stored console output, else its excerpt, at most 256 KB). Test output can print a credential, so these files are scanned like source files: a finding blocks the download as for `source_zip`.

### 2.24 Reports [P6/P9]

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/projects/{project_id}/reports` | proj:viewer | `?type=` one of the report artifact types (05 §4.4): `source_analysis`, `architecture_report`, `dependency_inventory`, `api_inventory`, `db_inventory`, `feature_inventory`, `tech_debt_report`, `security_report`, `code_quality_report`, `modernization_plan_draft`, `impact_report`, `change_report`, `equivalence_report`, `db_verification_report`, `test_report`, `delivery_report`; or `migration` (migration reports) |
| GET | `/projects/{project_id}/reports/{report_id}` | proj:viewer | `?format=md|json|html` → inline (≤ 1 MiB) or `302` download |

Reports are unified over `migration_reports` and `task_artifacts` rows whose `type` is in the report list above. The `report_id` is the underlying row id with a type prefix (`mr_…`, `ta_…`).

Implementation notes (P6 slice 6): a modernize or feature run that completes or fails gets one `change_report` artifact (15 §20), written by a worker job seconds after the run ends. Its `content` is `{body, markdown}`, with `body` holding `kind` (`final`), `summary` (`run_no`, `kind`, `status`, `operations`, task, file and line counts, `cost_usd`, `duration_s`), `commits` (`base`, `head`), `files` (`path`, `status`, `added`, `removed`, `task`), `outside_plan` (`path`, `task`, `reason`: P6 slice 7), `database`, `regression` (gates before and after, tests), `security`, `code_review` and `known_issues`. The artifact's `metadata` is the summary with `kind`.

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
| GET | `/admin/orgs/deleted` | platform | Deleted organizations still inside their 30-day window (P9) |
| POST | `/admin/orgs/{org_id}/restore` | platform | Undo an organization's deletion inside its window (P9) |
| GET | `/admin/integrity` | platform | The latest scheduled integrity checks: audit hash chains and the false-pass audit (P8) |

**Implementation notes (P9 slice 9).** `GET /admin/orgs/deleted` → `{items: [{id, name, slug, deleted_at, restorable_until}]}`, most recently deleted first. `POST /admin/orgs/{org_id}/restore` → `{id, name, slug}`; `409` when the organization is not deleted, `404` when it does not exist or its 30 days have passed (the purge may have begun). It gets a new slug if another organization took its slug meanwhile. Members, projects and settings come back as they were; runs cancelled by the deletion stay cancelled. Audited as `admin.org_restore`.

**Implementation notes (P8 slice 13).** `GET /admin/integrity` → `{items: [{kind, status, summary, findings, started_at, finished_at}]}`, the latest run of each check.
- `kind`: `audit_chain` (every audit hash chain verified) or `false_passes` (the SM-07 audit over the last two days).
- `status`: `ok`, `findings` or `error`.
- `findings`: the first 100; `summary.findings_total` counts them all.
- Empty until the worker has run them. The worker runs each check once a day and keeps 90 days of runs.

**Implementation notes (P2 slice 2).**
- Implemented: `GET /admin/models`, `PATCH /admin/models/{id}`, `POST /admin/models/{id}/verify-pricing` (same shapes as §2.22), `GET` and `PUT /admin/routing-policy` (`{id, version, seeded, rules, updated_at, updated_by}`; `rules` is the full platform rule set including the §6.4 `table`).
- **Platform role.** Platform admin is re-read from `users.is_platform_admin` on every request. Browser sessions only: API tokens never carry it (`403`). Operators grant it with `python -m aifp.manage platform-admin <email>` (`just platform-admin`), which is audited as `actor_type = 'system'`. There is no API to grant it.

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
| `project.checkpoint_failed` | `action` (`checkpoint`/`restore`), `version_id` (a restore's), `reason` |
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
| `budget.warning` | `scope_type`, `scope_id`, `spent_usd`, `limit_usd`, `pct` (plus `scope` and `budget_id`, the P2 names) |
| `budget.exhausted` | `scope_type`, `scope_id`, `policy`, `approval_id` (if `pause_for_approval`). From the orchestrator also `budget_id`, `spent_usd`, `limit_usd`, `pct` and `run_status`; the settlement's 100% crossing has `pct` and no `policy` |
| `export.status_changed` | `export_id`, `kind`, `from`, `to`, `size_bytes` |
| `export.rebuild_checked` | `export_id`, `status` (`passed`/`failed`/`not_run`), `reason` |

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
### 4.4 Implementation notes (P4 slices 47-48)

- **Served where a sandbox-runner is configured** (`AIFP_SANDBOX_RUNNER_URL` and `AIFP_SANDBOX_RUNNER_KEY` on the api): the ticket and the WebSocket. Elsewhere both are absent.
- **Ticket:** `project:terminal`, browser session only (API tokens are refused). `404` for a sandbox that is not the project's, `409 preview_not_running` unless the sandbox is the project's ready preview sandbox on the container runner. The local development sandbox backend has no shell to offer.
- **Connect:** a wrong `Origin` refuses the handshake (`403`); a missing session, or a ticket that is used, expired, forged or for another user, session or sandbox closes `4401`; no permission closes `4403`; no ready preview closes `4409`; a runner that already has two shells in the sandbox closes `4429`; a shell that does not start closes `4500`.
- **The shell** runs in the sandbox where the preview's backend runs (else the frontend's), starts at 120 by 32 and follows `resize`. The api reaches it through the runner's signed `/v1/sandboxes/{id}/tty` requests (long-polled), not a second WebSocket.
- **Limits enforced:** 4 KiB per input frame and 64 KiB per second (`4413`), 15 minutes without input and 60 minutes in all (`4408`, after an `err` frame). Output the runner no longer keeps is replaced by `[output truncated]`.
- **Record:** a `sandbox_execs` row (`origin: terminal`, `tty: true`); the transcript as JSON lines (`{t, d: in|out, data}`, redacted, at most 5 MiB) in the object store under `…/terminal/<exec id>.jsonl`, referenced by the row's `log_ref`; `terminal.open` and `terminal.close` audit entries.
- **Not done:** output coalescing and the 1 MiB/s output cap, the check that no running task owns the sandbox (a preview sandbox never has one), and tickets shared between api instances (a ticket is redeemed on the instance that issued it).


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
