/**
 * The Claude session on the providers page: task attempts run as Claude Code sessions on the
 * account the deployment is signed in with, instead of per-token calls with a provider key
 * (`aifp/agents/session.py`). The card shows the sign-in the host reports and lets owners and
 * admins choose between the session and the provider key for this organization. Signing in is
 * done on the host; no credential is entered or shown here.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Terminal } from "lucide-react";

import { api, call, type Schemas } from "@/api/http";
import { ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";

type Session = Schemas["SessionBackendOut"];

const STATE: Record<Session["state"], { tone: Tone; label: string }> = {
  signed_in: { tone: "ok", label: "Signed in" },
  signed_out: { tone: "fail", label: "Not signed in" },
  unavailable: { tone: "warn", label: "Unavailable" },
  not_offered: { tone: "idle", label: "Not set up" },
};

function sessionKey(orgId: string) {
  return ["session-backend", orgId] as const;
}

export function SessionBackendCard({ orgId, admin }: { orgId: string; admin: boolean }) {
  const client = useQueryClient();
  const path = { org_id: orgId };
  const session = useQuery({
    queryKey: sessionKey(orgId),
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(api.GET("/api/v1/orgs/{org_id}/models/session", { params: { path }, signal })),
  });
  const store = (data: Session) => {
    client.setQueryData(sessionKey(orgId), data);
  };
  const toggle = useMutation({
    mutationFn: (enabled: boolean) =>
      call(
        api.PUT("/api/v1/orgs/{org_id}/models/session", { params: { path }, body: { enabled } }),
      ),
    onSuccess: store,
  });
  const check = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/orgs/{org_id}/models/session/check", { params: { path } })),
    onSuccess: store,
  });

  if (session.isPending) return <Skeleton className="h-28" />;
  if (session.isError) {
    return <ProblemAlert error={session.error} onRetry={() => void session.refetch()} />;
  }
  const data = session.data;
  const state = STATE[data.state];

  return (
    <Card className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <Terminal aria-hidden="true" className="mt-1 size-5 text-muted-foreground" />
          <div>
            <h2 className="text-lg font-semibold">Claude session</h2>
            <p className="text-sm text-muted-foreground">
              Claude Code · subscription usage instead of an API key
            </p>
          </div>
        </div>
        <StatusBadge tone={state.tone} label={state.label} />
      </div>

      {data.offered ? (
        <>
          <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
            {data.account ? (
              <>
                <dt className="text-muted-foreground">Account</dt>
                <dd>
                  {data.account}
                  {data.organization ? ` · ${data.organization}` : ""}
                </dd>
              </>
            ) : null}
            {data.subscription ? (
              <>
                <dt className="text-muted-foreground">Plan</dt>
                <dd className="capitalize">{data.subscription}</dd>
              </>
            ) : null}
            <dt className="text-muted-foreground">Sign-in</dt>
            <dd>
              {data.auth === "token"
                ? "Token set on the server (checked when a session starts)"
                : data.auth === "login"
                  ? `claude login${
                      data.login_expires_at
                        ? ` · valid until ${new Date(data.login_expires_at).toLocaleDateString()}`
                        : ""
                    }`
                  : "None"}
            </dd>
            <dt className="text-muted-foreground">Model</dt>
            <dd>{data.model ?? "The account's default"}</dd>
          </dl>
          {data.state === "signed_out" ? (
            <p className="rounded-md border border-border p-3 text-sm" role="status">
              Sign in on the server: run <code className="font-mono">claude login</code> as the
              worker&apos;s user, or set{" "}
              <code className="font-mono">AIFP_CLAUDE_SESSION_TOKEN</code>. Until then, tasks that
              use the session fail to start.
            </p>
          ) : null}
          {data.detail ? <p className="text-sm text-destructive">{data.detail}</p> : null}

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border p-3">
            <div className="text-sm">
              <p className="font-medium">Build with the Claude session</p>
              <p className="text-muted-foreground">
                {data.enabled
                  ? "Planning, analysis and coding run on the session; no API credit is used."
                  : "Off: every task uses the provider key and is billed per token."}
              </p>
            </div>
            {admin ? (
              <button
                type="button"
                role="switch"
                aria-checked={data.enabled}
                aria-label="Build with the Claude session"
                disabled={toggle.isPending}
                onClick={() => {
                  toggle.mutate(!data.enabled);
                }}
                className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border transition-colors before:absolute before:-inset-x-1 before:-inset-y-2.5 before:content-[""] disabled:opacity-50 ${
                  data.enabled ? "bg-primary" : "bg-muted"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`inline-block size-4 rounded-full bg-background shadow transition-transform ${
                    data.enabled ? "translate-x-4" : "translate-x-0.5"
                  }`}
                />
              </button>
            ) : (
              <span className="text-sm">{data.enabled ? "On" : "Off"}</span>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            Session usage counts against the plan&apos;s limits, not a budget here. When the plan
            limit is reached the run pauses until it resets.
          </p>
          {toggle.error ? <ProblemAlert error={toggle.error} /> : null}
          {check.error ? <ProblemAlert error={check.error} /> : null}
          {admin ? (
            <div>
              <Button
                variant="outline"
                size="sm"
                disabled={check.isPending}
                onClick={() => {
                  check.mutate();
                }}
              >
                <RefreshCw aria-hidden="true" className="size-4" />
                {check.isPending ? "Checking…" : "Check sign-in"}
              </Button>
            </div>
          ) : null}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          This deployment builds with provider keys only. To build on a Claude subscription, the
          operator sets <code className="font-mono">AIFP_AGENT_BACKEND=claude_session</code> and
          signs the server in with <code className="font-mono">claude login</code>.
        </p>
      )}
    </Card>
  );
}
