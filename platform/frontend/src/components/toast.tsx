import { CheckCircle2, Info, X, XCircle } from "lucide-react";

import { useToasts } from "@/components/toast-store";
import { cn } from "@/lib/utils";

const ICON = { ok: CheckCircle2, fail: XCircle, info: Info } as const;

export function Toaster() {
  const toasts = useToasts((s) => s.toasts);
  const dismiss = useToasts((s) => s.dismiss);
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed right-4 bottom-4 z-[100] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2"
    >
      {toasts.map((t) => {
        const Icon = ICON[t.tone];
        return (
          <div
            key={t.id}
            role={t.tone === "fail" ? "alert" : "status"}
            className="pointer-events-auto flex items-start gap-3 rounded-lg border border-border bg-card p-3 text-sm shadow-lg"
          >
            <Icon
              aria-hidden="true"
              className={cn(
                "mt-0.5 size-4 shrink-0",
                t.tone === "ok" && "text-success",
                t.tone === "fail" && "text-destructive",
                t.tone === "info" && "text-accent",
              )}
            />
            <div className="min-w-0 flex-1">
              <p className="font-medium">{t.title}</p>
              {t.detail ? (
                <p className="mt-0.5 break-words text-muted-foreground">{t.detail}</p>
              ) : null}
            </div>
            <button
              type="button"
              aria-label="Dismiss"
              className="rounded p-0.5 text-muted-foreground hover:text-foreground"
              onClick={() => {
                dismiss(t.id);
              }}
            >
              <X aria-hidden="true" className="size-4" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
