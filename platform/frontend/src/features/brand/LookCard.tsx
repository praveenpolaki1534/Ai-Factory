import { ChevronDown, Palette } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { DesignReferencesNote } from "@/features/brand/DesignReferences";
import type { Mode } from "@/features/brand/palette";
import { type Brand, type StyleInfo, type ThemeInfo, useBrand } from "@/features/brand/queries";
import { designReferences } from "@/features/brand/references";
import { StylePicker } from "@/features/brand/StylePicker";
import { loadFonts } from "@/features/brand/theme-fonts";
import { AppMock, Swatches } from "@/features/brand/ThemePreview";
import { canEditProject } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { cn } from "@/lib/utils";

const LOGO: Record<string, string> = {
  monogram: "monogram of the initials",
  upload: "uploaded logo",
  ai: "AI-designed logo",
};

/**
 * The look the application will be built with, before a build: its name, theme, UI style and
 * logo, with a link to change them and the UI style picker in place. Nothing when the API does
 * not serve the brand; the design references instead when the project has any.
 */
export function LookCard({ projectId }: { projectId: string }) {
  const headingId = useId();
  const pickerId = useId();
  const [picking, setPicking] = useState(false);
  const { available, query } = useBrand(projectId);
  const brand = query.data;
  // The theme as the application is built with it: the person's own colours included.
  const theme = brand?.effective;
  useEffect(() => {
    if (theme) void loadFonts([theme.heading.family, theme.body.family]);
  }, [theme]);
  if (available === "missing" || !brand || !theme) return null;
  // Design references decide the look: no theme or UI style is offered for this application.
  const references = designReferences(brand);
  if (references.length > 0) return <DesignReferencesNote references={references} />;
  // An API from before UI styles serves none: the card shows the rest as before.
  const catalog: readonly StyleInfo[] = Array.isArray(brand.styles) ? brand.styles : [];
  const style = catalog.find((s) => s.key === brand.style_key);
  const mode: Mode = theme.default_mode === "dark" ? "dark" : "light";
  return (
    <section
      aria-labelledby={headingId}
      className="space-y-4 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
    >
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
        <AppMock
          theme={theme}
          mode={mode}
          appName={brand.app_name}
          logoUrl={brand.logo.url}
          className="w-full shrink-0 overflow-hidden rounded-lg border border-border sm:w-56"
        />
        <div className="min-w-0 flex-1 space-y-1.5">
          <h2 id={headingId} className="flex items-center gap-2 font-semibold">
            <Palette aria-hidden="true" className="size-4 text-accent" /> Look and feel
          </h2>
          <p className="text-sm">
            <span className="font-medium">{brand.app_name}</span>
            {` in the ${theme.name} theme${brand.theme_chosen ? "" : " (suggested)"}, with the ${LOGO[brand.logo.kind] ?? "logo"}.`}
          </p>
          {style ? (
            <p className="text-sm text-muted-foreground">
              {`UI style: ${style.name}${style.approximate ? " (approximation)" : ""}${brand.style_chosen ? "" : ", the starter kit's own look"}.`}
            </p>
          ) : null}
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            <Swatches theme={theme} mode="light" />
            {theme.mood}
          </p>
        </div>
        <div className="flex shrink-0 flex-col gap-2 self-start sm:self-center">
          <Link
            to={projectUrl(projectId, "brand")}
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-md border border-border px-3 text-sm font-medium hover:bg-muted"
          >
            Choose theme and logo
          </Link>
          {style ? (
            <button
              type="button"
              aria-expanded={picking}
              aria-controls={pickerId}
              onClick={() => {
                setPicking((open) => !open);
              }}
              className="inline-flex h-8 items-center justify-center gap-1.5 rounded-md border border-border px-3 text-sm font-medium hover:bg-muted"
            >
              Choose UI style
              <ChevronDown
                aria-hidden="true"
                className={cn("size-4 transition-transform", picking && "rotate-180")}
              />
            </button>
          ) : null}
        </div>
      </div>
      {picking ? (
        <div id={pickerId}>
          <LookStylePicker projectId={projectId} brand={brand} theme={theme} mode={mode} />
        </div>
      ) : null}
    </section>
  );
}

/** The picker, opened on demand: only then is the project's role (who may save) asked for. */
function LookStylePicker({
  projectId,
  brand,
  theme,
  mode,
}: {
  projectId: string;
  brand: Brand;
  theme: ThemeInfo;
  mode: Mode;
}) {
  const project = useProject(projectId);
  return (
    <StylePicker
      key={brand.style_key}
      projectId={projectId}
      brand={brand}
      theme={theme}
      mode={mode}
      canWrite={canEditProject(project.data?.my_role)}
    />
  );
}
