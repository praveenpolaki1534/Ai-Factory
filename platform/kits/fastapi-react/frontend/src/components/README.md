# The design system

Every screen is built from these components, imported from `@/components`. They read only the
tokens in `src/styles` (`tokens.css` primitives, the theme in `theme.css`, the component tokens at
the top of `components.css`, the UI style in `style.css`), so a change of theme or style restyles
the whole app and every screen keeps the same heights, spacing and alignment. `npm run dev`, then
`/gallery.html`, shows each one in this project's theme and style (`?mode=dark`, `?dialog=open`).

Feature code never renders a raw `<button>`, `<input>`, `<select>` or `<textarea>`, never an
`<Input type="date|month|time|file|number|password">` (the browsers' own pickers), and never
hard-codes a colour or a size: `npm run lint` and `src/components/design-system.test.ts` (a unit
test) refuse it. A missing pattern becomes a component here, used by every screen.

## Sizes
Controls share three heights: `sm` 32 px (dense tables), `md` 40 px (forms, toolbars; the
default), `lg` 48 px. `Button size`, `controlSize` on Input, Select, MultiSelect, Combobox, the
pickers, NumberInput and FileInput, `SearchField controlSize` and `IconButton size` take them, so
a row of controls lines up. Spacing is the 4 px grid (`--space-1` 4 ... `--space-8` 48); text
`--text-xs` 12 ... `--text-3xl` 30. Compact density (Account > Preferences) sets
`data-density="compact"` on the root: 28/36/44 px controls and tighter rows, nothing to do in a
screen.

## Forms
```tsx
<Form onSubmit={save}>
  {error ? <Alert tone="danger">{error}</Alert> : null}
  <FormSection title="Buyer" description="Who the invoice is for.">
    <FormGrid columns={2}>
      <Field label="Buyer name" required><Input value={name} onChange={...} /></Field>
      <Field label="GSTIN" hint="15 characters."><Input value={gstin} onChange={...} /></Field>
      <Field label="State"><Select value={state} onValueChange={setState} options={STATES} /></Field>
      <Field label="Invoice date" required><DatePicker value={date} onChange={setDate} /></Field>
      <Field label="Amount"><NumberInput prefix="₹" precision={2} value={amount} onChange={setAmount} /></Field>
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
  (`aria-describedby`, `aria-invalid`, `aria-required`) and gives the control its id, so every
  control below works inside one. Labels are unique on a screen.
- `FormGrid columns={1|2|3}`: fields line up row by row (labels, controls and hints share
  tracks); `span={2}` or `span="full"`; one column below 768 px. A non-field child (a Checkbox,
  an Alert) takes the whole row.
- `FormSection` (`aside` for title beside the fields on wide screens), `FormActions` (`sticky`
  on long forms, `plain` without the rule, `align`), `Stepper` above a form split in steps.
- Choices: `Checkbox` (`indeterminate`), `Radio`, `RadioGroup` (2-5 options), `ChoiceGroup`
  (a labelled group of checkboxes), `Switch` (takes effect at once).

## Choosing values: which control
| The person chooses | Use |
|---|---|
| one of 2-5 options, all visible | `RadioGroup` (in a form), `SegmentedControl` (a view or mode, at once) |
| one of a list | `Select` (search box from 8 options) |
| several of a list | `MultiSelect` (chips); 2-6 options: checkboxes in a `ChoiceGroup` |
| one of a long or server-side list, by typing | `Combobox` (`options` or `loadOptions`) |
| a date / a period / a month / a time | `DatePicker` / `DateRangePicker` / `MonthPicker` / `TimePicker` |
| a number, an amount, a percentage | `NumberInput` (`prefix="₹"`, `suffix="%"`, `stepper`) |
| a file to upload | `FileDropzone` (uploading is the task), `FileInput` (one file in a form row) |
| a profile picture | `AvatarUpload` |
| a password | `PasswordInput` (`showStrength` for a new one) |

All of them open their list or calendar in the same popover (portalled above dialogs, flipping
up near the bottom of the window, as wide as a select, scrolling when long) and as a sheet from
the bottom of the screen on a phone. Escape closes it without leaving a dialog around it.

### Select, MultiSelect, Combobox
```tsx
const STATUSES: SelectOption[] = [
  { value: 'draft', label: 'Draft', color: 'var(--color-text-faint)' },
  { value: 'paid', label: 'Paid', icon: CheckCircle2, description: 'Money received' },
];
<Field label="Status"><Select value={status} onValueChange={setStatus} options={STATUSES} /></Field>
<Field label="Tags"><MultiSelect value={tags} onChange={setTags} options={TAGS} max={5} /></Field>
<Field label="Customer">
  <Combobox value={customerId} onChange={(id, option) => setCustomerId(id)}
    loadOptions={(q, signal) => api.get<Page>('/customers', { search: q }).then((p) => p.items.map(toOption))} />
</Field>
```
- `SelectOption`: `value`, `label` (text: searched and typed to), `description`, `icon`,
  `color` (a token: a dot), `disabled`, `group` (a heading).
- `Select`: `value`/`defaultValue`, `onValueChange(value, option)` or `onChange(event)` (the
  native select's event, `event.target.value`), `options` or `<option>`/`<optgroup>` children,
  `placeholder`, `searchable` (default from 8 options), `clearable`, `name`, `required`,
  `disabled`, `controlSize`. A hidden native select carries the value, so it submits with a
  form and takes part in validation; screens written for the old native Select still work.
  Keyboard: arrows, Home/End, Page Up/Down, typing letters, Enter/Space, Escape.
- `MultiSelect`: `value: string[]`, `onChange(values, options)`, `max`; typing filters,
  Backspace removes the last chip, the list stays open while choosing.
- `Combobox`: `value: string | null`, `onChange(value, option)`, `options` (filtered locally,
  `maxResults` 50) or `loadOptions(query, signal)` (debounced, `minChars`), `selectedOption`
  (the value's label before the list loads), `allowCustomValue`.

### Dates and times
```tsx
<Field label="Due date"><DatePicker value={due} onChange={setDue} min={today()} /></Field>
<Field label="Period"><DateRangePicker value={range} onChange={setRange} /></Field>
<MonthPicker aria-label="Month" value={month} onChange={setMonth} controlSize="sm" />
<Field label="Start"><TimePicker value={start} onChange={setStart} step={30} min="08:00" max="20:00" /></Field>
```
Values are ISO text, as the API and native inputs exchange them: `"2026-11-21"`, `"2026-11"`,
`"14:30"`, `{ from, to }`. `DatePicker` takes a typed date in the person's format
("21/11/2026", "21 Nov 2026", or ISO) or opens a calendar (button or Alt+Down); `min`, `max`,
`isDateDisabled(day)`. `DateRangePicker`: two months (one on a phone) and quick ranges
(`presets`, `DEFAULT_RANGE_PRESETS`, `false` for none), `names={['from','to']}` for a form.
`MonthPicker`: a year of months. `TimePicker`: a Select of times every `step` minutes in the
locale's clock. `Calendar` is the grid alone. Calendars: arrows by day and week, Home/End,
Page Up/Down by month (Shift: by year), Enter. Helpers: `today()`, `addDays`, `addMonths`,
`startOfMonth`, `endOfMonth` (ISO text in, ISO text out).

### Formats
`useFormat()` gives `formatDay(iso)`, `formatDateTime(value, options?)`, `formatRelative(value)`,
`formatNumber(n, options?)`, `locale`, `timeZone`, in the person's locale, time zone, date and
number format (Account > Profile; the layout's `FormatProvider`). Show every date and number
with them, never with `toLocaleString()` alone; the pickers already do.

### Numbers, passwords, files, pictures
```tsx
<Field label="Price"><NumberInput prefix="₹" precision={2} min={0} value={price} onChange={setPrice} /></Field>
<Field label="Discount"><NumberInput suffix="%" min={0} max={100} stepper value={pct} onChange={setPct} /></Field>
<Field label="New password"><PasswordInput showStrength autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
<Field label="Receipts" hint="Photos or PDFs.">
  <FileDropzone accept="image/*,.pdf" maxSize={5 * 1024 * 1024} multiple value={files} onChange={setFiles}
    progress={(file) => uploads[file.name]} onReject={(r) => toast.error(r[0].reason)} />
</Field>
<Field label="Contract"><FileInput accept=".pdf" value={file} onChange={setFile} /></Field>
<AvatarUpload name={user.full_name} src={avatarUrl} onUpload={upload} onRemove={remove} />
```
- `NumberInput`: typed in the person's number format, shown grouped, `min`/`max`/`step`
  (arrows; Shift or Page Up/Down ten times), `precision`, `prefix`, `suffix`, `stepper`,
  `grouping`; value `number | null`.
- `PasswordInput`: an Input with show/hide; `showStrength` (`passwordStrength(pw)` is the
  estimate: a hint, the server decides).
- `FileDropzone`: drop or browse (a real file input: keyboard and label work), accepted types
  and size shown and enforced with a message, files listed with a thumbnail, size, `progress`
  and remove. `FileInput`: the same in an Input-sized row. Both submit with a plain form too.
- `AvatarUpload`: the circle (photo or initials), upload/change/remove, drop on it; photos are
  shrunk in the browser (`resize`, `downscaleImage`), never cropped. `Avatar name src size`.

## Actions and navigation
`Button` (`primary` one per screen, `secondary`, `ghost`, `danger`; `icon`, `iconEnd`,
`loading`, `block`), `IconButton` (`icon` + `label`, its accessible name), `LinkButton` (a link
that looks like a button), `Menu` + `MenuItem` (`onSelect` or `to`, `danger`), `MenuSeparator`,
`MenuHeader` (row actions: `<Menu label={`Actions for ${row.number}`}>`), `Tabs` (+ `TabPanel`,
arrow keys; `orientation="vertical"` for a settings side navigation, a row on a phone),
`SegmentedControl` (`label`, `options` with `icon`, `iconOnly`, `size`, `block`: a view or a
mode that applies at once), `Popover` (`trigger`, `label`, children or `(close) => ...`: a small
panel of filters or settings; focus moves in, Escape returns it), `Tooltip` (short help on a
focusable element), `CommandMenu` + `CommandMenuButton` (Ctrl/⌘+K quick navigation: the layout
lists every screen of the person's role from the feature registry, the account pages and a few
actions; `items` with `to` or `onSelect`, `group`, `keywords`), `Sidebar`, `Brand`, `NavGroup`,
`NavItem` (the layout uses them).

## Pages, lists, panels and feedback
`PageHeader` (`title`, `description`, `actions`, `back`), `Card`, `CardHeader`, `CardBody`,
`CardFooter`, `StatCard`, `Toolbar` + `ToolbarSpacer` (a `SearchField`, filter `Select`s,
`MonthPicker`s or `DateRangePicker`s with `aria-label` and `controlSize="sm"` or default),
`DataTable` (`columns`, `rows`, `rowKey`, `loading`, `empty`, `onRowClick`, `label`; numbers
`align: 'right'`), `Pagination`, `Badge` (`tone` neutral/primary/info/success/warning/danger,
`variant` soft/solid/outline, `size`, `dot`, `icon`), `StatusPill` (a record's state with a dot;
`pulse` while in progress), `Progress` (`value`/`max` or none for unknown length, `label`,
`showValue`, `tone`, `size`), `Avatar`, `Alert`, `EmptyState` (`icon` or `illustration` drawn in
`currentColor`, `title`, `description`, `action`, `secondaryAction`, `size="sm"` in a card),
`ErrorState` (`onRetry`), `LoadingState`, `Skeleton`, `SkeletonText`, `Spinner`, `Modal`
(`title`, `description`, `footer`, `size`; focus stays inside; a sheet on a phone; a form
inside: `<Form id="x">` and the footer's `<Button type="submit" form="x">`), `Drawer` /
`SidePanel` (the same from the side: a record's details beside its list, `side`, `size`
sm/md/lg), `ConfirmDialog`, `useToast()` (`success`, `error`, `info`), `SafeHtml` (rich text,
cleaned).

## Component tokens (for UI styles)
The top of `components.css` defines what each part is made of; a UI style (`style.css`)
restyles the app by changing these, never heights or gaps:
- Popovers (select lists, calendars, Popover): `--popover-bg`, `--popover-border`,
  `--popover-border-width`, `--popover-radius`, `--popover-shadow`, `--popover-blur`,
  `--popover-max-height` (default from the `--overlay-*` tokens).
- Options: `--option-radius`, `--option-active-bg` (keyboard/hover highlight),
  `--option-selected-bg`, `--option-selected-text`. Chips: `--chip-bg`, `--chip-text`,
  `--chip-radius`.
- Calendars: `--calendar-day-size`, `--calendar-day-radius`, `--calendar-selected-bg`,
  `--calendar-selected-text`, `--calendar-range-bg`, `--calendar-today-mark`.
- File drop zones: `--dropzone-bg`, `--dropzone-border`, `--dropzone-border-style`,
  `--dropzone-border-width`, `--dropzone-radius`, `--dropzone-active-bg`,
  `--dropzone-active-border`, `--file-chip-bg`, `--file-chip-border`.
- Segmented controls: `--segmented-bg`, `--segmented-radius`, `--segmented-thumb-bg`,
  `--segmented-thumb-shadow`.
- Progress and steps: `--progress-track`, `--progress-height`, `--stepper-marker-size`,
  `--stepper-line`. Drawers: `--drawer-bg`, `--drawer-shadow`. Pictures: `--avatar-ring`.
- Tables: `--table-row-height` (tokens.css; compact density lowers it).
