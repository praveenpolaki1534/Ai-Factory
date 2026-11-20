import { Info, Loader2, Moon, Palette, Save, Sun } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";

import { useEndpoint } from "@/api/capabilities";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { tabId, tabPanelId } from "@/components/ui/tab-ids";
import { Tabs } from "@/components/ui/tabs";
import { CustomizePanel } from "@/features/brand/CustomizePanel";
import { LogoPanel } from "@/features/brand/LogoPanel";
import {
  BRAND_OPS,
  type Brand,
  type StyleInfo,
  type ThemeInfo,
  useBrand,
  useStylePreviews,
  useUpdateBrand,
} from "@/features/brand/queries";
import { StyleList } from "@/features/brand/StyleList";
import { type StageScreen, StyleSheets, StyleStage } from "@/features/brand/StylePreview";
import { loadFonts } from "@/features/brand/theme-fonts";
import { ThemeChip, ThemeList } from "@/features/brand/ThemeList";
import type { Mode } from "@/features/brand/palette";
import { AppMock, SignInMock, Swatches } from "@/features/brand/ThemePreview";
import { canEditProject } from "@/features/preview/queries";
import { useProject } from "@/features/projects/queries";
import { readableProblem } from "@/features/scope/queries";
import { cn } from "@/lib/utils";

const WRITERS_ONLY = "Only project editors and maintainers can change the look.";

/**
 * `/projects/:projectId/brand`: the generated application's name, logo, theme and UI style. The
 * starter kit applies them when the application is built (no AI tokens), and the agents that
 * build screens follow them. Every choice has a default, so a build never waits for this page.
 *
 * Laid out as a studio: a summary of the four choices, a stage that shows the application with
 * all of them at once (and stays in view on wide screens), and an editor with one tab per choice.
 */
export function BrandPage() {
  const { projectId = "" } = useParams();
  return <BrandView key={projectId} projectId={projectId} />;
}

function Header({ appName }: { appName: string | undefined }) {
  return (
    <header className="max-w-3xl space-y-1">
      <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
        <Palette aria-hidden="true" className="size-6 text-accent" /> Look and feel
      </h1>
      <p className="text-sm text-muted-foreground">
        {`How ${appName ?? "your application"} looks: its name and logo, its colours, and what its screens are made of. The starter kit applies your choices when the application is built, without AI tokens. Anything you leave alone uses the best match for the product.`}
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
      <div className="mx-auto max-w-7xl space-y-5 p-4 md:p-6">
        <Header appName={query.data?.app_name} />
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

type EditorTab = "theme" | "style" | "colours" | "identity";
type StageView = StageScreen | "signin";

const STAGE_VIEWS: readonly (readonly [StageView, string])[] = [
  ["dashboard", "Dashboard"],
  ["board", "Board"],
  ["form", "Form"],
  ["signin", "Sign-in"],
];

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
  const styleUpdate = useUpdateBrand(projectId);
  // The styles' previews need an API that serves them; without it the stage shows the theme only.
  const stylesServed = useEndpoint(BRAND_OPS.styles) !== "missing";
  const previews = useStylePreviews(projectId);
  const loaded = stylesServed ? previews.query.data : undefined;
  const catalog: readonly StyleInfo[] = Array.isArray(brand.styles) ? brand.styles : [];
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
  // The style being looked at: shown on the stage at once, built only once it is saved.
  const [styleDraft, setStyleDraft] = useState<string | null>(null);
  const styleShown = styleDraft ?? brand.style_key;
  const [mode, setMode] = useState<Mode>(selected?.default_mode === "dark" ? "dark" : "light");
  const [tab, setTab] = useState<EditorTab>("theme");
  const [view, setView] = useState<StageView>("dashboard");
  const editor = useRef<HTMLDivElement>(null);
  const tabsPrefix = useId();
  // Every theme's fonts, so each sketch and the stage show their own type (this page only).
  const families = useMemo(
    () => brand.themes.flatMap((t) => [t.heading.family, t.body.family]),
    [brand.themes],
  );
  useEffect(() => {
    void loadFonts(families);
  }, [families]);

  const shown = draft ?? (pendingTheme ? selected : brand.effective);
  if (!selected || !shown) return null;
  // A monogram follows each theme's colours; an uploaded or designed logo is the same in all.
  // While colours change, the stored monogram still wears the old ones: draw it from the draft.
  const previewLogo = draft && brand.logo.kind === "monogram" ? null : brand.logo.url;
  const stageLogo = brand.logo.kind === "monogram" ? null : brand.logo.url;
  const readOnly = !canWrite || update.available === "missing";
  const chosenTheme = brand.theme_chosen || pendingTheme !== undefined;
  const status = draft
    ? "previewing your colours, not saved yet"
    : brand.colors
      ? "your theme, in your colours"
      : chosenTheme
        ? "your theme"
        : "suggested, not chosen yet";
  const style = catalog.find((s) => s.key === styleShown);
  const styleStatus =
    styleShown !== brand.style_key
      ? "on the preview, not saved yet"
      : brand.style_chosen
        ? "your style"
        : "the starter kit's own look";

  const open = (next: EditorTab) => {
    setTab(next);
    editor.current?.scrollIntoView({ block: "nearest" });
  };
  const saveStyle = () => {
    styleUpdate.mutation.mutate(
      { style_key: styleShown },
      {
        onSuccess: (saved) => {
          setStyleDraft(null);
          const name = saved.styles.find((s) => s.key === saved.style_key)?.name;
          toast.ok("UI style saved", `The application is built in ${name ?? "it"}.`);
        },
        onError: (error) => {
          toast.error("Could not save the UI style", readableProblem(error));
        },
      },
    );
  };

  const tabs = [
    { id: "theme" as const, label: "Theme" },
    ...(catalog.length > 0 && stylesServed ? [{ id: "style" as const, label: "UI style" }] : []),
    { id: "colours" as const, label: "Colours" },
    { id: "identity" as const, label: "Name and logo" },
  ];
  const panel = (id: EditorTab, children: ReactNode) => (
    <div
      role="tabpanel"
      id={tabPanelId(tabsPrefix, id)}
      aria-labelledby={tabId(tabsPrefix, id)}
      hidden={tab !== id}
      className="space-y-4 pt-4"
    >
      {children}
    </div>
  );

  return (
    <div className="space-y-5">
      {loaded ? <StyleSheets previews={loaded} /> : null}
      <section aria-label="Your look" className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <SummaryTile
          label="Theme"
          active={tab === "theme"}
          onOpen={() => {
            open("theme");
          }}
          art={<ThemeChip theme={shown} mode={mode} />}
          value={selected.name}
          detail={status}
        />
        {catalog.length > 0 && stylesServed ? (
          <SummaryTile
            label="UI style"
            active={tab === "style"}
            onOpen={() => {
              open("style");
            }}
            art={<StyleGlyph styleKey={styleShown} />}
            value={style?.name ?? "Minimalism"}
            detail={styleStatus}
          />
        ) : null}
        <SummaryTile
          label="Colours"
          active={tab === "colours"}
          onOpen={() => {
            open("colours");
          }}
          art={<Swatches theme={shown} mode={mode} />}
          value={brand.colors ? "Your colours" : "The theme's colours"}
          detail={brand.colors ? "on top of the theme" : "set your brand colour"}
        />
        <SummaryTile
          label="Name and logo"
          active={tab === "identity"}
          onOpen={() => {
            open("identity");
          }}
          art={
            <img
              src={brand.logo.url}
              alt=""
              className="size-9 rounded-md border border-border bg-background object-contain"
            />
          }
          value={brand.app_name}
          detail={brand.app_name_set ? "your name" : "the project's name"}
        />
      </section>

      <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(0,1.2fr)_minmax(380px,1fr)]">
        <section
          aria-label="Preview of the application"
          className="min-w-0 space-y-3 xl:sticky xl:top-0"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Segmented
              legend="Screen"
              value={view}
              options={STAGE_VIEWS}
              onChange={(next) => {
                setView(next);
              }}
            />
            <ModeSwitch mode={mode} onChange={setMode} />
          </div>
          <div className="rounded-xl border border-border bg-[radial-gradient(var(--border)_1px,transparent_1px)] [background-size:14px_14px] p-3 md:p-5">
            <div
              key={`${view}:${shown.key}:${styleShown}:${mode}:${JSON.stringify(brand.colors)}`}
              className="stage-in overflow-hidden rounded-lg border border-border shadow-lg"
            >
              {view === "signin" ? (
                <SignInMock
                  theme={shown}
                  mode={mode}
                  appName={brand.app_name}
                  tagline={brand.tagline}
                  highlights={brand.highlights}
                  logoUrl={previewLogo}
                />
              ) : loaded ? (
                <StyleStage
                  styleKey={styleShown}
                  theme={shown}
                  mode={mode}
                  screen={view}
                  appName={brand.app_name}
                  logoUrl={draft ? null : stageLogo}
                />
              ) : stylesServed && previews.query.isPending ? (
                <Skeleton className="aspect-[16/10] w-full rounded-none" />
              ) : (
                <AppMock theme={shown} mode={mode} appName={brand.app_name} logoUrl={previewLogo} />
              )}
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            {`What the starter kit builds: ${draft || brand.colors ? `the ${selected.name} theme in your colours` : `${selected.name} colours`}${style && view !== "signin" ? `, ${style.name} surfaces` : ""}, in ${mode} mode.`}
            {note ? ` ${note}` : ""}
          </p>
        </section>

        <div ref={editor} className="min-w-0 scroll-mt-4">
          <Tabs
            items={tabs}
            value={tab}
            onChange={setTab}
            label="Look and feel settings"
            idPrefix={tabsPrefix}
          />
          {panel(
            "theme",
            <>
              <p className="text-sm text-muted-foreground">
                Colours, fonts, corners and the sidebar, in light and dark. Choosing a theme saves
                it.
              </p>
              {brand.colors ? (
                <p className="flex items-start gap-2 rounded-lg border border-accent/40 bg-accent-soft/40 p-3 text-sm">
                  <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent" />
                  {`Your own colours are on (brand colour ${brand.colors.primary}), on top of the theme. Picking a theme uses its colours instead and sets yours aside.`}
                </p>
              ) : null}
              {!chosenTheme && !brand.colors ? (
                <p className="flex items-start gap-2 rounded-lg border border-border bg-muted/40 p-3 text-sm">
                  <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent" />
                  {`No theme is chosen yet: the application is built with ${selected.name}, the best match${brand.domain ? ` for ${brand.domain}` : ""}. Pick any theme to make it yours.`}
                </p>
              ) : null}
              <ThemeList
                themes={brand.themes}
                suggested={brand.suggested}
                selected={selectedKey}
                mode={mode}
                disabled={readOnly}
                domain={brand.domain}
                onSelect={(key) => {
                  // Own colours sit on top of any theme: picking a theme means its colours, so
                  // they are set aside (and the person is told), or the pick would seem to do
                  // nothing.
                  const ownColours = brand.colors !== null;
                  update.mutation.mutate(
                    ownColours ? { theme_key: key, colors: null } : { theme_key: key },
                    {
                      onSuccess: (saved) => {
                        if (!ownColours) return;
                        const name = saved.themes.find((t) => t.key === saved.theme_key)?.name;
                        toast.ok(
                          `${name ?? "The theme"} is on`,
                          "Your own colours were set aside. Set them again on the Colours tab.",
                        );
                      },
                      onError: (error) => {
                        toast.error("Could not choose the theme", readableProblem(error));
                      },
                    },
                  );
                }}
              />
              <p className="text-xs text-muted-foreground">
                An application that is already built keeps its look until it is changed: ask for the
                new theme in the change chat on the Live Preview page.
              </p>
            </>,
          )}
          {catalog.length > 0 && stylesServed
            ? panel(
                "style",
                <>
                  <p className="text-sm text-muted-foreground">
                    What the surfaces are made of: cards, panels, buttons, inputs, shadows and
                    depth. Any style works with any theme. Pick one to see it on the preview.
                  </p>
                  {previews.query.isError ? (
                    <ProblemAlert
                      error={previews.query.error}
                      onRetry={() => void previews.query.refetch()}
                    />
                  ) : null}
                  <StyleList
                    styles={catalog}
                    choice={styleShown}
                    saved={brand.style_key}
                    savedIsChosen={brand.style_chosen}
                    theme={shown}
                    mode={mode}
                    ready={Boolean(loaded)}
                    canWrite={canWrite}
                    disabled={!canWrite || styleUpdate.available === "missing"}
                    saving={styleUpdate.mutation.isPending}
                    onChoose={(key) => {
                      setStyleDraft(key === brand.style_key ? null : key);
                      if (view === "signin") setView("dashboard");
                    }}
                    onSave={saveStyle}
                  />
                </>,
              )
            : null}
          {panel(
            "colours",
            <CustomizePanel
              // Start again from what is stored when the theme or the saved colours change.
              key={`${brand.theme_key}:${JSON.stringify(brand.colors)}`}
              projectId={projectId}
              brand={brand}
              base={selected}
              canWrite={canWrite}
              onDraft={onDraft}
            />,
          )}
          {panel(
            "identity",
            <>
              <NamePanel projectId={projectId} brand={brand} canWrite={canWrite} />
              <LogoPanel projectId={projectId} brand={brand} canWrite={canWrite} />
            </>,
          )}
        </div>
      </div>
    </div>
  );
}

/** One of the four choices at a glance; opens its tab in the editor. */
function SummaryTile({
  label,
  value,
  detail,
  art,
  active,
  onOpen,
}: {
  label: string;
  value: string;
  detail: string;
  art: ReactNode;
  active: boolean;
  onOpen: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-pressed={active}
      className={cn(
        "flex min-w-0 items-center gap-3 rounded-xl border bg-card p-3 text-left shadow-sm transition-colors",
        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
        active ? "border-accent" : "border-border hover:border-muted-foreground/40",
      )}
    >
      <span className="flex shrink-0 items-center">{art}</span>
      <span className="min-w-0">
        <span className="block text-xs text-muted-foreground">{label}</span>
        <span className="block truncate text-sm font-semibold">{value}</span>
        <span className="block truncate text-xs text-muted-foreground">{detail}</span>
      </span>
    </button>
  );
}

/** A tiny abstract of a style for the summary: the shape of its surfaces, drawn in CSS. */
function StyleGlyph({ styleKey }: { styleKey: string }) {
  return (
    <span
      aria-hidden="true"
      className="relative grid size-9 place-items-center overflow-hidden rounded-md border border-border bg-muted"
    >
      <span
        className={cn(
          "h-5 w-6 bg-card",
          {
            minimalism: "rounded-sm border border-border",
            bento: "rounded-md border border-border",
            glassmorphism: "rounded-md border border-white/60 bg-white/50 backdrop-blur-sm",
            "liquid-glass": "rounded-lg border border-white/70 bg-white/40 shadow-sm",
            neumorphism:
              "rounded-md shadow-[2px_2px_4px_rgba(0,0,0,0.15),-2px_-2px_4px_rgba(255,255,255,0.9)]",
            claymorphism:
              "rounded-lg shadow-[inset_-2px_-2px_3px_rgba(0,0,0,0.12),2px_3px_4px_rgba(0,0,0,0.12)]",
            brutalism:
              "rounded-none border-2 border-foreground shadow-[2px_2px_0_0_var(--foreground)]",
            skeuomorphism:
              "rounded-sm border border-border bg-gradient-to-b from-card to-muted shadow-sm",
            maximalism: "rounded-md border-2 border-accent shadow-[2px_2px_0_0_var(--accent)]",
            spatial: "rounded-lg shadow-[0_6px_10px_rgba(0,0,0,0.18)]",
          }[styleKey] ?? "rounded-sm border border-border",
        )}
      />
    </span>
  );
}

/** A small segmented control: a radio group that looks like buttons. */
function Segmented<T extends string>({
  legend,
  value,
  options,
  onChange,
}: {
  legend: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (value: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="flex w-fit flex-wrap rounded-lg border border-border bg-card p-0.5">
      <legend className="sr-only">{legend}</legend>
      {options.map(([key, label]) => (
        <label
          key={key}
          className={cn(
            "relative flex cursor-pointer items-center rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
            value === key && "bg-muted font-medium text-foreground",
          )}
        >
          <input
            type="radio"
            name={name}
            value={key}
            checked={value === key}
            onChange={() => {
              onChange(key);
            }}
            className="sr-only"
          />
          {label}
        </label>
      ))}
    </fieldset>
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
