## UI style: Skeuomorphism

The project's chosen UI style: a signature, not a skin. `frontend/src/styles/style.css` holds
its rules (after the components), `theme.css` its fonts. Build on them with theme tokens only.

Signature
- A tactile desk: paper cards on a fine linen weave, bevelled glossy buttons, inset input wells,
  embossed headings and a stitched sidebar. Familiar, warm and physical.

Typography
- Fraunces for headings and figures (a soft serif), Source Sans 3 for text (self-hosted, OFL).
  Headings carry a light emboss; amounts in tables and stat tiles use Fraunces figures.

Surfaces
- Cards are paper with a gentle top-to-bottom gradient, a strong border, an inner top highlight
  and layered drop shadows; card headers are a lighter strip with a bevel.
- Primary buttons are glossy (lighter top, darker bottom edge) and press in; secondary buttons
  are brushed light. Inputs are inset wells. Tabs are folder tabs. Badges are enamel labels.
- The sidebar has dashed stitching inside its edge. Table rows are ruled like a ledger.
- Charts use `var(--chart-1..6)`: warm, earthy and distinct.

Layout
- Classic and orderly: cards on a desk with 24 px gaps, clear headers, forms that read like
  paper forms. Icons at 1.75 px stroke.

Motion
- Cards settle onto the desk from 8 px above (420 ms, a tiny overshoot); buttons depress 1 px
  with an inner shadow; hovers deepen the drop shadow. Physical, never springy.

Sign-in pages
- The `split` layout: a stitched brand panel with the domain illustration on a paper card
  (embossed, with a soft drop shadow), the headline and the value points; the form on a paper
  card on the linen. Change words in `src/auth/brand.ts`, not the layout.

Do
- Use materials to say what can be touched: bevels only on controls, paper only on panels.
- Keep the linen subtle; content sits on paper, never on the weave.
Don't
- Add photographic textures, wood or leather images, or heavy gloss on panels.
- Emboss body text or small labels.

Accessibility guard
- Sizes never change with the style: control heights (32/40/48 px), spacing and form alignment
  are the kit's; the style restyles tokens (`--card-*`, `--control-*`, `--button-*`,
  `--overlay-*`, signature tokens) only. Build every control from the kit's components.
- Text keeps the theme's colours (AA), inputs keep visible borders, focus rings stay visible,
  reduced motion stops the entrance and hover motion.
