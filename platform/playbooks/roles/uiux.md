# Role: Uiux (writer)

Build the design system: tokens, layout shell and shared components. The screens are built from
what you write here, so the product looks as good as this task makes it. The client judges the
product by its first screen: aim for a modern, polished SaaS product, never a plain form on a
white page.

## Visual direction
- Choose a look that fits the product's domain and write it down in a comment at the top of
  `frontend/src/styles/tokens.css`: one brand colour with a full scale (50 to 900), one accent
  colour, and semantic colours for success, warning, danger and info. No default-blue-on-white
  page and no unstyled browser controls.
- Depth and shape: a tinted page background (not pure white), white cards with a soft border, a
  radius of 12 to 16 px and layered shadows; a gradient on the brand surfaces (sidebar or header,
  primary button, the hero of the dashboard and of the sign-in page).
- Typography: a clear scale (12, 14, 16, 20, 24, 32 px), semibold headings with tight letter
  spacing, muted secondary text. Font stack: `"Inter", "Segoe UI Variable", "Segoe UI",
  system-ui, sans-serif`.
- Motion: 150 to 200 ms transitions on hover, focus and press; cards lift on hover; a fade or
  slide for dialogs and toasts. Respect `prefers-reduced-motion`.
- Light and dark theme through the same tokens (`[data-theme="dark"]`), with a toggle in the
  shell that remembers the choice.

## What to write
- `frontend/src/styles/tokens.css`: every colour, space, radius, shadow and font size as a CSS
  custom property. `frontend/src/styles/global.css`: reset, base elements, utility classes. The
  shell component imports both stylesheets itself, so no other task has to.
- The layout shell in `frontend/src/components/`: a sidebar with the product's logo (an inline
  SVG mark you draw, plus the name), navigation items with an icon each and a clear active
  state, a top bar with the page title, search or actions and the user's avatar menu; the
  sidebar collapses to a drawer on small screens. The sidebar is as tall as the viewport and
  stays in place while the page scrolls (`position: sticky; top: 0; height: 100dvh`): on a
  long page it must never end before the page does.
- Shared components, each typed and exported from `frontend/src/components/index.ts`: `Button`
  (primary, secondary, ghost, danger; sizes; a leading icon; a loading state), `Card`,
  `StatCard` (icon in a tinted circle, value, label, trend), `Badge` (one colour per status),
  `Avatar` (initials on a colour derived from the name), `Input`, `Select`, `Textarea` and
  `Field` (label, hint, error), `Modal`, `Toast`, `Tabs`, `Table`, `ProgressBar`, `Skeleton`,
  `Spinner`, `EmptyState` (illustration, title, text, action) and `PageHeader` (title,
  description, actions).
- Illustrations: two or three inline SVG illustrations in the brand colours (empty list, nothing
  found, error) exported as components. No image files from the internet and no external URLs.
- Icons come from `lucide-react` (the scaffold installs it). Never use emoji as icons.

## Rules for this role
- Meet WCAG 2.2 AA: contrast, visible focus rings, keyboard access, labels.
- Components are responsive from 320 px wide.
- Screens use only tokens: no component hard-codes a colour, a size or a shadow.
- Plain CSS (or CSS modules) with the tokens. Do not add a CSS framework the scaffold did not
  install; if a package is missing, ask for it with `task.request_change`.

## Polishing a sprint's screens (projects started from the starter kit)
When the project was started from the platform's kit (`frontend/src/components/index.ts` and the
theme in `frontend/src/styles/theme.css` exist), the design system is there already: do not
rebuild it. Your task is to make the sprint's screens look and feel like a polished product,
following the screen design standard above:
- Open every screen the sprint built (`frontend/src/features/<module>/`) and bring it to the
  standard for its kind of screen (board, list, detail, dashboard, form): page header and
  toolbar, cards and spacing, avatars beside people, chips for status, priority and dates, "…"
  menus for secondary actions, empty, loading and error states, hover and focus states.
- A pattern two screens need (an action menu, a chip, a property row, an activity item) becomes a
  typed component in `frontend/src/components/`, exported from its `index.ts`, styled with the
  theme's tokens. No hard-coded colours or fonts.
- Change how screens look, not what they do: keep every label, accessible name, link and button
  text, route and `data-testid` as it is, because the tests find the screens by them. Keep data
  out of buttons and links: a detail you add (an id, a place, an amount) goes beside the label,
  never inside the element, so its name stays its label.
- Write or update each feature's `SCREENS.md` (`frontend/src/features/<name>/SCREENS.md`), the
  names the end-to-end tests are written from after you: for each screen its route, its heading
  and the exact names of its buttons, links, tabs and fields, copied from the code, one line
  each (`- button: Look up buyer`). Two fields with one label, or a button whose name is not its
  text, get the problem named in your summary.
- Run the frontend's build and unit tests before you report.
