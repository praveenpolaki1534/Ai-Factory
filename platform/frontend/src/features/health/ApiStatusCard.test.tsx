import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiStatusCard } from "@/features/health/ApiStatusCard";

type Route = { status: number; body: unknown } | Error;

function stubFetch(routes: Record<string, Route>) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const route = routes[url];
    if (route === undefined) {
      return Promise.reject(new Error(`unexpected request ${url}`));
    }
    if (route instanceof Error) {
      return Promise.reject(route);
    }
    return Promise.resolve(
      new Response(JSON.stringify(route.body), {
        status: route.status,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ApiStatusCard />
    </QueryClientProvider>,
  );
}

const HEALTHY = { status: 200, body: { status: "ok", service: "api", version: "0.1.0" } };

describe("ApiStatusCard", () => {
  it("shows live and ready states from real responses", async () => {
    stubFetch({
      "/healthz": HEALTHY,
      "/readyz": {
        status: 200,
        body: {
          status: "ready",
          checks: { database: { status: "ok", detail: null } },
        },
      },
    });

    renderCard();

    expect(await screen.findByText("Up · api v0.1.0")).toBeInTheDocument();
    expect(await screen.findByText("Ready")).toBeInTheDocument();
    const checks = screen.getByRole("list", { name: "Readiness checks" });
    expect(within(checks).getByText("database")).toBeInTheDocument();
    expect(within(checks).getByText("ok")).toBeInTheDocument();
  });

  it("reports not ready with failing check details from a 503", async () => {
    stubFetch({
      "/healthz": HEALTHY,
      "/readyz": {
        status: 503,
        body: {
          status: "not_ready",
          checks: {
            database: { status: "ok", detail: null },
            migrations: { status: "fail", detail: "schema not migrated" },
          },
        },
      },
    });

    renderCard();

    expect(await screen.findByText("Not ready")).toBeInTheDocument();
    expect(screen.getByText("fail: schema not migrated")).toBeInTheDocument();
  });

  it("reports the API as unreachable on network errors instead of a fake status", async () => {
    stubFetch({
      "/healthz": new TypeError("Failed to fetch"),
      "/readyz": new TypeError("Failed to fetch"),
    });

    renderCard();

    expect(
      await screen.findByText("API unreachable: Network error: Failed to fetch"),
    ).toBeInTheDocument();
    expect(screen.getByText("Unknown: Network error: Failed to fetch")).toBeInTheDocument();
    expect(screen.queryByText("Ready")).not.toBeInTheDocument();
  });

  it("treats an unexpected body as an error", async () => {
    stubFetch({
      "/healthz": { status: 200, body: { hello: "world" } },
      "/readyz": { status: 500, body: { type: "urn:aifp:error:internal_error" } },
    });

    renderCard();

    expect(
      await screen.findByText("API unreachable: Unexpected response from /healthz (HTTP 200)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Unknown: Unexpected response from /readyz (HTTP 500)"),
    ).toBeInTheDocument();
  });
});
