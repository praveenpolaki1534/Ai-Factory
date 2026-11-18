import { FileText, Layers, type LucideIcon, Sparkles } from "lucide-react";

import { SIZE_HINT, TIER_LABEL } from "@/features/scope/scope-totals";
import { cn } from "@/lib/utils";

/**
 * Tier colours that read in the light, dark and system themes alike: `light-dark()` follows the
 * page's `color-scheme`, which index.css sets for all three. Colour is never alone: every badge
 * has its label and icon.
 */
const TIER_STYLE: Partial<Record<string, { icon: LucideIcon; className: string; hint: string }>> = {
  prd: {
    icon: FileText,
    className: "[color:light-dark(#075985,#7dd3fc)] [background-color:light-dark(#e0f2fe,#0f3354)]",
    hint: "Stated by the project's documents",
  },
  standard: {
    icon: Layers,
    className: "[color:light-dark(#115e59,#5eead4)] [background-color:light-dark(#ccfbf1,#0f3a3d)]",
    hint: "What a production application of this kind normally has",
  },
  extra: {
    icon: Sparkles,
    className: "[color:light-dark(#5b21b6,#c4b5fd)] [background-color:light-dark(#ede9fe,#2a2457)]",
    hint: "Optional: AI assistance, integrations and the like",
  },
};

export function TierBadge({ tier }: { tier: string }) {
  const style = TIER_STYLE[tier];
  const Icon = style?.icon ?? Layers;
  return (
    <span
      title={style?.hint}
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        style?.className ?? "bg-muted text-muted-foreground",
      )}
    >
      <Icon aria-hidden="true" className="size-3" />
      {TIER_LABEL[tier] ?? tier}
    </span>
  );
}

export function SizeBadge({ size }: { size: string }) {
  const hint = SIZE_HINT[size];
  return (
    <span
      title={hint ? `Size ${size}: ${hint}` : `Size ${size}`}
      className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-border px-1 font-mono text-xs text-muted-foreground"
    >
      <span className="sr-only">Size </span>
      {size}
    </span>
  );
}
