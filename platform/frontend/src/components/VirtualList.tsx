import { type ReactNode, useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

interface Props<T> {
  items: readonly T[];
  rowHeight: number;
  renderRow: (item: T, index: number) => ReactNode;
  getKey: (item: T, index: number) => string;
  className?: string;
  overscan?: number;
  label: string;
  empty?: ReactNode;
}

/** Fixed-row-height windowing: only the visible rows (plus overscan) are in the DOM. */
export function VirtualList<T>({
  items,
  rowHeight,
  renderRow,
  getKey,
  className,
  overscan = 6,
  label,
  empty,
}: Props<T>) {
  const ref = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(400);

  useEffect(() => {
    const el = ref.current;
    // Without ResizeObserver (old browsers, jsdom) the list keeps its default window height.
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      setHeight(el.clientHeight || 400);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);

  const first = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
  const last = Math.min(items.length, Math.ceil((scrollTop + height) / rowHeight) + overscan);
  const visible = items.slice(first, last);

  return (
    <div
      ref={ref}
      role="list"
      aria-label={label}
      className={cn("relative overflow-y-auto", className)}
      onScroll={(e) => {
        setScrollTop(e.currentTarget.scrollTop);
      }}
    >
      {items.length === 0 ? (
        empty
      ) : (
        <div style={{ height: items.length * rowHeight, position: "relative" }}>
          {visible.map((item, i) => (
            <div
              key={getKey(item, first + i)}
              role="listitem"
              style={{
                position: "absolute",
                top: (first + i) * rowHeight,
                left: 0,
                right: 0,
                height: rowHeight,
              }}
            >
              {renderRow(item, first + i)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
