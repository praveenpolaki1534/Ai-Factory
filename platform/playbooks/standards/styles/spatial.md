## UI style: Spatial UI (approximation)

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.
A browser has no real depth: this approximates floating panels with layered depth shadows.

Layout
- Panels float at different depths in a softly lit space. On wide screens the sidebar and the top
  bar are detached from the window's edges (a margin, a large radius, their own shadow). Group
  content into a few large panels; the most important panel is nearest (deepest shadow).

Surfaces
- Cards and stat cards are slightly translucent (about 88 percent surface) with a light 12 px blur,
  a 1 px border and a stack of four shadows (contact, near, mid, far) for depth. Menus, modals and
  toasts float highest with the deepest shadows. Buttons and inputs share one radius (the theme's radius plus 4 px).
- Blur only on panels and cards, never on table rows or list items; no 3D transforms on content.

Typography
- The theme's fonts; clear hierarchy by size; avoid thin weights on translucent panels.

Motion
- Interactive panels rise a few pixels with a deeper shadow on hover (250 ms ease); nothing loops.

Do
- Keep depth meaningful: nearer means more important or temporary (menus, dialogs).
Don't
- Tilt, rotate or parallax content, or float every small element.

Accessibility guard
- Text keeps the theme's text colours on mostly opaque panels; interactive elements keep borders
  and visible focus rings; browsers without backdrop-filter get solid panels; reduced motion
  stops the rise.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
