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
 * The UI styles as tiles, each a sample of its material (a card with a field and a button) in the
 * project's theme. What the chosen one is and what it suits is said once, above them. Choosing a
 * style shows it on the page's stage at once; the button saves it, so moving through the styles
 * with the arrow keys saves nothing.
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
      {chosen ? (
        <div className="rounded-lg border border-border bg-card p-3">
          <p className="text-sm">
            <span className="font-semibold">{chosen.name}</span>
            <span className="text-muted-foreground">{`: ${chosen.summary}`}</span>
          </p>
          <p className="text-xs text-muted-foreground">
            {`Suits ${chosen.suits.charAt(0).toLowerCase()}${chosen.suits.slice(1)}`}
            {chosen.approximate
              ? " A browser can only approximate it, with blur and layered light."
              : ""}
          </p>
        </div>
      ) : null}
      <fieldset
        role="radiogroup"
        aria-labelledby={legend}
        disabled={disabled}
        className="grid grid-cols-2 gap-3 sm:grid-cols-3"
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
                value={style.key}
                checked={checked}
                disabled={disabled}
                onChange={() => {
                  onChoose(style.key);
                }}
                className="sr-only"
              />
              {ready ? (
                <MaterialSwatch
                  styleKey={style.key}
                  theme={theme}
                  mode={mode}
                  className="w-full overflow-hidden"
                />
              ) : (
                <Skeleton className="aspect-[4/3] w-full rounded-none" />
              )}
              <span className="flex items-center justify-between gap-2 border-t border-border px-2.5 py-2">
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">{style.name}</span>
                  {style.approximate ? (
                    <span
                      className="inline-flex items-center gap-1 text-xs text-muted-foreground"
                      title="A browser can only approximate this style: blur and layered light."
                    >
                      <Sparkles aria-hidden="true" className="size-3" /> Approximation
                    </span>
                  ) : style.key === saved && savedIsChosen && !checked ? (
                    <span className="text-xs text-accent">In use</span>
                  ) : null}
                </span>
                {checked ? (
                  <span className="grid size-5 shrink-0 place-items-center rounded-full bg-accent text-accent-foreground">
                    <Check aria-hidden="true" className="size-3" />
                  </span>
                ) : null}
              </span>
              {/* What it is stays part of the radio's name for screen readers. */}
              <span className="sr-only">{style.summary}</span>
            </label>
          );
        })}
      </fieldset>
      {canWrite ? (
        <div className="sticky bottom-0 flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card/95 px-3 py-2 shadow-sm backdrop-blur">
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
