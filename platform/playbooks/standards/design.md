## Production standards: screen design

The client judges the product by its screens: professional, calm and consistent, every page built
the same way. Kit projects: the design system is `frontend/src/components` (catalog in its
`README.md`; `/gallery.html` shows each in the project's style) on the tokens in
`frontend/src/styles`. Add a shared component there when a pattern repeats; never one-off styles.

Layout and alignment
- Page = `PageHeader` (title, one line of purpose, actions right: one primary, then secondary),
  then content cards. 24 px between sections, 16-24 px inside cards; spacing from the tokens
  (`--space-*`, 4 px grid), never ad-hoc pixels.
- Every form: `Form` > `FormSection` (title, description) > `FormGrid columns={1|2|3}` > `Field`
  (label above the control, hint or error under it) > `Input`/`Select`/`Textarea`; choices with
  `Checkbox`, `RadioGroup` (2-5 options) or `Switch` (takes effect at once); `FormActions` last:
  cancel, then the primary (submit) on the right. Related short fields share a row; long text and
  addresses `span="full"`. Grids drop to one column on a phone by themselves.
- One control height per density: `md` for forms and toolbars, `sm` only in dense tables;
  inputs, selects, search fields and buttons in one row share it.
- Lists: a `Card` with `Toolbar` (`SearchField`, filter `Select`s with `aria-label`, view actions)
  above a `DataTable` and `Pagination`. Main column first, status as `Badge`, numbers right
  aligned, row actions in a `Menu` ("…", named `Actions for <row>`). Phones: the table scrolls.
- Short create/edit forms in a `Modal` (a sheet on a phone; the footer's submit has `form={id}`);
  long ones on their own page. Confirm destructive actions with `ConfirmDialog`.

Every screen
- States: loading (`Skeleton` in the content's shape, or `LoadingState`), empty (`EmptyState`:
  icon, a helpful sentence, the action that fills it), error (`ErrorState` with "Try again"),
  success (a toast, the busy button while it runs). Never a blank area.
- People: `Avatar` beside the name. Status, priority, dates: `Badge` with a dot and a label,
  overdue in danger, due soon in warning; colour is never the only signal.
- Dashboard: greeting, 3-4 `StatCard`s, what needs attention, recent activity; charts only where
  they answer a question. Detail page: back link (`PageHeader back`), main column, a side card of
  label/value rows.
- Sentence case; buttons say what they do ("Create invoice"); counts as text ("3 invoices").
  Icons from `lucide-react`, never emoji.
- The chosen UI style (its guide is in your context) changes surfaces only: same heights,
  spacing and alignment in every style.

Avoid: random gradients, glow, more than the theme's colours, mixed or oversized radii, headings
above 24 px on app pages, decorative animation, crowded layouts (more than 3 form columns,
toolbars that wrap into a wall), misaligned inputs, generic AI dashboards of invented numbers,
and anything that looks functional but is not.

Design review checklist (the UI/UX task checks it; a frontend task self-checks before reporting)
1. Alignment: forms on `FormGrid`; labels above, one rhythm; row controls share a height.
2. Components: no raw `<button>/<input>/<select>/<textarea>`, no hard-coded colour, size or font.
3. States: loading, empty, error and success on every request and action.
4. Responsive: 390 px wide works (one column, no horizontal page scroll, dialogs as sheets).
5. Accessible: every control labelled, focus visible, keyboard reaches all, contrast AA.
6. Consistent: same page header, card, toolbar and table pattern as the other screens.
7. Spec: headings, labels and buttons match `docs/design/<module>.md` and `SCREENS.md`.
8. Real: every button and link works; no sample data shown as real.

Keep tests working: changing a screen's look keeps its labels, accessible names, link and button
texts and `data-testid`s; the unit and end-to-end tests find the screen by them.
