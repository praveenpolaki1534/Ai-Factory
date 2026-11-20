## UI style: Liquid glass (approximation)

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.
A browser cannot refract light: this is an approximation with blur and layered highlights.

Layout
- Content floats on a vivid backdrop of the theme's primary and accent. The top bar is a floating
  pill on wide screens; buttons and inputs share one near-pill radius (the theme's radius
  plus 10 px).

Surfaces
- Cards, stat cards, menus, modals and toasts are glossy glass: a diagonal gradient of the surface
  colour between about 80 and 68 percent opacity, `backdrop-filter: blur(22px) saturate(180%)`,
  bright edge light (inset highlights on the top and left edges, a faint inner glow) and a soft
  drop shadow. Primary buttons are solid primary with a light top edge.
- Keep it cheap: blur only on panels and cards, never on table rows or list items; no SVG
  displacement or turbulence filters; no animated blur.

Typography
- The theme's fonts, semibold for labels on glass; generous line height.

Motion
- Soft 150 to 200 ms fades and scale on press; nothing loops.

Do
- Keep text on surfaces opaque enough to read on the brightest part of the backdrop.
Don't
- Stack glass panels more than two deep or put long scrolling lists on blurred layers.

Accessibility guard
- Text keeps the theme's text colours; interactive elements keep visible borders and focus rings;
  `prefers-reduced-transparency` and browsers without backdrop-filter get solid surfaces (already
  in `style.css`); reduced motion stops motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
