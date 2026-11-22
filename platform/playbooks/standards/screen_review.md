## Production standards: screen review

<!-- Written for the platform (G-15): the states every screen owes its user and the patterns
that make a generated application look like every other one. Not taken from another project. -->

Judge what the browser shows, not the code. `browser.check` (`sign_in: true`) each screen at
`desktop` and at `phone`; read the outline, take a screenshot only for layout or look.

States, on every screen, each one reached (an empty list, a form sent empty, a search without a
match, the action done):
- loading: a skeleton in the content's shape, never a blank page;
- empty: says what is missing and offers the action that fills it;
- error: beside its cause, says how to go on, keeps what was typed;
- success: the result shows (toast, new row, new status) without a reload.
Also: no console or page error, failed request or 5xx; no `overflow_px` on a phone.

Generic patterns fail the review: filler where the persona's main job belongs (a greeting
hero, stat cards nobody reads); gradient, glass or glow as the identity; every entity the same
table and modal; everything centred; buttons named "Submit" or "Learn more"; placeholder text
or invented figures; a control that does nothing.

Fix what you own. Report the rest in `role_payload.findings` (`[]` when clean), each `{id,
severity, confidence, category: "design", file: <the screen's source file>, summary: "<screen>,
<viewport>, <state>: <fault>", suggested_fix}`: `error` with `high` for a broken or missing
state, sideways scroll, an error the browser reported or a dead control; `warning` for look.
