## UI style: Claymorphism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Friendly, roomy screens on a page tinted with the primary's soft colour; chunky tiles.

Surfaces
- Cards are puffy clay: a very large radius (the theme's radius plus 12 px), a soft coloured drop
  shadow, a light inner highlight at the top left and a tinted inner shade at the bottom right.
- Buttons and inputs share one generous radius (the theme's radius plus 6 px): buttons with a
  soft drop shadow and a pressed bottom edge, inputs with a slight inner shadow; icons sit in
  rounded clay squares; navigation items are pills.

Typography
- The theme's fonts, headings bold (700); short, warm copy.

Motion
- A 1 px lift on hover and a press-in on click (150 ms); nothing loops.

Do
- Use soft colour tints from the theme (`--color-primary-soft`) for backgrounds and chips.
Don't
- Add hard borders, sharp corners or dense tables without a rounded card around them.

Accessibility guard
- Text keeps the theme's text colours; inputs and secondary buttons keep visible borders; focus
  rings are outlines that the clay shadows cannot hide; reduced motion removes the lift and squash.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
