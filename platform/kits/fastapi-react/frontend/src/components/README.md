# The design system

Every screen is built from these components, imported from `@/components`. They read only the
tokens in `src/styles` (`tokens.css` primitives, the theme in `theme.css`, the component tokens at
the top of `components.css`, the UI style in `style.css`), so a change of theme or style restyles
the whole app and every screen keeps the same heights, spacing and alignment. `npm run dev`, then
`/gallery.html`, shows each one in this project's theme and style (`?mode=dark`, `?dialog=open`).

Feature code never renders a raw `<button>`, `<input>`, `<select>` or `<textarea>`, and never
hard-codes a colour or a size: `npm run lint` and `src/components/design-system.test.ts` (a unit
test) refuse it. A missing pattern becomes a component here, used by every screen.

## Sizes
Controls share three heights: `sm` 32 px (dense tables), `md` 40 px (forms, toolbars; the
default), `lg` 48 px. `Button size`, `Input/Select controlSize`, `SearchField controlSize` and
`IconButton size` take them, so a row of controls lines up. Spacing is the 4 px grid
(`--space-1` 4 ... `--space-8` 48); text `--text-xs` 12 ... `--text-3xl` 30.

## Forms
```tsx
<Form onSubmit={save}>
  {error ? <Alert tone="danger">{error}</Alert> : null}
  <FormSection title="Buyer" description="Who the invoice is for.">
    <FormGrid columns={2}>
      <Field label="Buyer name" required><Input value={name} onChange={...} /></Field>
      <Field label="GSTIN" hint="15 characters."><Input value={gstin} onChange={...} /></Field>
      <Field label="State"><Select value={state} onChange={...}>{options}</Select></Field>
      <RadioGroup label="Supply type" inline value={supply} onChange={setSupply} options={[...]} />
      <Field label="Billing address" span="full"><Textarea value={address} onChange={...} /></Field>
      <Checkbox label="Send a copy by email" checked={copy} onChange={...} />
    </FormGrid>
  </FormSection>
  <FormActions>
    <Button variant="secondary" onClick={cancel}>Cancel</Button>
    <Button type="submit" loading={saving}>Save invoice</Button>
  </FormActions>
</Form>
```
- `Field`: label above, the control, then a hint or an error; it links them for screen readers
  (`aria-describedby`, `aria-invalid`, `aria-required`). Labels are unique on a screen.
- `FormGrid columns={1|2|3}`: fields line up row by row (labels, controls and hints share
  tracks); `span={2}` or `span="full"`; one column below 768 px. A non-field child (a Checkbox,
  an Alert) takes the whole row.
- `FormSection` (`aside` for title beside the fields on wide screens), `FormActions` (`sticky`
  on long forms, `plain` without the rule, `align`).
- Choices: `Checkbox` (`indeterminate`), `Radio`, `RadioGroup` (2-5 options), `ChoiceGroup`
  (a labelled group of checkboxes), `Switch` (takes effect at once).

## Actions and navigation
`Button` (`primary` one per screen, `secondary`, `ghost`, `danger`; `icon`, `iconEnd`,
`loading`, `block`), `IconButton` (`icon` + `label`, its accessible name), `LinkButton` (a link
that looks like a button), `Menu` + `MenuItem` (`onSelect` or `to`, `danger`), `MenuSeparator`,
`MenuHeader` (row actions: `<Menu label={`Actions for ${row.number}`}>`), `Tabs` (+ `TabPanel`,
arrow keys), `Tooltip` (short help on a focusable element), `Sidebar`, `Brand`, `NavGroup`,
`NavItem` (the layout uses them).

## Pages, lists and feedback
`PageHeader` (`title`, `description`, `actions`, `back`), `Card`, `CardHeader`, `CardBody`,
`CardFooter`, `StatCard`, `Toolbar` + `ToolbarSpacer` (a `SearchField` and filter `Select`s with
`aria-label`), `DataTable` (`columns`, `rows`, `rowKey`, `loading`, `empty`, `onRowClick`,
`label`; numbers `align: 'right'`), `Pagination`, `Badge` (`tone`, `dot`), `Avatar`, `Alert`,
`EmptyState`, `ErrorState` (`onRetry`), `LoadingState`, `Skeleton`, `SkeletonText`, `Spinner`,
`Modal` (`title`, `description`, `footer`, `size`; focus stays inside; a sheet on a phone; a form
inside: `<Form id="x">` and the footer's `<Button type="submit" form="x">`), `ConfirmDialog`,
`useToast()` (`success`, `error`, `info`), `SafeHtml` (rich text, cleaned).
