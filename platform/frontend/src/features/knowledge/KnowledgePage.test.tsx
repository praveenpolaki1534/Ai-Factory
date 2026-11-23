import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { KnowledgePage } from "@/features/knowledge/KnowledgePage";
import { KNOWLEDGE_DOC_OP, KNOWLEDGE_OP, KNOWLEDGE_POLL_MS } from "@/features/knowledge/queries";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-0000000000k1";
const BASE = `/api/v1/projects/${PROJECT}/knowledge`;
const COMMIT = "c0ffee1234567890c0ffee1234567890c0ffee12";
const DOCUMENTS = [
  ["PROJECT_OVERVIEW.md", "Project overview"],
  ["BUSINESS_LOGIC.md", "Business logic"],
  ["DESIGN_SYSTEM.md", "Design system"],
].map(([name, title]) => ({ name, title, bytes: 2048 }));

function ready() {
  return {
    status: "ready",
    reason: null,
    commit_sha: COMMIT,
    version_no: 1,
    generated_at: "2026-11-21T10:00:00Z",
    documents: DOCUMENTS,
    summary: {
      stack: ["React ^18.3.1", "FastAPI >=0.110"],
      languages: ["TypeScript", "Python"],
      kind: "full-stack web application",
      files: 134,
      modules: 21,
      endpoints: 15,
      tables: 0,
      components: 64,
      tokens: 167,
      databases: ["PostgreSQL"],
      services: ["AWS S3"],
      detailed_model: false,
    },
  };
}

function renderPage(search = "") {
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/knowledge", element: <KnowledgePage /> }],
    { initialEntries: [`/projects/${PROJECT}/knowledge${search}`] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("knowledge base", () => {
  it("shows what the application is made of and its documents, one at a time", async () => {
    const requests = stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: { status: 200, body: ready() },
      [`GET ${BASE}/PROJECT_OVERVIEW.md`]: {
        status: 200,
        text: "# Project overview: HRMS\n\nHRMS is a full-stack web application.\n",
        contentType: "text/markdown; charset=utf-8",
      },
      [`GET ${BASE}/DESIGN_SYSTEM.md`]: {
        status: 200,
        text: "# Design system: HRMS\n\n## Tokens\n\n| Token | Value |\n|---|---|\n| `--color-primary` | `#4338ca` |\n",
        contentType: "text/markdown; charset=utf-8",
      },
    });
    const router = renderPage();

    expect(
      await screen.findByRole("heading", { name: "Project overview: HRMS" }),
    ).toBeInTheDocument();
    const facts = screen.getByRole("region", { name: "What the application is made of" });
    expect(within(facts).getByText("full-stack web application")).toBeInTheDocument();
    expect(within(facts).getByText("FastAPI >=0.110")).toBeInTheDocument();
    expect(within(facts).getByText("PostgreSQL")).toBeInTheDocument();
    expect(within(facts).getByText("64")).toBeInTheDocument(); // UI components
    expect(within(facts).getByText(/not read in detail yet/)).toBeInTheDocument();
    expect(within(facts).getByText("c0ffee1")).toBeInTheDocument();

    const nav = screen.getByRole("navigation", { name: "Knowledge documents" });
    expect(within(nav).getByRole("button", { name: /Project overview/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
    fireEvent.click(within(nav).getByRole("button", { name: /Design system/ }));
    expect(await screen.findByText("--color-primary")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?doc=DESIGN_SYSTEM.md");
    // Only the documents asked for were fetched.
    expect(requests.filter((r) => r.path.startsWith(`${BASE}/`)).map((r) => r.path)).toEqual([
      `${BASE}/PROJECT_OVERVIEW.md`,
      `${BASE}/DESIGN_SYSTEM.md`,
    ]);
  });

  it("says what changed since the previous version", async () => {
    const changed = ready();
    stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: {
        status: 200,
        body: {
          ...changed,
          summary: {
            ...changed.summary,
            changes: { endpoints: { added: 3, removed: 1 }, tables: { added: 1, removed: 0 } },
            changes_since: "d00d" + "0".repeat(36),
          },
        },
      },
      [`GET ${BASE}/PROJECT_OVERVIEW.md`]: {
        status: 200,
        text: "# Overview\n",
        contentType: "text/markdown",
      },
    });
    renderPage();
    expect(
      await screen.findByText(/endpoints \+3 −1, tables \+1\. The project overview lists them\./),
    ).toBeInTheDocument();
    expect(screen.getByText("d00d000")).toBeInTheDocument();
  });

  it("opens the document the link names, and says while the knowledge base is built", async () => {
    let calls = 0;
    stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: () => {
        calls += 1;
        return calls === 1
          ? { status: 200, body: { ...ready(), status: "pending", documents: [], summary: {} } }
          : { status: 200, body: ready() };
      },
      [`GET ${BASE}/BUSINESS_LOGIC.md`]: {
        status: 200,
        text: "# Business logic: HRMS\n",
        contentType: "text/markdown",
      },
    });
    renderPage("?doc=BUSINESS_LOGIC.md");
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Reading the code of commit c0ffee1",
    );
    await waitFor(
      () => {
        expect(screen.getByRole("heading", { name: "Business logic: HRMS" })).toBeInTheDocument();
      },
      { timeout: 8000 },
    );
  }, 15_000);

  it("says why a build failed, and stops asking until it can be tried again", async () => {
    let calls = 0;
    stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: () => {
        calls += 1;
        return {
          status: 200,
          body: {
            ...ready(),
            status: "failed",
            reason: "The last build stopped: it failed on each of 2 deliveries (OSError: disk).",
            retry_at: "2026-11-23T10:10:00Z",
            documents: [],
            summary: {},
          },
        };
      },
    });
    renderPage();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("could not be built");
    expect(alert).toHaveTextContent("it failed on each of 2 deliveries (OSError: disk)");
    expect(alert).toHaveTextContent(/Opening this page after .+ builds it again\./);
    expect(screen.queryByRole("status")).toBeNull();
    await new Promise((resolve) => setTimeout(resolve, KNOWLEDGE_POLL_MS + 500));
    expect(calls).toBe(1); // a failed build is not polled
  }, 15_000);

  it("explains a project without code, and a document that failed", async () => {
    stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: {
        status: 200,
        body: {
          status: "unavailable",
          reason: "The knowledge base is built from the project's code; it has none yet",
          documents: [],
          summary: {},
        },
      },
    });
    renderPage();
    expect(await screen.findByText("No code to read yet")).toBeInTheDocument();
    expect(screen.getByText(/it has none yet/)).toBeInTheDocument();
  });

  it("shows the problem when a document cannot be read", async () => {
    stubApi({
      ...catalogRoute([KNOWLEDGE_OP, KNOWLEDGE_DOC_OP]),
      [`GET ${BASE}`]: { status: 200, body: ready() },
      [`GET ${BASE}/PROJECT_OVERVIEW.md`]: problem(
        409,
        "precondition_failed",
        "Precondition failed",
        "The knowledge base is being built; ask again shortly",
      ),
    });
    renderPage();
    expect(await screen.findByText(/being built; ask again shortly/)).toBeInTheDocument();
  });

  it("waits for the backend when the endpoint is not served", async () => {
    stubApi({ ...catalogRoute([]) });
    renderPage();
    expect(await screen.findByText(/The application knowledge base/)).toBeInTheDocument();
  });
});
