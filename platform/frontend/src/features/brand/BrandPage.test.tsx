import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { useToasts } from "@/components/toast-store";
import { BrandPage } from "@/features/brand/BrandPage";
import type { Brand, Palette, ThemeInfo } from "@/features/brand/queries";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/brand",
  "PATCH /api/v1/projects/{project_id}/brand",
  "PUT /api/v1/projects/{project_id}/brand/logo",
  "DELETE /api/v1/projects/{project_id}/brand/logo",
  "POST /api/v1/projects/{project_id}/brand/logo/ideas",
  "POST /api/v1/projects/{project_id}/brand/logo/ideas/{idea_id}",
  "POST /api/v1/projects/{project_id}/brand/preview-theme",
];

const PALETTE: Palette = {
  bg: "#f6f5f1", surface: "#ffffff", surface_2: "#f0eee7", border: "#e2dfd3",
  border_strong: "#cfcab8", text: "#141b2d", text_muted: "#535a6b", text_faint: "#858a98",
  primary: "#1e3a8a", primary_hover: "#172f6e", primary_soft: "#e8edf9", on_primary: "#ffffff",
  accent: "#a16207", sidebar_bg: "#14213d", sidebar_border: "#1f2f52", sidebar_text: "#c4cde0",
  sidebar_text_strong: "#ffffff", sidebar_section: "#d4b46a", sidebar_hover_bg: "#1f2f52",
  sidebar_active_bg: "#263a66", sidebar_active_text: "#f1d48a", hero_from: "#14213d",
  hero_to: "#1e3a8a", on_hero: "#ffffff",
}; // prettier-ignore

function theme(key: string, name: string): ThemeInfo {
  return {
    key,
    name,
    mood: `${name} mood.`,
    best_for: [],
    heading: { label: "Inter", family: "Inter Variable", serif: false },
    body: { label: "Inter", family: "Inter Variable", serif: false },
    radius: 10,
    default_mode: "system",
    light: PALETTE,
    dark: PALETTE,
  };
}

const SCHOLAR = theme("scholar", "Royal Scholar");
const THEMES = [
  theme("indigo", "Indigo Pro"),
  theme("aurora", "Aurora"),
  SCHOLAR,
  theme("clinic", "Clinic"),
];
const BRAND: Brand = {
  app_name: "Academy",
  app_name_set: false,
  tagline: "Teachers run courses.",
  tagline_set: false,
  theme_key: "scholar",
  theme_chosen: false,
  style_key: "minimalism",
  style_chosen: false,
  styles: [],
  suggested: ["scholar", "indigo", "aurora"],
  domain: "Learning management",
  logo: {
    kind: "monogram",
    media_type: "image/svg+xml",
    url: `${BASE}/brand/logo?v=abc`,
  },
  ideas: { status: "none", items: [], error: null, cost_usd: null },
  themes: THEMES,
  colors: null,
  effective: SCHOLAR,
  highlights: ["Courses & Enrollment", "Exams & Grading"],
  highlights_set: false,
  references: [],
  font_pairings: [
    {
      key: "plex",
      label: "IBM Plex Sans",
      heading: { label: "IBM Plex Sans", family: "IBM Plex Sans Variable", serif: false },
      body: { label: "IBM Plex Sans", family: "IBM Plex Sans Variable", serif: false },
    },
  ],
  updated_at: null,
};
const IDEA_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><circle r="30"/></svg>';

type Routes = Parameters<typeof stubApi>[0];

function routes(extra: Routes, role = "editor"): Routes {
  return {
    ...catalogRoute(OPS),
    [`GET ${BASE}`]: { status: 200, body: { id: PROJECT, name: "Academy", my_role: role } },
    ...extra,
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/brand", element: <BrandPage /> }],
    { initialEntries: [`/projects/${PROJECT}/brand`] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

/** The editor keeps each choice in its own tab: open it as a person would. */
async function openTab(name: string) {
  fireEvent.click(await screen.findByRole("tab", { name }));
}

describe("look and feel", () => {
  it("previews the suggested theme and saves the one the person picks", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
        [`PATCH ${BASE}/brand`]: (request) => ({
          status: 200,
          body: { ...BRAND, theme_chosen: true, ...(JSON.parse(request.body) as object) },
        }),
      }),
    );
    renderPage();

    expect(await screen.findByText("suggested, not chosen yet")).toBeInTheDocument();
    expect(screen.getByText(/the application is built with Royal Scholar/)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Suggested for Learning management" }),
    ).toBeInTheDocument();
    const gallery = screen.getByRole("group", { name: "Theme" });
    expect(within(gallery).getAllByRole("radio")).toHaveLength(4);
    const scholar = within(gallery).getByRole("radio", { name: /Royal Scholar/ });
    await waitFor(() => {
      expect(scholar).toBeEnabled();
    });
    expect(scholar).toBeChecked();

    fireEvent.click(within(gallery).getByRole("radio", { name: /Aurora/ }));
    const patch = () => requests.find((r) => r.method === "PATCH");
    await waitFor(() => {
      expect(patch()).toBeDefined();
    });
    expect(JSON.parse(patch()?.body ?? "{}")).toEqual({ theme_key: "aurora" });
    expect(await screen.findByText("your theme")).toBeInTheDocument();
    expect(within(gallery).getByRole("radio", { name: /Aurora/ })).toBeChecked();
  });

  it("sets the person's own colours aside when they pick a theme, and says so", async () => {
    const colors = {
      primary: "#4338ca",
      accent: null,
      sidebar: "dark" as const,
      corners: null,
      fonts: null,
    };
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: { ...BRAND, colors } },
        [`PATCH ${BASE}/brand`]: (request) => ({
          status: 200,
          body: { ...BRAND, theme_chosen: true, ...(JSON.parse(request.body) as object) },
        }),
      }),
    );
    renderPage();

    expect(
      await screen.findByText(/Your own colours are on \(brand colour #4338ca\)/),
    ).toBeInTheDocument();
    const gallery = screen.getByRole("group", { name: "Theme" });
    const aurora = within(gallery).getByRole("radio", { name: /Aurora/ });
    await waitFor(() => {
      expect(aurora).toBeEnabled();
    });
    fireEvent.click(aurora);
    const patch = () => requests.find((r) => r.method === "PATCH");
    await waitFor(() => {
      expect(patch()).toBeDefined();
    });
    // The theme's colours, not the person's on top of them.
    expect(JSON.parse(patch()?.body ?? "{}")).toEqual({ theme_key: "aurora", colors: null });
    await waitFor(() => {
      expect(useToasts.getState().toasts).toContainEqual(
        expect.objectContaining({
          tone: "ok",
          detail: "Your own colours were set aside. Set them again on the Colours tab.",
        }),
      );
    });
  });

  it("saves the name and tagline, empty fields going back to the defaults", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
        [`PATCH ${BASE}/brand`]: {
          status: 200,
          body: { ...BRAND, app_name: "Academy LMS", app_name_set: true },
        },
      }),
    );
    renderPage();

    await openTab("Name and logo");
    const name = await screen.findByRole("textbox", { name: "Application name" });
    expect(name).toHaveAttribute("placeholder", "Academy (the project's name)");
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    fireEvent.change(name, { target: { value: "  Academy LMS " } });
    await waitFor(() => {
      expect(save).toBeEnabled();
    });
    fireEvent.click(save);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      app_name: "Academy LMS",
      tagline: null,
      highlights: null,
    });
  });

  it("asks the logo designer for ideas and uses the chosen one", async () => {
    let phase: "none" | "generating" | "ready" = "none";
    const ideas = () =>
      phase === "ready"
        ? {
            status: "ready" as const,
            items: [{ id: "idea1", name: "Open book", concept: "A book opening.", svg: IDEA_SVG }],
            error: null,
            cost_usd: "0.031000",
          }
        : { status: phase, items: [], error: null, cost_usd: null };
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: () => ({ status: 200, body: { ...BRAND, ideas: ideas() } }),
        [`POST ${BASE}/brand/logo/ideas`]: () => {
          phase = "ready"; // the next read has them, as after the worker's job
          return { status: 202, body: { ...BRAND, ideas: { ...ideas(), status: "generating" } } };
        },
        [`POST ${BASE}/brand/logo/ideas/idea1`]: {
          status: 200,
          body: { ...BRAND, logo: { ...BRAND.logo, kind: "ai" } },
        },
      }),
    );
    renderPage();

    await openTab("Name and logo");
    fireEvent.click(await screen.findByRole("button", { name: "Design logo ideas with AI" }));
    expect(await screen.findByText(/Designing four logo ideas/)).toBeInTheDocument();
    const idea = await screen.findByRole(
      "img",
      { name: "Logo idea: Open book" },
      { timeout: 8000 },
    );
    expect(idea.getAttribute("src")).toMatch(/^data:image\/svg\+xml;charset=utf-8,/);
    fireEvent.click(screen.getByRole("button", { name: "Use this logo" }));
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/brand/logo/ideas/idea1`)).toBe(true);
    });
    expect(await screen.findByText("Designed by AI, chosen by you.")).toBeInTheDocument();
  });

  it("uploads a logo file as multipart", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
        [`PUT ${BASE}/brand/logo`]: {
          status: 200,
          body: { ...BRAND, logo: { ...BRAND.logo, kind: "upload" } },
        },
      }),
    );
    renderPage();

    const input = await screen.findByLabelText("Logo file");
    const file = new File([IDEA_SVG], "logo.svg", { type: "image/svg+xml" });
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    const put = requests.find((r) => r.method === "PUT");
    expect(put?.headers.get("Content-Type")).toMatch(/^multipart\/form-data/);
    // The field the API reads; jsdom's File loses its name in Node's FormData, browsers do not.
    expect(put?.body).toContain('name="file"');
    expect(await screen.findByText("Your uploaded logo.")).toBeInTheDocument();
  });

  it("previews and saves the person's own colours", async () => {
    const custom: ThemeInfo = { ...SCHOLAR, name: "Royal Scholar, your colours" };
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
        [`POST ${BASE}/brand/preview-theme`]: { status: 200, body: custom },
        [`PATCH ${BASE}/brand`]: (request) => {
          const change = JSON.parse(request.body) as { colors: unknown };
          return { status: 200, body: { ...BRAND, colors: change.colors, effective: custom } };
        },
      }),
    );
    renderPage();

    await openTab("Colours");
    const panel = await screen.findByRole("region", { name: "Your own colours" });
    const save = within(panel).getByRole("button", { name: "Save my colours" });
    await waitFor(() => {
      expect(within(panel).getByRole("button", { name: "Teal #0f766e" })).toBeEnabled();
    });
    expect(save).toBeDisabled(); // nothing changed yet
    fireEvent.click(within(panel).getByRole("button", { name: "Teal #0f766e" }));
    fireEvent.click(within(panel).getByRole("radio", { name: "Brand colour" }));
    expect(within(panel).getByRole("textbox", { name: "Brand colour" })).toHaveValue("#0f766e");

    // The live preview asks the platform for the readable version of the colours.
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/brand/preview-theme`)).toBe(true);
    });
    const asked = requests.find((r) => r.path === `${BASE}/brand/preview-theme`);
    expect(JSON.parse(asked?.body ?? "{}")).toMatchObject({
      theme_key: "scholar",
      colors: { primary: "#0f766e", sidebar: "brand" },
    });
    expect(await screen.findByText("previewing your colours, not saved yet")).toBeInTheDocument();

    fireEvent.click(save);
    const patch = () => requests.find((r) => r.method === "PATCH");
    await waitFor(() => {
      expect(patch()).toBeDefined();
    });
    expect(JSON.parse(patch()?.body ?? "{}")).toEqual({
      colors: { primary: "#0f766e", accent: null, sidebar: "brand", corners: null, fonts: null },
    });
    expect(await screen.findByText("Your colours are on")).toBeInTheDocument();
  });

  it("saves the sign-in page's highlights with the name", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
        [`PATCH ${BASE}/brand`]: { status: 200, body: BRAND },
      }),
    );
    renderPage();

    await openTab("Name and logo");
    const first = await screen.findByRole("textbox", { name: "Highlight 1" });
    expect(first).toHaveAttribute("placeholder", "Courses & Enrollment"); // the product's default
    await waitFor(() => {
      expect(first).toBeEnabled();
    });
    fireEvent.change(first, { target: { value: "Run every course online" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      app_name: null,
      tagline: null,
      highlights: ["Run every course online"],
    });
  });

  it("shows a viewer the look without letting them change it", async () => {
    stubApi(routes({ [`GET ${BASE}/brand`]: { status: 200, body: BRAND } }, "viewer"));
    renderPage();

    expect(await screen.findByText(/Only project editors and maintainers/)).toBeInTheDocument();
    for (const radio of within(screen.getByRole("group", { name: "Theme" })).getAllByRole(
      "radio",
    )) {
      expect(radio).toBeDisabled();
    }
    await openTab("Name and logo");
    expect(screen.queryByRole("button", { name: "Upload logo" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Application name" })).toBeDisabled();
  });
});
