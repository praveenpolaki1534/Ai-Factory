import { Moon, Sun } from "lucide-react";
import { useId } from "react";

import type { Mode } from "@/features/brand/palette";
import { cn } from "@/lib/utils";

/** Light or dark preview: the application is built with both. */
export function ModeSwitch({ mode, onChange }: { mode: Mode; onChange: (mode: Mode) => void }) {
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

/** A small segmented control: a radio group that looks like buttons. */
export function Segmented<T extends string>({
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
