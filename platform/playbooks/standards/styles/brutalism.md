## UI style: Brutalism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- A raw grid: a visible 32 px grid on the page, 2 px ink borders, square corners, hard offset
  shadows in the text colour, mono labels and loud uppercase titles. Honest and high contrast.

Typography
- Space Grotesk for headings and text, JetBrains Mono for labels, buttons, badges, table heads
  and figures (self-hosted, OFL). Page and card titles are uppercase with tight tracking.

Surfaces
- Cards: 2 px ink border, 0 radius, a 6 px ink offset shadow. Table heads are ink with surface
  text. The first stat tile is solid primary, the second solid ink (automatic in `.grid-stats`).
- Buttons have an ink border and offset shadow, shift up-left on hover and press flat into the
  page. Inputs keep 2 px ink borders. Badges and icon tiles are square and outlined.
- Charts use `var(--chart-1..6)`: ink first, then primary, accent and the states; square bars.

Layout
- Strict columns aligned to the grid; dividers in ink between sections; big type does the
  hierarchy. Icons at 2.5 px stroke with square caps.

Motion
- Stepped, not eased: blocks snap into place in three steps from a 10 px offset (80 ms apart);
  hovers move by whole pixels. No fades, no blur.

Sign-in pages
- The `editorial` layout: a ruled brand bar, an oversized headline, the value points numbered
  01 to 03 over an ink rule, the illustration as an outlined figure with a hard shadow, and the
  form in an ink-bordered column. Change words in `src/auth/brand.ts`, not the layout.

Do
- Use the primary as a block colour, not a tint; keep everything else ink on paper.
- Let numbers be big and mono.
Don't
- Round corners, blur, soften shadows or add gradients.
- Use more than two block colours on one screen.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA, ink flips with dark mode), inputs keep visible borders,
  focus rings stay visible, reduced motion stops the entrance and hover shifts.
