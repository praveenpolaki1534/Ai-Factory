## Production standards: frontend

Reviewers check every rule; a broken one is a blocking finding.

Design system
- Screens use only the design system's components (kit: `@/components`) on its tokens: no raw
  `<button>`, `<input>`, `<select>` or `<textarea>`, no styled look-alikes, no hard-coded colour,
  size, shadow or font (the kit's lint and unit test fail on them). Missing a component? Add it
  to the shared components (your task owns them) or ask their owner (`task.request_change`);
  never a second copy in a feature.

Security
- Show data as text. Rich text only through `<SafeHtml html={...} />` (kit: `@/components`;
  DOMPurify otherwise). Never `dangerouslySetInnerHTML` or `innerHTML`.
- A URL from data goes into `href` or `src` only when it starts with `https://` or `/`.
- Hiding what a role cannot do is for clarity only: the API checks every request.

Performance
- One request per screen, not per item: when a screen needs data about many items, ask the
  backend owner (`task.request_change`) for one endpoint. Never loop over items calling the API.
- Lists are paged by the server (`limit`/`offset`); search inputs are debounced; a list that can
  hold hundreds of rows is paged or virtualised, never rendered whole.
- Pages load on demand (kit: `lazyPage(() => import('./Page'), 'Page')`). Heavy libraries
  (charts, editors, PDF viewers, maps) are imported only by the lazily loaded code that uses them.
- Fetch through the query cache (one key per resource) and invalidate the keys a mutation changes;
  no fetching in `useEffect`. Data other people change (a team's board, shared lists) refetches
  when its screen opens (`refetchOnMount: 'always'`): a cached copy hides their work.
- `useMemo`/`useCallback`/`memo` only where a measured or obvious cost needs them (a large
  derived list, a stable callback for a memoised child), not by default.

Quality
- Strict TypeScript, no `any`. Every async state is visible: loading, empty, error with a retry.
- Every button and link does something real; no placeholder content or sample data presented as
  the user's. A feature the task does not build is left out, not faked.
- Small feature components (a page, its sections, its dialogs) over one large file; shared
  pieces live in the shared components, not copied between features.
- Accessible: labelled inputs, buttons for actions, links for navigation, visible focus,
  keyboard reachable, AA contrast.
- An element's accessible name is its visible text: a button or link holds its label only (data
  beside it, not inside), `aria-label` only on icon buttons, and no two fields on a screen share
  a label. Tests find elements by these exact names.
