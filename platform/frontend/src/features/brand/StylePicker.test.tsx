import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { useToasts } from "@/components/toast-store";
import { BrandPage } from "@/features/brand/BrandPage";
import { LookCard } from "@/features/brand/LookCard";
import type { Brand, Palette, StyleInfo, StylePreviews, ThemeInfo } from "@/features/brand/queries";
import { themeVars } from "@/features/brand/style-vars";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000002";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/brand",
  "PATCH /api/v1/projects/{project_id}/brand",
  "GET /api/v1/projects/{project_id}/brand/styles",
];

const PALETTE: Palette = {
  bg: "#f7f8fa", surface: "#ffffff", surface_2: "#f1f3f7", border: "#e4e7ec",
  border_strong: "#cdd3dd", text: "#111827", text_muted: "#4b5563", text_faint: "#6b7280",
  primary: "#4338ca", primary_hover: "#3730a3", primary_soft: "#eef0fd", on_primary: "#ffffff",
  accent: "#0e7490", sidebar_bg: "#ffffff", sidebar_border: "#e4e7ec", sidebar_text: "#4b5563",
  sidebar_text_strong: "#111827", sidebar_section: "#6b7280", sidebar_hover_bg: "#f3f4f6",
  sidebar_active_bg: "#eef0fd", sidebar_active_text: "#3730a3", hero_from: "#312e81",
  hero_to: "#3730a3", on_hero: "#ffffff",
}; // prettier-ignore

const INDIGO: ThemeInfo = {
  key: "indigo",
  name: "Indigo",
  mood: "Calm indigo.",
  best_for: [],
  heading: { label: "Inter", family: "Inter Variable", serif: false },
  body: { label: "Inter", family: "Inter Variable", serif: false },
  radius: 8,
  default_mode: "system",
  light: PALETTE,
  dark: { ...PALETTE, bg: "#0b0d12", primary: "#a5b4fc" },
};

const STYLES: StyleInfo[] = [
  ["minimalism", "Minimalism", false],
  ["bento", "Bento Grid", false],
  ["glassmorphism", "Glassmorphism", false],
  ["neumorphism", "Neumorphism", false],
  ["claymorphism", "Claymorphism", false],
  ["brutalism", "Brutalism", false],
  ["skeuomorphism", "Skeuomorphism", false],
  ["maximalism", "Maximalism", false],
  ["liquid-glass", "Liquid glass", true],
  ["spatial", "Spatial UI", true],
].map(([key, name, approximate]) => ({
  key: key as string,
  name: name as string,
  summary: `${name as string} surfaces.`,
  suits: "Any product.",
  approximate: approximate as boolean,
}));

const PREVIEWS: StylePreviews = {
  base_css: ".ui-style-preview .card { border: 1px solid var(--color-border); }",
  styles: STYLES.map((s) => ({
    ...s,
    css: s.key === "minimalism" ? "" : `.ui-style-preview[data-style='${s.key}'] .card {}`,
  })),
};

const BRAND: Brand = {
  app_name: "Shop",
  app_name_set: false,
  tagline: null,
  tagline_set: false,
  theme_key: "indigo",
  theme_chosen: true,
  style_key: "minimalism",
  style_chosen: false,
  suggested: ["indigo"],
  domain: null,
  logo: { kind: "monogram", media_type: "image/svg+xml", url: `${BASE}/brand/logo?v=1` },
  ideas: { status: "none", items: [], error: null, cost_usd: null },
  themes: [INDIGO],
  styles: STYLES,
  colors: null,
  effective: INDIGO,
  highlights: [],
  highlights_set: false,
  references: [],
  font_pairings: [],
  updated_at: null,
};

type Routes = Parameters<typeof stubApi>[0];

function routes(extra: Routes, role = "editor", ops: readonly string[] = OPS): Routes {
  return {
    ...catalogRoute(ops),
    [`GET ${BASE}`]: { status: 200, body: { id: PROJECT, name: "Shop", my_role: role } },
    [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
    [`GET ${BASE}/brand/styles`]: { status: 200, body: PREVIEWS },
    ...extra,
  };
}

function renderAt(element: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: "/projects/:projectId/brand", element }], {
    initialEntries: [`/projects/${PROJECT}/brand`],
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

/** The Look and feel page keeps the styles in their own tab of the editor. */
async function openStyles() {
  fireEvent.click(await screen.findByRole("tab", { name: "UI style" }));
}

async function picker({ inTab = true } = {}) {
  if (inTab) await openStyles();
  const group = await screen.findByRole("radiogroup", { name: "UI style" });
  await waitFor(() => {
    expect(within(group).getByRole("radio", { name: /Glassmorphism/ })).toBeEnabled();
  });
  return group;
}

beforeEach(() => {
  useToasts.setState({ toasts: [] });
});

describe("UI style picker", () => {
  it("shows every style with live previews, marking the approximations", async () => {
    stubApi(routes({}));
    renderAt(<BrandPage />);

    const group = await picker();
    const radios = within(group).getAllByRole("radio");
    expect(radios).toHaveLength(10);
    // One native radio group: arrow keys move between the styles.
    expect(new Set(radios.map((r) => r.getAttribute("name"))).size).toBe(1);
    expect(within(group).getByRole("radio", { name: /Minimalism/ })).toBeChecked();
    expect(within(group).getAllByText("Approximation")).toHaveLength(2);
    expect(within(group).getByRole("radio", { name: /Liquid glass/ })).toHaveAccessibleName(
      /Approximation/,
    );
    expect(within(group).getByRole("radio", { name: /Brutalism/ })).not.toHaveAccessibleName(
      /Approximation/,
    );

    // The swatches are drawn with the served CSS, in the project's theme colours.
    const sheet = await screen.findByTestId("ui-style-css");
    expect(sheet.textContent).toContain(".ui-style-preview .card");
    expect(sheet.textContent).toContain(".ui-style-preview[data-style='spatial'] .card");
    const swatch = await screen.findByTestId("style-swatch-glassmorphism");
    expect(swatch).toHaveAttribute("aria-hidden", "true");
    const scoped = swatch.querySelector(".ui-style-preview");
    expect(scoped).toHaveAttribute("data-style", "glassmorphism");
    expect(scoped).toHaveAttribute("data-theme", "light");
    expect(swatch.querySelector(".card .input")).not.toBeNull();
    expect(swatch.querySelector(".btn-primary")).not.toBeNull();

    // The stage shows the application in the style being looked at, before it is saved.
    const stage = screen.getByTestId("look-stage-canvas");
    expect(stage).toHaveAttribute("aria-hidden", "true");
    expect(stage).toHaveAttribute("data-style", "minimalism");
    expect(stage.querySelectorAll(".stat-card")).toHaveLength(3);
    fireEvent.click(within(group).getByRole("radio", { name: /Bento Grid/ }));
    const bento = screen.getByTestId("look-stage-canvas");
    expect(bento).toHaveAttribute("data-style", "bento");
    expect(bento.querySelector(".bento-grid")).not.toBeNull();
    // Nothing in a picture is focusable.
    expect(bento.querySelector("button, input, a, [tabindex]")).toBeNull();
    expect(swatch.querySelector("button, input, a, [tabindex]")).toBeNull();
  });

  it("saves the chosen style with a toast", async () => {
    const requests = stubApi(
      routes({
        [`PATCH ${BASE}/brand`]: (request) => {
          const change = JSON.parse(request.body) as { style_key: string };
          return {
            status: 200,
            body: { ...BRAND, style_key: change.style_key, style_chosen: true },
          };
        },
      }),
    );
    renderAt(<BrandPage />);

    const group = await picker();
    const save = screen.getByRole("button", { name: "Save UI style" });
    expect(save).toBeDisabled(); // nothing chosen yet
    expect(screen.getByText(/Minimalism, the starter kit's own look/)).toBeInTheDocument();
    fireEvent.click(within(group).getByRole("radio", { name: /Glassmorphism/ }));
    expect(within(group).getByRole("radio", { name: /Glassmorphism/ })).toBeChecked();
    expect(
      screen.getByText(
        "Showing Glassmorphism on the preview. Save it to build the application in it.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("on the preview, not saved yet")).toBeInTheDocument();
    // Choosing saves nothing; the button does.
    expect(requests.some((r) => r.method === "PATCH")).toBe(false);
    fireEvent.click(save);

    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      style_key: "glassmorphism",
    });
    await waitFor(() => {
      expect(useToasts.getState().toasts).toContainEqual(
        expect.objectContaining({
          tone: "ok",
          title: "UI style saved",
          detail: "The application is built in Glassmorphism.",
        }),
      );
    });
    expect(
      await screen.findByText("This is the style the application is built in."),
    ).toBeInTheDocument();
    expect(screen.getByText("your style")).toBeInTheDocument();
    const saved = await screen.findByRole("radiogroup", { name: "UI style" });
    expect(within(saved).getByRole("radio", { name: /Glassmorphism/ })).toBeChecked();
  });

  it("says why a style could not be saved", async () => {
    stubApi(
      routes({
        [`PATCH ${BASE}/brand`]: {
          status: 422,
          body: { title: "Validation failed", detail: "The platform has no UI style 'x'" },
        },
      }),
    );
    renderAt(<BrandPage />);

    const group = await picker();
    fireEvent.click(within(group).getByRole("radio", { name: /Brutalism/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save UI style" }));
    await waitFor(() => {
      expect(useToasts.getState().toasts).toContainEqual(
        expect.objectContaining({ tone: "fail", title: "Could not save the UI style" }),
      );
    });
  });

  it("keeps the styles choosable while the previews fail, with a retry", async () => {
    stubApi(
      routes({
        [`GET ${BASE}/brand/styles`]: { status: 500, body: { title: "Server error" } },
      }),
    );
    renderAt(<BrandPage />);

    const group = await picker();
    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(within(group).getAllByRole("radio")).toHaveLength(10);
    expect(screen.queryByTestId("ui-style-css")).not.toBeInTheDocument();
  });

  it("shows a viewer the styles without letting them save", async () => {
    stubApi(routes({}, "viewer"));
    renderAt(<BrandPage />);

    await openStyles();
    const group = await screen.findByRole("radiogroup", { name: "UI style" });
    await screen.findByText(/Only project editors and maintainers/);
    for (const radio of within(group).getAllByRole("radio")) {
      expect(radio).toBeDisabled();
    }
    expect(screen.queryByRole("button", { name: "Save UI style" })).not.toBeInTheDocument();
  });

  it("hides the picker when the API does not serve the styles yet", async () => {
    stubApi(routes({}, "editor", OPS.slice(0, 2)));
    renderAt(<BrandPage />);

    expect(await screen.findByRole("tab", { name: "Theme" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "UI style" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
  });

  it("opens the picker from the look and feel card", async () => {
    const requests = stubApi(
      routes({
        [`PATCH ${BASE}/brand`]: {
          status: 200,
          body: { ...BRAND, style_key: "spatial", style_chosen: true },
        },
      }),
    );
    renderAt(<LookCard projectId={PROJECT} />);

    expect(
      await screen.findByText("UI style: Minimalism, the starter kit's own look."),
    ).toBeInTheDocument();
    const open = screen.getByRole("button", { name: "Choose UI style" });
    expect(open).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");
    const group = await picker({ inTab: false }); // the card has no tabs
    fireEvent.click(within(group).getByRole("radio", { name: /Spatial UI/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save UI style" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(await screen.findByText("UI style: Spatial UI (approximation).")).toBeInTheDocument();
  });
});

describe("theme tokens of a preview", () => {
  it("are the kit's theme.css tokens for the mode", () => {
    const light = themeVars(INDIGO, "light") as Record<string, string>;
    expect(light["--color-primary"]).toBe("#4338ca");
    expect(light["--color-surface-2"]).toBe("#f1f3f7");
    expect(light["--sidebar-active-text"]).toBe("#3730a3");
    expect(light["--radius-sm"]).toBe("5px");
    expect(light["--radius-lg"]).toBe("11px");
    expect(light["--focus"]).toBe("0 0 0 3px rgba(67, 56, 202, 0.35)");
    expect(light["--font-heading"]).toContain("'Inter Variable'");
    expect(light).not.toHaveProperty("--color-hero-from");
    expect((themeVars(INDIGO, "dark") as Record<string, string>)["--color-bg"]).toBe("#0b0d12");
  });
});
