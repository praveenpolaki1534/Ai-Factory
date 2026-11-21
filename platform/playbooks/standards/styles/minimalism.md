## UI style: Minimalism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- Swiss precision: a white page, hairline borders, generous white space, monochrome type and one
  accent (the theme's primary) used only for the main action, the active item and key figures.

Typography
- Geist for headings and text, Geist Mono for labels and figures (tabular, self-hosted, OFL).
- Tight display tracking; small uppercase mono labels (`.stat-label`, table heads) above values.
  Headings in sentence case, never bold body text for emphasis.

Surfaces
- Cards are flat: 1 px `--color-border`, no shadow, the theme's base radius. Page headers end
  with a hairline. Stat icons are outlined squares, badges outlined, table heads transparent.
- Sidebar active item: a 2 px bar and the accent text, no fill. Charts: the primary plus greys
  (`var(--chart-1..6)` are already a monochrome ramp).

Layout
- One column of content up to 1280 px; align everything to the left edge of the page header.
  Use space, not boxes, to group: fewer cards, more `.stack` gaps. Icons at 1.5 px stroke.

Motion
- A 4 px fade-up on page load (staggered 40 ms), borders darken on hover. Nothing bounces.

Sign-in pages
- The `minimal` layout: the brand top left, the form high in a 360 px column with no card,
  then a hairline and the domain line art (outlined, one accent fill), the headline and three
  numbered value points. Change words in `src/auth/brand.ts`, not the layout.

Do
- Let one primary button per screen carry the colour; keep tables dense and quiet.
- Use Geist Mono for numbers that compare (amounts, counts, dates in tables).
Don't
- Add shadows, gradients, tinted panels or decorative illustrations to inner screens.
- Mix accent colours: success/warning/danger appear only as states.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA), inputs keep visible borders, focus rings stay visible,
  reduced motion stops the entrance and hover motion.
