/**
 * Screens behind emailed links (13 §2.1-2.2): forgot / reset password, email verification and
 * invitations. Tokens come from the URL fragment and are removed from the address bar at once.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type SubmitEvent, useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { api, ApiProblem, call } from "@/api/http";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { AuthLayout } from "@/features/session/AuthLayout";
import {
  forgetInvite,
  rememberedInvite,
  rememberInvite,
  tokenFromHash,
} from "@/features/session/link-token";
import { storeOrgId } from "@/features/session/org-context";
import { ME_KEY, useLogout, useMe } from "@/features/session/queries";

/** Read `#token=` once, keep it in state, and strip it from the URL. */
function useLinkToken(): string | null {
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => tokenFromHash(location.hash));
  useEffect(() => {
    if (location.hash) void navigate({ pathname: location.pathname }, { replace: true });
  }, [location.hash, location.pathname, navigate]);
  return token;
}

const linkClass = "font-medium text-accent hover:underline";

export function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const forgot = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/password/forgot", { body: { email } })),
  });
  const fields = forgot.error instanceof ApiProblem ? forgot.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    forgot.mutate();
  };
  return (
    <AuthLayout title="Reset your password">
      {forgot.isSuccess ? (
        <p role="status" className="text-sm">
          If an account exists for <strong>{email}</strong>, we sent it a link to choose a new
          password. The link works once, for 30 minutes.
        </p>
      ) : (
        <form className="space-y-4" onSubmit={onSubmit} noValidate>
          {forgot.error && !Object.keys(fields).length ? (
            <ProblemAlert error={forgot.error} />
          ) : null}
          <Field label="Email" error={fields.email}>
            {(props) => (
              <Input
                {...props}
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                }}
              />
            )}
          </Field>
          <Button type="submit" className="w-full" disabled={forgot.isPending || !email.trim()}>
            {forgot.isPending ? "Sending…" : "Send reset link"}
          </Button>
        </form>
      )}
      <p className="mt-6 border-t border-border pt-5 text-sm text-muted-foreground">
        <Link className={linkClass} to="/login">
          Back to sign in
        </Link>
      </p>
    </AuthLayout>
  );
}

export function ResetPasswordPage() {
  const token = useLinkToken();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const reset = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/auth/password/reset", {
          body: { token: token ?? "", new_password: password },
        }),
      ),
  });
  const fields = reset.error instanceof ApiProblem ? reset.error.fieldErrors() : {};
  const mismatch = confirm.length > 0 && confirm !== password;

  if (!token) {
    return (
      <AuthLayout title="Reset your password">
        <p className="text-sm">
          This page needs the link from the reset email.{" "}
          <Link className={linkClass} to="/forgot-password">
            Request a new link
          </Link>
          .
        </p>
      </AuthLayout>
    );
  }
  if (reset.isSuccess) {
    return (
      <AuthLayout title="Password changed">
        <p role="status" className="text-sm">
          Your password was changed and every session was signed out.{" "}
          <Link className={linkClass} to="/login">
            Sign in
          </Link>{" "}
          with the new password.
        </p>
      </AuthLayout>
    );
  }
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    if (!mismatch) reset.mutate();
  };
  return (
    <AuthLayout title="Choose a new password">
      <form className="space-y-4" onSubmit={onSubmit} noValidate>
        {fields.token ? (
          <p role="alert" className="text-sm text-destructive">
            {fields.token}{" "}
            <Link className={linkClass} to="/forgot-password">
              Request a new link
            </Link>
          </p>
        ) : reset.error && !Object.keys(fields).length ? (
          <ProblemAlert error={reset.error} />
        ) : null}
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
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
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
        <Button
          type="submit"
          className="w-full"
          disabled={reset.isPending || !password || mismatch || confirm !== password}
        >
          {reset.isPending ? "Saving…" : "Set new password"}
        </Button>
      </form>
    </AuthLayout>
  );
}

export function VerifyEmailPage() {
  const token = useLinkToken();
  const client = useQueryClient();
  const verify = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/email/verify", { body: { token: token ?? "" } })),
    onSuccess: () => client.invalidateQueries({ queryKey: ME_KEY }),
  });
  const fields = verify.error instanceof ApiProblem ? verify.error.fieldErrors() : {};
  return (
    <AuthLayout title="Confirm your email">
      {!token ? (
        <p className="text-sm">This page needs the link from the confirmation email.</p>
      ) : verify.isSuccess ? (
        <p role="status" className="text-sm">
          Your email address is confirmed.{" "}
          <Link className={linkClass} to="/">
            Continue
          </Link>
        </p>
      ) : (
        <div className="space-y-4">
          {fields.token ? (
            <p role="alert" className="text-sm text-destructive">
              {fields.token} Sign in and send a new link from the banner.
            </p>
          ) : verify.error ? (
            <ProblemAlert error={verify.error} />
          ) : null}
          <Button
            className="w-full"
            disabled={verify.isPending}
            onClick={() => {
              verify.mutate();
            }}
          >
            {verify.isPending ? "Confirming…" : "Confirm my email address"}
          </Button>
        </div>
      )}
    </AuthLayout>
  );
}

export function InvitePage() {
  const fromLink = useLinkToken();
  const [token] = useState(() => fromLink ?? rememberedInvite());
  useEffect(() => {
    if (fromLink) rememberInvite(fromLink);
  }, [fromLink]);
  const me = useMe();
  const client = useQueryClient();
  const navigate = useNavigate();
  const logout = useLogout();
  const preview = useQuery({
    queryKey: ["invitation", token],
    enabled: Boolean(token),
    queryFn: () => call(api.POST("/api/v1/invitations/lookup", { body: { token: token ?? "" } })),
  });
  const finish = async (orgId: string) => {
    forgetInvite();
    storeOrgId(orgId);
    await client.invalidateQueries({ queryKey: ME_KEY });
    void navigate("/", { replace: true });
  };
  const accept = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/invitations/accept", { body: { token: token ?? "" } })),
    onSuccess: (org) => finish(org.id),
  });
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const register = useMutation({
    mutationFn: (email: string) =>
      call(
        api.POST("/api/v1/auth/register", {
          body: { email, password, display_name: name, invite_token: token ?? "" },
        }),
      ),
    onSuccess: (result) => finish(result.organization.id),
  });

  if (!token) {
    return (
      <AuthLayout title="Invitation">
        <p className="text-sm">This page needs the link from the invitation email.</p>
      </AuthLayout>
    );
  }
  if (preview.isPending || me.isPending) {
    return (
      <AuthLayout title="Invitation">
        <Skeleton className="h-24" />
      </AuthLayout>
    );
  }
  if (preview.isError) {
    const expired = preview.error instanceof ApiProblem && preview.error.status === 422;
    return (
      <AuthLayout title="Invitation">
        {expired ? (
          <p role="alert" className="text-sm">
            This invitation is invalid, was revoked or has expired. Ask the person who invited you
            for a new one.
          </p>
        ) : (
          <ProblemAlert error={preview.error} onRetry={() => void preview.refetch()} />
        )}
      </AuthLayout>
    );
  }
  const invite = preview.data;
  const summary = (
    <p className="text-sm">
      You are invited to join <strong>{invite.organization_name}</strong> as{" "}
      <strong>{invite.role}</strong>. The invitation is for <strong>{invite.email}</strong>.
    </p>
  );

  if (me.data) {
    const sameEmail = me.data.user.email.toLowerCase() === invite.email;
    return (
      <AuthLayout title="Join organization">
        <div className="space-y-4">
          {summary}
          {accept.error ? <ProblemAlert error={accept.error} /> : null}
          {sameEmail ? (
            <Button
              className="w-full"
              disabled={accept.isPending}
              onClick={() => {
                accept.mutate();
              }}
            >
              {accept.isPending ? "Joining…" : `Join ${invite.organization_name}`}
            </Button>
          ) : (
            <div className="space-y-3 text-sm">
              <p>
                You are signed in as {me.data.user.email}. Sign out and sign in with {invite.email}{" "}
                to accept.
              </p>
              <Button
                variant="outline"
                onClick={() => {
                  logout.mutate();
                }}
              >
                Sign out
              </Button>
            </div>
          )}
        </div>
      </AuthLayout>
    );
  }

  const fields = register.error instanceof ApiProblem ? register.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    register.mutate(invite.email);
  };
  return (
    <AuthLayout title="Join organization">
      <div className="space-y-4">
        {summary}
        <p className="text-sm text-muted-foreground">
          Already have an account?{" "}
          <Link className={linkClass} to="/login" state={{ from: "/invite" }}>
            Sign in to accept
          </Link>
        </p>
        <form className="space-y-4 border-t border-border pt-4" onSubmit={onSubmit} noValidate>
          <p className="text-sm font-medium">Or create your account</p>
          {register.error && !Object.keys(fields).length ? (
            <ProblemAlert error={register.error} />
          ) : null}
          <Field label="Email">
            {(props) => <Input {...props} value={invite.email} readOnly />}
          </Field>
          <Field label="Your name" error={fields.display_name}>
            {(props) => (
              <Input
                {...props}
                autoComplete="name"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="Password"
            error={fields.password}
            hint="At least 12 characters. Common or breached passwords are rejected."
          >
            {(props) => (
              <Input
                {...props}
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                }}
              />
            )}
          </Field>
          <Button
            type="submit"
            className="w-full"
            disabled={register.isPending || !name.trim() || !password}
          >
            {register.isPending ? "Creating account…" : "Create account and join"}
          </Button>
        </form>
      </div>
    </AuthLayout>
  );
}
