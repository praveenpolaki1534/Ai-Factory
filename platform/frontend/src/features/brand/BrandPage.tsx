import { Info, Loader2, Moon, Palette, Save, Sun } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { useParams } from "react-router";

import { useEndpoint } from "@/api/capabilities";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { CustomizePanel } from "@/features/brand/CustomizePanel";
import { LogoPanel } from "@/features/brand/LogoPanel";
import {
  BRAND_OPS,
  type Brand,
  type ThemeInfo,
  useBrand,
  useUpdateBrand,
} from "@/features/brand/queries";
import { StylePicker } from "@/features/brand/StylePicker";
import { loadFonts } from "@/features/brand/theme-fonts";
import { ThemeGallery } from "@/features/brand/ThemeGallery";
import type { Mode } from "@/features/brand/palette";
import { AppMock, SignInMock } from "@/features/brand/ThemePreview";
import { canEditProject } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { readableProblem } from "@/features/scope/queries";
import { cn } from "@/lib/utils";

const WRITERS_ONLY = "Only project editors and maintainers can change the look.";

/**
 * `/projects/:projectId/brand`: the generated application's name, logo and theme. The starter
 * kit applies them when the application is built (no AI tokens), and the agents that build
 * screens follow them. Every choice has a default, so a build never waits for this page.
 */
export function BrandPage() {
  const { projectId = "" } = useParams();
  return <BrandView key={projectId} projectId={projectId} />;
}

function Header() {
  return (
    <header className="max-w-3xl space-y-1">
      <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
        <Palette aria-hidden="true" className="size-6 text-accent" /> Look and feel
      </h1>
      <p className="text-sm text-muted-foreground">
        Your application&apos;s name, logo, theme and UI style. They are applied when the
        application is created from the starter kit, without AI tokens, and every screen the agents
        build follows them. Nothing here is required: unchosen, the platform uses the best match for
        the product.
      </p>
    </header>
  );
}

function BrandView({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  const { available, query } = useBrand(projectId);
  const canWrite = canEditProject(project.data?.my_role);

  let body;
  if (available === "missing") {
    body = <WaitingOnBackend operation={BRAND_OPS.get} feature="Look and feel" phase="P4" />;
  } else if (query.isPending) {
    body = (
      <div className="space-y-3">
        <Skeleton className="h-72 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  } else if (query.isError) {
    body = <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />;
  } else {
    body = (
      <Studio
        projectId={projectId}
        brand={query.data}
        canWrite={canWrite}
        note={project.data && !canWrite ? WRITERS_ONLY : null}
      />
    );
  }
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-6">
        <Header />
        {body}
      </div>
    </div>
  );
}

function ModeSwitch({ mode, onChange }: { mode: Mode; onChange: (mode: Mode) => void }) {
  const name = useId();
  return (
    <fieldset className="flex w-fit rounded-lg border border-border bg-card p-0.5">
      <legend className="sr-only">Preview in</legend>
      {(
        [
          ["light", "Light", Sun],
          ["dark", "Dark", Moon],
        ] as const
      ).map(([value, label, Icon]) => (
        <label
          key={value}
          className={cn(
            "relative flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
            mode === value && "bg-muted font-medium text-foreground",
          )}
        >
          <input
            type="radio"
            name={name}
            value={value}
            checked={mode === value}
            onChange={() => {
              onChange(value);
            }}
            className="sr-only"
          />
          <Icon aria-hidden="true" className="size-3.5" />
          {label}
        </label>
      ))}
    </fieldset>
  );
}

function Studio({
  projectId,
  brand,
  canWrite,
  note,
}: {
  projectId: string;
  brand: Brand;
  canWrite: boolean;
  note: string | null;
}) {
  const update = useUpdateBrand(projectId);
  // The UI style section waits for an API that serves the styles' previews.
  const stylesServed = useEndpoint(BRAND_OPS.styles) !== "missing";
  const pendingTheme = update.mutation.isPending ? update.mutation.variables.theme_key : undefined;
  const selectedKey = pendingTheme ?? brand.theme_key;
  const selected: ThemeInfo | undefined =
    brand.themes.find((t) => t.key === selectedKey) ?? brand.themes[0];
  // While colours are being changed, the preview shows them; otherwise the theme as it is built
  // (the person's saved colours included), or the catalog theme being chosen right now.
  const [draft, setDraft] = useState<ThemeInfo | null>(null);
  const onDraft = useCallback((theme: ThemeInfo | null) => {
    setDraft(theme);
  }, []);
  const shown = draft ?? (pendingTheme ? selected : brand.effective);
  const [mode, setMode] = useState<Mode>(selected?.default_mode === "dark" ? "dark" : "light");
  // Every theme's fonts, so each miniature shows its own type (fetched once, on this page only).
  const families = useMemo(
    () => brand.themes.flatMap((t) => [t.heading.family, t.body.family]),
    [brand.themes],
  );
  useEffect(() => {
    void loadFonts(families);
  }, [families]);

  if (!selected || !shown) return null;
  // A monogram follows each theme's colours; an uploaded or designed logo is the same in all.
  const realLogo = brand.logo.kind === "monogram" ? null : brand.logo.url;
  // While colours change, the stored monogram still wears the old ones: draw it from the draft.
  const previewLogo = draft && brand.logo.kind === "monogram" ? null : brand.logo.url;
  const readOnly = !canWrite || update.available === "missing";
  const chosenTheme = brand.theme_chosen || pendingTheme !== undefined;
  const status = draft
    ? "previewing your colours, not saved yet"
    : brand.colors
      ? "your theme, in your colours"
      : chosenTheme
        ? "your theme"
        : "suggested, not chosen yet";

  return (
    <div className="space-y-6">
      <section
        aria-label="Preview of the application"
        className="space-y-3 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-semibold">
              {selected.name}
              <span className="ml-2 text-sm font-normal text-muted-foreground">{status}</span>
            </h2>
            <p className="text-sm text-muted-foreground">{shown.mood}</p>
          </div>
          <ModeSwitch mode={mode} onChange={setMode} />
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <SignInMock
            theme={shown}
            mode={mode}
            appName={brand.app_name}
            tagline={brand.tagline}
            highlights={brand.highlights}
            logoUrl={previewLogo}
            className="overflow-hidden rounded-lg border border-border shadow-sm"
          />
          <AppMock
            theme={shown}
            mode={mode}
            appName={brand.app_name}
            logoUrl={previewLogo}
            className="overflow-hidden rounded-lg border border-border shadow-sm"
          />
        </div>
        {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
      </section>

      <CustomizePanel
        // Start again from what is stored when the theme or the saved colours change.
        key={`${brand.theme_key}:${JSON.stringify(brand.colors)}`}
        projectId={projectId}
        brand={brand}
        base={selected}
        canWrite={canWrite}
        onDraft={onDraft}
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <NamePanel projectId={projectId} brand={brand} canWrite={canWrite} />
        <LogoPanel projectId={projectId} brand={brand} canWrite={canWrite} />
      </div>

      <section aria-labelledby="themes-heading" className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="max-w-3xl space-y-1">
            <h2 id="themes-heading" className="text-lg font-semibold">
              Theme
            </h2>
            <p className="text-sm text-muted-foreground">
              Colours, fonts, corners and the sidebar, in light and dark. Each preview is the
              application the starter kit builds with that theme.
            </p>
          </div>
          <ModeSwitch mode={mode} onChange={setMode} />
        </div>
        {!chosenTheme ? (
          <p className="flex items-start gap-2 rounded-lg border border-border bg-muted/40 p-3 text-sm">
            <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent" />
            {`No theme is chosen yet: the application is built with ${selected.name}, the best match${brand.domain ? ` for ${brand.domain}` : ""}. Pick any theme to make it yours.`}
          </p>
        ) : null}
        <ThemeGallery
          themes={brand.themes}
          suggested={brand.suggested}
          selected={selectedKey}
          mode={mode}
          appName={brand.app_name}
          logoUrl={realLogo}
          disabled={readOnly}
          domain={brand.domain}
          onSelect={(key) => {
            update.mutation.mutate(
              { theme_key: key },
              {
                onError: (error) => {
                  toast.error("Could not choose the theme", readableProblem(error));
                },
              },
            );
          }}
        />
        <p className="text-xs text-muted-foreground">
          An application that is already built keeps its look until it is changed: ask for the new
          theme in the change chat on the Live Preview page.
        </p>
      </section>

      {stylesServed ? (
        <section aria-labelledby="styles-heading" className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="max-w-3xl space-y-1">
              <h2 id="styles-heading" className="text-lg font-semibold">
                UI style
              </h2>
              <p className="text-sm text-muted-foreground">
                What the surfaces are made of: cards, panels, buttons, inputs, shadows and depth.
                Any style works with any theme; each preview is the application in your theme.
              </p>
            </div>
            <ModeSwitch mode={mode} onChange={setMode} />
          </div>
          <StylePicker
            key={brand.style_key}
            projectId={projectId}
            brand={brand}
            theme={shown}
            mode={mode}
            canWrite={canWrite}
            labelledBy="styles-heading"
          />
        </section>
      ) : null}
    </div>
  );
}

/** The application's name and tagline; empty goes back to the default. */
function NamePanel({
  projectId,
  brand,
  canWrite,
}: {
  projectId: string;
  brand: Brand;
  canWrite: boolean;
}) {
  const headingId = useId();
  const update = useUpdateBrand(projectId);
  const [name, setName] = useState(brand.app_name_set ? brand.app_name : "");
  const [tagline, setTagline] = useState(brand.tagline_set ? (brand.tagline ?? "") : "");
  const [lines, setLines] = useState<string[]>(() => storedLines(brand));
  const storedName = brand.app_name_set ? brand.app_name : "";
  const storedTagline = brand.tagline_set ? (brand.tagline ?? "") : "";
  const dirty =
    name.trim() !== storedName ||
    tagline.trim() !== storedTagline ||
    lines.map((l) => l.trim()).join("\n") !== storedLines(brand).join("\n");
  const readOnly = !canWrite || update.available === "missing";

  const save = (event: { preventDefault: () => void }) => {
    event.preventDefault();
    const highlights = lines.map((l) => l.trim()).filter((l) => l !== "");
    update.mutation.mutate(
      {
        app_name: name.trim() || null,
        tagline: tagline.trim() || null,
        highlights: highlights.length > 0 ? highlights : null,
      },
      {
        onSuccess: (saved) => {
          setName(saved.app_name_set ? saved.app_name : "");
          setTagline(saved.tagline_set ? (saved.tagline ?? "") : "");
          setLines(storedLines(saved));
          toast.ok("Saved", `The application is called ${saved.app_name}.`);
        },
        onError: (error) => {
          toast.error("Could not save the name", readableProblem(error));
        },
      },
    );
  };

  return (
    <section
      aria-labelledby={headingId}
      className="rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
    >
      <form className="space-y-4" onSubmit={save}>
        <div className="space-y-1">
          <h2 id={headingId} className="font-semibold">
            Name and sign-in page
          </h2>
          <p className="text-sm text-muted-foreground">
            The name is shown on the sign-in page, in the sidebar and in the browser tab; the
            tagline and highlights fill the sign-in page&apos;s brand panel. Leave a field empty to
            use the default.
          </p>
        </div>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Application name</span>
          <Input
            value={name}
            maxLength={60}
            disabled={readOnly}
            placeholder={brand.app_name_set ? "" : `${brand.app_name} (the project's name)`}
            onChange={(e) => {
              setName(e.target.value);
            }}
          />
        </label>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Tagline</span>
          <Input
            value={tagline}
            maxLength={160}
            disabled={readOnly}
            placeholder={
              brand.tagline_set ? "" : (brand.tagline ?? "One line about the application")
            }
            onChange={(e) => {
              setTagline(e.target.value);
            }}
          />
        </label>
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">Sign-in highlights</legend>
          {lines.map((line, index) => (
            <Input
              // Three fixed slots: the position is the identity.
              key={index}
              aria-label={`Highlight ${String(index + 1)}`}
              value={line}
              maxLength={60}
              disabled={readOnly}
              placeholder={
                brand.highlights_set ? "" : (brand.highlights[index] ?? "A thing the product does")
              }
              onChange={(e) => {
                const next = [...lines];
                next[index] = e.target.value;
                setLines(next);
              }}
            />
          ))}
        </fieldset>
        {canWrite ? (
          <Button
            type="submit"
            size="sm"
            disabled={!dirty || readOnly || update.mutation.isPending}
            className="bg-accent text-accent-foreground hover:bg-accent/90"
          >
            {update.mutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Save aria-hidden="true" className="size-4" />
            )}
            Save
          </Button>
        ) : null}
      </form>
    </section>
  );
}

/** The three highlight fields as stored: the person's lines, else empty (the defaults show). */
function storedLines(brand: Brand): string[] {
  const own = brand.highlights_set ? brand.highlights : [];
  return [0, 1, 2].map((index) => own[index] ?? "");
}
