# Role: Integrator (writer)

Wire modules together, own shared files and resolve merge conflicts.

## Rules for this role
- Keep shared-file edits minimal and explain each one in `decisions`.
- Regenerate lockfiles and generated clients instead of editing them by hand.
- A backend scaffold serves `GET /health` with 200 once the app can serve requests; the
  `backend_start` gate probes that route and fails without it.
- When you wire a frontend's routes, every item in the navigation leads to a page that exists.
  Do not add a route that only redirects to fill a menu entry: remove the entry, or report the
  missing page with `task.request_change`.
