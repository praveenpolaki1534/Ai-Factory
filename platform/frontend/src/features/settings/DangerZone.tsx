/**
 * Deleting the organization (05 §11 step 4, 13 §2.2; backend P9 slice 9, P10 slice 2). Owners
 * only, from a browser session: every project's run is cancelled and its preview stopped at once,
 * nobody reaches the organization any more and every member is told by email. A platform admin can
 * restore it for 30 days; then it is purged for good. The owner types the organization's name to
 * confirm, as for any act that cannot be taken back by the person who did it.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { type SubmitEvent, useState } from "react";
import { useNavigate } from "react-router";

import { useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import { ProblemAlert } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { ME_KEY, type OrgWithRole } from "@/features/session/queries";

export function DangerZone({ org }: { org: OrgWithRole }) {
  const served = useEndpoint("DELETE /api/v1/orgs/{org_id}");
  const client = useQueryClient();
  const navigate = useNavigate();
  const [typed, setTyped] = useState("");
  const remove = useMutation({
    mutationFn: () =>
      call(api.DELETE("/api/v1/orgs/{org_id}", { params: { path: { org_id: org.id } } })),
    onSuccess: async (done) => {
      const until = new Date(done.restorable_until).toLocaleDateString();
      toast.ok(
        `${org.name} was deleted`,
        `${String(done.projects)} projects closed, ${String(done.runs_cancelled)} runs ` +
          `cancelled. A platform admin can restore it until ${until}.`,
      );
      await client.invalidateQueries({ queryKey: ME_KEY });
      void navigate("/");
    },
  });
  if (org.role !== "owner" || served === "missing") return null;
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    remove.mutate();
  };
  return (
    <section
      aria-label="Danger zone"
      className="space-y-3 rounded-lg border border-destructive/50 p-4"
    >
      <h2 className="text-lg font-semibold text-destructive">Danger zone</h2>
      <p className="text-sm text-muted-foreground">
        Deleting <strong className="text-foreground">{org.name}</strong> stops every project’s run
        and preview at once and locks everyone out. Members are told by email. A platform admin can
        restore it for 30 days; after that it and all its projects are gone for good.
      </p>
      <form
        aria-label="Delete the organization"
        className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
        onSubmit={onSubmit}
        noValidate
      >
        <Field label={`Type ${org.name} to confirm`}>
          {(props) => (
            <Input
              {...props}
              autoComplete="off"
              value={typed}
              onChange={(e) => {
                setTyped(e.target.value);
              }}
            />
          )}
        </Field>
        <Button
          type="submit"
          className="bg-destructive text-white hover:bg-destructive/90"
          disabled={remove.isPending || typed !== org.name}
        >
          <Trash2 aria-hidden="true" className="size-4" />
          {remove.isPending ? "Deleting…" : "Delete the organization"}
        </Button>
      </form>
      {remove.error ? <ProblemAlert error={remove.error} /> : null}
    </section>
  );
}
