## UI style: Skeuomorphism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Familiar, physical metaphors: a desk of cards, tabs like folder tabs, a toolbar like a bar.

Surfaces
- The page has a faint linen texture (CSS gradients only, no images). Cards have a gentle
  top-to-bottom gradient, a solid border, an inner highlight on the top edge and a soft drop
  shadow; card headers are a slightly darker band.
- Buttons are bevelled: a vertical gradient, a light top edge, a small drop shadow; they press in
  (inset shadow) when active. Inputs are recessed with an inner shadow. Badges and icons are glossy.

Typography
- The theme's fonts; titles get a one-pixel embossed text shadow (light in light mode, dark in
  dark mode), body text none.

Motion
- Press and release feedback only (100 to 150 ms).

Do
- Keep the materials subtle; real objects are rarely saturated.
Don't
- Use images for textures, photographic backgrounds, or more than one material per surface.

Accessibility guard
- Text keeps the theme's text colours and gradients stay within a few percent of the surface so
  contrast holds; interactive elements keep borders and visible focus rings; reduced motion stops
  motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
