import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { PreviewPage } from "@/features/preview/PreviewPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const PROJECT_BODY = { id: PROJECT, name: "Shopfront", my_role: "editor", status: "developing" };
const ALL_PREVIEW_OPS = [
  "GET /api/v1/projects/{project_id}/preview",
  "POST /api/v1/projects/{project_id}/preview/start",
  "POST /api/v1/projects/{project_id}/preview/stop",
  "POST /api/v1/projects/{project_id}/preview/restart",
  "POST /api/v1/projects/{project_id}/preview/{preview_id}/url",
];

function renderPreview() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const store = createExecutionStore(PROJECT);
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/preview", element: <PreviewPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/preview`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={store}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
  return store;
}

describe("preview page", () => {
  it("starts the preview and shows each service's real status", async () => {
    let started = false;
    const requests = stubApi({
      ...catalogRoute(ALL_PREVIEW_OPS),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/preview`]: () =>
        started
          ? {
              status: 200,
              body: {
                sandbox: { id: "sb_1", status: "provisioning" },
                sessions: [
                  {
                    id: "pv_1",
                    service_name: "frontend",
                    status: "starting",
                    container_port: 5173,
                    url: null,
                  },
                ],
              },
            }
          : { status: 200, body: { sandbox: null, sessions: [] } },
      [`POST ${BASE}/preview/start`]: () => {
        started = true;
        return {
          status: 202,
          body: { sandbox: { id: "sb_1", status: "provisioning" }, sessions: [] },
        };
      },
    });
    renderPreview();

    expect(
      await screen.findByRole("heading", { name: "The preview is not running" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start preview" }));

    expect(
      await screen.findByRole("heading", { name: "The preview is starting" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Starting").length).toBeGreaterThan(0);
    const start = requests.find((r) => r.method === "POST" && r.path === `${BASE}/preview/start`);
    expect(JSON.parse(start?.body ?? "{}")).toEqual({ ref: "head", services: null });
  });

  it("loads exactly the URL the API issued into the frame", async () => {
    const issued = "https://pv-0192abcd.preview.example.test/?aifp_pt=signed-token";
    const requests = stubApi({
      ...catalogRoute(ALL_PREVIEW_OPS),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/preview`]: {
        status: 200,
        body: {
          sandbox: { id: "sb_1", status: "running" },
          sessions: [
            {
              id: "pv_1",
              service_name: "frontend",
              status: "running",
              container_port: 5173,
              url: null,
            },
            {
              id: "pv_2",
              service_name: "backend",
              status: "running",
              container_port: 8000,
              url: null,
            },
          ],
        },
      },
      [`POST ${BASE}/preview/pv_1/url`]: { status: 200, body: { url: issued, expires_in: 300 } },
    });
    renderPreview();

    const frame = await screen.findByTitle("Preview of frontend");
    expect(frame).toHaveAttribute("src", issued);
    expect(frame).toHaveAttribute(
      "sandbox",
      "allow-scripts allow-forms allow-same-origin allow-popups",
    );
    expect(screen.getByTitle("Preview URL")).toHaveTextContent(
      "https://pv-0192abcd.preview.example.test",
    );
    expect(requests.filter((r) => r.path === `${BASE}/preview/pv_1/url`)).toHaveLength(1);
  });

  it("explains which endpoint is missing instead of showing a fake preview", async () => {
    const requests = stubApi({
      ...catalogRoute([]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
    });
    renderPreview();

    expect(
      await screen.findByText("Live application preview is not served by the API yet"),
    ).toBeInTheDocument();
    expect(screen.getByText("GET /api/v1/projects/{project_id}/preview")).toBeInTheDocument();
    await waitFor(() => {
      expect(requests.some((r) => r.path === "/api/v1/openapi.json")).toBe(true);
    });
    expect(requests.some((r) => r.path === `${BASE}/preview`)).toBe(false);
    expect(screen.queryByRole("button", { name: "Start preview" })).not.toBeInTheDocument();
  });
});
