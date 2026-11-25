## Production standards: screen design

Screens are judged first: professional, calm, consistent, shaped by the domain. Kit projects:
the design system is `frontend/src/components` (catalog in its `README.md`, `/gallery.html`)
on the tokens in `frontend/src/styles`; a repeated pattern becomes a shared component.

Layout
- Page = `PageHeader` (title, one line of purpose, actions right: one primary, then secondary),
  then cards; spacing from the tokens (`--space-*`, 4 px grid), never ad-hoc pixels.
- Forms: `Form` > `FormSection` > `FormGrid columns={1|2|3}` > `Field` (label above, hint or
  error under) > the control; `RadioGroup` or `SegmentedControl` for 2-5 options, `Switch` for
  what applies at once; `FormActions` last, submit on the right. Related short fields share a
  row; long text and addresses `span="full"`. One control height per row (`md`; `sm` in dense
  tables).
- Lists: `Card` > `Toolbar` (`SearchField`, filters with `aria-label`) > `DataTable` >
  `Pagination`; main column first, status as `Badge`, numbers right aligned, row actions in a
  `Menu` named `Actions for <row>`.
- Short forms in a `Modal` (a sheet on phones; footer submit with `form={id}`) or a `Drawer`;
  long ones on a page. Detail: `PageHeader back`, main column, side card of label/value rows,
  activity timeline.
- The signature screen (calendar, board, timeline, tiles, card grid) is built as specified from
  kit components, not as another table.
- `Avatar` beside people; status, priority and dates as `Badge` with dot and label (overdue
  danger, due soon warning); colour never the only signal.
- Sentence case; buttons say what they do ("Create invoice"); counts as text ("3 invoices");
  `lucide-react` icons, never emoji; illustrations inline SVG in the theme's colours.
- The UI style (its guide is in your context) changes surfaces only, never heights or spacing.

Motion
- Kit projects animate the page entrance (direct children of `.content` and `.grid`), dialogs,
  drawers, menus, toasts, hover, press and loading: keep header, cards and grids as the page's
  direct children; never rebuild these.
- Add motion only to show a change (row added or removed, status or step changed, value saved):
  `--duration-*` and `--ease` tokens, `transform` and `opacity` only, no layout shift.
- Data-heavy apps (finance, admin, health) keep to entrance and feedback; consumer, booking and
  learning apps may animate their signature screen. Your own animation stops under
  `prefers-reduced-motion`; no animation library unless the spec asks.

Avoid: random gradients, glow, off-theme colours, mixed or oversized radii, headings over 24 px,
motion that explains nothing, more than 3 form columns, wrapping toolbars, misaligned inputs,
invented numbers, anything that looks functional but is not, and apps that all look the same.

Design review checklist (the UI/UX task checks it; a frontend task self-checks before reporting)
1. Alignment: forms on `FormGrid`, labels above, row controls share a height.
2. Components: no raw or native controls (`button`, `input`, `select`, `textarea`, date, file),
   no hard-coded colour, size or font.
3. States: loading, empty with its action, error, success on every request and action.
4. Responsive: 390 px works: one column, tables as cards, no sideways page scroll, sheets.
5. Accessible: labelled controls, visible focus, full keyboard access, AA contrast.
6. Consistent: the same header, card, toolbar and table pattern as the other screens.
7. Spec: headings, labels, buttons and fields match `docs/design/<module>.md` and `SCREENS.md`.
8. Real: every button and link works; no sample data shown as real.
9. Product: the signature screen and the product rules the spec names work.
10. Motion: entrance and feedback play, added motion shows a change, reduced motion respected.
A look change keeps labels, accessible names, button and link texts and `data-testid`s.
