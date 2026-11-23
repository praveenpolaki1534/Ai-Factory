/**
 * Organization members and invitations (13 §2.2, 09 SC-07). The API enforces every rule; the page
 * only hides controls the caller's role can never use (admins cannot grant owner/admin).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MailPlus, Trash2 } from "lucide-react";
import { type SubmitEvent, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";

type Role = Schemas["OrgWithRole"]["role"];
const ALL_ROLES: Role[] = ["owner", "admin", "member", "viewer"];

function assignable(actor: Role | undefined): Role[] {
  if (actor === "owner") return ALL_ROLES;
  if (actor === "admin") return ["member", "viewer"];
  return [];
}

export function MembersPage() {
  const { org, me } = useSession();
  const orgId = org?.id ?? "";
  const manager = canManage(org?.role);
  const client = useQueryClient();
  const membersKey = ["members", orgId] as const;
  const invitesKey = ["invitations", orgId] as const;
  const members = useQuery({
    queryKey: membersKey,
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: orgId } }, signal }),
      ),
  });
  const invites = useQuery({
    queryKey: invitesKey,
    enabled: Boolean(orgId) && manager,
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/invitations", {
          params: { path: { org_id: orgId } },
          signal,
        }),
      ),
  });
  const refresh = async () => {
    await client.invalidateQueries({ queryKey: membersKey });
    await client.invalidateQueries({ queryKey: invitesKey });
  };
  const changeRole = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) =>
      call(
        api.PATCH("/api/v1/orgs/{org_id}/members/{user_id}", {
          params: { path: { org_id: orgId, user_id: userId } },
          body: { role },
        }),
      ),
    onSettled: refresh,
  });
  const removeMember = useMutation({
    mutationFn: (userId: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/members/{user_id}", {
          params: { path: { org_id: orgId, user_id: userId } },
        }),
      ),
    onSettled: refresh,
  });
  const revoke = useMutation({
    mutationFn: (invitationId: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/invitations/{invitation_id}", {
          params: { path: { org_id: orgId, invitation_id: invitationId } },
        }),
      ),
    onSettled: refresh,
  });
  const roles = assignable(org?.role);

  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Members</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {org?.name}. Owners manage everyone; admins manage members and viewers.
        </p>
      </div>
      {changeRole.error ? <ProblemAlert error={changeRole.error} /> : null}
      {removeMember.error ? <ProblemAlert error={removeMember.error} /> : null}
      {members.isPending ? (
        <Skeleton className="h-32" />
      ) : members.isError ? (
        <ProblemAlert error={members.error} onRetry={() => void members.refetch()} />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-left text-sm">
            <thead className="bg-muted/50 text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Email</th>
                <th className="px-4 py-2 font-medium">Role</th>
                <th className="px-4 py-2 font-medium">Joined</th>
                <th className="px-4 py-2" aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {members.data.items.map((member) => {
                const self = member.user.id === me.user.id;
                // The last owner can neither leave nor be removed (API answers 409).
                const lastOwner =
                  member.role === "owner" &&
                  members.data.items.filter((m) => m.role === "owner").length === 1;
                const editable =
                  roles.length > 0 && (org?.role === "owner" || roles.includes(member.role));
                return (
                  <tr key={member.user.id} className="border-t border-border">
                    <td className="px-4 py-2 font-medium">
                      {member.user.display_name}
                      {self ? " (you)" : ""}
                    </td>
                    <td className="px-4 py-2">{member.user.email}</td>
                    <td className="px-4 py-2">
                      {editable ? (
                        <Select
                          aria-label={`Role of ${member.user.display_name}`}
                          className="w-auto"
                          value={member.role}
                          disabled={changeRole.isPending}
                          onChange={(e) => {
                            changeRole.mutate({
                              userId: member.user.id,
                              role: e.target.value as Role,
                            });
                          }}
                        >
                          {(org?.role === "owner" ? ALL_ROLES : roles).map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <span className="capitalize">{member.role}</span>
                      )}
                    </td>
                    <td className="px-4 py-2 text-muted-foreground">
                      {new Date(member.joined_at).toLocaleDateString()}
                    </td>
                    <td className="px-4 py-2 text-right">
                      {(self || editable) && !lastOwner ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={removeMember.isPending}
                          onClick={() => {
                            const prompt = self
                              ? `Leave ${org?.name ?? "this organization"}?`
                              : `Remove ${member.user.display_name}?`;
                            if (window.confirm(prompt)) removeMember.mutate(member.user.id);
                          }}
                        >
                          <Trash2 aria-hidden="true" className="size-4" />
                          {self ? "Leave" : "Remove"}
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {manager ? (
        <>
          <InviteForm orgId={orgId} roles={roles} onInvited={refresh} />
          <Card className="space-y-3">
            <h2 className="text-lg font-semibold">Pending invitations</h2>
            {revoke.error ? <ProblemAlert error={revoke.error} /> : null}
            {invites.isPending ? (
              <Skeleton className="h-16" />
            ) : invites.isError ? (
              <ProblemAlert error={invites.error} onRetry={() => void invites.refetch()} />
            ) : invites.data.items.length === 0 ? (
              <EmptyState title="No pending invitations" />
            ) : (
              <ul className="divide-y divide-border rounded-md border border-border text-sm">
                {invites.data.items.map((invite) => (
                  <li key={invite.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
                    <span className="flex-1 font-medium">{invite.email}</span>
                    <span className="capitalize">{invite.role}</span>
                    <span className="text-muted-foreground">
                      expires {new Date(invite.expires_at).toLocaleDateString()}
                    </span>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={revoke.isPending}
                      onClick={() => {
                        revoke.mutate(invite.id);
                      }}
                    >
                      Revoke
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      ) : null}
    </div>
  );
}

function InviteForm({
  orgId,
  roles,
  onInvited,
}: {
  orgId: string;
  roles: Role[];
  onInvited: () => Promise<void>;
}) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const invite = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/invitations", {
          params: { path: { org_id: orgId } },
          body: { email, role },
        }),
      ),
    onSuccess: async () => {
      setEmail("");
      await onInvited();
    },
  });
  const fields = invite.error instanceof ApiProblem ? invite.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    invite.mutate();
  };
  return (
    <Card>
      <h2 className="mb-4 text-lg font-semibold">Invite someone</h2>
      <form
        className="grid grid-cols-1 gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end"
        onSubmit={onSubmit}
        noValidate
      >
        {invite.error && !Object.keys(fields).length ? (
          <div className="sm:col-span-3">
            <ProblemAlert error={invite.error} />
          </div>
        ) : null}
        <Field label="Email" error={fields.email}>
          {(props) => (
            <Input
              {...props}
              type="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Role" error={fields.role}>
          {(props) => (
            <Select
              {...props}
              value={role}
              onChange={(e) => {
                setRole(e.target.value as Role);
              }}
            >
              {roles.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Button type="submit" disabled={invite.isPending || !email.trim()}>
          <MailPlus aria-hidden="true" className="size-4" />
          {invite.isPending ? "Sending…" : "Send invitation"}
        </Button>
      </form>
      {invite.isSuccess ? (
        <p role="status" className="mt-3 text-sm text-muted-foreground">
          Invitation sent. The link works once and expires in 7 days.
        </p>
      ) : null}
    </Card>
  );
}
