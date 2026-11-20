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
 * Every theme as a compact row: a sketch of the application in its colours and heading font, its
 * name and mood. The suggested ones first. The Look and feel page's stage shows the chosen one in
 * full, so the rows stay small enough to compare at a glance. A native radio group: arrow keys
 * move between themes, and choosing one saves it.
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
  const row = (theme: ThemeInfo) => (
    <ThemeRow
      key={theme.key}
      theme={theme}
      name={name}
      checked={theme.key === selected}
      suggested={suggested.includes(theme.key)}
      mode={mode}
      disabled={disabled}
      onSelect={onSelect}
    />
  );
  return (
    <fieldset className="space-y-5" disabled={disabled}>
      <legend className="sr-only">Theme</legend>
      <div className="space-y-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold">
          <Sparkles aria-hidden="true" className="size-4 text-accent" />
          {domain ? `Suggested for ${domain}` : "Suggested"}
        </h3>
        <div className="grid gap-2">{first.map(row)}</div>
      </div>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold">More themes</h3>
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
          {rest.map(row)}
        </div>
      </div>
    </fieldset>
  );
}

function ThemeRow({
  theme,
  name,
  checked,
  suggested,
  mode,
  disabled,
  onSelect,
}: {
  theme: ThemeInfo;
  name: string;
  checked: boolean;
  suggested: boolean;
  mode: Mode;
  disabled: boolean;
  onSelect: (key: string) => void;
}) {
  return (
    <label
      className={cn(
        "relative flex items-center gap-3 rounded-lg border p-2 pr-3 transition-colors",
        "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        checked
          ? "border-accent bg-accent-soft/50"
          : "border-border bg-card hover:border-muted-foreground/40",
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
      <ThemeChip theme={theme} mode={mode} />
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-2">
          <span className="text-sm font-medium">{theme.name}</span>
          {suggested ? <span className="text-xs text-accent">Suggested</span> : null}
        </span>
        <span className="line-clamp-2 text-xs text-muted-foreground">{theme.mood}</span>
      </span>
      {checked ? <Check aria-hidden="true" className="size-4 shrink-0 text-accent" /> : null}
    </label>
  );
}

/**
 * The application in a theme, reduced to what tells themes apart: the sidebar, the page, the
 * heading font and the brand and accent colours.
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
