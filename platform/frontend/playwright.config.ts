import { defineConfig, devices } from "@playwright/test";

const isCI = Boolean(process.env.CI);

// Suites run against a real stack (API + Vite): set E2E_BASE_URL to the web origin.
// E2E_CHANNEL=chrome (or msedge) drives an installed browser instead of the downloaded build.
const channel = process.env.E2E_CHANNEL;
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 2 : 0,
  reporter: isCI ? "github" : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "on-first-retry",
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"], ...(channel ? { channel } : {}) } },
  ],
});
