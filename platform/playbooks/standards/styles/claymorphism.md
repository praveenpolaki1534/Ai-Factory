## UI style: Claymorphism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- Inflated clay: puffy, very round tiles with a soft coloured shadow below and inner light on
  the top left, on a pastel page with two big soft colour pools. Playful but tidy.

Typography
- Baloo 2 for headings and figures, Nunito for text (self-hosted, OFL): round and friendly.
  Bold headings, sentence case, no uppercase labels.

Surfaces
- Cards: radius of the theme plus 16 px, no border, a tinted drop shadow and inner highlights.
  Stat tiles take pastel tints in turn (primary, accent, warning, success) with text colour
  labels. Primary stat icons are glossy clay blobs in the brand colour.
- Buttons are pills with a darker bottom lip that squash when pressed; inputs are soft wells;
  nav items and badges are pills. Charts use `var(--chart-1..6)`: a playful, distinct palette.

Layout
- Roomy: 24 px gaps, big rounded tiles, one idea per tile; friendly empty states with an icon.
  Icons are chunky (2.25 px stroke).

Motion
- Bouncy: tiles pop up with an overshoot (640 ms, 70 ms apart), lift 4 px on hover, buttons
  squash to 95% when pressed. Fun on entry, calm afterwards.

Sign-in pages
- The `split` layout: a brand panel with the domain illustration on a tilted clay card (puffy
  shapes, soft shadow), the headline and the value points; the form in a clay card on the
  other half. Change words in `src/auth/brand.ts`, not the layout.

Do
- Use the tints to group related numbers; keep text on tints in the text colour.
- Keep corners consistent: tiles, buttons and inputs all round.
Don't
- Put clay tiles inside clay tiles or tint every surface on a screen.
- Use small, dense tables: switch to card lists on narrow screens.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA), inputs keep visible borders, focus rings stay visible,
  reduced motion stops the bounce, lift and squash.
