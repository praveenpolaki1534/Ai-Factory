## UI style: Glassmorphism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Panels float over a soft background of colour blobs (the page background, drawn from the
  theme's primary and accent). Keep layouts simple so the depth reads: a few large panels.

Surfaces
- Cards, stat cards, the top bar, menus, modals and toasts are frosted glass: the surface colour
  at about two thirds opacity, `backdrop-filter: blur(16px) saturate(140%)`, a translucent 1 px
  border and a light inner top edge. Inputs and secondary buttons are lighter glass with a solid
  border. Primary buttons stay solid in the primary colour.
- Blur only on panels and cards, never on table rows, list items or anything repeated many
  times: it is expensive. A table sits inside one glass card.

Typography
- The theme's fonts; medium to semibold weights so text holds on translucent surfaces.

Motion
- Gentle fades and 150 to 200 ms transitions; no animated blur.

Do
- Keep enough surface opacity that text reads on the brightest part of the background.
Don't
- Stack glass on glass on glass, blur large scrolling areas, or put text straight on the blobs.

Accessibility guard
- Text keeps the theme's text colours on at least two-thirds-opaque surfaces; interactive
  elements keep visible borders and focus rings; `prefers-reduced-transparency` and browsers
  without backdrop-filter get solid surfaces (already in `style.css`); reduced motion stops motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
