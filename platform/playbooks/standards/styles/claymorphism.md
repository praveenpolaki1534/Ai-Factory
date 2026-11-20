## UI style: Claymorphism

The project's chosen UI style. It governs the surfaces of every screen; the theme still decides
colours, fonts and corners. `frontend/src/styles/style.css` holds its rules: build on them.

Layout
- Friendly, roomy screens on a page tinted with the primary's soft colour; chunky tiles.

Surfaces
- Cards are puffy clay: a very large radius (the theme's radius plus 14 px), a soft coloured drop
  shadow, a light inner highlight at the top left and a tinted inner shade at the bottom right.
- Buttons are pills with a soft drop shadow and a pressed bottom edge; inputs are rounded with a
  slight inner shadow; icons sit in rounded clay squares.

Typography
- The theme's fonts, headings heavier (750); short, warm copy.

Motion
- A small springy lift on hover and a squash on press (200 ms, overshooting ease); nothing loops.

Do
- Use soft colour tints from the theme (`--color-primary-soft`) for backgrounds and chips.
Don't
- Add hard borders, sharp corners or dense tables without a rounded card around them.

Accessibility guard
- Text keeps the theme's text colours; inputs and secondary buttons keep visible borders; focus
  rings are outlines that the clay shadows cannot hide; reduced motion removes the lift and squash.
