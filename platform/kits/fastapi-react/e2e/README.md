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
- The database is new and empty but for the administrator: a test creates its own data, through
  the screens or the API, and does not depend on another test.
- A test checks behaviour a person sees; unit and API tests (`tests/`) check the rest.

The unit tests never collect this folder (`testpaths = ["tests"]`).
