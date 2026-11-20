import { Check, Loader2, Save, Sparkles } from "lucide-react";
import { useId } from "react";

import { Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import type { Mode } from "@/features/brand/palette";
import type { StyleInfo, ThemeInfo } from "@/features/brand/queries";
import { MaterialSwatch } from "@/features/brand/StylePreview";
import { cn } from "@/lib/utils";

interface ListProps {
  styles: readonly StyleInfo[];
  /** The style being looked at (shown on the stage); `saved` is the one the build uses. */
  choice: string;
  saved: string;
  savedIsChosen: boolean;
  theme: ThemeInfo;
  mode: Mode;
  /** False until the styles' CSS has loaded: the swatches wait for it. */
  ready: boolean;
  canWrite: boolean;
  disabled: boolean;
  saving: boolean;
  onChoose: (key: string) => void;
  onSave: () => void;
}

/**
 * The UI styles as compact rows, each with a thumbnail of its material in the project's theme.
 * Choosing one shows it on the page's stage at once; the button saves it, so moving through the
 * styles with the arrow keys saves nothing.
 */
export function StyleList({
  styles,
  choice,
  saved,
  savedIsChosen,
  theme,
  mode,
  ready,
  canWrite,
  disabled,
  saving,
  onChoose,
  onSave,
}: ListProps) {
  const name = useId();
  const legend = useId();
  const chosen = styles.find((s) => s.key === choice);
  const dirty = choice !== saved;
  return (
    <div className="space-y-4">
      <fieldset
        role="radiogroup"
        aria-labelledby={legend}
        disabled={disabled}
        className="grid gap-2"
      >
        <legend id={legend} className="sr-only">
          UI style
        </legend>
        {styles.map((style) => {
          const checked = style.key === choice;
          return (
            <label
              key={style.key}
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
                value={style.key}
                checked={checked}
                disabled={disabled}
                onChange={() => {
                  onChoose(style.key);
                }}
                className="sr-only"
              />
              {ready ? (
                <MaterialSwatch styleKey={style.key} theme={theme} mode={mode} />
              ) : (
                <Skeleton className="h-16 w-24 shrink-0" />
              )}
              <span className="min-w-0 flex-1 space-y-0.5">
                <span className="flex flex-wrap items-center gap-x-2">
                  <span className="text-sm font-medium">{style.name}</span>
                  {style.approximate ? (
                    <span
                      className="inline-flex items-center gap-1 text-xs text-muted-foreground"
                      title="A browser can only approximate this style: blur and layered light."
                    >
                      <Sparkles aria-hidden="true" className="size-3" /> Approximation
                    </span>
                  ) : null}
                  {style.key === saved && savedIsChosen && !checked ? (
                    <span className="text-xs text-accent">In use</span>
                  ) : null}
                </span>
                <span className="line-clamp-2 block text-xs text-muted-foreground">
                  {style.summary}
                </span>
                <span className="line-clamp-1 block text-xs text-muted-foreground/80">
                  {style.suits}
                </span>
              </span>
              {checked ? (
                <Check aria-hidden="true" className="size-4 shrink-0 text-accent" />
              ) : null}
            </label>
          );
        })}
      </fieldset>
      {canWrite ? (
        <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card/95 px-3 py-2 shadow-sm backdrop-blur">
          <Button
            type="button"
            size="sm"
            disabled={!dirty || disabled || saving}
            onClick={onSave}
            className="bg-accent text-accent-foreground hover:bg-accent/90"
          >
            {saving ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Save aria-hidden="true" className="size-4" />
            )}
            Save UI style
          </Button>
          <span className="text-xs text-muted-foreground" aria-live="polite">
            {dirty && chosen
              ? `Showing ${chosen.name} on the preview. Save it to build the application in it.`
              : savedIsChosen
                ? "This is the style the application is built in."
                : "Minimalism, the starter kit's own look, until you choose."}
          </span>
        </div>
      ) : null}
    </div>
  );
}
