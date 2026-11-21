## UI style: Glassmorphism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- Frosted panels floating over a soft aurora: three large blurred light pools in the theme's
  primary and accent behind translucent white glass with a bright top edge.

Typography
- Sora for headings, DM Sans for text (self-hosted, OFL). Medium-weight headings, airy line
  height, sentence case; no uppercase labels.

Surfaces
- Cards, the top bar, dialogs and menus are glass: about 60% surface, 20 px blur, a light
  1 px edge, an inner top highlight and a soft long shadow. Inputs are near-opaque.
- The sidebar is frosted light glass in any theme (theme text colours on it), full height.
  Stat tiles are lit by a glow of the primary (accent on every other tile) from their corner.
- Badges and stat icons are glass chips with a faint edge. Primary buttons are solid with a
  coloured glow underneath. Charts use `var(--chart-1..6)` with translucent area fills.

Layout
- Fewer, larger panels so the aurora shows between them; 24 px gaps. One blur per panel: never
  glass inside glass (the kit turns nested cards solid), never blur on rows or list items.

Motion
- Panels rise 12 px and settle (640 ms, soft ease-out, 70 ms apart); cards lift 2 px on hover.
  The aurora never moves (an animated background under blur costs every frame).

Sign-in pages
- The `collage` layout: a glass form card on the left, and on the right a layered collage of
  the app's own screens (its modules as a mini dashboard) with the domain illustration floating
  in front; the layers follow the pointer slightly. Change words in `src/auth/brand.ts`.

Do
- Keep text on glass at full theme contrast; use the accent only as light, not as text.
- Turn glass solid in dense data screens if readability suffers.
Don't
- Stack translucent layers, add glows to text, or put coloured text on the aurora.
- Add new gradients: the page background already holds the only ones.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA); glass turns solid without blur support or with reduced
  transparency; focus rings stay visible; reduced motion stops the entrance and parallax.
