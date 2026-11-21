## UI style: Bento Grid

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- A keynote of tiles: rounded tiles of different sizes on one grid, a soft grey page between
  them, big numbers, and one tile in the solid brand colour that leads the eye.

Typography
- Outfit for headings and big figures, Figtree for text (self-hosted, OFL). Stat values are
  30 px Outfit with tight tracking; labels short, sentence case, above the value.

Surfaces
- Tiles: radius of the theme plus 12 px, a 1 px hairline, almost no shadow; card headers lose
  their divider. The first stat tile is solid primary with on-primary text (automatic in
  `.grid-stats`, which also makes it two columns wide). Badges are small rounded squares.
- Sidebar and top bar sit on the page grey; the active nav item is a white raised pill.

Layout
- Dashboards and home pages: `.bento-grid` (4 columns, rows of 148 px, 16 px gaps, dense) with
  `.bento-hero` (2x2: the main chart or number), `.bento-wide` (lists that need attention) and
  `.bento-tall` (activity). Every tile answers one question. Other screens keep their normal
  layout on large rounded cards. Charts use `var(--chart-1..6)` with rounded bars.

Motion
- Tiles pop in one by one (scale 0.96 to 1, a slight overshoot, 55 ms apart); interactive tiles
  lift 3 px with a deeper shadow on hover.

Sign-in pages
- The `bento` layout: a tall form tile, the headline on a brand-coloured tile, the domain
  illustration on a tinted tile, the value points, and a preview tile of the app built from its
  module names. Change words in `src/auth/brand.ts`, not the layout.

Do
- Vary tile sizes by importance; keep gaps equal; align every tile to the grid.
- Put one big number or one chart per tile, with its label and period.
Don't
- Put long tables inside small tiles, nest tiles in tiles, or fill a grid with equal tiles.
- Use more than one solid colour tile per screen.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA); tile order in the DOM follows reading order; inputs keep
  borders; focus rings stay visible; reduced motion stops the pop-in and the hover lift.
