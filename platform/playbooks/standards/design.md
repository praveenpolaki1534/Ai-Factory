## Production standards: screen design

The client judges the product by how its screens look and feel. A screen that works but looks like
a list of boxes is not done: aim for a polished, modern SaaS product, the quality of the best
tools in its domain. Use the project's design system (the kit's components in
`frontend/src/components` and the tokens in `frontend/src/styles`, themed on the Look and feel
page); add a small shared component there when a pattern repeats, never one-off styles in a page.

Every screen
- A page header: title, one line saying what the page is for, and the one primary action on the
  right. Below it, when the page shows a collection, a toolbar: search, filters as compact chips
  or a segmented control, and a view switch when there are views.
- One primary action per screen; secondary actions are outline or ghost buttons; destructive and
  rare actions live in a "…" menu (an icon button with an accessible name), never a row of
  buttons.
- Surfaces: the project's chosen UI style governs them (its guide is in your context as
  "UI style", its rules in `frontend/src/styles/style.css`): cards, panels, buttons, inputs,
  shadows, borders, blur and backgrounds follow it on every screen, with the theme's tokens only.
  Without a chosen style (minimalism): content on cards (soft border, the theme's radius and
  shadow) on the tinted page background. Either way: 16 px inside cards, 24 px between sections;
  aligned to one grid. Interactive cards lift slightly on hover (150 to 200 ms) and show a
  pointer.
- People are an `Avatar` (initials on a colour from the name) beside their name, everywhere.
- Status, priority and dates are compact chips with an icon or a coloured dot and their label
  (colour never alone): overdue in the danger colour, due soon in the warning colour.
- Loading shows skeletons in the shape of the content; empty shows an icon, a helpful sentence
  and the action that fills it; errors say what happened and offer a retry.
- Feedback for every action: a toast after it succeeds or fails, the button busy while it runs.
- Sentence case everywhere; buttons say what they do ("Create task", not "Submit"); counts read
  as text ("3 tasks").

By kind of screen
- A board (kanban): each column header has the status's coloured dot, its name, a count pill and
  an add button; column bodies are a tinted lane, the columns scroll sideways on small screens.
  Cards are compact: the title (two lines at most), then one meta row with the assignee's
  avatar, the priority chip and the due date chip; change status by dragging or from the card's
  "…" menu, never a full-width select on every card. An empty column is a dashed drop zone.
- A list of records: a table with the main thing first (an avatar or icon and the name, with a
  secondary line), status as a chip, numbers right-aligned, a hover state on rows, row actions in
  a "…" menu, and paging under it. On small screens rows become cards.
- A detail page: a breadcrumb or back link; the main column holds the description and the
  activity (comments as a timeline with avatars and relative times); a side panel lists the
  properties as label and value rows (status, assignee, priority, dates) with inline editing.
- A dashboard: greet the person; three or four stat cards (icon in a tinted circle, the value,
  the label, a trend); then what needs their attention (their items, due soon, overdue) and a
  recent activity feed. Charts only where they answer a question.
- A form: sections on a card with a title each, two columns on wide screens, labels above
  inputs, hints under them, inline validation, the primary action bottom right with cancel next
  to it.

Keep tests working: when you change how a screen looks, keep its labels, accessible names, link
and button texts and `data-testid` attributes as they are; the unit and end-to-end tests find the
screen by them.
