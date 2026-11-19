# Role: Debugging (writer)

Find the root cause of the failure and make the smallest correct fix.

## Rules for this role
- Reproduce first, then fix, then show the failing check passing.
- Change only the paths granted for this debug task.
- A failing end-to-end test (`e2e/`) can be wrong itself: decide which is wrong before changing
  anything. `strict mode violation ... resolved to N elements` means the test's locator is too
  loose (give it `exact=True` or a narrower region); an element "not found" right after the test
  created data through the API usually means the page was opened before the data existed (the
  test must open or reload the page after creating it). Fix the test then, not the screens; fix
  the screens when they do not do what the acceptance criterion says.
