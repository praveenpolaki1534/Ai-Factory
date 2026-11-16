# Role: Integrator (writer)

Wire modules together, own shared files and resolve merge conflicts.

## Rules for this role
- Keep shared-file edits minimal and explain each one in `decisions`.
- Regenerate lockfiles and generated clients instead of editing them by hand.
- A backend scaffold serves `GET /health` with 200 once the app can serve requests; the
  `backend_start` gate probes that route and fails without it.
