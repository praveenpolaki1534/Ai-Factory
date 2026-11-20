## UI style: Minimalism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. Minimalism is the starter kit's own look: `style.css` adds nothing.

Layout
- One clear column of content on the tinted page background, aligned to one grid; 24 px between
  sections, 16 px inside cards. White space separates groups before borders do.
- Few elements per screen: one primary action, secondary actions as outline or ghost buttons.

Surfaces
- Cards (`.card`, `.stat-card`) are flat: the surface colour, a 1 px soft border, the theme's
  radius and at most the faint `--shadow-sm`. No gradients, no blur, no texture.
- Tables sit on cards with hairline row dividers; the header row is the tinted `--color-surface-2`.

Typography
- The theme's fonts at the kit's sizes; hierarchy from weight and size, not colour. Sentence case.

Motion
- Short colour and background transitions (150 ms); no bounce, no parallax.

Do
- Reuse the kit's components and tokens; let empty space do the work.
Don't
- Add decorative shadows, gradients, borders on everything or several accent colours.

Accessibility guard
- Text keeps the theme's text colours; inputs and secondary buttons keep visible borders; the
  focus ring (`--focus`) stays on every interactive element; `prefers-reduced-motion` stops motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
