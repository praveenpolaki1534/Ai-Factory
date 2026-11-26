import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const ME = {
  user: {
    id: "u1",
    email: "ada@example.test",
    display_name: "Ada",
    is_platform_admin: false,
    email_verified_at: "2026-11-05T10:00:00.000Z",
    default_organization_id: ORG,
    settings: {},
    created_at: "2026-11-05T10:00:00.000Z",
  },
  organizations: [{ id: ORG, name: "Ada Co", slug: "ada-co", role: "member" }],
};

function renderNew() {
  const router = createMemoryRouter(routes, { initialEntries: ["/projects/new"] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("project creation workspace", () => {
  it("creates a build project with the chosen stack and reports a start step the API cannot serve yet", async () => {
    const requests = stubApi({
      ...catalogRoute(["POST /api/v1/projects"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Shopfront" } },
    });
    renderNew();

    fireEvent.change(await screen.findByLabelText("Project name"), {
      target: { value: "Shopfront" },
    });
    fireEvent.change(screen.getByLabelText("Describe the application"), {
      target: { value: "An online shop with orders." },
    });
    fireEvent.change(screen.getByLabelText("Backend"), { target: { value: "django" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByText("Project set up")).toBeInTheDocument();
    expect(screen.getByText(/Starting runs arrives with the planner/)).toBeInTheDocument();
    const created = requests.find((r) => r.method === "POST" && r.path === "/api/v1/projects");
    expect(JSON.parse(created?.body ?? "{}")).toMatchObject({
      name: "Shopfront",
      mode: "build",
      description: "An online shop with orders.",
      tech_stack: {
        frontend: { framework: "react", language: "typescript" },
        backend: { framework: "django", language: "python" },
        database: { engine: "postgresql" },
      },
    });
  });

  it("shows each option with what it means: stack presets, models, approvals and budget", async () => {
    const requests = stubApi({
      ...catalogRoute(["POST /api/v1/projects"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Clinic" } },
    });
    renderNew();

    // The description box has no example chips above it; it is still named for screen readers.
    const description = await screen.findByLabelText<HTMLTextAreaElement>(
      "Describe the application",
    );
    expect(screen.queryByRole("button", { name: "Booking app" })).not.toBeInTheDocument();
    fireEvent.change(description, { target: { value: "A booking app for a small clinic." } });
    expect(description.value).toMatch(/^A booking app for a small clinic/);
    // A stack preset sets the stack, which stays adjustable below it.
    fireEvent.click(screen.getByRole("radio", { name: /Next\.js and NestJS/ }));
    expect(screen.getByLabelText<HTMLSelectElement>("Backend").value).toBe("nestjs");
    // Models, approvals, visibility and budget are shown with what they mean.
    fireEvent.click(screen.getByRole("radio", { name: /Max quality/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Autonomous/ }));
    expect(screen.getByText("Everyone in Ada Co can view it")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "$50" }));
    // What happens next follows the choices (no scope review served here): no approval step
    // when autonomous.
    expect(screen.getByText("Plan the whole application")).toBeInTheDocument();
    expect(screen.queryByText("You approve the plan")).toBeNull();
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Clinic" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByText("Project set up")).toBeInTheDocument();
    const created = requests.find((r) => r.method === "POST" && r.path === "/api/v1/projects");
    expect(JSON.parse(created?.body ?? "{}")).toMatchObject({
      name: "Clinic",
      ai_mode: "quality",
      autonomy: "autonomous",
      budget_usd: "50",
      tech_stack: {
        frontend: { framework: "nextjs", language: "typescript" },
        backend: { framework: "nestjs", language: "typescript" },
      },
    });
  });

  it("suggests the project name from the repository", async () => {
    stubApi({
      ...catalogRoute(["POST /api/v1/projects"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
    });
    renderNew();
    fireEvent.click(await screen.findByLabelText(/Extend existing application/));
    fireEvent.change(screen.getByLabelText("Repository URL"), {
      target: { value: "https://github.com/fastapi/full-stack-fastapi-template.git" },
    });
    fireEvent.click(screen.getByRole("button", { name: /use “Full Stack Fastapi Template”/ }));
    expect(screen.getByLabelText<HTMLInputElement>("Project name").value).toBe(
      "Full Stack Fastapi Template",
    );
    expect(screen.getByText("Build, start and test the application as it is")).toBeInTheDocument();
    expect(screen.getByText("You approve the plan")).toBeInTheDocument();
  });

  it("proposes the product scope first and opens it for review, starting no build", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "POST /api/v1/projects",
        "POST /api/v1/projects/{project_id}/execute",
        "POST /api/v1/projects/{project_id}/scope/propose",
      ]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Shopfront" } },
      [`POST /api/v1/projects/${PROJECT}/scope/propose`]: {
        status: 202,
        body: { id: "s1", status: "proposing" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();

    fireEvent.change(await screen.findByLabelText("Project name"), {
      target: { value: "Shopfront" },
    });
    fireEvent.change(screen.getByLabelText("Describe the application"), {
      target: { value: "An online shop." },
    });
    expect(screen.getByRole("radio", { name: /Review the scope and phases first/ })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Create and propose the scope" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/scope`);
    });
    expect(
      requests.some(
        (r) => r.method === "POST" && r.path === `/api/v1/projects/${PROJECT}/scope/propose`,
      ),
    ).toBe(true);
    // Development starts only once the scope is approved.
    expect(requests.some((r) => r.path.endsWith("/execute"))).toBe(false);
  });

  it("starts the factory and opens the Virtual Office when every step succeeds", async () => {
    const requests = stubApi({
      ...catalogRoute(["POST /api/v1/projects", "POST /api/v1/projects/{project_id}/execute"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Shopfront" } },
      [`POST /api/v1/projects/${PROJECT}/execute`]: {
        status: 202,
        body: { id: "r1", run_no: 1, status: "queued" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();

    fireEvent.change(await screen.findByLabelText("Project name"), {
      target: { value: "Shopfront" },
    });
    fireEvent.change(screen.getByLabelText("Describe the application"), {
      target: { value: "An online shop." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create and start the factory" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/office`);
    });
    const start = requests.find(
      (r) => r.method === "POST" && r.path === `/api/v1/projects/${PROJECT}/execute`,
    );
    // A new project has no plan: the description is what the run starts from.
    expect(JSON.parse(start?.body ?? "{}")).toMatchObject({
      prompt: "An online shop.",
      document_ids: null,
    });
  });

  it("offers modernize and migrate with real inputs, validating the repository URL", async () => {
    stubApi({
      ...catalogRoute(["POST /api/v1/projects"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
    });
    renderNew();
    fireEvent.click(await screen.findByLabelText(/Migrate technology stack/));
    // 18 T0: a preset the platform cannot build says so, and so does the form once it is chosen.
    expect(screen.getByRole("button", { name: "PHP to Python" })).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Laravel to Django (plan only)" }));
    expect(
      screen.getByText("Laravel Blade, Laravel, MySQL to React, Django, PostgreSQL"),
    ).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent(
      "AI Factory builds migrations to FastAPI + React + PostgreSQL.",
    );
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Legacy" } });
    fireEvent.change(screen.getByLabelText("Repository URL"), {
      target: { value: "http://user:pw@example.com/a.git" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(
      (await screen.findAllByText("Only https repository URLs are accepted")).length,
    ).toBeGreaterThan(0);
  });

  it("imports a ZIP for modernization, analyses its source and opens the analysis", async () => {
    let checks = 0;
    const requests = stubApi({
      ...catalogRoute([
        "POST /api/v1/projects",
        "POST /api/v1/projects/{project_id}/repository/upload",
        "POST /api/v1/projects/{project_id}/analyze",
      ]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Legacy" } },
      [`POST /api/v1/projects/${PROJECT}/repository/upload`]: {
        status: 202,
        body: { id: "s1", kind: "zip", status: "importing" },
      },
      // The worker unpacks the archive after the upload is accepted.
      [`GET /api/v1/projects/${PROJECT}/sources/s1`]: () => {
        checks += 1;
        return {
          status: 200,
          body: { id: "s1", kind: "zip", status: "imported", file_count: 42, error: null },
        };
      },
      [`POST /api/v1/projects/${PROJECT}/analyze`]: {
        status: 202,
        body: { id: "r1", run_no: 1, kind: "analyze", status: "queued" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();
    fireEvent.click(await screen.findByLabelText(/Modernize existing project/));
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Legacy" } });
    fireEvent.click(screen.getByRole("radio", { name: "ZIP upload" }));
    const zip = new File(["PK"], "legacy.zip", { type: "application/zip" });
    fireEvent.change(screen.getByLabelText("Source ZIP"), { target: { files: [zip] } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/analysis`);
      },
      { timeout: 8000 },
    );
    expect(checks).toBe(1);
    const analyze = requests.find(
      (r) => r.method === "POST" && r.path === `/api/v1/projects/${PROJECT}/analyze`,
    );
    expect(JSON.parse(analyze?.body ?? "{}")).toEqual({ include_repository: true });
  }, 15_000);

  it("imports a ZIP for modernization and starts the run, which measures the code itself", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "POST /api/v1/projects",
        "POST /api/v1/projects/{project_id}/repository/upload",
        "POST /api/v1/projects/{project_id}/analyze",
        "POST /api/v1/projects/{project_id}/modernize",
      ]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Notes" } },
      [`POST /api/v1/projects/${PROJECT}/repository/upload`]: {
        status: 202,
        body: { id: "s1", kind: "zip", status: "importing" },
      },
      [`GET /api/v1/projects/${PROJECT}/sources/s1`]: {
        status: 200,
        body: { id: "s1", kind: "zip", status: "imported", file_count: 7, error: null },
      },
      [`POST /api/v1/projects/${PROJECT}/modernize`]: {
        status: 202,
        body: { id: "r1", run_no: 1, kind: "modernize", status: "queued" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();
    fireEvent.click(await screen.findByLabelText(/Modernize existing project/));
    // The run measures the untouched code first; the page says so and which code it can build.
    expect(
      screen.getByText(/The run first builds, starts and tests your code/),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Notes" } });
    fireEvent.click(screen.getByRole("radio", { name: "ZIP upload" }));
    const zip = new File(["PK"], "notes.zip", { type: "application/zip" });
    fireEvent.change(screen.getByLabelText("Source ZIP"), { target: { files: [zip] } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Generate documentation" }));
    fireEvent.change(screen.getByLabelText("Anything the agents should know"), {
      target: { value: "Keep the API as it is." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/office`);
      },
      { timeout: 8000 },
    );
    expect(requests.some((r) => r.path.endsWith("/analyze"))).toBe(false);
    const modernize = requests.find((r) => r.method === "POST" && r.path.endsWith("/modernize"));
    expect(JSON.parse(modernize?.body ?? "{}")).toEqual({
      operations: ["code_refactoring", "improve_testing", "generate_docs"],
      scope_paths: null,
      notes: "Keep the API as it is.",
    });
  }, 15_000);

  it("imports a ZIP to extend and starts the feature run, which measures the application first", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "POST /api/v1/projects",
        "POST /api/v1/projects/{project_id}/repository/upload",
        "POST /api/v1/projects/{project_id}/analyze",
        "POST /api/v1/projects/{project_id}/features",
      ]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "HRMS" } },
      [`POST /api/v1/projects/${PROJECT}/repository/upload`]: {
        status: 202,
        body: { id: "s1", kind: "zip", status: "importing" },
      },
      [`GET /api/v1/projects/${PROJECT}/sources/s1`]: {
        status: 200,
        body: { id: "s1", kind: "zip", status: "imported", file_count: 310, error: null },
      },
      [`POST /api/v1/projects/${PROJECT}/features`]: {
        status: 202,
        body: { id: "r1", run_no: 1, kind: "feature", status: "queued" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();
    fireEvent.click(await screen.findByLabelText(/Extend existing application/));
    expect(
      screen.getByText(/The run first builds, starts and tests your application as it is/),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "HRMS" } });
    fireEvent.click(screen.getByRole("radio", { name: "ZIP upload" }));
    const zip = new File(["PK"], "hrms.zip", { type: "application/zip" });
    fireEvent.change(screen.getByLabelText("Source ZIP"), { target: { files: [zip] } });
    fireEvent.change(screen.getByLabelText("Describe the feature"), {
      target: { value: "Add performance reviews with manager feedback and ratings." },
    });
    fireEvent.change(screen.getByLabelText("What must not change (optional)"), {
      target: { value: "The /api/employees contract\n\n  Payroll exports  " },
    });
    expect(
      screen.getByText("One feature, built into your application; 2 things must not change"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create and plan the feature" }));

    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/office`);
      },
      { timeout: 8000 },
    );
    const created = requests.find((r) => r.method === "POST" && r.path === "/api/v1/projects");
    expect(JSON.parse(created?.body ?? "{}")).toMatchObject({ name: "HRMS", mode: "extend" });
    // The feature run is the analysis: no separate run would leave it waiting.
    expect(requests.some((r) => r.path.endsWith("/analyze"))).toBe(false);
    const feature = requests.find((r) => r.method === "POST" && r.path.endsWith("/features"));
    expect(JSON.parse(feature?.body ?? "{}")).toEqual({
      description: "Add performance reviews with manager feedback and ratings.",
      document_ids: null,
      constraints: ["The /api/employees contract", "Payroll exports"],
      regression: { suites: ["unit"] },
    });
  }, 15_000);

  it("asks for the feature before extending an application", async () => {
    const requests = stubApi({
      ...catalogRoute(["POST /api/v1/projects"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
    });
    renderNew();
    fireEvent.click(await screen.findByLabelText(/Extend existing application/));
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "HRMS" } });
    fireEvent.change(screen.getByLabelText("Repository URL"), {
      target: { value: "https://github.com/acme/hrms.git" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create and plan the feature" }));
    expect(
      await screen.findByText("Describe the feature to add", { selector: "li" }),
    ).toBeVisible();
    expect(requests.some((r) => r.method === "POST")).toBe(false);
  });

  it("imports a ZIP for migration and analyses it, so the UI can be chosen on its screens", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "POST /api/v1/projects",
        "POST /api/v1/projects/{project_id}/repository/upload",
        "POST /api/v1/projects/{project_id}/analyze",
        "POST /api/v1/projects/{project_id}/migrate",
      ]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
      "POST /api/v1/projects": { status: 201, body: { id: PROJECT, name: "Legacy" } },
      [`POST /api/v1/projects/${PROJECT}/repository/upload`]: {
        status: 202,
        body: { id: "s1", kind: "zip", status: "importing" },
      },
      [`GET /api/v1/projects/${PROJECT}/sources/s1`]: {
        status: 200,
        body: { id: "s1", kind: "zip", status: "imported", file_count: 31, error: null },
      },
      [`POST /api/v1/projects/${PROJECT}/analyze`]: {
        status: 202,
        body: { id: "r1", run_no: 1, kind: "analyze", status: "queued" },
      },
      [`GET /api/v1/projects/${PROJECT}`]: { status: 404, body: null },
      [`GET /api/v1/projects/${PROJECT}/usage`]: { status: 404, body: null },
    });
    const router = renderNew();
    fireEvent.click(await screen.findByLabelText(/Migrate technology stack/));
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Legacy" } });
    fireEvent.click(screen.getByRole("radio", { name: "ZIP upload" }));
    const zip = new File(["PK"], "legacy.zip", { type: "application/zip" });
    fireEvent.change(screen.getByLabelText("Source ZIP"), { target: { files: [zip] } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/analysis`);
      },
      { timeout: 8000 },
    );
    // The source is analysed; the migration starts on Source Analysis, after the UI choice.
    expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/analyze"))).toBe(true);
    expect(requests.some((r) => r.path.endsWith("/migrate"))).toBe(false);
  }, 15_000);
});
