import { Frame, Image, Link2 } from "lucide-react";
import { Link } from "react-router";

import type { DesignReference } from "@/features/brand/queries";
import { cn } from "@/lib/utils";

const ICONS = { figma: Frame, link: Link2, image: Image } as const;

/**
 * The design references the application is built from (a Figma design, screenshots, sites the
 * person likes): with any, the platform asks for no UI style or theme, and the agents build the
 * screens to look like them.
 */
export function DesignReferencesNote({
  references,
  className,
}: {
  references: readonly DesignReference[];
  className?: string;
}) {
  if (references.length === 0) return null;
  return (
    <section
      aria-label="Design references"
      className={cn(
        "space-y-2 rounded-xl border border-accent/40 bg-accent-soft/30 p-4",
        className,
      )}
    >
      <p className="text-sm font-medium">The look comes from your design references</p>
      <p className="text-sm text-muted-foreground">
        The screens are built to match them: their layout, colours, fonts and components. No UI
        style or theme is chosen for this application; its name and logo still come from the Look
        and feel page.
      </p>
      <ul className="space-y-1 text-sm">
        {references.map((ref, index) => {
          const Icon = ICONS[ref.kind];
          return (
            <li key={`${ref.kind}-${String(index)}`} className="flex min-w-0 items-center gap-2">
              <Icon aria-hidden="true" className="size-4 shrink-0 text-accent" />
              {ref.url ? (
                <a
                  href={ref.url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="truncate text-accent underline-offset-2 hover:underline"
                >
                  {ref.label}
                </a>
              ) : (
                <span className="truncate">{`Screenshot: ${ref.label}`}</span>
              )}
            </li>
          );
        })}
      </ul>
      {references.some((ref) => ref.kind === "figma") ? (
        <p className="text-xs text-muted-foreground">
          The agents open a Figma link that anyone with the link can view, and map every screen of
          its prototype. For a private file,{" "}
          <Link
            to="/settings/integrations"
            className="text-accent underline-offset-2 hover:underline"
          >
            sign in with Figma in Integrations
          </Link>
          .
        </p>
      ) : null}
    </section>
  );
}
