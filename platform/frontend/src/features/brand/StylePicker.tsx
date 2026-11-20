import { Check, Loader2, Save, Sparkles } from "lucide-react";
import { type ReactNode, useId, useState } from "react";

import { ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import type { Mode } from "@/features/brand/palette";
import {
  type Brand,
  type StyleInfo,
  type ThemeInfo,
  useStylePreviews,
  useUpdateBrand,
} from "@/features/brand/queries";
import { StyleSample, StyleSheets } from "@/features/brand/StylePreview";
import { readableProblem } from "@/features/scope/queries";
import { cn } from "@/lib/utils";

interface PickerProps {
  projectId: string;
  brand: Brand;
  /** The theme the previews wear: the project's current one (or the one being chosen). */
  theme: ThemeInfo;
  mode: Mode;
  canWrite: boolean;
  /** Where the picker's title is (the page's section heading); a visible one otherwise. */
  labelledBy?: string;
}

/**
 * The UI style the application is built in: every style as a miniature of three screens (a
 * dashboard, a board, a form) in the project's theme, drawn with the very CSS the application
 * gets. A native radio group (arrow keys move between styles); the choice is saved with the
 * button, so moving through the styles with the keyboard saves nothing.
 */
export function StylePicker({ projectId, brand, theme, mode, canWrite, labelledBy }: PickerProps) {
  const name = useId();
  const ownLabel = useId();
  const previews = useStylePreviews(projectId);
  const update = useUpdateBrand(projectId);
  const [choice, setChoice] = useState(brand.style_key);
  const readOnly = !canWrite || update.available === "missing";
  // An API from before UI styles serves no catalog: no picker then.
  const catalog: readonly StyleInfo[] = Array.isArray(brand.styles) ? brand.styles : [];
  const chosen = catalog.find((s) => s.key === choice);
  const dirty = choice !== brand.style_key;

  if (previews.available === "missing" || catalog.length === 0) return null;
  const loaded = previews.query.data;

  const save = () => {
    update.mutation.mutate(
      { style_key: choice },
      {
        onSuccess: (saved) => {
          const style = saved.styles.find((s) => s.key === saved.style_key);
          toast.ok("UI style saved", `The application is built in ${style?.name ?? "it"}.`);
        },
        onError: (error) => {
          toast.error("Could not save the UI style", readableProblem(error));
        },
      },
    );
  };

  return (
    <div className="space-y-4">
      {loaded ? <StyleSheets previews={loaded} /> : null}
      {labelledBy ? null : (
        <h3 id={ownLabel} className="text-sm font-semibold">
          UI style
        </h3>
      )}
      {previews.query.isError ? (
        <ProblemAlert error={previews.query.error} onRetry={() => void previews.query.refetch()} />
      ) : null}
      <fieldset
        role="radiogroup"
        aria-labelledby={labelledBy ?? ownLabel}
        disabled={readOnly}
        className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3"
      >
        {catalog.map((style) => (
          <StyleCard
            key={style.key}
            style={style}
            name={name}
            checked={style.key === choice}
            inUse={style.key === brand.style_key}
            disabled={readOnly}
            preview={
              loaded ? (
                <StyleSample
                  styleKey={style.key}
                  theme={theme}
                  mode={mode}
                  className="border-b border-border"
                />
              ) : previews.query.isError ? null : (
                <Skeleton className="aspect-[16/11] w-full rounded-none" />
              )
            }
            onSelect={setChoice}
          />
        ))}
      </fieldset>
      {canWrite ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            size="sm"
            disabled={!dirty || readOnly || update.mutation.isPending}
            onClick={save}
            className="bg-accent text-accent-foreground hover:bg-accent/90"
          >
            {update.mutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Save aria-hidden="true" className="size-4" />
            )}
            Save UI style
          </Button>
          <span className="text-xs text-muted-foreground" aria-live="polite">
            {dirty && chosen
              ? `${chosen.name} is selected, not saved yet.`
              : brand.style_chosen
                ? "Your style."
                : "Minimalism, the starter kit's own look, until you choose."}
          </span>
        </div>
      ) : null}
    </div>
  );
}

function StyleCard({
  style,
  name,
  checked,
  inUse,
  disabled,
  preview,
  onSelect,
}: {
  style: StyleInfo;
  name: string;
  checked: boolean;
  inUse: boolean;
  disabled: boolean;
  preview: ReactNode;
  onSelect: (key: string) => void;
}) {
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
        value={style.key}
        checked={checked}
        disabled={disabled}
        onChange={() => {
          onSelect(style.key);
        }}
        className="sr-only"
      />
      {preview}
      <span className="flex flex-1 flex-col gap-1 p-3">
        <span className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold">{style.name}</span>
          <span className="flex items-center gap-1.5">
            {style.approximate ? (
              <span
                className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs font-medium text-muted-foreground"
                title="A browser can only approximate this style: blur and layered light."
              >
                <Sparkles aria-hidden="true" className="size-3" /> Approximation
              </span>
            ) : null}
            {checked ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-accent px-2 py-0.5 text-xs font-medium text-accent-foreground">
                <Check aria-hidden="true" className="size-3" /> Selected
              </span>
            ) : inUse ? (
              <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs font-medium text-accent">
                In use
              </span>
            ) : null}
          </span>
        </span>
        <span className="text-xs text-muted-foreground">{style.summary}</span>
        <span className="mt-auto pt-1 text-xs text-muted-foreground">{style.suits}</span>
      </span>
    </label>
  );
}
