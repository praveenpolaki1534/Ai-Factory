import { ImageUp, Loader2, RotateCcw, Sparkles, TriangleAlert, Wand2 } from "lucide-react";
import { useId, useRef } from "react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import {
  BRAND_OPS,
  type Brand,
  ideasFailure,
  svgDataUrl,
  useLogoIdea,
  useProposeLogos,
  useRemoveLogo,
  useUploadLogo,
} from "@/features/brand/queries";
import { readableProblem } from "@/features/scope/queries";
import { formatUsd } from "@/lib/money";

const KIND_LABEL: Record<Brand["logo"]["kind"], string> = {
  monogram: "The initials on the theme's colours, until you upload or choose a logo.",
  upload: "Your uploaded logo.",
  ai: "Designed by AI, chosen by you.",
};
const ACCEPT = ".svg,.png,.jpg,.jpeg,.webp,image/svg+xml,image/png,image/jpeg,image/webp";

/**
 * The application's logo: upload one, let the logo designer propose four, or keep the monogram.
 * The logo is shown where the application shows it: large on the sign-in page, small in the
 * sidebar and the browser tab, on light and dark backgrounds.
 */
export function LogoPanel({
  projectId,
  brand,
  canWrite,
}: {
  projectId: string;
  brand: Brand;
  canWrite: boolean;
}) {
  const headingId = useId();
  const input = useRef<HTMLInputElement>(null);
  const upload = useUploadLogo(projectId);
  const remove = useRemoveLogo(projectId);
  const propose = useProposeLogos(projectId);
  const choose = useLogoIdea(projectId);
  const busy =
    upload.mutation.isPending ||
    remove.mutation.isPending ||
    choose.mutation.isPending ||
    propose.mutation.isPending;
  const ideas = brand.ideas;
  const generating = ideas.status === "generating";

  return (
    <section
      aria-labelledby={headingId}
      className="space-y-4 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
    >
      <div className="space-y-1">
        <h2 id={headingId} className="font-semibold">
          Logo
        </h2>
        <p className="text-sm text-muted-foreground">{KIND_LABEL[brand.logo.kind]}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        {/* The same image the generated application serves; light and dark backgrounds. */}
        {(["bg-white", "bg-[#0f121a]"] as const).map((tile) => (
          <span
            key={tile}
            className={`grid size-24 place-items-center rounded-lg border border-border ${tile}`}
          >
            <img
              src={brand.logo.url}
              alt={tile === "bg-white" ? "The logo" : ""}
              className="size-16"
            />
          </span>
        ))}
        <span
          className="flex items-end gap-2 rounded-lg border border-border p-2"
          title="Sidebar and tab sizes"
        >
          <img src={brand.logo.url} alt="" className="size-8" />
          <img src={brand.logo.url} alt="" className="size-4" />
        </span>
      </div>
      {canWrite ? (
        <div className="flex flex-wrap gap-2">
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            className="sr-only"
            aria-label="Logo file"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (!file) return;
              upload.mutation.mutate(file, {
                onSuccess: () => {
                  toast.ok("Logo uploaded", "The application is built with it.");
                },
                onError: (error) => {
                  toast.error("Could not use this logo", readableProblem(error));
                },
              });
            }}
          />
          {upload.available === "missing" ? (
            <WaitingOnBackend
              compact
              operation={BRAND_OPS.upload}
              feature="Uploading a logo"
              phase="P4"
            />
          ) : (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => {
                input.current?.click();
              }}
            >
              {upload.mutation.isPending ? (
                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <ImageUp aria-hidden="true" className="size-4" />
              )}
              Upload logo
            </Button>
          )}
          <Button
            size="sm"
            className="bg-accent text-accent-foreground hover:bg-accent/90"
            disabled={busy || generating || propose.available === "missing"}
            title={propose.available === "missing" ? "Not served by the API yet" : undefined}
            onClick={() => {
              propose.mutation.mutate(undefined, {
                onError: (error) => {
                  toast.error("Could not ask for logo ideas", readableProblem(error));
                },
              });
            }}
          >
            {generating ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Wand2 aria-hidden="true" className="size-4" />
            )}
            {ideas.items.length > 0 ? "New logo ideas" : "Design logo ideas with AI"}
          </Button>
          {brand.logo.kind !== "monogram" ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={busy || remove.available === "missing"}
              onClick={() => {
                remove.mutation.mutate(undefined, {
                  onError: (error) => {
                    toast.error("Could not go back to the initials", readableProblem(error));
                  },
                });
              }}
            >
              <RotateCcw aria-hidden="true" className="size-4" /> Use the initials
            </Button>
          ) : null}
        </div>
      ) : null}
      {canWrite ? (
        <p className="text-xs text-muted-foreground">
          SVG, PNG, JPEG or WebP, at most 512 KB; an SVG keeps its drawing only. Logo ideas take one
          AI call (usually a few cents of the project&apos;s AI budget).
        </p>
      ) : null}

      {generating ? (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 aria-hidden="true" className="size-4 animate-spin text-accent" />
          Designing four logo ideas from the name, the product and the theme…
        </p>
      ) : null}
      {ideas.status === "failed" ? (
        <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          {ideasFailure(ideas.error)}
        </p>
      ) : null}
      {ideas.items.length > 0 ? (
        <div className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <Sparkles aria-hidden="true" className="size-4 text-accent" /> Logo ideas
            {ideas.cost_usd ? (
              <span className="text-xs font-normal text-muted-foreground">
                ({formatUsd(ideas.cost_usd)})
              </span>
            ) : null}
          </h3>
          <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {ideas.items.map((idea) => (
              <li
                key={idea.id}
                className="flex gap-3 rounded-lg border border-border bg-background p-3"
              >
                <img
                  src={svgDataUrl(idea.svg)}
                  alt={`Logo idea: ${idea.name}`}
                  className="size-16 shrink-0 rounded-md"
                />
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="text-sm font-medium">{idea.name}</span>
                  <span className="text-xs text-muted-foreground">{idea.concept}</span>
                  {canWrite ? (
                    <Button
                      size="sm"
                      variant="outline"
                      className="mt-auto self-start"
                      disabled={busy || choose.available === "missing"}
                      onClick={() => {
                        choose.mutation.mutate(idea.id, {
                          onSuccess: () => {
                            toast.ok("Logo chosen", `"${idea.name}" is the application's logo.`);
                          },
                          onError: (error) => {
                            toast.error("Could not use this idea", readableProblem(error));
                          },
                        });
                      }}
                    >
                      Use this logo
                    </Button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
