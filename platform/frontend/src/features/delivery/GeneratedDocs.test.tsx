import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { markdownDocuments } from "@/features/delivery/documents";
import { GeneratedDocs } from "@/features/delivery/GeneratedDocs";
import { problem, type Recorded, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000006";
const BASE = `/api/v1/projects/${PROJECT}`;
const TREE = "GET /api/v1/projects/{project_id}/files";
const CONTENT = "GET /api/v1/projects/{project_id}/files/content";

function file(path: string) {
  return { path, type: "file", size: 10, language: null };
}

function tree(path: string, entries: object[]) {
  return { status: 200, body: { ref: "head", commit_sha: "c1", path, entries, truncated: false } };
}

const TREES: Record<string, { status: number; body?: unknown }> = {
  docs: tree("docs", [
    file("docs/guide.md"),
    file("docs/RELEASE_NOTES.md"),
    file("docs/API.md"),
    file("docs/diagram.png"),
    { path: "docs/adr", type: "dir", size: null, language: null },
    file("docs/adr/0001-database.md"),
  ]),
  ".ai-factory": tree(".ai-factory", [file(".ai-factory/DESCRIPTION.md")]),
  delivery: tree("delivery", [file("delivery/RELEASE_REPORT.md"), file("delivery/report.json")]),
};

function treeReply(request: Recorded) {
  const path = new URLSearchParams(request.search).get("path") ?? "";
  return TREES[path] ?? problem(404, "not_found", "Not found");
}

function contentReply(request: Recorded) {
  const path = new URLSearchParams(request.search).get("path") ?? "";
  return {
    status: 200,
    body: {
      path,
      ref: "head",
      commit_sha: "c1",
      blob_sha: "b1",
      size: 20,
      language: "markdown",
      binary: false,
      truncated: false,
      content: `# Title of ${path}\n\nBody of ${path}.`,
    },
  };
}

function renderDocs() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/delivery", element: <GeneratedDocs projectId={PROJECT} /> }],
    { initialEntries: [`/projects/${PROJECT}/delivery`] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

describe("generated documentation on the delivery page", () => {
  it("lists the repository's Markdown, the generated documents first, and renders one", async () => {
    const requests = stubApi({
      ...catalogRoute([TREE, CONTENT]),
      [`GET ${BASE}/files`]: treeReply,
      [`GET ${BASE}/files/content`]: contentReply,
    });
    renderDocs();

    const list = await screen.findByRole("list", { name: "Documents" });
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual([
      "docs/API.md",
      "docs/RELEASE_NOTES.md",
      "delivery/RELEASE_REPORT.md",
      ".ai-factory/DESCRIPTION.md",
      "docs/adr/0001-database.md",
      "docs/guide.md",
    ]);
    // The first document is shown without a click.
    const view = await screen.findByRole("region", { name: "Document docs/API.md" });
    expect(await within(view).findByText("Body of docs/API.md.")).toBeInTheDocument();

    fireEvent.click(within(list).getByRole("button", { name: "docs/guide.md" }));
    expect(await screen.findByText("Body of docs/guide.md.")).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: "docs/guide.md" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    // Read-only: nothing but reads of the head of the repository.
    expect(requests.every((r) => r.method === "GET")).toBe(true);
    const read = requests.find((r) => r.path === `${BASE}/files/content`);
    expect(read?.search).toContain("ref=head");
  });

  it("says so when the repository has no documents yet", async () => {
    stubApi({
      ...catalogRoute([TREE, CONTENT]),
      [`GET ${BASE}/files`]: problem(404, "not_found", "Not found"),
    });
    renderDocs();
    expect(
      await screen.findByText(/The repository has no Markdown documents under docs\//),
    ).toBeInTheDocument();
  });

  it("shows the problem when the repository cannot be read", async () => {
    stubApi({
      ...catalogRoute([TREE, CONTENT]),
      [`GET ${BASE}/files`]: problem(
        503,
        "service_unavailable",
        "The repository could not be read",
      ),
    });
    renderDocs();
    expect(await screen.findByRole("alert")).toHaveTextContent("The repository could not be read");
  });

  it("names the missing endpoint when the file tree is not served", async () => {
    const requests = stubApi({ ...catalogRoute([CONTENT]) });
    renderDocs();
    expect(await screen.findByText(TREE)).toBeInTheDocument();
    await waitFor(() => {
      expect(requests.some((r) => r.path === "/api/v1/openapi.json")).toBe(true);
    });
    expect(requests.some((r) => r.path.startsWith(BASE))).toBe(false);
  });
});

describe("the documents of the listed trees", () => {
  it("keeps Markdown files only, each once", () => {
    expect(markdownDocuments([undefined])).toEqual([]);
    const docs = {
      ref: "head",
      commit_sha: "c1",
      path: "docs",
      truncated: false,
      entries: [
        { path: "docs/b.md", type: "file" as const },
        { path: "docs/a.MD", type: "file" as const },
        { path: "docs/notes.md", type: "dir" as const },
        { path: "docs/DATA_MODEL.md", type: "file" as const },
      ],
    };
    expect(markdownDocuments([docs, docs])).toEqual([
      "docs/DATA_MODEL.md",
      "docs/a.MD",
      "docs/b.md",
    ]);
  });
});
