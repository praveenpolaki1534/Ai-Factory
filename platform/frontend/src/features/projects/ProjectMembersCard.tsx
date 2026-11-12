import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UserPlus, X } from "lucide-react";
import { useState } from "react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Card, Select } from "@/components/ui/field";
import { useSession } from "@/features/session/org-context";

type ProjectRole = Schemas["ProjectRole"];
type Member = Schemas["ProjectMemberOut"];

const ROLES: readonly { id: ProjectRole; label: string; detail: string }[] = [
  { id: "viewer", label: "Viewer", detail: "Reads the project, its code and reports" },
  { id: "editor", label: "Editor", detail: "Also uploads documents and runs the factory" },
  {
    id: "maintainer",
    label: "Maintainer",
    detail: "Also manages people, the budget and quarantined text",
  },
];

function roleLabel(role: ProjectRole): string {
  return ROLES.find((r) => r.id === role)?.label ?? role;
}

/**
 * Who can work on the project (13 §2.5). Organization owners and admins are maintainers of every
 * project (`implicit`); maintainers add organization members with a role, change it, or remove it.
 */
export function ProjectMembersCard({
  projectId,
  canManage,
}: {
  projectId: string;
  canManage: boolean;
}) {
  const { org, me } = useSession();
  const orgId = org?.id ?? "";
  const client = useQueryClient();
  const key = ["project", projectId, "members"] as const;
  const available = useEndpoint("GET /api/v1/projects/{project_id}/members");
  const members = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/members", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
  });
  const put = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: ProjectRole }) =>
      call(
        api.PUT("/api/v1/projects/{project_id}/members/{user_id}", {
          params: { path: { project_id: projectId, user_id: userId } },
          body: { role },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: key }),
  });
  const remove = useMutation({
    mutationFn: (userId: string) =>
      call(
        api.DELETE("/api/v1/projects/{project_id}/members/{user_id}", {
          params: { path: { project_id: projectId, user_id: userId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: key }),
  });

  // Nothing while the catalog loads or when the endpoint is not served (no flash, no dead card);
  // an unreadable catalog ("unknown") still tries the request.
  if (!canTry(available)) return null;
  const items = members.data?.items ?? [];
  return (
    <Card className="space-y-4" aria-labelledby="people-title">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="people-title" className="text-lg font-semibold">
          People
        </h2>
        <span className="text-sm text-muted-foreground">
          {members.data ? `${String(items.length)} with access` : ""}
        </span>
      </div>
      {members.isPending ? (
        <Skeleton className="h-24" />
      ) : members.isError ? (
        <ProblemAlert error={members.error} onRetry={() => void members.refetch()} />
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border text-sm">
          {items.map((m) => (
            <MemberRow
              key={m.user.id}
              member={m}
              self={m.user.id === me.user.id}
              canManage={canManage}
              busy={put.isPending || remove.isPending}
              onRole={(role) => {
                put.mutate(
                  { userId: m.user.id, role },
                  {
                    onSuccess: () => {
                      toast.ok(`${m.user.display_name} is now ${roleLabel(role).toLowerCase()}`);
                    },
                    onError: (e) => {
                      toast.error("Could not change the role", e);
                    },
                  },
                );
              }}
              onRemove={() => {
                remove.mutate(m.user.id, {
                  onSuccess: () => {
                    toast.ok(`${m.user.display_name} no longer has project access`);
                  },
                  onError: (e) => {
                    toast.error("Could not remove the person", e);
                  },
                });
              }}
            />
          ))}
        </ul>
      )}
      {canManage && members.data ? (
        <AddMember
          orgId={orgId}
          present={new Set(items.map((m) => m.user.id))}
          busy={put.isPending}
          onAdd={(userId, role, name) => {
            put.mutate(
              { userId, role },
              {
                onSuccess: () => {
                  toast.ok(`${name} added as ${roleLabel(role).toLowerCase()}`);
                },
                onError: (e) => {
                  toast.error("Could not add the person", e);
                },
              },
            );
          }}
        />
      ) : null}
    </Card>
  );
}

function MemberRow({
  member: m,
  self,
  canManage,
  busy,
  onRole,
  onRemove,
}: {
  member: Member;
  self: boolean;
  canManage: boolean;
  busy: boolean;
  onRole: (role: ProjectRole) => void;
  onRemove: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const name = m.user.display_name || m.user.email;
  return (
    <li className="flex flex-wrap items-center gap-3 px-3 py-2">
      <span
        aria-hidden="true"
        className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent"
      >
        {name.charAt(0).toUpperCase()}
      </span>
      <span className="min-w-40 flex-1">
        <span className="block font-medium">
          {name}
          {self ? <span className="font-normal text-muted-foreground"> (you)</span> : null}
        </span>
        <span className="block text-xs text-muted-foreground">{m.user.email}</span>
      </span>
      {m.implicit ? (
        <span title="Organization owners and admins are maintainers of every project">
          <StatusBadge tone="idle" label="Maintainer · organization admin" />
        </span>
      ) : canManage ? (
        <Select
          aria-label={`Role of ${name}`}
          className="w-36"
          value={m.role}
          disabled={busy}
          onChange={(e) => {
            onRole(e.target.value as ProjectRole);
          }}
        >
          {ROLES.map((r) => (
            <option key={r.id} value={r.id}>
              {r.label}
            </option>
          ))}
        </Select>
      ) : (
        <StatusBadge tone="idle" label={roleLabel(m.role)} />
      )}
      {canManage && !m.implicit ? (
        confirming ? (
          <span className="flex items-center gap-1">
            <Button
              size="sm"
              variant="outline"
              className="text-destructive"
              disabled={busy}
              onClick={() => {
                setConfirming(false);
                onRemove();
              }}
            >
              {self ? "Remove yourself" : "Confirm removal"}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setConfirming(false);
              }}
            >
              Keep
            </Button>
          </span>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Remove ${name} from the project`}
            disabled={busy}
            onClick={() => {
              setConfirming(true);
            }}
          >
            <X aria-hidden="true" className="size-4" />
          </Button>
        )
      ) : null}
    </li>
  );
}

function AddMember({
  orgId,
  present,
  busy,
  onAdd,
}: {
  orgId: string;
  present: ReadonlySet<string>;
  busy: boolean;
  onAdd: (userId: string, role: ProjectRole, name: string) => void;
}) {
  // Same cache as /settings/members.
  const orgMembers = useQuery({
    queryKey: ["members", orgId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: orgId } }, signal }),
      ),
    enabled: orgId !== "",
  });
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<ProjectRole>("editor");
  const candidates = (orgMembers.data?.items ?? []).filter((m) => !present.has(m.user.id));
  const chosen = candidates.find((m) => m.user.id === userId);
  if (orgMembers.isError) return <ProblemAlert error={orgMembers.error} />;
  if (orgMembers.data && candidates.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        Everyone in the organization already has access. Invite people in Settings → Members.
      </p>
    );
  }
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (!chosen) return;
        onAdd(chosen.user.id, role, chosen.user.display_name || chosen.user.email);
        setUserId("");
      }}
    >
      <label className="min-w-48 flex-1 space-y-1 text-sm">
        <span className="block font-medium">Add a person from the organization</span>
        <Select
          value={userId}
          disabled={!orgMembers.data}
          onChange={(e) => {
            setUserId(e.target.value);
          }}
        >
          <option value="">Choose someone</option>
          {candidates.map((m) => (
            <option key={m.user.id} value={m.user.id}>
              {m.user.display_name} ({m.user.email})
            </option>
          ))}
        </Select>
      </label>
      <label className="space-y-1 text-sm">
        <span className="block font-medium">Role</span>
        <Select
          className="w-36"
          value={role}
          onChange={(e) => {
            setRole(e.target.value as ProjectRole);
          }}
        >
          {ROLES.map((r) => (
            <option key={r.id} value={r.id} title={r.detail}>
              {r.label}
            </option>
          ))}
        </Select>
      </label>
      <Button type="submit" size="sm" disabled={!chosen || busy}>
        <UserPlus aria-hidden="true" className="size-4" /> Add
      </Button>
      <p className="w-full text-xs text-muted-foreground">
        {ROLES.find((r) => r.id === role)?.detail}.
      </p>
    </form>
  );
}
