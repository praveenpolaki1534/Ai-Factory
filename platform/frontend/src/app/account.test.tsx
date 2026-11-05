import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { problem, stubApi } from "@/test/api-stub";

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde";
const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const SIGNED_OUT = {
  "GET /api/v1/auth/me": problem(401, "unauthenticated", "Authentication required"),
};

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
});

describe("emailed-link screens", () => {
  it("reset: takes the token from the fragment, strips it, and posts it in the body", async () => {
    const requests = stubApi({
      ...SIGNED_OUT,
      "POST /api/v1/auth/password/reset": { status: 204 },
    });
    const router = renderAt(`/reset-password#token=${TOKEN}`);

    expect(
      await screen.findByRole("heading", { name: "Choose a new password" }),
    ).toBeInTheDocument();
    expect(router.state.location.hash).toBe("");
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "copper-lantern-58" },
    });
    fireEvent.change(screen.getByLabelText("Repeat the new password"), {
      target: { value: "copper-lantern-58" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));

    expect(await screen.findByRole("heading", { name: "Password changed" })).toBeInTheDocument();
    const post = requests.find((r) => r.path === "/api/v1/auth/password/reset");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      token: TOKEN,
      new_password: "copper-lantern-58",
    });
    expect(requests.every((r) => !r.path.includes(TOKEN))).toBe(true);
  });

  it("reset: an expired link offers a new one", async () => {
    stubApi({
      ...SIGNED_OUT,
      "POST /api/v1/auth/password/reset": {
        status: 422,
        body: {
          ...problem(422, "validation_failed", "Request validation failed").body,
          errors: [
            {
              loc: ["body", "token"],
              msg: "This link is invalid or has expired.",
              type: "token_invalid",
            },
          ],
        },
      },
    });
    renderAt(`/reset-password#token=${TOKEN}`);
    fireEvent.change(await screen.findByLabelText("New password"), {
      target: { value: "copper-lantern-58" },
    });
    fireEvent.change(screen.getByLabelText("Repeat the new password"), {
      target: { value: "copper-lantern-58" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(screen.getByRole("link", { name: "Request a new link" })).toHaveAttribute(
      "href",
      "/forgot-password",
    );
  });

  it("forgot: shows the same answer whether or not the account exists", async () => {
    stubApi({ ...SIGNED_OUT, "POST /api/v1/auth/password/forgot": { status: 204 } });
    renderAt("/forgot-password");
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "who@x.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "If an account exists for who@x.test",
    );
  });

  it("invite: a signed-out visitor creates an account for the invited address and joins", async () => {
    const requests = stubApi({
      ...SIGNED_OUT,
      "POST /api/v1/invitations/lookup": {
        status: 200,
        body: {
          organization_name: "Acme",
          email: "new@acme.test",
          role: "member",
          expires_at: "2026-11-12T10:00:00.000Z",
        },
      },
      "POST /api/v1/auth/register": {
        status: 201,
        body: { organization: { id: ORG, name: "Acme", slug: "acme", role: "member" } },
      },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
    });
    const router = renderAt(`/invite#token=${TOKEN}`);

    expect(await screen.findByText("Acme", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveValue("new@acme.test");
    fireEvent.change(screen.getByLabelText("Your name"), { target: { value: "Nia" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "violet-harbour-77" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account and join" }));

    await screen.findByRole("heading", { name: "Sign in" }); // /auth/me still 401 in this stub
    const register = requests.find((r) => r.path === "/api/v1/auth/register");
    expect(JSON.parse(register?.body ?? "{}")).toEqual({
      email: "new@acme.test",
      password: "violet-harbour-77",
      display_name: "Nia",
      invite_token: TOKEN,
    });
    expect(window.localStorage.getItem("aifp.org")).toBe(ORG);
    expect(window.sessionStorage.getItem("aifp.invite")).toBeNull();
    expect(router.state.location.hash).toBe("");
  });
});
