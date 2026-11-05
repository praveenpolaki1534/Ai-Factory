# aifp frontend

React + TypeScript (strict) + Vite SPA (ADR-002), with TanStack Query, Tailwind CSS v4 and shadcn/ui conventions (`components.json`, `@/` alias). Overview: [`../README.md`](../README.md).

```bash
npm ci
npm run dev          # http://localhost:5173; proxies /api, /healthz, /readyz to VITE_API_PROXY_TARGET (default http://localhost:8000)
npm test             # Vitest + Testing Library (jsdom)
npm run lint && npm run typecheck && npm run format:check
npm run build
npm run gen:api      # regenerate src/api/schema.gen.ts from ../backend/openapi.json
npm run e2e          # Playwright; needs the stack running and `npx playwright install` once
```

**P1 status (E1.8 shell):**

| Route                                                             | Screen                                                                                                                                                                                                                                                                                                                                 |
| ----------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/login`, `/register`                                             | Sign in and sign up                                                                                                                                                                                                                                                                                                                    |
| `/forgot-password`, `/reset-password`, `/verify-email`, `/invite` | Screens behind emailed links. The `#token=` fragment is read once and removed from the address bar; the token is sent in the request body                                                                                                                                                                                              |
| `/settings/members`                                               | Members and roles, invitations (send, list, revoke). Unverified accounts see a banner with "Send a new link"                                                                                                                                                                                                                           |
| `/`                                                               | Overview: real project counts, AI spend and cost per agent (org usage ledger), recent projects with a link to each Virtual Office, API status. Run, agent and quality-rate figures name the endpoint they wait for                                                                                                                     |
| `/projects`                                                       | Searchable project list with cursor paging                                                                                                                                                                                                                                                                                             |
| `/projects/new`                                                   | Creation workspace: Build (prompt, PRD and reference uploads, stack and database, design links), Modernize (Git URL or ZIP, goals), Migrate (source and target stack and databases, presets, strategy). Submitting runs each real step and reports its outcome; steps whose endpoint is not served are shown as waiting on the backend |
| `/projects/:id`                                                   | AI budget card (spent, reserved, limit, policy; maintainers edit it), AI usage card (tokens, cache hit ratio and savings, failed calls, cost by model and agent role, 30-day trend), documents with per-file rejection reasons, upload, delete, and live `document.uploaded` events over SSE with a connection indicator               |
| `/settings/providers`                                             | Model providers and write-only API keys: add, replace, delete and test, with connection status                                                                                                                                                                                                                                         |
| `/settings/models`                                                | Model registry: tiers, prices per million tokens, pricing status, enable switch; verify pricing (org models for org admins, platform models for platform admins)                                                                                                                                                                       |
| `/settings/tokens`                                                | Personal API tokens: create (name, organization, access, expiry), copy once from a reveal panel, list with last use, revoke                                                                                                                                                                                                            |

Every state comes from real responses, including "unreachable" and "not ready" (FR-UI-12).

**Project workspace (`/projects/:id/*`):**

| Route                               | Screen                                                                                                                                                                                                                                                                                                   |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `office`                            | Virtual Office: 3D isometric office (React Three Fiber, lazy chunk) with one robot per backend `agent_role`. Robots move and animate only from task status and `agent.*` events; 2D map fallback without WebGL; activity timeline, agent inspector, delivery stages, collaboration paths from plan edges |
| `agents`                            | Agent workforce: every agent with status, current task, progress, tokens and cost                                                                                                                                                                                                                        |
| `tasks`                             | Task manager: twelve delivery stages, task table, dependency graph, task retry                                                                                                                                                                                                                           |
| `files`, `architecture`, `versions` | File explorer and read-only Monaco editor with diffs and agent edit marks; architecture document and module map; checkpoints, commits, restore and source ZIP export                                                                                                                                     |
| `preview`, `logs`, `tests`          | Live preview in a sandboxed iframe with device frames; logs per service and the recorded preview terminal (xterm, WebSocket ticket); test runs and quality gates                                                                                                                                         |
| `usage`                             | Token and cost analytics (org-level at `/analytics`)                                                                                                                                                                                                                                                     |

Start Factory, Pause, Resume and Stop sit in the top bar. `/demo/office` is an isolated, labelled **simulated** replay that drives the production reducer with spec-shaped events; it never touches project data.

**Built against a backend that is still landing.** `src/api/capabilities.ts` reads the live `GET /api/v1/openapi.json`; each feature asks for the operation it needs and renders "waiting on backend" with the exact endpoint while it is missing, then turns on without a frontend change. Spec-only resources are typed by hand in `src/api/contract.ts` (runs and tasks mirror `aifp/api/v1/runs.py`); move them to `schema.gen.ts` after `npm run gen:api`.

| Module                    | Responsibility                                                                                                                                                                                                                    |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/api/http.ts`         | Typed client (`openapi-fetch` + `schema.gen.ts`). Sends `X-CSRF-Token` on unsafe methods; turns RFC 9457 problems into `ApiProblem` with field errors                                                                             |
| `src/features/events/`    | `useProjectEvents`: EventSource with named event types and `Last-Event-ID` resume                                                                                                                                                 |
| `src/lib/theme.ts`        | Light, dark or system theme, persisted, applied as `data-theme`                                                                                                                                                                   |
| `src/features/execution/` | Per-project zustand store: REST snapshot (runs, tasks, usage by role) plus the SSE feed, reduced into per-agent views (`derive.ts`, `reducer.ts`). Unchanged agents keep their object identity, so one event re-renders one robot |
| `src/features/office/`    | Floor plan and corridor routing (`layout.ts`), the 3D scene (`scene/`, lazy), the 2D map fallback and DOM labels                                                                                                                  |

Tests stub `fetch` per route (`src/test/api-stub.ts`) and render the real routes in a memory router.

TypeScript is pinned to 5.9: TypeScript 7 is incompatible with the current `typescript-eslint` and `openapi-typescript` peer ranges.
