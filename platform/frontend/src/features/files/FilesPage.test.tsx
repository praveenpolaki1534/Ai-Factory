import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { FilesPage } from "@/features/files/FilesPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

// Monaco needs a real browser: a marker stands in for the source view.
vi.mock("@/features/files/CodeEditor", () => {
  const Editor = ({ path, line }: { path: string; line: number | null }) => (
    <div data-testid="code-editor">
      source of {path}
      {line ? ` at line ${String(line)}` : ""}
    </div>
  );
  return { CodeEditor: Editor, default: Editor };
});

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;

const FILES: Record<string, string> = {
  "docs/architecture/overview.md": [
    "# Overview",
    "",
    "See the [requirements](../requirements.md) and [the site](https://example.com).",
    "",
    "| Service | Port |",
    "|---|---|",
    "| api | 8000 |",
  ].join("\n"),
  "docs/requirements.md": "# Requirements\n\n- [x] Sign in",
  "app/main.py": "print('hi')\n",
};

function content(path: string) {
  return {
    status: 200,
    body: {
      path,
      ref: "head",
      commit_sha: "4be1",
      blob_sha: "b10b",
      size: FILES[path]?.length ?? 0,
      binary: false,
      truncated: false,
      language: path.endsWith(".md") ? "markdown" : "python",
      content: FILES[path] ?? "",
    },
  };
}

function renderFiles(search: string) {
  stubApi({
    ...catalogRoute([
      "GET /api/v1/projects/{project_id}/files",
      "GET /api/v1/projects/{project_id}/files/content",
      "GET /api/v1/projects/{project_id}/files/diff",
    ]),
    [`GET ${BASE}`]: { status: 200, body: { id: PROJECT, name: "Shopfront", my_role: "editor" } },
    [`GET ${BASE}/runs`]: { status: 200, body: { items: [] } },
    [`GET ${BASE}/files`]: {
      status: 200,
      body: { ref: "head", commit_sha: "4be1", path: "", entries: [], truncated: false },
    },
    [`GET ${BASE}/files/content`]: (request) =>
      content(new URLSearchParams(request.search).get("path") ?? ""),
    [`GET ${BASE}/files/diff`]: {
      status: 200,
      body: {
        from: { ref: "baseline", commit_sha: "4b82" },
        to: { ref: "head", commit_sha: "4be1" },
        format: "structured",
        stats: { files_changed: 0, insertions: 0, deletions: 0 },
        files: [],
        patch: null,
        truncated: false,
      },
    },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/files", element: <FilesPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/files${search}`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

const OVERVIEW = "?open=docs%2Farchitecture%2Foverview.md";

describe("Markdown files in the code editor", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });
  afterEach(() => {
    window.localStorage.clear();
  });

  it("previews Markdown by default and switches to the source", async () => {
    renderFiles(OVERVIEW);
    const preview = await screen.findByRole("region", {
      name: "Preview of docs/architecture/overview.md",
    });
    expect(preview).toHaveTextContent("Overview");
    expect(screen.getByRole("region", { name: "Table" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Preview" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByTestId("code-editor")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Source" }));
    expect(await screen.findByTestId("code-editor")).toHaveTextContent(
      "source of docs/architecture/overview.md",
    );
    expect(screen.queryByRole("region", { name: /^Preview of/ })).not.toBeInTheDocument();
    // The choice is remembered for the next Markdown file.
    expect(window.localStorage.getItem("aifp.files.markdown-view")).toBe("source");
  });

  it("starts in the remembered view", async () => {
    window.localStorage.setItem("aifp.files.markdown-view", "source");
    renderFiles(OVERVIEW);
    expect(await screen.findByTestId("code-editor")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Source" })).toHaveAttribute("aria-pressed", "true");
  });

  it("opens a relative link's target in the editor", async () => {
    renderFiles(OVERVIEW);
    fireEvent.click(await screen.findByRole("link", { name: "requirements" }));
    expect(
      await screen.findByRole("region", { name: "Preview of docs/requirements.md" }),
    ).toHaveTextContent("Sign in");
    expect(screen.getByRole("tab", { name: /requirements\.md/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("shows the source when a line is requested, and no toggle for other files", async () => {
    renderFiles(`${OVERVIEW}&line=3`);
    expect(await screen.findByTestId("code-editor")).toHaveTextContent("at line 3");
    expect(screen.getByRole("button", { name: "Source" })).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps plain code files in the editor without a Markdown toggle", async () => {
    renderFiles("?open=app%2Fmain.py");
    expect(await screen.findByTestId("code-editor")).toHaveTextContent("source of app/main.py");
    expect(screen.queryByRole("group", { name: "Markdown view" })).not.toBeInTheDocument();
  });

  it("keeps diffs in source form: no preview toggle while comparing", async () => {
    renderFiles(`${OVERVIEW}&compare=baseline`);
    expect(await screen.findByRole("button", { name: /Close diff/ })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Markdown view" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /^Preview of/ })).not.toBeInTheDocument();
  });
});
