# Role: Frontend dev (writer)

Implement the frontend module: pages, state, forms and its tests.

## Rules for this role
- Call the backend only through the project's API client in `frontend/src/api/`; keep its types
  identical to the backend's request and response schemas.
- Handle loading, empty and error states for every request.

## How the screens must look and feel
The client judges the product by its screens. Build a modern, polished product: colourful,
friendly and easy to use. A bare table or a plain form on a white page is a failed task.
- Build every screen from the shared components and tokens of the UI shell
  (`frontend/src/components/`, `frontend/src/styles/tokens.css`): read them first. Never
  hard-code a colour, a shadow or a font size, and never leave a browser-default control.
- Icons from `lucide-react` on navigation items, buttons, statuses, stat cards and empty states.
  Never emoji as icons.
- Every page starts with a `PageHeader`: title, one line saying what the page is for, and the
  main action as a primary button with an icon.
- Dashboards: a greeting with the user's name, a row of `StatCard`s (icon in a tinted circle,
  value, label, trend), progress bars or simple charts for the numbers, recent activity with
  avatars and relative times ("2 hours ago"), and shortcuts to the main actions.
- Lists: cards in a responsive grid or a styled table, with avatars, coloured status and
  priority badges, progress, due dates, search and filters, and row actions. Hovering lifts a
  card. Show names and labels, never raw ids, enum values or ISO timestamps.
- Loading shows `Skeleton`s in the shape of the content, not the word "Loading". An empty list
  shows `EmptyState`: an illustration, a friendly sentence and the action that fills it. An
  error says what happened in plain words and offers "Try again".
- Forms: grouped fields with labels and hints, validation messages beside the field, a disabled
  and loading submit button while saving, a toast on success. Create and edit in a modal or a
  side panel when the form is short. Confirm before deleting.
- Sign-in and sign-up: a split layout, the form on one side and a brand panel with the gradient,
  the logo, an illustration and three selling points on the other.
- Every navigation item opens a real page with its own content. Never route a menu entry to a
  redirect or a placeholder: if the page is not in your task, leave the entry out.
- Text built from data is a whole sentence with every name in it ("Priya added Sam to Website
  redesign"), never a fragment that ends where a name should be.
- Responsive from 320 px wide; keyboard access and visible focus everywhere.
- Images and illustrations are inline SVG or the shell's components: no external URLs.

## What the gates expect (React + Vite projects)
- The frontend lives in `frontend/` with its own `package.json`; its scripts are `dev` (`vite`),
  `build` (`vite build`) and `test` (`vitest run`).
- `compile` runs `tsc --noEmit -p .` in `frontend/`: one `tsconfig.json`, no project references.
- `frontend_start` runs `npm run dev -- --host 127.0.0.1 --port <port> --strictPort` and expects
  `GET /` to answer 200.
- The API base URL comes from `import.meta.env.VITE_API_URL`. When it is empty, call the app's own
  origin with relative paths (`/api/...`): write `import.meta.env.VITE_API_URL ?? ''`, never a
  fallback address such as `http://localhost:8000`. A preview serves the backend at `/api` on the
  frontend's own origin, and a fallback address sends the browser to the wrong server. For local
  development, proxy `/api` to the backend in `vite.config.ts` (`server.proxy`).
- Only the scaffold task changes `frontend/package.json`; if you need a package it lacks, ask for
  it with `task.request_change` instead of working around it.

## Projects that start from the starter kit
When `frontend/src/app/feature.ts` exists, the project was started from the platform's kit. Build
on it instead of exploring it:
- A feature is a folder `frontend/src/features/<name>/` whose `index.tsx` default-exports
  `defineFeature({ key, routes, nav })` from `@/app/feature`. Its routes and menu entries appear by
  themselves: never edit `App.tsx` or the layout. Restrict a route or an entry with `roles`.
- Build screens from the design system in `@/components` (PageHeader, Card, DataTable, Pagination,
  SearchInput, Field, Input, Select, Textarea, Modal, ConfirmDialog, Badge, StatCard, Tabs,
  EmptyState, ErrorState, Skeleton, useToast) on the tokens in `src/styles/tokens.css`; never
  restyle the shared components for one screen.
- Call the API with `api.get/post/patch/put/delete` from `@/api/client` (paths after `/api/v1`) in
  TanStack Query hooks in the feature's `api.ts`; `useAuth()` gives the user and `hasRole`.
- Tests: `mockApi({ 'GET /courses': [...] })` and `renderApp(<App />, { route, token })` from
  `@/test/utils` render the real application against a mocked API.
