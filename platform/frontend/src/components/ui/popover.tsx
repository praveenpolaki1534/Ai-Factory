import { type ReactNode, useEffect, useId, useRef, useState } from "react";

import { cn } from "@/lib/utils";

interface PopoverProps {
  /** Renders the trigger; spread `props` onto a <button>. */
  trigger: (props: {
    "aria-expanded": boolean;
    "aria-controls": string;
    onClick: () => void;
  }) => ReactNode;
  children: (close: () => void) => ReactNode;
  align?: "start" | "end";
  className?: string;
  /** Classes for the wrapper around the trigger, e.g. `min-w-0` so a truncating trigger can
   * shrink inside a flex row. */
  rootClassName?: string;
  label: string;
}

/** A disclosure panel that closes on Escape and outside clicks, returning focus to the trigger. */
export function Popover({
  trigger,
  children,
  align = "end",
  className,
  rootClassName,
  label,
}: PopoverProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        root.current?.querySelector<HTMLButtonElement>("button")?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={root} className={cn("relative", rootClassName)}>
      {trigger({
        "aria-expanded": open,
        "aria-controls": id,
        onClick: () => {
          setOpen((v) => !v);
        },
      })}
      {open ? (
        <>
          {/* Phones: the panel is a bottom sheet over a dimmed page; tapping the page closes it. */}
          <div
            aria-hidden="true"
            className="fixed inset-0 z-50 bg-black/30 sm:hidden"
            onClick={() => {
              setOpen(false);
            }}
          />
          <div
            id={id}
            role="dialog"
            aria-label={label}
            className={cn(
              "absolute top-full z-50 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-lg border border-border bg-card text-card-foreground shadow-lg",
              align === "end" ? "right-0" : "left-0",
              className,
              "max-sm:fixed max-sm:inset-x-0 max-sm:top-auto max-sm:bottom-0 max-sm:mt-0 max-sm:max-h-[85dvh] max-sm:w-auto max-sm:max-w-none max-sm:overflow-y-auto max-sm:rounded-b-none max-sm:rounded-t-xl max-sm:pb-[env(safe-area-inset-bottom)]",
            )}
          >
            {children(() => {
              setOpen(false);
            })}
          </div>
        </>
      ) : null}
    </div>
  );
}
