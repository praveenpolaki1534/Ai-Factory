import {
  type ReactNode,
  type Ref,
  type UIEvent,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";

import { cn } from "@/lib/utils";

export interface VirtualListHandle {
  scrollToEnd: () => void;
}

interface VirtualListProps<T> {
  items: readonly T[];
  rowHeight: number;
  getKey: (item: T, index: number) => string;
  renderRow: (item: T, index: number) => ReactNode;
  /** Called with whether the view is at the end after the user scrolls. */
  onAtEndChange?: (atEnd: boolean) => void;
  className?: string;
  label: string;
  overscan?: number;
  ref?: Ref<VirtualListHandle>;
}

// When the container has not been measured (tests, hidden tabs), render this tall a window.
const FALLBACK_HEIGHT = 640;

/** Fixed-row-height windowed list: renders only the rows in view plus `overscan`. */
export function VirtualList<T>({
  items,
  rowHeight,
  getKey,
  renderRow,
  onAtEndChange,
  className,
  label,
  overscan = 20,
  ref,
}: VirtualListProps<T>) {
  const container = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(0);

  useImperativeHandle(ref, () => ({
    scrollToEnd: () => {
      const el = container.current;
      if (el) el.scrollTop = el.scrollHeight;
    },
  }));

  useEffect(() => {
    const el = container.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) setHeight(entry.contentRect.height);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);

  const onScroll = (event: UIEvent<HTMLDivElement>) => {
    const el = event.currentTarget;
    setScrollTop(el.scrollTop);
    onAtEndChange?.(el.scrollHeight - el.scrollTop - el.clientHeight < rowHeight * 2);
  };

  const viewport = height > 0 ? height : FALLBACK_HEIGHT;
  const first = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
  const last = Math.min(items.length, Math.ceil((scrollTop + viewport) / rowHeight) + overscan);
  const visible = items.slice(first, last);

  return (
    <div
      ref={container}
      role="log"
      aria-label={label}
      tabIndex={0}
      onScroll={onScroll}
      className={cn("relative overflow-auto", className)}
    >
      <div style={{ height: items.length * rowHeight }} className="relative">
        <div
          style={{ transform: `translateY(${String(first * rowHeight)}px)` }}
          className="absolute inset-x-0 top-0"
        >
          {visible.map((item, i) => (
            <div key={getKey(item, first + i)} style={{ height: rowHeight }}>
              {renderRow(item, first + i)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
