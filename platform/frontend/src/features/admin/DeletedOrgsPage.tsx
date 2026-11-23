/**
 * Deleted organizations (05 §11 step 4; backend P9 slice 9): those still inside their 30-day
 * restore window, and restoring one. Platform admins only. Restoring brings the organization and
 * its projects back (a new slug if another organization took it); runs the deletion cancelled stay
 * cancelled. Past the window the worker purges an organization for good.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArchiveRestore, Building2 } from "lucide-react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { useSession } from "@/features/session/org-context";

const KEY = ["admin-deleted-orgs"] as const;

function daysLeft(until: string, now: number): number {
  return Math.max(0, Math.ceil((new Date(until).getTime() - now) / 86_400_000));
}

export function DeletedOrgsPage() {
  const { me } = useSession();
  const admin = me.user.is_platform_admin;
  const available = useEndpoint("GET /api/v1/admin/orgs/deleted");
  const client = useQueryClient();
  const deleted = useQuery({
    queryKey: KEY,
    enabled: admin && canTry(available),
    queryFn: ({ signal }) => call(api.GET("/api/v1/admin/orgs/deleted", { signal })),
  });
  const restore = useMutation({
    mutationFn: (orgId: string) =>
      call(
        api.POST("/api/v1/admin/orgs/{org_id}/restore", { params: { path: { org_id: orgId } } }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: KEY }),
  });
  const now = deleted.dataUpdatedAt; // when the list was read
  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
          <Building2 aria-hidden="true" className="size-6 text-accent" />
          Deleted organizations
        </h1>
        <p className="text-sm text-muted-foreground">
          Organizations deleted in the last 30 days can be restored with their projects. After that
          they are purged for good.
        </p>
      </div>
      {!admin ? (
        <EmptyState title="Platform admins only" />
      ) : available === "missing" ? (
        <WaitingOnBackend
          operation="GET /api/v1/admin/orgs/deleted"
          feature="Deleted organizations"
          phase="P9"
        />
      ) : deleted.isPending ? (
        <Skeleton className="h-32" />
      ) : deleted.isError ? (
        <ProblemAlert error={deleted.error} onRetry={() => void deleted.refetch()} />
      ) : (
        <>
          {restore.error ? <ProblemAlert error={restore.error} /> : null}
          {restore.data ? (
            <p role="status" className="text-sm">
              Restored {restore.data.name} (/{restore.data.slug}). Its owners can sign in to it
              again.
            </p>
          ) : null}
          {deleted.data.items.length === 0 ? (
            <EmptyState title="No deleted organizations">
              Nothing was deleted in the last 30 days.
            </EmptyState>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-left text-sm">
                <thead className="bg-muted/50 text-muted-foreground">
                  <tr>
                    <th className="px-4 py-2 font-medium">Organization</th>
                    <th className="px-4 py-2 font-medium">Deleted</th>
                    <th className="px-4 py-2 font-medium">Restorable for</th>
                    <th className="px-4 py-2" aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {deleted.data.items.map((org) => {
                    const left = daysLeft(org.restorable_until, now);
                    return (
                      <tr key={org.id} className="border-t border-border">
                        <td className="px-4 py-2">
                          <span className="font-medium">{org.name}</span>{" "}
                          <span className="text-muted-foreground">/{org.slug}</span>
                        </td>
                        <td className="px-4 py-2 text-muted-foreground">
                          {new Date(org.deleted_at).toLocaleString()}
                        </td>
                        <td className="px-4 py-2">
                          {left} day{left === 1 ? "" : "s"}
                        </td>
                        <td className="px-4 py-2 text-right">
                          <Button
                            size="sm"
                            disabled={restore.isPending}
                            onClick={() => {
                              if (window.confirm(`Restore ${org.name} and its projects?`)) {
                                restore.mutate(org.id);
                              }
                            }}
                          >
                            <ArchiveRestore aria-hidden="true" className="size-4" />
                            Restore
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
