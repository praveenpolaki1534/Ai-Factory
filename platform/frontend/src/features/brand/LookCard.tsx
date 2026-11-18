import { Palette } from "lucide-react";
import { useEffect, useId } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { useBrand } from "@/features/brand/queries";
import { loadFonts } from "@/features/brand/theme-fonts";
import { AppMock, Swatches } from "@/features/brand/ThemePreview";

const LOGO: Record<string, string> = {
  monogram: "monogram of the initials",
  upload: "uploaded logo",
  ai: "AI-designed logo",
};

/**
 * The look the application will be built with, before a build: its name, theme and logo, with
 * a link to change them. Nothing when the API does not serve the brand.
 */
export function LookCard({ projectId }: { projectId: string }) {
  const headingId = useId();
  const { available, query } = useBrand(projectId);
  const brand = query.data;
  // The theme as the application is built with it: the person's own colours included.
  const theme = brand?.effective;
  useEffect(() => {
    if (theme) void loadFonts([theme.heading.family, theme.body.family]);
  }, [theme]);
  if (available === "missing" || !brand || !theme) return null;
  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-xl border border-border bg-card p-4 shadow-sm sm:flex-row sm:items-center md:p-5"
    >
      <AppMock
        theme={theme}
        mode={theme.default_mode === "dark" ? "dark" : "light"}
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
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Swatches theme={theme} mode="light" />
          {theme.mood}
        </p>
      </div>
      <Link
        to={projectUrl(projectId, "brand")}
        className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 self-start rounded-md border border-border px-3 text-sm font-medium hover:bg-muted sm:self-center"
      >
        Choose theme and logo
      </Link>
    </section>
  );
}
