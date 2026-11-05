import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  CircleSlash,
  Loader2,
  type LucideIcon,
  XCircle,
} from "lucide-react";
import type { ReactNode } from "react";

import { ApiProblem } from "@/api/http";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type Tone = "ok" | "warn" | "fail" | "busy" | "idle";

const TONES: Record<Tone, { icon: LucideIcon; className: string }> = {
  ok: { icon: CheckCircle2, className: "border-success/40 text-success" },
  warn: {
    icon: AlertTriangle,
    className: "border-amber-500/40 text-amber-600 dark:text-amber-400",
  },
  fail: { icon: XCircle, className: "border-destructive/40 text-destructive" },
  busy: { icon: Loader2, className: "border-border text-foreground" },
  idle: { icon: CircleDashed, className: "border-border text-muted-foreground" },
};

/** Colour + icon + text, never colour alone (02 §8 global rules). */
export function StatusBadge({ tone, label }: { tone: Tone; label: string }) {
  const { icon: Icon, className } = TONES[tone];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
        className,
      )}
    >
      <Icon aria-hidden="true" className={cn("size-3.5", tone === "busy" && "animate-spin")} />
      {label}
    </span>
  );
}

export function ProblemAlert({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const problem = error instanceof ApiProblem ? error.problem : null;
  const title = problem?.title ?? "Something went wrong";
  const detail =
    problem?.detail ?? (error instanceof Error ? error.message : "The request did not complete.");
  return (
    <div
      role="alert"
      className="flex items-start justify-between gap-4 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm"
    >
      <div>
        <p className="font-medium text-destructive">{title}</p>
        {detail !== title ? <p className="mt-0.5 text-foreground">{detail}</p> : null}
      </div>
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed border-border px-6 py-10 text-center">
      <CircleSlash aria-hidden="true" className="size-6 text-muted-foreground" />
      <p className="font-medium">{title}</p>
      {children ? <div className="max-w-md text-sm text-muted-foreground">{children}</div> : null}
      {action}
    </div>
  );
}

/** A feature that has not shipped yet: disabled with the reason, never simulated (FR-UI-12). */
export function NotYet({ phase, children }: { phase: string; children: ReactNode }) {
  return (
    <p className="text-sm text-muted-foreground">
      {children} <span className="whitespace-nowrap">(arrives in {phase})</span>
    </p>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("animate-pulse rounded-md bg-muted", className)} />;
}
