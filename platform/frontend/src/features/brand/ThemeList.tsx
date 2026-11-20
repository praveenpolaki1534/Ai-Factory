import { Check, Sparkles } from "lucide-react";
import { useId } from "react";

import { type Mode, paletteOf } from "@/features/brand/palette";
import type { ThemeInfo } from "@/features/brand/queries";
import { fontStack } from "@/features/brand/theme-fonts";
import { cn } from "@/lib/utils";

interface ListProps {
  themes: readonly ThemeInfo[];
  suggested: readonly string[];
  selected: string;
  mode: Mode;
  disabled: boolean;
  onSelect: (key: string) => void;
  domain: string | null;
}

/**
 * Every theme as a tile: a sketch of the application in its colours and heading font, and its
 * name. The suggested ones first. What the chosen theme is about (its mood and fonts) is said once,
 * above the tiles, and the page's stage shows it in full. A native radio group: arrow keys move
 * between themes, and choosing one saves it.
 */
export function ThemeList({
  themes,
  suggested,
  selected,
  mode,
  disabled,
  onSelect,
  domain,
}: ListProps) {
  const name = useId();
  const first = themes.filter((t) => suggested.includes(t.key));
  first.sort((a, b) => suggested.indexOf(a.key) - suggested.indexOf(b.key));
  const rest = themes.filter((t) => !suggested.includes(t.key));
  const current = themes.find((t) => t.key === selected);
  const tile = (theme: ThemeInfo) => (
    <ThemeTile
      key={theme.key}
      theme={theme}
      name={name}
      checked={theme.key === selected}
      mode={mode}
      disabled={disabled}
      onSelect={onSelect}
    />
  );
  return (
    <div className="space-y-5">
      {current ? <ThemeDetail theme={current} mode={mode} /> : null}
      <fieldset className="space-y-5" disabled={disabled}>
        <legend className="sr-only">Theme</legend>
        <div className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <Sparkles aria-hidden="true" className="size-4 text-accent" />
            {domain ? `Suggested for ${domain}` : "Suggested"}
          </h3>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">{first.map(tile)}</div>
        </div>
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">More themes</h3>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">{rest.map(tile)}</div>
        </div>
      </fieldset>
    </div>
  );
}

/** The chosen theme in words: its mood, what it suits, its type and corners. */
function ThemeDetail({ theme, mode }: { theme: ThemeInfo; mode: Mode }) {
  const p = paletteOf(theme, mode);
  const fonts =
    theme.heading.label === theme.body.label
      ? `${theme.heading.label} throughout`
      : `${theme.heading.label} headings, ${theme.body.label} text`;
  return (
    <div className="flex gap-3 rounded-lg border border-border bg-card p-3">
      <span aria-hidden="true" className="flex w-2 shrink-0 flex-col overflow-hidden rounded-full">
        {[p.primary, p.accent, p.sidebar_bg].map((color, index) => (
          <span
            key={`${String(index)}-${color}`}
            className="flex-1"
            style={{ background: color }}
          />
        ))}
      </span>
      <div className="min-w-0 space-y-1">
        <p className="text-sm">
          <span className="font-semibold" style={{ fontFamily: fontStack(theme.heading) }}>
            {theme.name}
          </span>
          <span className="text-muted-foreground">{`: ${theme.mood}`}</span>
        </p>
        <p className="text-xs text-muted-foreground">
          {`${fonts}; ${String(theme.radius)} px corners.`}
          {theme.best_for.length > 0 ? ` Suits ${theme.best_for.slice(0, 3).join(", ")}.` : ""}
        </p>
      </div>
    </div>
  );
}

function ThemeTile({
  theme,
  name,
  checked,
  mode,
  disabled,
  onSelect,
}: {
  theme: ThemeInfo;
  name: string;
  checked: boolean;
  mode: Mode;
  disabled: boolean;
  onSelect: (key: string) => void;
}) {
  return (
    <label
      className={cn(
        "relative flex flex-col overflow-hidden rounded-lg border bg-card transition-[border-color,box-shadow]",
        "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        checked
          ? "border-accent ring-2 ring-accent/50"
          : "border-border hover:border-muted-foreground/50",
        !disabled && "cursor-pointer",
      )}
    >
      <input
        type="radio"
        name={name}
        value={theme.key}
        checked={checked}
        disabled={disabled}
        onChange={() => {
          onSelect(theme.key);
        }}
        className="sr-only"
      />
      <ThemeSketch theme={theme} mode={mode} />
      <span className="flex items-center justify-between gap-2 border-t border-border px-2.5 py-2">
        <span className="truncate text-sm font-medium">{theme.name}</span>
        {checked ? (
          <span className="grid size-5 shrink-0 place-items-center rounded-full bg-accent text-accent-foreground">
            <Check aria-hidden="true" className="size-3" />
          </span>
        ) : null}
      </span>
      {/* The mood stays part of the radio's name for screen readers; the detail shows it. */}
      <span className="sr-only">{theme.mood}</span>
    </label>
  );
}

/**
 * The application in a theme, at tile size: the sidebar with its active item, a heading in the
 * theme's font on the page, a card on its surface and the brand and accent colours.
 */
export function ThemeSketch({ theme, mode }: { theme: ThemeInfo; mode: Mode }) {
  const p = paletteOf(theme, mode);
  const radius = Math.min(theme.radius, 8);
  return (
    <span
      aria-hidden="true"
      className="grid h-20 grid-cols-[26%_1fr] overflow-hidden"
      style={{ background: p.bg }}
    >
      <span
        className="flex flex-col gap-1 p-1.5 pt-2.5"
        style={{ background: p.sidebar_bg, borderRight: `1px solid ${p.sidebar_border}` }}
      >
        <span
          className="h-1.5 w-full"
          style={{ background: p.sidebar_active_bg, borderRadius: radius / 2 }}
        />
        {[70, 55, 62].map((width) => (
          <span
            key={width}
            className="h-1 opacity-60"
            style={{ width: `${String(width)}%`, background: p.sidebar_text, borderRadius: 2 }}
          />
        ))}
      </span>
      <span className="flex min-w-0 flex-col gap-1.5 p-2">
        <span className="flex items-center justify-between">
          <span
            className="text-sm leading-none font-semibold"
            style={{ color: p.text, fontFamily: fontStack(theme.heading) }}
          >
            Aa
          </span>
          <span className="h-2.5 w-7" style={{ background: p.primary, borderRadius: radius }} />
        </span>
        <span
          className="flex flex-1 items-end gap-1 p-1.5"
          style={{ background: p.surface, border: `1px solid ${p.border}`, borderRadius: radius }}
        >
          {[45, 75, 60, 90].map((height, index) => (
            <span
              key={height}
              className="flex-1"
              style={{
                height: `${String(height)}%`,
                background: index === 3 ? p.primary : p.primary_soft,
                borderRadius: 2,
              }}
            />
          ))}
          <span className="ml-0.5 size-1.5 rounded-full" style={{ background: p.accent }} />
        </span>
      </span>
    </span>
  );
}

/**
 * A theme's colours as a small chip (sidebar, page, heading font, brand and accent colours), for
 * the page's summary.
 */
export function ThemeChip({ theme, mode }: { theme: ThemeInfo; mode: Mode }) {
  const p = paletteOf(theme, mode);
  return (
    <span
      aria-hidden="true"
      className="grid h-11 w-16 shrink-0 grid-cols-[30%_1fr] overflow-hidden rounded-md border border-border"
      style={{ background: p.bg }}
    >
      <span style={{ background: p.sidebar_bg, borderRight: `1px solid ${p.sidebar_border}` }} />
      <span className="flex flex-col justify-between p-1.5">
        <span
          className="text-[13px] leading-none font-semibold"
          style={{ color: p.text, fontFamily: fontStack(theme.heading) }}
        >
          Aa
        </span>
        <span className="flex items-center gap-1">
          <span
            className="h-1.5 w-5"
            style={{ background: p.primary, borderRadius: Math.min(theme.radius, 6) }}
          />
          <span className="size-1.5 rounded-full" style={{ background: p.accent }} />
        </span>
      </span>
    </span>
  );
}
