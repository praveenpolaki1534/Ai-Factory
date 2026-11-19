"""Sign in: a person signs in with their email and password and reaches the application."""

from playwright.sync_api import expect

STORY = "Sign in"


def test_sign_in(page, app, step):
    step("The sign-in page asks for an email and a password")
    page.goto(app.url("/login"))
    expect(page.get_by_label("Email")).to_be_visible()
    expect(page.get_by_label("Password")).to_be_visible()

    step("A wrong password is refused with a message")
    page.get_by_label("Email").fill(app.admin_email)
    page.get_by_label("Password").fill("not-the-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_be_visible()

    step("The administrator signs in and reaches the application")
    app.sign_in(page)
    expect(page).not_to_have_url(app.url("/login"))
