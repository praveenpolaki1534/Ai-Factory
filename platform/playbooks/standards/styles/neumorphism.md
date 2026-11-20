## UI style: Neumorphism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Calm, spacious screens with few controls; generous padding so the soft shadows have room.

Surfaces
- Cards are the page's own colour, extruded by two soft shadows (dark to the bottom right, light
  to the top left) with a faint border. Inputs, icons and badges are pressed in (inset shadows).
- Buttons are raised and press in when active; the primary button keeps the primary colour.
- Menus, modals and toasts are raised panels of the page colour.

Typography
- The theme's fonts; semibold labels; muted text only for secondary information.

Motion
- Shadows change on press (150 ms); nothing slides or bounces.

Do
- Use the effect for a few large surfaces and the main controls.
Don't
- Rely on shadows alone to show what is clickable, or make every element raised.

Accessibility guard
- Neumorphism is low-contrast by nature, so every interactive element keeps a visible border
  (`--color-border-strong` on inputs and secondary buttons) and a visible focus ring (outline,
  not shadow); text keeps the theme's text colours; reduced motion stops motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
