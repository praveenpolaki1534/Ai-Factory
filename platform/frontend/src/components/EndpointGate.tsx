import { Unplug } from "lucide-react";
import type { ReactNode } from "react";

import { type Availability, type Operation, useEndpoint } from "@/api/capabilities";
import { cn } from "@/lib/utils";

interface WaitingProps {
  operation: Operation;
  /** What the user would get, in their words. */
  feature: string;
  /** Delivery phase from 10 (implementation roadmap), e.g. "P4". */
  phase: string;
  className?: string;
  compact?: boolean;
}

/**
 * The backend does not serve this endpoint yet. Shown instead of the feature, never a simulation
 * (FR-UI-12). Names the exact operation so frontend and backend developers can line up.
 */
export function WaitingOnBackend({ operation, feature, phase, className, compact }: WaitingProps) {
  if (compact) {
    return (
      <p className={cn("flex items-center gap-2 text-sm text-muted-foreground", className)}>
        <Unplug aria-hidden="true" className="size-4 shrink-0" />
        <span>
          {feature} arrives in {phase} <code className="font-mono text-xs">{operation}</code>
        </span>
      </p>
    );
  }
  return (
    <div
      role="status"
      className={cn(
        "flex flex-col items-center gap-2 rounded-lg border border-dashed border-border px-6 py-10 text-center",
        className,
      )}
    >
      <Unplug aria-hidden="true" className="size-6 text-muted-foreground" />
      <p className="font-medium">{feature} is not served by the API yet</p>
      <p className="max-w-md text-sm text-muted-foreground">
        This screen turns on by itself when the backend publishes{" "}
        <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground">
          {operation}
        </code>{" "}
        (planned for {phase}).
      </p>
    </div>
  );
}

interface GateProps extends Omit<WaitingProps, "className"> {
  children: ReactNode | ((availability: Availability) => ReactNode);
  className?: string;
}

/** Render children when the operation is served (or the catalog is unknown); otherwise explain. */
export function EndpointGate({
  operation,
  feature,
  phase,
  compact,
  className,
  children,
}: GateProps) {
  const availability = useEndpoint(operation);
  if (availability === "missing") {
    return (
      <WaitingOnBackend
        operation={operation}
        feature={feature}
        phase={phase}
        {...(compact ? { compact } : {})}
        {...(className ? { className } : {})}
      />
    );
  }
  return <>{typeof children === "function" ? children(availability) : children}</>;
}
