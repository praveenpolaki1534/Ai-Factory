# End-to-end tests: one per user story

Each test opens the running application in a browser and walks through one user story, one
acceptance criterion at a time. The platform runs them against the built web app served by the API
(`FRONTEND_DIST`) on a new database, at the end of every sprint, and records them as the phase's
demo video: each test is one clip, and each `step(...)` is a caption in it.

## The contract

A test file is `e2e/test_<story>.py`. It names the story it demonstrates and has one or more
`test_*` functions that take any of `page`, `app` and `step`:

```python
"""REQ-0003 Place an order: a customer orders products and sees the order confirmed."""

from playwright.sync_api import expect

STORY = "REQ-0003"  # the user story's key (REQ-...)


def test_place_an_order(page, app, step):
    step("AC-0003.1 A signed-in customer adds a product to the cart")
    app.sign_in(page)
    page.get_by_role("link", name="Products").click()
    page.get_by_role("button", name="Add to cart").first.click()
    expect(page.get_by_text("1 item")).to_be_visible()

    step("AC-0003.2 Placing the order shows its number")
    page.get_by_role("button", name="Place order").click()
    expect(page.get_by_text("Order placed")).to_be_visible()
```

- `page`: a Playwright page (1280 x 800). Find elements the way a person does: `get_by_role`,
  `get_by_label`, `get_by_text`. Assert with `expect(...)`: it waits for the screen to update.
- `app.url(path)`: the address of a path of the running application. `app.sign_in(page)` signs
  in as the administrator created at startup (`ADMIN_EMAIL`, `ADMIN_PASSWORD`);
  `app.sign_in(page, email, password)` as anyone else. `page.request` calls the API directly,
  to create what a test needs before it starts.
- `step(text)`: starts the next acceptance criterion. Begin the text with its key (`AC-0003.1`)
  and say what a person sees happen; it is the caption of the demo.
- The database is new for each run of the tests, empty but for the administrator, and shared by
  all of them: a test creates its own data, through the screens or the API, and does not depend
  on another test.
- A test checks behaviour a person sees; unit and API tests (`tests/`) check the rest.

Use the names the screens show. The screens exist before their tests: read each screen's code
and its feature's `frontend/src/features/<name>/SCREENS.md` (each screen's route, heading and
the exact names of its buttons, links, tabs and fields), and copy the names from there. An
acceptance criterion describes behaviour; its wording is not a button's name.

Three mistakes fail these tests while the screens work:
- A name guessed or matched by substring: `get_by_role("link", name="Board")` also finds "Team
  Task Board", and `get_by_label(re.compile("^Discount"))` finds "Discount" and "Discount %".
  Pass the whole visible name with `exact=True`; when an element's text holds data, narrow the
  search to its region first (`get_by_test_id("column-todo").get_by_...`,
  `get_by_role("row").filter(has_text=...)`).
- Data created through `page.request` after a page loaded is not on that page: the app shows what
  it fetched (and caches it). Create the data first, then open the page with
  `page.goto(app.url(...))`, or `page.reload()` after creating it.
- The tests share one database and run one after another: give what a test creates its own email
  and title (add a short random suffix), and never count rows another test may have added.

The unit tests never collect this folder (`testpaths = ["tests"]`).
