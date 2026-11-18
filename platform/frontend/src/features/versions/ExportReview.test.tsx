import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { VersionsPage } from "@/features/versions/VersionsPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/exports",
  "POST /api/v1/projects/{project_id}/exports",
];
const REASON = "Development defaults and test fixtures, not real credentials.";

function exportJob(scan: Record<string, unknown> | null, error: Record<string, unknown> | null) {
  return {
    id: "01a1a7f7-6666-7000-8000-000000000006",
    kind: "source_zip",
    status: error ? "failed" : "queued",
    version_id: "01a1a7f7-2222-7000-8000-000000000002",
    version_no: 4,
    commit_sha: "c".repeat(40),
    options: {},
    size_bytes: null,
    sha256: null,
    secret_scan: scan,
    excluded_paths: [],
    error,
    download_expires_at: null,
    requested_by: null,
    created_at: "2026-11-18T10:27:37.000Z",
    completed_at: error ? "2026-11-18T10:27:41.000Z" : null,
  };
}

const FIXTURE = {
  path: "tests/conftest.py",
  rules: ["credential_assignment"],
  lines: [[3, "credential_assignment"]],
  count: 1,
  sha256: "a".repeat(64),
  hard: false,
  test: true,
};
const DEV_URL = {
  path: "app/core/config.py",
  rules: ["url_credentials"],
  lines: [[21, "url_credentials"]],
  count: 1,
  sha256: "b".repeat(64),
  hard: false,
  test: false,
};
const KEY = {
  ...DEV_URL,
  path: "app/settings.py",
  rules: ["openai_key"],
  lines: [[21, "openai_key"]],
  hard: true,
};
const BLOCKED = { code: "export_blocked_secrets", message: "The secret scan found …" };

function blocked(findings: Record<string, unknown>[], hard = false) {
  return exportJob(
    { blocked: true, hard_block: hard, findings_count: findings.length, findings },
    { ...BLOCKED, paths: findings.map((f) => f.path) },
  );
}

function renderPage(role: string, job: ReturnType<typeof exportJob>) {
  const requests = stubApi({
    ...catalogRoute(OPS),
    [`GET ${BASE}`]: {
      status: 200,
      body: { id: PROJECT, name: "LMS", my_role: role, status: "completed" },
    },
    [`GET ${BASE}/exports`]: { status: 200, body: { items: [job] } },
    [`POST ${BASE}/exports`]: { status: 202, body: exportJob(null, null) },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/versions", element: <VersionsPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/versions`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
  return requests;
}

describe("an export the secret scan blocked", () => {
  it("lists each finding by line, and a maintainer overrides look-alikes with a reason", async () => {
    const requests = renderPage("maintainer", blocked([FIXTURE, DEV_URL]));

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText("Export blocked: possible credentials to review"),
    ).toBeInTheDocument();
    const findings = within(alert).getByRole("list", { name: "Findings" });
    expect(within(findings).getByRole("link", { name: "tests/conftest.py" })).toHaveAttribute(
      "href",
      `/projects/${PROJECT}/files?open=tests%2Fconftest.py&line=3`,
    );
    expect(within(findings).getByText("line 3: password or key assigned")).toBeInTheDocument();
    expect(within(findings).getByText("line 21: user and password in a URL")).toBeInTheDocument();
    expect(within(findings).getByText("test file")).toBeInTheDocument();

    // A justification and the confirmation that each line was checked, then the export.
    const submit = within(alert).getByRole("button", { name: "Override and export" });
    expect(submit).toBeDisabled();
    fireEvent.change(
      within(alert).getByRole("textbox", { name: "Why these are not credentials" }),
      {
        target: { value: REASON },
      },
    );
    expect(submit).toBeDisabled();
    fireEvent.click(
      within(alert).getByRole("checkbox", {
        name: "I checked every line listed: none is a real credential.",
      }),
    );
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    const isCreate = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/exports`;
    await waitFor(() => {
      expect(requests.some(isCreate)).toBe(true);
    });
    const body = JSON.parse(requests.find(isCreate)?.body ?? "{}") as Record<string, unknown>;
    expect(body.override).toEqual({
      export_id: "01a1a7f7-6666-7000-8000-000000000006",
      justification: REASON,
    });
  });

  it("tells an editor that a maintainer overrides", async () => {
    renderPage("editor", blocked([FIXTURE]));
    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText("A project maintainer can review these and override them."),
    ).toBeInTheDocument();
    expect(
      within(alert).queryByRole("button", { name: "Override and export" }),
    ).not.toBeInTheDocument();
  });

  it("offers no override for an issued credential", async () => {
    renderPage("maintainer", blocked([KEY, FIXTURE], true));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Export blocked: credentials in the code")).toBeInTheDocument();
    expect(within(alert).getByText("never exported")).toBeInTheDocument();
    expect(within(alert).getByText("line 21: OpenAI API key")).toBeInTheDocument();
    expect(
      within(alert).queryByRole("button", { name: "Override and export" }),
    ).not.toBeInTheDocument();
  });

  it("asks for a new export when the scan predates reviews", async () => {
    const legacy = exportJob(
      {
        blocked: true,
        hard_block: false,
        findings_count: 1,
        findings: [{ path: "README.md", rules: ["url_credentials"] }],
      },
      { ...BLOCKED, paths: ["README.md"] },
    );
    renderPage("maintainer", legacy);
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link", { name: "README.md" })).toBeInTheDocument();
    expect(
      within(alert).getByText(/create a new export to review them line by line/),
    ).toBeInTheDocument();
    expect(
      within(alert).queryByRole("button", { name: "Override and export" }),
    ).not.toBeInTheDocument();
  });
});
