## UI style: Neumorphism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- One calm plane: everything is the page colour, shaped by light from the top left. Panels and
  buttons are extruded, inputs and active items pressed in, icons sit in round raised dials.

Typography
- Lexend for headings and text (self-hosted, OFL): soft, wide and very readable. Medium
  weights, sentence case, generous spacing; colour comes from the theme's primary only.

Surfaces
- Cards, the sidebar, the top bar and dialogs share the page colour (the sidebar too, whatever
  the theme's sidebar) with paired light and dark shadows; no borders on panels. The sidebar is
  a raised slab floating on the plane; the page header sits in a pressed-in well.
- Stat tiles are centred: a big raised dial with the icon, the label, then the value.
- Inputs are inset wells and keep their visible border; buttons are raised and sink when
  pressed; badges and the active nav item are pressed in; stat icons are round raised dials.
- Charts use `var(--chart-1..6)`: soft tints of the primary and accent.

Layout
- Few controls per screen and plenty of space: shadows need 24 px or more around each shape.
  Group with raised panels, not lines; avoid dense tables (use lists of raised rows instead).

Motion
- Shapes swell into place (scale 0.97 to 1, 560 ms); panels extrude further on hover; buttons
  press in on click. Quiet and tactile, never springy.

Sign-in pages
- The `centered` layout: the headline, then one extruded card in the upper middle of the plane,
  the domain illustration inside a raised round dial on its left and the value points as
  pressed-in chips on its right. Change words in `src/auth/brand.ts`, not the layout.

Do
- Keep every interactive shape distinguishable by more than shadow: borders, icons, labels.
- Use the primary for the one action that matters on the screen.
Don't
- Put shadows on text, use extruded shapes inside extruded shapes, or colour the plane.
- Use this style for data-heavy back offices.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA), inputs keep visible borders, focus rings stay visible,
  reduced motion stops the entrance and hover motion.
