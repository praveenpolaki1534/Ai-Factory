import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Laptop, Save, UserRound } from "lucide-react";
import { useState } from "react";

import { ApiProblem, api, call, type Schemas } from "@/api/http";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Card, Field, Input } from "@/components/ui/field";
import { describeAgent } from "@/features/account/agent";
import { useSession } from "@/features/session/org-context";
import { type Me, ME_KEY } from "@/features/session/queries";
import { formatDateTime, formatRelative } from "@/lib/format";

type SessionInfo = Schemas["SessionInfo"];

const SESSIONS_KEY = ["auth", "sessions"] as const;

/** `/settings/account`: your name, password and signed-in sessions (13 §2.1). */
export function AccountPage() {
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Your account</h1>
        <p className="text-sm text-muted-foreground">
          These settings apply to you in every organization.
        </p>
      </div>
      <Profile />
      <Password />
      <Sessions />
    </div>
  );
}

function Profile() {
  const { me } = useSession();
  const client = useQueryClient();
  const [name, setName] = useState(me.user.display_name);
  const save = useMutation({
    mutationFn: (displayName: string) =>
      call(api.PATCH("/api/v1/auth/me", { body: { display_name: displayName } })),
    onSuccess: (user) => {
      client.setQueryData<Me | null>(ME_KEY, (current) =>
        current ? { ...current, user } : current,
      );
      toast.ok("Name saved");
    },
    onError: (error) => {
      toast.error("Could not save your name", error);
    },
  });
  const fields = save.error instanceof ApiProblem ? save.error.fieldErrors() : {};
  const trimmed = name.trim();
  return (
    <Card aria-labelledby="profile-title" className="space-y-4">
      <h2 id="profile-title" className="flex items-center gap-2 text-lg font-semibold">
        <UserRound aria-hidden="true" className="size-5 text-muted-foreground" /> Profile
      </h2>
      <form
        className="space-y-4"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (trimmed && trimmed !== me.user.display_name) save.mutate(trimmed);
        }}
      >
        <Field
          label="Display name"
          error={fields.display_name}
          hint="Shown to your team in projects, approvals and audit records."
        >
          {(props) => (
            <Input
              {...props}
              autoComplete="name"
              maxLength={120}
              value={name}
              onChange={(e) => {
                setName(e.target.value);
              }}
            />
          )}
        </Field>
        <div className="text-sm">
          <span className="font-medium">Email</span>
          <p className="flex flex-wrap items-center gap-2 text-muted-foreground">
            {me.user.email}
            {me.user.email_verified_at ? (
              <StatusBadge tone="ok" label="Verified" />
            ) : (
              <StatusBadge tone="warn" label="Not verified" />
            )}
          </p>
        </div>
        <Button
          type="submit"
          size="sm"
          disabled={!trimmed || trimmed === me.user.display_name || save.isPending}
        >
          <Save aria-hidden="true" className="size-4" /> Save name
        </Button>
      </form>
    </Card>
  );
}

function Password() {
  const client = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const change = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/auth/password/change", {
          body: { current_password: current, new_password: next },
        }),
      ),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      setConfirm("");
      // Every other session was revoked and this one was reissued (SC-03).
      void client.invalidateQueries({ queryKey: SESSIONS_KEY });
      toast.ok("Password changed", "Every other session was signed out.");
    },
  });
  const fields = change.error instanceof ApiProblem ? change.error.fieldErrors() : {};
  const mismatch = confirm.length > 0 && confirm !== next;
  return (
    <Card aria-labelledby="password-title" className="space-y-4">
      <h2 id="password-title" className="flex items-center gap-2 text-lg font-semibold">
        <KeyRound aria-hidden="true" className="size-5 text-muted-foreground" /> Password
      </h2>
      <form
        className="space-y-4"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (current && next && !mismatch && confirm === next) change.mutate();
        }}
      >
        {change.error && Object.keys(fields).length === 0 ? (
          <ProblemAlert error={change.error} />
        ) : null}
        <Field label="Current password" error={fields.current_password}>
          {(props) => (
            <Input
              {...props}
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => {
                setCurrent(e.target.value);
              }}
            />
          )}
        </Field>
        <Field
          label="New password"
          error={fields.new_password}
          hint="At least 12 characters. Common or breached passwords are rejected."
        >
          {(props) => (
            <Input
              {...props}
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(e) => {
                setNext(e.target.value);
              }}
            />
          )}
        </Field>
        <Field
          label="Repeat the new password"
          error={mismatch ? "The passwords differ" : undefined}
        >
          {(props) => (
            <Input
              {...props}
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => {
                setConfirm(e.target.value);
              }}
            />
          )}
        </Field>
        <p className="text-sm text-muted-foreground">Changing it signs you out everywhere else.</p>
        <Button
          type="submit"
          size="sm"
          disabled={change.isPending || !current || !next || confirm !== next}
        >
          {change.isPending ? "Changing…" : "Change password"}
        </Button>
      </form>
    </Card>
  );
}

function Sessions() {
  const client = useQueryClient();
  const sessions = useQuery({
    queryKey: SESSIONS_KEY,
    queryFn: ({ signal }) => call(api.GET("/api/v1/auth/sessions", { signal })),
  });
  const revoke = useMutation({
    mutationFn: (sessionId: string) =>
      call(
        api.DELETE("/api/v1/auth/sessions/{session_id}", {
          params: { path: { session_id: sessionId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: SESSIONS_KEY }),
  });
  const items = sessions.data?.items ?? [];
  const others = items.filter((s) => !s.current);
  const revokeAll = async () => {
    const results = await Promise.allSettled(others.map((s) => revoke.mutateAsync(s.id)));
    const failed = results.filter((r) => r.status === "rejected");
    const first = failed[0];
    if (first?.status === "rejected") {
      const n = failed.length;
      toast.error(`Could not sign out ${String(n)} session${n === 1 ? "" : "s"}`, first.reason);
    } else toast.ok("Signed out everywhere else");
  };
  return (
    <Card aria-labelledby="sessions-title" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="sessions-title" className="flex items-center gap-2 text-lg font-semibold">
          <Laptop aria-hidden="true" className="size-5 text-muted-foreground" /> Signed-in sessions
        </h2>
        {others.length > 0 ? (
          <Button
            size="sm"
            variant="outline"
            disabled={revoke.isPending}
            onClick={() => void revokeAll()}
          >
            Sign out everywhere else
          </Button>
        ) : null}
      </div>
      {sessions.isPending ? (
        <Skeleton className="h-24" />
      ) : sessions.isError ? (
        <ProblemAlert error={sessions.error} onRetry={() => void sessions.refetch()} />
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border text-sm">
          {items.map((s) => (
            <SessionRow
              key={s.id}
              session={s}
              busy={revoke.isPending}
              onRevoke={() => {
                revoke.mutate(s.id, {
                  onSuccess: () => {
                    toast.ok("Session signed out");
                  },
                  onError: (e) => {
                    toast.error("Could not sign out the session", e);
                  },
                });
              }}
            />
          ))}
        </ul>
      )}
      <p className="text-xs text-muted-foreground">
        Personal API tokens are separate: manage them in Settings → Personal API tokens.
      </p>
    </Card>
  );
}

function SessionRow({
  session: s,
  busy,
  onRevoke,
}: {
  session: SessionInfo;
  busy: boolean;
  onRevoke: () => void;
}) {
  const device = describeAgent(s.user_agent);
  return (
    <li className="flex flex-wrap items-center gap-3 px-3 py-2">
      <span className="min-w-48 flex-1">
        <span className="block font-medium" title={s.user_agent ?? undefined}>
          {device}
          {s.current ? (
            <span className="font-normal text-muted-foreground"> · this browser</span>
          ) : null}
        </span>
        <span className="block text-xs text-muted-foreground">
          {s.ip ?? "Unknown address"} · signed in {formatDateTime(s.created_at)} · active{" "}
          {formatRelative(s.last_seen_at)}
        </span>
      </span>
      {s.current ? (
        <StatusBadge tone="ok" label="Current" />
      ) : (
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          aria-label={`Sign out ${device}`}
          onClick={onRevoke}
        >
          Sign out
        </Button>
      )}
    </li>
  );
}
