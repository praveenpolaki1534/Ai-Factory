## UI style: Maximalism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Bold, layered and dense with personality, still on one grid: big page titles, colour bands,
  offset accents. Every screen keeps one clear primary action.

Surfaces
- The page has a dot pattern over a primary-to-accent wash. Cards have 2 px borders tinted with
  the primary, an offset accent shadow and a soft coloured glow; card headers are a gradient band
  from the primary's soft colour to the accent's. Stat cards have a thick top bar cycling
  primary, accent and warning.
- Primary buttons are a primary gradient with an offset accent shadow; secondary buttons are
  outlined in the primary; badges are outlined and uppercase.

Typography
- Heavy headings (800); the page title is large (34 px) with a thick accent underline.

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
