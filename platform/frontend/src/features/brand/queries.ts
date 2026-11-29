/**
 * Look and feel (`aifp/api/v1/brand.py`): the generated application's name, tagline, theme and
 * logo, every default filled in, with the theme catalog and the logo designer's ideas. The
 * starter kit applies them when the application is built; no model call.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, csrfHeaders, parseResponse, type Schemas } from "@/api/http";
import { absolute, projectPath } from "@/api/request";

export type Brand = Schemas["BrandOut"];
export type ThemeInfo = Schemas["ThemeOut"];
export type Palette = Schemas["PaletteOut"];
export type LogoIdea = Schemas["IdeaOut"];
export type BrandChange = Schemas["BrandIn"];
/** A person's own colours on top of the chosen theme (`aifp/brand/custom.py`). */
export type Colors = Schemas["ColorsIn"];
export type FontPairing = Schemas["PairingOut"];
/** A UI style of the catalog (`aifp/brand/styles.py`): what the surfaces are made of. */
export type StyleInfo = Schemas["StyleOut"];
/** A design reference of the project (`aifp/brand/references.py`): a Figma design, a site, a screenshot. */
export type DesignReference = Schemas["DesignReferenceOut"];
export type StylePreviews = Schemas["StylePreviewsOut"];

export const BRAND_OPS = {
  get: "GET /api/v1/projects/{project_id}/brand",
  update: "PATCH /api/v1/projects/{project_id}/brand",
  upload: "PUT /api/v1/projects/{project_id}/brand/logo",
  remove: "DELETE /api/v1/projects/{project_id}/brand/logo",
  ideas: "POST /api/v1/projects/{project_id}/brand/logo/ideas",
  useIdea: "POST /api/v1/projects/{project_id}/brand/logo/ideas/{idea_id}",
  preview: "POST /api/v1/projects/{project_id}/brand/preview-theme",
  styles: "GET /api/v1/projects/{project_id}/brand/styles",
} as const satisfies Record<string, Operation>;

export const brandKeys = {
  brand: (projectId: string) => ["project", projectId, "brand"] as const,
  styles: (projectId: string) => ["project", projectId, "brand", "styles"] as const,
};

/** The logo designer works in a worker for under a minute: poll while it does. */
export const IDEAS_POLL_MS = 4000;

export function useBrand(projectId: string) {
  const available = useEndpoint(BRAND_OPS.get);
  const query = useQuery({
    queryKey: brandKeys.brand(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/brand", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) => (q.state.data?.ideas.status === "generating" ? IDEAS_POLL_MS : false),
  });
  return { available, query };
}

function useBrandMutation<V>(
  projectId: string,
  operation: Operation,
  run: (v: V) => Promise<Brand>,
) {
  const client = useQueryClient();
  const available = useEndpoint(operation);
  return {
    available,
    mutation: useMutation({
      mutationFn: run,
      onSuccess: (brand) => {
        client.setQueryData(brandKeys.brand(projectId), brand);
      },
      onError: () => client.invalidateQueries({ queryKey: brandKeys.brand(projectId) }),
    }),
  };
}

/** Name, tagline or theme: a field left out stays, null goes back to the default. */
export function useUpdateBrand(projectId: string) {
  return useBrandMutation(projectId, BRAND_OPS.update, (change: BrandChange) =>
    call(
      api.PATCH("/api/v1/projects/{project_id}/brand", {
        params: { path: { project_id: projectId } },
        body: change,
      }),
    ),
  );
}

/** Multipart upload (field `file`): SVG, PNG, JPEG or WebP, at most 512 KB. */
export async function uploadLogo(projectId: string, file: File): Promise<Brand> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(absolute(projectPath(projectId, "/brand/logo")), {
    method: "PUT",
    body: form,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...csrfHeaders("PUT") },
  });
  return parseResponse<Brand>(response);
}

export function useUploadLogo(projectId: string) {
  return useBrandMutation(projectId, BRAND_OPS.upload, (file: File) => uploadLogo(projectId, file));
}

/** Back to the monogram of the initials. */
export function useRemoveLogo(projectId: string) {
  return useBrandMutation(projectId, BRAND_OPS.remove, () =>
    call(
      api.DELETE("/api/v1/projects/{project_id}/brand/logo", {
        params: { path: { project_id: projectId } },
      }),
    ),
  );
}

/** The logo designer proposes four logos (one model call in a worker). */
export function useProposeLogos(projectId: string) {
  return useBrandMutation(projectId, BRAND_OPS.ideas, () =>
    call(
      api.POST("/api/v1/projects/{project_id}/brand/logo/ideas", {
        params: { path: { project_id: projectId } },
      }),
    ),
  );
}

export function useLogoIdea(projectId: string) {
  return useBrandMutation(projectId, BRAND_OPS.useIdea, (ideaId: string) =>
    call(
      api.POST("/api/v1/projects/{project_id}/brand/logo/ideas/{idea_id}", {
        params: { path: { project_id: projectId, idea_id: ideaId } },
      }),
    ),
  );
}

/**
 * A theme in the person's colours as the platform would build it (every text kept readable),
 * without saving: what the page previews while the colours are being chosen. Off without colours.
 */
export function useThemePreview(projectId: string, themeKey: string, colors: Colors | null) {
  const available = useEndpoint(BRAND_OPS.preview);
  return useQuery({
    queryKey: ["project", projectId, "theme-preview", themeKey, colors] as const,
    queryFn: ({ signal }) =>
      call(
        api.POST("/api/v1/projects/{project_id}/brand/preview-theme", {
          params: { path: { project_id: projectId } },
          body: { theme_key: themeKey, colors },
          signal,
        }),
      ),
    enabled: colors !== null && canTry(available) && projectId !== "",
    placeholderData: (previous) => previous, // no flash while a new colour is computed
    staleTime: 60_000,
  });
}

/**
 * The CSS the UI style previews are drawn with: the starter kit's own components and every
 * style's layer, scoped (the same rules the application gets). The same for every theme, so it
 * is fetched once.
 */
export function useStylePreviews(projectId: string) {
  const available = useEndpoint(BRAND_OPS.styles);
  const query = useQuery({
    queryKey: brandKeys.styles(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/brand/styles", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    staleTime: Infinity,
  });
  return { available, query };
}

/** An SVG drawing the platform rebuilt, shown as an image (an image never runs scripts). */
export function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** Why the logo designer stopped (`aifp/brand/designer.py`). */
export function ideasFailure(error: string | null): string {
  if (!error) return "The logo designer stopped without giving a reason.";
  if (error.startsWith("invalid_output")) {
    return "The designer's answer had no usable drawing. Trying again usually works.";
  }
  const reasons: Partial<Record<string, string>> = {
    budget_denied: "The project's AI budget has no room for logo ideas.",
    no_route_available: "No AI model is available for design work. Check the model routing.",
    no_provider: "No AI model could design the logos. Check the organization's model providers.",
    auth_error: "The AI provider rejected its credentials. Check the API key under Settings.",
    provider_quota: "The AI provider account has no usage left.",
    refused: "The model declined to design logos for this brief.",
  };
  return reasons[error] ?? error;
}
