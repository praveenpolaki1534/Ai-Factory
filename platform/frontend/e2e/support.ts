import { randomBytes } from "node:crypto";

import { expect, type Page } from "@playwright/test";

/**
 * Helpers for suites that run against a real stack (API + Vite). Every run registers its own
 * throwaway account and organization, so suites never depend on seeded data or on each other.
 */
export interface Account {
  name: string;
  email: string;
  password: string;
  organization: string;
}

export function newAccount(): Account {
  const id = randomBytes(5).toString("hex");
  return {
    name: `E2E ${id}`,
    email: `e2e-${id}@example.test`,
    // Generated per run; never a real credential.
    password: `E2e-${randomBytes(12).toString("base64url")}-pw`,
    organization: `E2E Org ${id}`,
  };
}

export async function register(page: Page, account: Account) {
  await page.goto("/register");
  await page.getByLabel("Your name").fill(account.name);
  await page.getByLabel("Email").fill(account.email);
  await page.getByLabel("Password").fill(account.password);
  await page.getByLabel("Organization name").fill(account.organization);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: `Account: ${account.name}` })).toBeVisible();
}

/** The CSRF token the app itself would send (double-submit cookie). */
async function csrf(page: Page): Promise<string> {
  const cookies = await page.context().cookies();
  const cookie = cookies.find((c) => c.name === "aifp_csrf" || c.name === "__Host-aifp_csrf");
  if (!cookie) throw new Error("no CSRF cookie: is the page signed in?");
  return decodeURIComponent(cookie.value);
}

/**
 * Create a project through the API with the page's own session. The creation screen always
 * starts a factory run, which these suites must not do (it would spend model budget).
 */
export async function createProject(page: Page, name: string): Promise<string> {
  const origin = new URL(page.url()).origin;
  const me = await page.request.get("/api/v1/auth/me");
  const { organizations } = (await me.json()) as { organizations: { id: string }[] };
  const response = await page.request.post("/api/v1/projects", {
    headers: { "X-CSRF-Token": await csrf(page), Origin: origin },
    data: {
      organization_id: organizations[0]?.id,
      name,
      mode: "build",
      description: "Created by the end-to-end suite.",
    },
  });
  expect(response.status(), await response.text()).toBe(201);
  return ((await response.json()) as { id: string }).id;
}

/** The app shell never lets the document itself scroll (regression: stray absolute elements). */
export async function expectNoPageOverflow(page: Page) {
  // A string expression: e2e files compile without the DOM library.
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollHeight - window.innerHeight",
  );
  expect(overflow).toBeLessThanOrEqual(0);
}
