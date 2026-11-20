import { Check, Loader2, Paintbrush, RotateCcw, Save } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/field";
import {
  type Brand,
  type Colors,
  type ThemeInfo,
  useThemePreview,
  useUpdateBrand,
} from "@/features/brand/queries";
import { readableProblem } from "@/features/scope/queries";
import { cn } from "@/lib/utils";

/** Brand colours people often start from; any colour can be picked. */
const PRESETS: readonly (readonly [string, string])[] = [
  ["Navy", "#1e3a8a"],
  ["Blue", "#0f62fe"],
  ["Indigo", "#4338ca"],
  ["Teal", "#0f766e"],
  ["Emerald", "#047857"],
  ["Burgundy", "#8b1e3f"],
  ["Terracotta", "#a8432a"],
  ["Slate", "#334155"],
  ["Graphite", "#18181b"],
];
const SIDEBARS: readonly (readonly [string, string])[] = [
  ["light", "Light"],
  ["dark", "Dark"],
  ["brand", "Brand colour"],
];
const CORNERS: readonly (readonly [string, string])[] = [
  ["", "Theme's"],
  ["sharp", "Sharp"],
  ["rounded", "Rounded"],
  ["soft", "Soft"],
];
const HEX = /^#[0-9a-fA-F]{6}$/;

function fromBrand(brand: Brand, base: ThemeInfo): Colors {
  return (
    brand.colors ?? {
      primary: base.light.primary,
      accent: null,
      sidebar: "light",
      corners: null,
      fonts: null,
    }
  );
}

function same(a: Colors | null | undefined, b: Colors | null | undefined): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

/** The value after a pause, so a colour being dragged is not previewed on every step. */
function useSettled<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSettled(value);
    }, ms);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, ms]);
  return settled;
}

interface CustomizeProps {
  projectId: string;
  brand: Brand;
  /** The catalog theme the colours go on. */
  base: ThemeInfo;
  canWrite: boolean;
  /** The theme to preview while the colours are being changed; null when nothing is changed. */
  onDraft: (theme: ThemeInfo | null) => void;
}

/**
 * "Your own colours": a brand colour (and optionally an accent), the sidebar's style, corners
 * and fonts, on top of the chosen theme. The platform derives every shade and keeps each text
 * readable in light and dark (`aifp/brand/custom.py`); the large preview shows the result live.
 */
export function CustomizePanel({ projectId, brand, base, canWrite, onDraft }: CustomizeProps) {
  const headingId = useId();
  const update = useUpdateBrand(projectId);
  const [draft, setDraft] = useState<Colors>(() => fromBrand(brand, base));
  const saved = brand.colors;
  // Changed from what is stored: the saved colours, or the theme's own when none are saved.
  const changed = !same(draft, fromBrand(brand, base));
  const settled = useSettled(draft);
  // Previewed once the colours stop changing, never with the values from before the change.
  const settledChanged = !same(settled, fromBrand(brand, base));
  const preview = useThemePreview(projectId, base.key, changed && settledChanged ? settled : null);
  const readOnly = !canWrite || update.available === "missing";

  const shown = changed ? (preview.data ?? null) : null;
  useEffect(() => {
    onDraft(shown);
  }, [shown, onDraft]);

  const patch = (next: Partial<Colors>) => {
    setDraft((current) => ({ ...current, ...next }));
  };
  const adjusted =
    preview.data &&
    changed &&
    preview.data.light.primary.toLowerCase() !== draft.primary.toLowerCase()
      ? preview.data.light.primary
      : null;

  const save = (colors: Colors | null) => {
    update.mutation.mutate(
      { colors },
      {
        onSuccess: (result) => {
          setDraft(fromBrand(result, base));
          onDraft(null);
          toast.ok(
            colors ? "Your colours are saved" : "Back to the theme's colours",
            "The application is built with them; the screens the agents build follow them.",
          );
        },
        onError: (error) => {
          toast.error("Could not save the colours", readableProblem(error));
        },
      },
    );
  };

  return (
    <section
      aria-labelledby={headingId}
      className="space-y-4 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-2xl space-y-1">
          <h2 id={headingId} className="flex items-center gap-2 font-semibold">
            <Paintbrush aria-hidden="true" className="size-4 text-accent" /> Your own colours
          </h2>
          <p className="text-sm text-muted-foreground">
            {`Start from ${base.name} and set your brand colour. The platform derives every shade for light and dark mode and keeps each text readable; the preview above shows the result as you change it.`}
          </p>
        </div>
        {saved ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-accent-soft px-2 py-0.5 text-xs font-medium text-accent">
            <Check aria-hidden="true" className="size-3" /> Your colours are on
          </span>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <ColourField
          label="Brand colour"
          value={draft.primary}
          disabled={readOnly}
          onChange={(primary) => {
            if (primary) patch({ primary }); // the brand colour is never empty
          }}
          presets
        />
        <ColourField
          label="Accent (charts and highlights)"
          value={draft.accent ?? null}
          disabled={readOnly}
          optional
          onChange={(accent) => {
            patch({ accent });
          }}
        />
        <Choice
          label="Sidebar"
          options={SIDEBARS}
          value={draft.sidebar}
          disabled={readOnly}
          onChange={(sidebar) => {
            patch({ sidebar: sidebar as Colors["sidebar"] });
          }}
        />
        <Choice
          label="Corners"
          options={CORNERS}
          value={draft.corners ?? ""}
          disabled={readOnly}
          onChange={(corners) => {
            patch({ corners: corners === "" ? null : (corners as "sharp" | "rounded" | "soft") });
          }}
        />
        <label className="block space-y-1.5 md:col-span-2">
          <span className="text-sm font-medium">Fonts</span>
          <Select
            value={draft.fonts ?? ""}
            disabled={readOnly}
            onChange={(e) => {
              patch({ fonts: e.target.value === "" ? null : e.target.value });
            }}
          >
            <option value="">
              {base.heading.label === base.body.label
                ? `Theme's: ${base.heading.label}`
                : `Theme's: ${base.heading.label} and ${base.body.label}`}
            </option>
            {brand.font_pairings.map((pairing) => (
              <option key={pairing.key} value={pairing.key}>
                {pairing.label}
              </option>
            ))}
          </Select>
        </label>
      </div>

      {adjusted ? (
        <p className="text-xs text-muted-foreground" aria-live="polite">
          {`Text on ${draft.primary} would be hard to read, so the platform uses ${adjusted} for buttons and links; the deeper shades keep your colour.`}
        </p>
      ) : null}
      {preview.isError ? (
        <p role="alert" className="text-sm text-destructive">
          The preview could not be made: check the colours.
        </p>
      ) : null}

      {canWrite ? (
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            className="bg-accent text-accent-foreground hover:bg-accent/90"
            disabled={!changed || readOnly || update.mutation.isPending || !HEX.test(draft.primary)}
            onClick={() => {
              save(draft);
            }}
          >
            {update.mutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Save aria-hidden="true" className="size-4" />
            )}
            Save my colours
          </Button>
          {changed ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={update.mutation.isPending}
              onClick={() => {
                setDraft(fromBrand(brand, base));
              }}
            >
              Undo changes
            </Button>
          ) : null}
          {saved ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={readOnly || update.mutation.isPending}
              onClick={() => {
                save(null);
              }}
            >
              <RotateCcw aria-hidden="true" className="size-4" /> Use the theme&apos;s colours
            </Button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function ColourField({
  label,
  value,
  disabled,
  onChange,
  optional = false,
  presets = false,
}: {
  label: string;
  value: string | null;
  disabled: boolean;
  onChange: (value: string | null) => void;
  optional?: boolean;
  presets?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState(value ?? "");
  // A colour picked with the picker or a suggestion replaces what is typed (adjusted while
  // rendering, as React recommends for state that follows a prop).
  const [shownValue, setShownValue] = useState(value);
  if (value !== shownValue) {
    setShownValue(value);
    setText(value ?? "");
  }
  return (
    <div className="space-y-1.5">
      <label htmlFor={`${id}-hex`} className="text-sm font-medium">
        {label}
      </label>
      <div className="flex items-center gap-2">
        <input
          type="color"
          aria-label={`${label}: pick`}
          value={value ?? "#808080"}
          disabled={disabled}
          onChange={(e) => {
            onChange(e.target.value);
          }}
          className="h-9 w-11 shrink-0 cursor-pointer rounded-md border border-border bg-background p-1 disabled:cursor-not-allowed"
        />
        <input
          id={`${id}-hex`}
          value={text}
          disabled={disabled}
          placeholder={optional ? "The theme's accent" : "#1e3a8a"}
          spellCheck={false}
          maxLength={7}
          onChange={(e) => {
            const next = e.target.value.trim();
            setText(next);
            if (HEX.test(next)) onChange(next.toLowerCase());
            else if (optional && next === "") onChange(null);
          }}
          className={cn(
            "h-9 w-28 rounded-md border border-input bg-background px-2 font-mono text-sm uppercase placeholder:font-sans placeholder:normal-case focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
            text !== "" && !HEX.test(text) && "border-destructive",
          )}
        />
        {optional && value !== null ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => {
              onChange(null);
            }}
          >
            Theme&apos;s
          </Button>
        ) : null}
      </div>
      {presets ? (
        <ul className="flex flex-wrap gap-1.5" aria-label={`${label}: suggestions`}>
          {PRESETS.map(([name, hex]) => (
            <li key={hex}>
              <button
                type="button"
                disabled={disabled}
                title={`${name} ${hex}`}
                aria-label={`${name} ${hex}`}
                aria-pressed={value?.toLowerCase() === hex}
                onClick={() => {
                  onChange(hex);
                }}
                className={cn(
                  "size-7 rounded-full border-2 border-card shadow-sm ring-1 ring-border transition-transform hover:scale-110 disabled:opacity-50",
                  value?.toLowerCase() === hex && "ring-2 ring-ring",
                )}
                style={{ background: hex }}
              />
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Choice({
  label,
  options,
  value,
  disabled,
  onChange,
}: {
  label: string;
  options: readonly (readonly [string, string])[];
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const name = useId();
  return (
    <fieldset className="space-y-1.5" disabled={disabled}>
      <legend className="text-sm font-medium">{label}</legend>
      <div className="flex w-fit flex-wrap rounded-lg border border-border bg-background p-0.5">
        {options.map(([key, text]) => (
          <label
            key={key}
            className={cn(
              "relative cursor-pointer rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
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
            {text}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
