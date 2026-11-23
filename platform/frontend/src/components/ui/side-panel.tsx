import { X } from "lucide-react";
import { type ReactNode, useId } from "react";

import { useDialog } from "@/components/ui/use-dialog";
import { cn } from "@/lib/utils";

interface SidePanelProps {
  title: ReactNode;
  /** Shown under the title, e.g. what the thing is. */
  description?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  className?: string;
}

/**
 * A modal panel that slides over the right edge of the page: details of one thing in a list, or
 * a form to add one. Escape and the scrim close it; Tab stays inside; focus returns to whatever
 * opened it.
 */
export function SidePanel({ title, description, onClose, children, className }: SidePanelProps) {
  const titleId = useId();
  const panel = useDialog(onClose);

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        type="button"
        aria-label="Close"
        tabIndex={-1}
        className="absolute inset-0 cursor-default bg-black/40"
        onClick={onClose}
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={cn(
          "side-panel-in relative flex h-full w-full max-w-xl flex-col border-l border-border bg-card text-card-foreground shadow-xl outline-none",
          className,
        )}
      >
        <header className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-lg font-semibold tracking-tight">
              {title}
            </h2>
            {description ? (
              <div className="mt-0.5 text-sm text-muted-foreground">{description}</div>
            ) : null}
          </div>
          <button
            type="button"
            aria-label="Close panel"
            className="-mr-2 rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={onClose}
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </div>
  );
}
