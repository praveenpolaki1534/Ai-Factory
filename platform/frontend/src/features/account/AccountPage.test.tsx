import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AccountPage } from "@/features/account/AccountPage";
import { describeAgent } from "@/features/account/agent";
import { problem, stubApi } from "@/test/api-stub";
import { WithSession } from "@/test/session";

const CHROME_WINDOWS =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36";
const FIREFOX_MAC =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:140.0) Gecko/20100101 Firefox/140.0";

const SESSIONS = {
  items: [
    {
      id: "s1",
      ip: "203.0.113.7",
      user_agent: CHROME_WINDOWS,
      created_at: "2026-11-10T09:00:00.000Z",
      last_seen_at: "2026-11-12T09:00:00.000Z",
      current: true,
    },
    {
      id: "s2",
      ip: "198.51.100.4",
      user_agent: FIREFOX_MAC,
      created_at: "2026-11-01T09:00:00.000Z",
      last_seen_at: "2026-11-05T09:00:00.000Z",
      current: false,
    },
  ],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <WithSession>
        <AccountPage />
      </WithSession>
    </QueryClientProvider>,
  );
}

describe("account settings", () => {
  it("names devices from their user agent", () => {
    expect(describeAgent(CHROME_WINDOWS)).toBe("Chrome on Windows");
    expect(describeAgent(FIREFOX_MAC)).toBe("Firefox on macOS");
    expect(
      describeAgent(
        "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/141.0 Mobile Safari/537.36",
      ),
    ).toBe("Chrome on Android");
    expect(describeAgent("curl/8.9.1")).toBe("Script");
    expect(describeAgent(null)).toBe("Unknown device");
  });

  it("lists sessions and signs out another one", async () => {
    const requests = stubApi({
      "GET /api/v1/auth/sessions": { status: 200, body: SESSIONS },
      "DELETE /api/v1/auth/sessions/s2": { status: 204 },
    });
    renderPage();
    const sessions = await screen.findByRole("region", { name: "Signed-in sessions" });
    expect(await within(sessions).findByText("Current")).toBeInTheDocument();
    expect(within(sessions).getByText(/this browser/)).toBeInTheDocument();
    fireEvent.click(within(sessions).getByRole("button", { name: "Sign out Firefox on macOS" }));
    await waitFor(() => {
      expect(
        requests.some((r) => r.method === "DELETE" && r.path === "/api/v1/auth/sessions/s2"),
      ).toBe(true);
    });
    // The current session cannot be signed out from the list.
    expect(
      within(sessions).queryByRole("button", { name: /Sign out Chrome/ }),
    ).not.toBeInTheDocument();
  });

  it("changes the password and shows the server's field error", async () => {
    let attempt = 0;
    const requests = stubApi({
      "GET /api/v1/auth/sessions": { status: 200, body: SESSIONS },
      "POST /api/v1/auth/password/change": () => {
        attempt += 1;
        if (attempt === 1) {
          const wrong = problem(422, "validation_failed", "Invalid input");
          return {
            status: 422,
            body: {
              ...wrong.body,
              errors: [
                {
                  loc: ["body", "current_password"],
                  msg: "Current password is incorrect",
                  type: "invalid_password",
                },
              ],
            },
          };
        }
        return { status: 200, body: { csrf_token: "new" } };
      },
    });
    renderPage();
    const form = await screen.findByRole("region", { name: "Password" });
    fireEvent.change(within(form).getByLabelText("Current password"), {
      target: { value: "old-secret-1" },
    });
    fireEvent.change(within(form).getByLabelText("New password"), {
      target: { value: "a-much-longer-passphrase" },
    });
    const submit = within(form).getByRole("button", { name: "Change password" });
    fireEvent.change(within(form).getByLabelText("Repeat the new password"), {
      target: { value: "different" },
    });
    expect(within(form).getByText("The passwords differ")).toBeInTheDocument();
    expect(submit).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Repeat the new password"), {
      target: { value: "a-much-longer-passphrase" },
    });
    fireEvent.click(submit);
    expect(await within(form).findByText("Current password is incorrect")).toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText("Current password"), {
      target: { value: "old-secret-2" },
    });
    fireEvent.click(submit);
    await waitFor(() => {
      expect(within(form).getByLabelText("Current password")).toHaveValue("");
    });
    const posts = requests.filter((r) => r.method === "POST");
    expect(JSON.parse(posts.at(-1)?.body ?? "{}")).toEqual({
      current_password: "old-secret-2",
      new_password: "a-much-longer-passphrase",
    });
  });

  it("saves the display name", async () => {
    const requests = stubApi({
      "GET /api/v1/auth/sessions": { status: 200, body: SESSIONS },
      "PATCH /api/v1/auth/me": { status: 200, body: { id: "u1", display_name: "Ada Lovelace" } },
    });
    renderPage();
    const profile = await screen.findByRole("region", { name: "Profile" });
    const save = within(profile).getByRole("button", { name: /Save name/ });
    expect(save).toBeDisabled();
    fireEvent.change(within(profile).getByLabelText("Display name"), {
      target: { value: " Ada Lovelace " },
    });
    fireEvent.click(save);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      display_name: "Ada Lovelace",
    });
  });
});
