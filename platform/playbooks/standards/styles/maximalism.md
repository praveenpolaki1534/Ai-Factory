## UI style: Maximalism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Bold, layered and dense with personality, still on one grid: big page titles, colour bands,
  offset accents. Every screen keeps one clear primary action.

Surfaces
- The page has a faint dot pattern on a primary-tinted background. Cards have 2 px borders tinted with
  the primary, and an offset accent shadow (no glow); card headers are a band of the primary's soft
  colour. Stat cards have a thick top bar, alternating primary and accent.
- Buttons have an offset accent shadow and controls 2 px borders; secondary buttons are
  outlined in the primary; badges are outlined and uppercase.

Typography
- Heavy headings (800); the page title keeps the kit's size (24 px) with a thick accent underline.

Motion
- Buttons jump with their offset shadow on hover (150 ms); no looping animation.

Do
- Use only the theme's colours (primary, accent, the status colours) mixed with transparency.
Don't
- Introduce colours outside the theme, put text over the pattern without a surface, or make
  everything compete: one hero element per screen.

Accessibility guard
- Text keeps the theme's text colours on solid surfaces; decoration never carries meaning;
  focus rings are outlines; reduced motion stops motion.
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style only restyles the component tokens (`--card-*`, `--control-*`,
  `--button-*`, `--overlay-*`) in `style.css`. Build every control from the kit's components.
