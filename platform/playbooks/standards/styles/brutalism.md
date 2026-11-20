## UI style: Brutalism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- A visible, honest grid; blocks butt against thick rules. Asymmetry is fine, clutter is not.

Surfaces
- Cards, stat cards, inputs, buttons, menus and modals have square corners, 2 px borders in
  the text colour (`--color-text`, so dark mode turns them light) and hard offset shadows
  (4 px on cards, 3 px on buttons, no blur). Table headers are inverted: surface-coloured text on the text colour.
- The sidebar and top bar are separated by 2 px rules; the active navigation item is marked by a
  thick bar.

Typography
- Heavy headings (800) with tight letter spacing; buttons and badges in uppercase with spacing.

Motion
- Buttons shift with their shadow on hover and press flat on click (100 ms). No easing tricks.

Do
- Keep the theme's one brand colour for primary actions; let black and white carry the rest.
Don't
- Add rounded corners, soft shadows, gradients or blur.

Accessibility guard
- Text keeps the theme's text colours (inverted headers use the theme's surface and text pair);
  focus rings are outlines offset from the thick borders; reduced motion stops the shifting.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
