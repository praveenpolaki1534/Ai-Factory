import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";

import { tabId, tabPanelId } from "@/components/ui/tab-ids";
import { cn } from "@/lib/utils";

export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
  badge?: ReactNode;
}

interface TabsProps<T extends string> {
  items: readonly TabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  className?: string;
  tone?: "default" | "ide";
  /** Id prefix for `aria-controls`; panels use `tabPanelId(prefix, id)`. */
  idPrefix?: string;
  /** Share the strip's width between the tabs (a narrow side panel) instead of scrolling. */
  fit?: boolean;
}

/** WAI-ARIA tabs with arrow-key navigation (automatic activation). */
export function Tabs<T extends string>({
  items,
  value,
  onChange,
  label,
  className,
  tone = "default",
  idPrefix,
  fit = false,
}: TabsProps<T>) {
  const generated = useId();
  const prefix = idPrefix ?? generated;
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = items.findIndex((i) => i.id === value);
    const next =
      event.key === "ArrowRight"
        ? (index + 1) % items.length
        : event.key === "ArrowLeft"
          ? (index - 1 + items.length) % items.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? items.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    const item = items[next];
    if (item) {
      onChange(item.id);
      refs.current[next]?.focus();
    }
  };

  return (
    <div
      role="tablist"
      aria-label={label}
      onKeyDown={onKeyDown}
      className={cn(
        // A strip wider than its place still scrolls (touch, keyboard focus), without a scrollbar.
        "flex overflow-x-auto overflow-y-hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        fit ? "gap-0" : "gap-1",
        tone === "ide" ? "border-b border-ide-border" : "border-b border-border",
        className,
      )}
    >
      {items.map((item, i) => {
        const selected = item.id === value;
        return (
          <button
            key={item.id}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={tabId(prefix, item.id)}
            aria-selected={selected}
            aria-controls={tabPanelId(prefix, item.id)}
            tabIndex={selected ? 0 : -1}
            onClick={() => {
              onChange(item.id);
            }}
            className={cn(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 py-2 text-sm whitespace-nowrap transition-colors",
              fit ? "min-w-0 flex-1 justify-center px-1" : "shrink-0 px-3",
              tone === "ide"
                ? selected
                  ? "border-ide-accent text-ide-foreground"
                  : "border-transparent text-ide-muted hover:text-ide-foreground"
                : selected
                  ? "border-accent font-medium text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {item.label}
            {item.badge}
          </button>
        );
      })}
    </div>
  );
}
