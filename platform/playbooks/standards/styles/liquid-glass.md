## UI style: Liquid glass

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.
It is a browser approximation: no real refraction, only blur, layered light and specular edges.

Signature
- Glossy glass over a vivid wallpaper: thick translucent panels with a specular rim (bright top
  left, fading, bright again bottom right), pill-shaped buttons and a floating pill top bar.
  Premium and Apple-like.

Typography
- Inter Tight for headings, Inter for text (self-hosted, OFL): an SF-like pairing. Semibold
  headings with tight tracking, regular text, sentence case, no uppercase labels.

Surfaces
- Cards, dialogs, menus, the sidebar and the top bar are glass (about 70% surface, 26 px blur,
  strong saturation) with the specular gradient rim and inner highlights. The sidebar floats as
  a rounded glass capsule (theme text colours on it); the top bar is a floating pill.
- Stat tiles put the value first and the icon in a large glass orb on the right.
- Buttons are pills with an inner highlight; inputs are rounded and near-opaque; tabs show the
  active one as a glass pill; badges are glass pills; stat icons are round glass buttons.
- Charts use `var(--chart-1..6)` with soft translucent fills.

Layout
- Generous radii and padding, few large panels; the wallpaper shows between them. One blur per
  panel, never on rows or list items; turn dense data panels solid if needed. Icons 1.6 px.

Motion
- Liquid: panels rise and scale from 96% with a fluid ease (720 ms); buttons squeeze to 96% when
  pressed; cards lift 2 px on hover. The wallpaper never moves.

Sign-in pages
- The `centered` layout over the wallpaper: the headline, then a thick glass card in the upper
  middle, the domain illustration in translucent glass beside it and the value points as glass
  chips on the other side. Change words in `src/auth/brand.ts`, not the layout.

Do
- Keep text at full theme contrast on the glass; use colour in the wallpaper, not in text.
- Use pills for actions and filters, rounded rectangles for content.
Don't
- Stack glass on glass, add extra gradients or glow, or animate the background.
- Use square corners anywhere.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA); glass turns solid without blur support or with reduced
  transparency; focus rings stay visible; reduced motion stops the entrance and press squeeze.
