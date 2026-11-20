## UI style: Bento Grid

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Content is a set of rounded tiles of different sizes on one grid, like a bento box. Use the
  kit's grid classes: `.bento-grid` (four columns, rows of at least 140 px, 14 px gaps, dense
  packing) with `.bento-wide` (two columns), `.bento-tall` (two rows) and `.bento-hero` (two by
  two). It falls to two columns under 900 px and one under 560 px by itself.
- Dashboards and home pages: one hero tile (`.bento-hero`) with the main number or chart, stat
  tiles (`.stat-card`) around it, a wide tile for the list that needs attention, a tall tile for
  recent activity. Every tile answers one question; no tile is only decoration.
- Other screens (lists, forms, details) keep their normal layout on large rounded cards.

Surfaces
- Tiles are cards with a large radius (the theme's radius plus 10 px), a 1 px soft border and no
  heavy shadow; card headers lose their divider line. Stat tiles stack icon, value and label.
- Inputs are tinted (`--color-surface-2`) with a border; buttons and badges are softly rounded.

Typography
- Big numbers in tiles (28 to 30 px, tight letter spacing), short labels; titles in sentence case.

Motion
- Interactive tiles lift slightly on hover (150 to 200 ms); nothing else moves.

Do
- Vary tile sizes by importance; keep gaps equal; align every tile to the grid.
Don't
- Put long tables inside small tiles, nest tiles in tiles, or fill a grid with tiles of one size.

Accessibility guard
- Text keeps the theme's text colours; tile order in the DOM follows reading order (dense packing
  must not reorder meaning); inputs keep borders; focus rings stay visible; reduced motion stops
  the hover lift.
