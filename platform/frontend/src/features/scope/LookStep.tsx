import { Check, Info, Palette } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";

import { useEndpoint } from "@/api/capabilities";
import { ProblemAlert, Skeleton } from "@/components/status";
import type { Mode } from "@/features/brand/palette";
import { BRAND_OPS, type Brand, useStylePreviews } from "@/features/brand/queries";
import { ModeSwitch, Segmented } from "@/features/brand/stage-controls";
import { STAGE_VIEWS, type StageView } from "@/features/brand/stage-views";
import { StyleList } from "@/features/brand/StyleList";
import { StyleSheets, StyleStage } from "@/features/brand/StylePreview";
import { loadFonts } from "@/features/brand/theme-fonts";
import { ThemeList } from "@/features/brand/ThemeList";
import { AppMock, SignInMock } from "@/features/brand/ThemePreview";
import {
  type LookDraft,
  lookSummary,
  type ScopeStep,
  shownTheme,
  styleCatalog,
} from "@/features/scope/look";
import { cn } from "@/lib/utils";

/**
 * The second step of approving a scope: the UI style and theme the whole application is built
 * in, chosen on a live preview of this product before anything is built. Nothing is saved here;
 * approving the scope saves the look first, then builds with it.
 */
export function LookStep({
  projectId,
  brand,
  draft,
  canEdit,
  onChange,
}: {
  projectId: string;
  brand: Brand;
  draft: LookDraft;
  canEdit: boolean;
  onChange: (draft: LookDraft) => void;
}) {
  const styleHeading = useId();
  const themeHeading = useId();
  // The styles' previews need an API that serves them; without it the stage shows the theme only.
  const stylesServed = useEndpoint(BRAND_OPS.styles) !== "missing";
  const previews = useStylePreviews(projectId);
  const loaded = stylesServed ? previews.query.data : undefined;
  const catalog = styleCatalog(brand);
  const offerStyles = catalog.length > 0 && stylesServed;
  const theme = shownTheme(brand, draft);
  const [mode, setMode] = useState<Mode>(theme.default_mode === "dark" ? "dark" : "light");
  const [view, setView] = useState<StageView>("dashboard");
  // Every theme's fonts, so each tile and the stage show their own type.
  const families = useMemo(
    () => brand.themes.flatMap((t) => [t.heading.family, t.body.family]),
    [brand.themes],
  );
  useEffect(() => {
    void loadFonts(families);
  }, [families]);

  const logo = brand.logo.kind === "monogram" ? null : brand.logo.url;
  const style = catalog.find((s) => s.key === draft.styleKey);
  const themeChanged = draft.themeKey !== brand.theme_key;

  return (
    <div className="space-y-4">
      {loaded ? <StyleSheets previews={loaded} /> : null}
      <p className="max-w-3xl text-sm text-muted-foreground">
        {`Every screen of ${brand.app_name}, from sign-in to settings, is built in the UI style and theme you choose here. Approving the scope saves them, then the build starts with them.`}
      </p>
      <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(0,1.15fr)_minmax(400px,1fr)]">
        <section
          aria-label={`Preview of ${brand.app_name}`}
          className="min-w-0 space-y-3 xl:sticky xl:top-0"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Segmented legend="Screen" value={view} options={STAGE_VIEWS} onChange={setView} />
            <ModeSwitch mode={mode} onChange={setMode} />
          </div>
          <div className="rounded-xl border border-border bg-[radial-gradient(var(--border)_1px,transparent_1px)] [background-size:14px_14px] p-3 md:p-5">
            <div
              key={`${view}:${theme.key}:${draft.styleKey}:${mode}`}
              className="stage-in overflow-hidden rounded-lg border border-border shadow-lg"
            >
              {view === "signin" ? (
                <SignInMock
                  theme={theme}
                  mode={mode}
                  appName={brand.app_name}
                  tagline={brand.tagline}
                  highlights={brand.highlights}
                  logoUrl={logo}
                />
              ) : loaded ? (
                <StyleStage
                  styleKey={draft.styleKey}
                  theme={theme}
                  mode={mode}
                  screen={view}
                  appName={brand.app_name}
                  logoUrl={logo}
                />
              ) : stylesServed && previews.query.isPending ? (
                <Skeleton className="aspect-[16/10] w-full rounded-none" />
              ) : (
                <AppMock theme={theme} mode={mode} appName={brand.app_name} logoUrl={logo} />
              )}
            </div>
          </div>
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground" aria-live="polite">
            <Palette aria-hidden="true" className="size-3.5 shrink-0 text-accent" />
            {`${brand.app_name} in ${lookSummary(brand, draft)}, ${mode} mode.`}
          </p>
        </section>

        <div className="min-w-0 space-y-6">
          {offerStyles ? (
            <section aria-labelledby={styleHeading} className="space-y-3">
              <div className="space-y-1">
                <h2 id={styleHeading} className="font-semibold">
                  UI style
                </h2>
                <p className="text-sm text-muted-foreground">
                  What the surfaces are made of: cards, panels, buttons, inputs and depth. Any style
                  works with any theme.
                </p>
              </div>
              {previews.query.isError ? (
                <ProblemAlert
                  error={previews.query.error}
                  onRetry={() => void previews.query.refetch()}
                />
              ) : null}
              <StyleList
                styles={catalog}
                choice={draft.styleKey}
                saved={brand.style_key}
                savedIsChosen={brand.style_chosen}
                theme={theme}
                mode={mode}
                ready={Boolean(loaded)}
                // The look is saved with the approval: no save button of its own here.
                canWrite={false}
                disabled={!canEdit}
                saving={false}
                onChoose={(key) => {
                  onChange({ ...draft, styleKey: key });
                  if (view === "signin") setView("dashboard");
                }}
                onSave={() => undefined}
              />
              {!brand.style_chosen && draft.styleKey === brand.style_key && style ? (
                <p className="text-xs text-muted-foreground">
                  {`${style.name} is the starter kit's own look. Pick another style to give ${brand.app_name} its own.`}
                </p>
              ) : null}
            </section>
          ) : null}

          <section aria-labelledby={themeHeading} className="space-y-3">
            <div className="space-y-1">
              <h2 id={themeHeading} className="font-semibold">
                Theme
              </h2>
              <p className="text-sm text-muted-foreground">
                Colours, fonts, corners and the sidebar, in light and dark.
              </p>
            </div>
            {brand.colors !== null && themeChanged ? (
              <p className="flex items-start gap-2 rounded-lg border border-accent/40 bg-accent-soft/40 p-3 text-sm">
                <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent" />
                Your own colours belong to the current theme. With another theme, the application
                uses that theme&apos;s colours.
              </p>
            ) : null}
            <ThemeList
              themes={brand.themes}
              suggested={brand.suggested}
              selected={draft.themeKey}
              mode={mode}
              disabled={!canEdit}
              domain={brand.domain}
              onSelect={(key) => {
                onChange({ ...draft, themeKey: key });
              }}
            />
          </section>
        </div>
      </div>
    </div>
  );
}

/**
 * The two steps of approving a scope, as a short numbered sequence: what to build, then how it
 * looks. A step that cannot be opened yet says why.
 */
export function ScopeSteps({
  step,
  onStep,
  lookReason,
}: {
  step: ScopeStep;
  onStep: (step: ScopeStep) => void;
  /** Why the look step cannot open yet (no feature selected), or null. */
  lookReason: string | null;
}) {
  const steps: readonly (readonly [ScopeStep, string, string])[] = [
    ["features", "Features and phases", "What to build, phase by phase"],
    ["look", "Look and feel", "The UI style and theme it is built in"],
  ];
  return (
    <nav aria-label="Approval steps">
      <ol className="flex flex-col gap-2 sm:flex-row sm:items-stretch sm:gap-3">
        {steps.map(([key, label, detail], index) => {
          const current = key === step;
          const done = key === "features" && step === "look";
          // Why this step cannot be opened now: the look waits for a selected feature.
          const reason = key === "look" && !current ? lookReason : null;
          return (
            <li key={key} className="flex min-w-0 flex-1 items-center gap-3">
              {index > 0 ? (
                <span aria-hidden="true" className="hidden h-px w-8 shrink-0 bg-border sm:block" />
              ) : null}
              <button
                type="button"
                aria-current={current ? "step" : undefined}
                disabled={reason !== null}
                title={reason ?? undefined}
                onClick={() => {
                  onStep(key);
                }}
                className={cn(
                  "flex w-full min-w-0 items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors",
                  "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                  current
                    ? "border-accent bg-accent-soft/40"
                    : "border-border bg-card hover:bg-muted disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-card",
                )}
              >
                <span
                  className={cn(
                    "grid size-7 shrink-0 place-items-center rounded-full text-sm font-semibold",
                    current || done
                      ? "bg-accent text-accent-foreground"
                      : "bg-muted text-muted-foreground",
                  )}
                >
                  {done ? <Check aria-hidden="true" className="size-4" /> : index + 1}
                </span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">{label}</span>
                  <span className="block truncate text-xs text-muted-foreground">{detail}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
