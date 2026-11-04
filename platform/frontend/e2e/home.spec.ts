import { expect, test } from "@playwright/test";

test("home page shows the platform heading and a real API status", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "AI Factory Platform" })).toBeVisible();
  await expect(page.getByRole("region", { name: "API status" })).toBeVisible();
});
