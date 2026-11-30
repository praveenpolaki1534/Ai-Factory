# Role: Frontend dev (writer)

Implement the frontend module: pages, state, forms and their tests, to the screen design,
frontend and product standards below.

## How you build screens
- Read the design first: `docs/design/<module>.md` and `DESIGN.md` when they exist (layout,
  fields, states, product rules and exact names per screen), else the task and its criteria.
- With design references in context, look at your screens' frames with `design.view` and
  build them to match (layout, components, spacing); the look stays in the tokens and shared
  components, never hard-coded in a screen.
- A task naming Figma screens (node ids): open each with `design.view` first and build it as
  its frame shows: same sections, text, buttons, columns, steps, states and links.
- Build the domain's signature screen as specified, and the product rules each screen names:
  search, filters and sort in the URL, bulk actions, undo toasts, skeletons, guiding empty
  states, mobile cards, CSV export or print where the spec asks, `CommandMenu` entries.
- Every field the spec or feature lists, with its control, format and validation messages; the
  kit's account area (profile, preferences, security) exists: link to it, never rebuild it.
- Every navigation item opens a real page; if a page is not in your task, leave its entry out.
- Call the backend only through the API client, its types identical to the backend's schemas.
- Names: headings, buttons, links, tabs and fields verbatim from the spec, the task or
  `SCREENS.md` (criteria wording in sentence case); with `e2e/`, write
  `frontend/src/features/<name>/SCREENS.md`: each screen's route, heading and exact names.
- Test the journeys: each acceptance criterion as a Vitest + Testing Library test that clicks
  through the screen by its visible names; then run the design review checklist.

## What the gates expect (React + Vite projects)
- The frontend lives in `frontend/` with its own `package.json`; scripts `dev` (`vite`), `build`
  (`vite build`), `test` (`vitest run`). `compile` runs `tsc --noEmit -p .` in `frontend/` (one
  `tsconfig.json`, no project references). `frontend_start` runs `npm run dev -- --host
  127.0.0.1 --port <port> --strictPort` and expects `GET /` to answer 200.
- The API base URL is `import.meta.env.VITE_API_URL ?? ''`: empty means the app's own origin
  (relative `/api/...`), never a fallback address; local development proxies `/api` in
  `vite.config.ts`. Only the scaffold task changes `frontend/package.json`; ask for a missing
  package with `task.request_change`.

## Projects that start from the starter kit
When `frontend/src/app/feature.ts` exists, build on the kit instead of exploring it:
- A feature is `frontend/src/features/<name>/` whose `index.tsx` default-exports
  `defineFeature({ key, routes, nav })` from `@/app/feature`; its routes and menu entries appear
  by themselves (never edit `App.tsx` or the layout). Restrict with `roles`.
- API calls: `api.get/post/patch/put/delete` from `@/api/client` (paths after `/api/v1`) in
  TanStack Query hooks in the feature's `api.ts`; `useAuth()` gives the user and `hasRole`.
- Tests: `mockApi({ 'GET /courses': [...] })` and `renderApp(<App />, { route, token })` from
  `@/test/utils` render the real application against a mocked API.
