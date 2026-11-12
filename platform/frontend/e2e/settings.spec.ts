import { expect, test } from "@playwright/test";

import { expectNoPageOverflow, newAccount, register } from "./support";

test("account: rename, see this session, and change the password", async ({ page }) => {
  const account = newAccount();
  await register(page, account);
  await page.goto("/settings/account");

  const profile = page.getByRole("region", { name: "Profile" });
  await profile.getByLabel("Display name").fill(`${account.name} Renamed`);
  await profile.getByRole("button", { name: "Save name" }).click();
  await expect(
    page.getByRole("button", { name: `Account: ${account.name} Renamed` }),
  ).toBeVisible();

  const sessions = page.getByRole("region", { name: "Signed-in sessions" });
  await expect(sessions.getByText(/this browser/)).toBeVisible();
  await expect(sessions.getByText("Current")).toBeVisible();

  const password = page.getByRole("region", { name: "Password" });
  await password.getByLabel("Current password").fill("not-the-password");
  await password.getByLabel("New password", { exact: true }).fill(`${account.password}-2`);
  await password.getByLabel("Repeat the new password").fill(`${account.password}-2`);
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByText("Current password is incorrect")).toBeVisible();

  await password.getByLabel("Current password").fill(account.password);
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText("Password changed")).toBeVisible();
  // The session was reissued: the page still works without signing in again.
  await page.reload();
  await expect(page.getByRole("heading", { name: "Your account" })).toBeVisible();
});

test("organization settings load the real routing policy and budget", async ({ page }) => {
  await register(page, newAccount());

  await page.goto("/settings/routing");
  await expect(page.getByRole("heading", { name: "Model routing" })).toBeVisible();
  await expect(page.getByLabel("Tier for Implement backend")).toBeEnabled();
  await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();
  await expectNoPageOverflow(page);

  await page.goto("/settings/budget");
  await expect(page.getByRole("heading", { name: "Organization budget" })).toBeVisible();
  await expect(page.getByLabel("Limit in USD")).toBeVisible();

  // Not a platform admin: the platform policy is neither linked nor fetched.
  await page.goto("/settings");
  await expect(page.getByRole("link", { name: /Platform routing policy/ })).toHaveCount(0);
  await page.goto("/admin/routing");
  await expect(page.getByText("Platform admins only")).toBeVisible();
});
