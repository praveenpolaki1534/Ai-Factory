## UI style: Maximalism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- Loud and layered: bold colour blocks, a dotted page with diagonal colour bands, thick borders
  with offset accent shadows, oversized display type and italic serif accents. Confident, not
  chaotic: the content grid stays strict.

Typography
- Bricolage Grotesque for headings, figures and text; Instrument Serif italic as the display
  accent in heroes, stat labels and the sign-in headline (self-hosted, OFL). Extra-bold
  headings with tight tracking; page titles keep the kit's size and get a thick accent underline.
  Display sizes only in heroes, dashboards' greeting and the sign-in poster.

Surfaces
- Cards: 2 px brand-mixed borders, an 8 px offset accent shadow, colour-blocked headers. Stat
  tiles alternate solid primary, accent tint and warning tint (automatic in `.grid-stats`).
- Table heads are solid primary with on-primary text. Buttons are extra bold with an offset
  accent shadow and tilt slightly on hover. Badges are outlined, uppercase and bold.
- Charts use `var(--chart-1..6)`: every colour of the theme, each series distinct.

Layout
- Big blocks of content, strong rhythm: a hero or a highlighted tile at the top of key screens,
  then strict cards. Icons are chunky (2.25 px stroke).

Motion
- Blocks swing up into place (22 px, a slight rotation, a spring, 75 ms apart); cards tilt and
  lift on hover; buttons tilt when hovered and press flat.

Sign-in pages
- The `poster` layout: a striped primary block with the app's name in giant display type, the
  headline in the italic serif, the value points as tilted stickers and the illustration on a
  round plate; the form on the dotted page with an offset shadow. Change words in
  `src/auth/brand.ts`, not the layout.

Do
- Use colour blocks to rank information: one solid block per section.
- Keep body text calm: regular weight, theme text colour, normal size.
Don't
- Put text on the patterned background, rotate text people must read, or add glows.
- Use display sizes for page titles or table text.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA: on-primary on primary blocks), inputs keep visible
  borders, focus rings stay visible, reduced motion stops the swing, tilt and lift.
