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

**P0 status:** one page that shows live API liveness and readiness. All states come from real responses, including "unreachable" and "not ready" (FR-UI-12). The app shell, auth screens and theme toggle arrive in P1 (E1.8).

TypeScript is pinned to 5.9: TypeScript 7 is incompatible with the current `typescript-eslint` and `openapi-typescript` peer ranges.
