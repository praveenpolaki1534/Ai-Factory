import { Check, Sparkles } from "lucide-react";
import { useId } from "react";

import type { ThemeInfo } from "@/features/brand/queries";
import type { Mode } from "@/features/brand/palette";
import { AppMock, Swatches } from "@/features/brand/ThemePreview";
import { cn } from "@/lib/utils";

interface GalleryProps {
  themes: readonly ThemeInfo[];
  suggested: readonly string[];
  selected: string;
  mode: Mode;
  appName: string;
  /** The real logo when one is uploaded or designed; cards draw the monogram otherwise. */
  logoUrl: string | null;
  disabled: boolean;
  onSelect: (key: string) => void;
  domain: string | null;
}

/**
 * Every theme as a miniature of the application it builds, the suggested ones first. A native
 * radio group: arrow keys move between themes, and choosing one saves it.
 */
export function ThemeGallery({
  themes,
  suggested,
  selected,
  mode,
  appName,
  logoUrl,
  disabled,
  onSelect,
  domain,
}: GalleryProps) {
  const name = useId();
  const first = themes.filter((t) => suggested.includes(t.key));
  first.sort((a, b) => suggested.indexOf(a.key) - suggested.indexOf(b.key));
  const rest = themes.filter((t) => !suggested.includes(t.key));
  const card = (theme: ThemeInfo) => (
    <ThemeCard
      key={theme.key}
      theme={theme}
      name={name}
      checked={theme.key === selected}
      suggested={suggested.includes(theme.key)}
      mode={mode}
      appName={appName}
      logoUrl={logoUrl}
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
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {first.map(card)}
        </div>
      </div>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold">More themes</h3>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">{rest.map(card)}</div>
      </div>
    </fieldset>
  );
}

function ThemeCard({
  theme,
  name,
  checked,
  suggested,
  mode,
  appName,
  logoUrl,
  disabled,
  onSelect,
}: {
  theme: ThemeInfo;
  name: string;
  checked: boolean;
  suggested: boolean;
  mode: Mode;
  appName: string;
  logoUrl: string | null;
  disabled: boolean;
  onSelect: (key: string) => void;
}) {
  const fonts =
    theme.heading.label === theme.body.label
      ? theme.heading.label
      : `${theme.heading.label} and ${theme.body.label}`;
  return (
    <label
      className={cn(
        "group relative flex flex-col overflow-hidden rounded-xl border bg-card shadow-sm transition-shadow",
        "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        checked ? "border-accent ring-2 ring-accent/60" : "border-border hover:shadow-md",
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
      <AppMock
        theme={theme}
        mode={mode}
        appName={appName}
        logoUrl={logoUrl}
        className="border-b border-border"
      />
      <span className="flex flex-1 flex-col gap-1 p-3">
        <span className="flex items-center justify-between gap-2">
          <span className="font-semibold">{theme.name}</span>
          {checked ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-accent px-2 py-0.5 text-xs font-medium text-accent-foreground">
              <Check aria-hidden="true" className="size-3" /> Selected
            </span>
          ) : suggested ? (
            <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs font-medium text-accent">
              Suggested
            </span>
          ) : null}
        </span>
        <span className="text-xs text-muted-foreground">{theme.mood}</span>
        <span className="mt-auto flex items-center justify-between gap-2 pt-1 text-xs text-muted-foreground">
          <span className="min-w-0 truncate">{fonts}</span>
          <Swatches theme={theme} mode={mode} />
        </span>
      </span>
    </label>
  );
}
