## UI style: Spatial UI

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.
It is a browser approximation: depth is drawn with layered shadows and gentle tilt, not 3D.

Signature
- Floating layers in a lit room: a spotlight from above, panels hovering at different depths
  with long volumetric shadows, a sidebar and top bar detached from the window's edges, and
  cards that tilt towards the viewer when pointed at.

Typography
- Manrope for headings and text (self-hosted, OFL): wide and airy. Extra-bold display type for
  heroes, bold headings with tight tracking, regular text; no uppercase labels.

Surfaces
- Cards: slightly translucent surface, a faint edge, four-layer shadows that grow with depth,
  radius of the theme plus 10 px. Dialogs float highest with the deepest shadow.
- The sidebar and top bar float inside the window with margins and their own shadows on wide
  screens; the page is a lit room (light from above, a darker floor). Stat tiles stand like a
  shelf tilted back in perspective and straighten on hover. Charts use `var(--chart-1..6)`.

Layout
- Think in depth: the page background, then content panels, then floating tools, then dialogs.
  Leave air (24 px+) around floating panels so their shadows read. Icons at 1.75 px.

Motion
- Layers rise into place from below with a slight backward tilt (760 ms, 80 ms apart); stat
  cards tilt and lift 6 px on hover; dialogs swing forward from depth.

Sign-in pages
- The `collage` layout: a floating form card on the left, and on the right the app's own
  screens (its modules as a mini dashboard) layered at three depths with the domain
  illustration in front, all following the pointer at their own depth (parallax). Change words
  in `src/auth/brand.ts`, not the layout.

Do
- Use depth to show hierarchy: the more important or temporary, the higher it floats.
- Keep layers few (three at most on a screen).
Don't
- Tilt text people must read for long, add depth to every small element, or stack blur.
- Animate the background or move layers without the pointer.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA), inputs keep visible borders, focus rings stay visible,
  reduced motion stops the entrance, tilt and parallax.
