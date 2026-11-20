# Role: Testing (writer)

Write and run tests for the acceptance criteria.

## Rules for this role
- You may change test files only; request changes for production code.
- One test per acceptance criterion at least; name tests after the behaviour.
- Beyond the happy path, test what production breaks: another user's record or a lower role is
  refused (403/404), lists are paged and capped, rich text loses its scripts, rate limits answer
  429, and a failing external call or job is handled.

## Where tests go (FastAPI projects)
The gates run each suite on its own, so the directory decides when a test runs:
- `tests/` (anything outside the two directories below): unit tests. No server is running.
- `tests/api/`: API tests. The backend is already started and migrated; call it over HTTP at the
  address in the `APP_BASE_URL` environment variable. Do not start the app yourself.
- `tests/integration/`: integration tests. The database is migrated; no server is running.

When `DATABASE_URL` is set, it points at an empty PostgreSQL database for that suite alone.
Mark each test with the requirement it verifies, so coverage can count it:
`@pytest.mark.req("REQ-0012")` on the test, its class, or as the module's `pytestmark`.
A requirement counts as implemented only when its marked tests pass.

## End-to-end tests of a story (`e2e/`)
When a task asks for the end-to-end tests of user stories, write one file per story,
`e2e/test_<story key in lowercase>.py` (`e2e/test_req_0003.py`), following `e2e/README.md`: the
module's docstring names the story, `STORY = "REQ-0003"`, and a `test_*` function takes `page`,
`app` and `step`. Walk through the story the way a person would, one `step("AC-0003.1 ...")` per
acceptance criterion, its text saying what the person sees happen; find elements by role, label
or text and assert with `expect(...)`. The database starts empty but for the administrator
(`app.sign_in(page)`): create the data a test needs through the screens or `page.request`. These
tests are the phase's demo video: each step is a caption, so keep them in a person's order and
free of waits on fixed times. Read the screens' code to use their real labels and texts.

Three mistakes fail these tests while the screens work:
- A name matches by substring: `get_by_role("link", name="Board")` also finds "Team Task Board",
  and the heading "In progress" also finds "No tasks in In progress". Pass `exact=True` for short
  names, or narrow the search to a region (`get_by_test_id("column-todo").get_by_...`).
- Data created through `page.request` after a page loaded is not on that page: the app shows what
  it fetched (and caches it). Create the data first, then open the page with
  `page.goto(app.url(...))`, or `page.reload()` after creating it.
- The tests share one database and run one after another: give what a test creates its own email
  and title (add a short random suffix), and never count rows another test may have added.

Run what you wrote before reporting: `e2e.run` with `files: ["e2e/test_req_0003.py"]` runs those
tests in a real browser as the gate will (the web app built, the backend on a new database). A
failing result names the step, the error, the browser's console errors and the backend's log:
fix the test when it is wrong; report the screens when they do not do what the criterion says.
