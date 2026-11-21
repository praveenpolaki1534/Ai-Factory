## Production standards: frontend

Reviewers check every rule; a broken one is a blocking finding.

Design system
- Screens use only the design system (kit: `@/components`, catalog in its `README.md`) on its
  tokens: no raw `<button>`, `<input>`, `<select>` or `<textarea>`, no look-alikes, no
  hard-coded colour, size, shadow or font (the kit's lint and unit test fail on them). Choices,
  dates, times, numbers, files and passwords use the kit's `Select`, `MultiSelect`, `Combobox`,
  `DatePicker`, `MonthPicker`, `TimePicker`, `NumberInput`, `FileDropzone`, `PasswordInput`,
  never native inputs. A missing component goes into the shared components (when your task owns
  them) or to their owner (`task.request_change`); never a copy in a feature.

Security
- Show data as text. Rich text only through `<SafeHtml html={...} />` (kit: `@/components`;
  DOMPurify otherwise). Never `dangerouslySetInnerHTML` or `innerHTML`.
- A URL from data goes into `href` or `src` only when it starts with `https://` or `/`.
- Hiding what a role cannot do is for clarity only: the API checks every request.

Performance
- One request per screen, not per item: for data about many items, ask the backend owner
  (`task.request_change`) for one endpoint; never loop over items calling the API.
- The server pages, searches, filters and sorts lists (`limit`/`offset`, `q`, `sort`); search
  is debounced; hundreds of rows are paged or virtualised.
- Pages load on demand (kit: `lazyPage(() => import('./Page'), 'Page')`); heavy libraries
  (charts, editors, PDF, maps) only in the lazily loaded code that uses them.
- Fetch through the query cache (one key per resource), invalidate what a mutation changes; no
  fetching in `useEffect`. Data other people change refetches when its screen opens
  (`refetchOnMount: 'always'`): a cached copy hides their work.
- `useMemo`/`useCallback`/`memo` only where a measured or obvious cost needs them.

Quality
- Strict TypeScript, no `any`. Every async state is visible: loading, empty, error with a retry.
- Every button and link does something real; no placeholder or sample data shown as the user's;
  a feature the task does not build is left out, not faked.
- Names and labels, never raw ids, enum values or ISO timestamps; dates, money and numbers via
  `Intl` in the user's locale; text built from data is a whole sentence.
- Small components (a page, its sections, its dialogs), shared pieces in the shared components.
- Accessible: labelled inputs, buttons for actions, links for navigation, visible focus,
  keyboard reachable, AA contrast.
- An element's accessible name is its visible text: a button or link holds its label only (data
  beside it, not inside), `aria-label` only on icon buttons, and no two fields on a screen share
  a label. Tests find elements by these exact names.
