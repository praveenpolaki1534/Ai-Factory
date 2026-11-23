import { Eye, EyeOff } from "lucide-react";
import { type ComponentProps, type SubmitEvent, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { ApiProblem } from "@/api/http";
import { ProblemAlert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { AuthLayout } from "@/features/session/AuthLayout";
import { useLogin, useMe, useRegister } from "@/features/session/queries";

/** A password field with a button to read back what was typed. */
function PasswordInput(props: ComponentProps<"input">) {
  const [shown, setShown] = useState(false);
  const Icon = shown ? EyeOff : Eye;
  return (
    <div className="relative">
      <Input {...props} type={shown ? "text" : "password"} className="pr-10" />
      <button
        type="button"
        aria-label={shown ? "Hide what you typed" : "Show what you typed"}
        aria-pressed={shown}
        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-md text-muted-foreground hover:text-foreground"
        onClick={() => {
          setShown((v) => !v);
        }}
      >
        <Icon aria-hidden="true" className="size-4" />
      </button>
    </div>
  );
}

function useRedirectTarget(): string {
  const location = useLocation();
  const state: unknown = location.state;
  if (typeof state === "object" && state !== null && "from" in state) {
    const from = state.from;
    if (typeof from === "string" && from.startsWith("/") && !from.startsWith("//")) return from;
  }
  return "/";
}

export function LoginPage() {
  const me = useMe();
  const login = useLogin();
  const navigate = useNavigate();
  const target = useRedirectTarget();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  if (me.data) return <Navigate to={target} replace />;

  const fields = login.error instanceof ApiProblem ? login.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    login.mutate(
      { email, password },
      { onSuccess: () => void navigate(target, { replace: true }) },
    );
  };

  return (
    <AuthLayout title="Sign in" subtitle="Pick up where your agents left off.">
      <form className="space-y-4" onSubmit={onSubmit} noValidate>
        {login.error && !Object.keys(fields).length ? <ProblemAlert error={login.error} /> : null}
        <Field label="Email" error={fields.email}>
          {(props) => (
            <Input
              {...props}
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Password" error={fields.password}>
          {(props) => (
            <PasswordInput
              {...props}
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit" className="h-10 w-full" disabled={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <div className="mt-6 flex flex-wrap justify-between gap-x-6 gap-y-2 border-t border-border pt-5 text-sm text-muted-foreground">
        <p>
          No account?{" "}
          <Link className="font-medium text-accent hover:underline" to="/register">
            Create one
          </Link>
        </p>
        <Link className="font-medium text-accent hover:underline" to="/forgot-password">
          Forgot your password?
        </Link>
      </div>
    </AuthLayout>
  );
}

export function RegisterPage() {
  const me = useMe();
  const register = useRegister();
  const navigate = useNavigate();
  const [form, setForm] = useState({
    display_name: "",
    email: "",
    password: "",
    organization_name: "",
  });

  if (me.data) return <Navigate to="/" replace />;

  const fields = register.error instanceof ApiProblem ? register.error.fieldErrors() : {};
  const update = (key: keyof typeof form) => (e: { target: { value: string } }) => {
    setForm((current) => ({ ...current, [key]: e.target.value }));
  };
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    register.mutate(
      {
        display_name: form.display_name,
        email: form.email,
        password: form.password,
        organization_name: form.organization_name || null,
      },
      { onSuccess: () => void navigate("/", { replace: true }) },
    );
  };

  return (
    <AuthLayout
      title="Create your account"
      subtitle="You get your own organization and can invite people once you are in."
    >
      <form className="space-y-4" onSubmit={onSubmit} noValidate>
        {register.error && !Object.keys(fields).length ? (
          <ProblemAlert error={register.error} />
        ) : null}
        <Field label="Your name" error={fields.display_name}>
          {(props) => (
            <Input
              {...props}
              autoComplete="name"
              required
              value={form.display_name}
              onChange={update("display_name")}
            />
          )}
        </Field>
        <Field label="Email" error={fields.email}>
          {(props) => (
            <Input
              {...props}
              type="email"
              autoComplete="email"
              required
              value={form.email}
              onChange={update("email")}
            />
          )}
        </Field>
        <Field
          label="Password"
          error={fields.password}
          hint="At least 12 characters. Common or breached passwords are rejected."
        >
          {(props) => (
            <PasswordInput
              {...props}
              autoComplete="new-password"
              required
              value={form.password}
              onChange={update("password")}
            />
          )}
        </Field>
        <Field
          label="Organization name"
          error={fields.organization_name}
          hint="Optional. Defaults to a personal organization."
        >
          {(props) => (
            <Input
              {...props}
              autoComplete="organization"
              value={form.organization_name}
              onChange={update("organization_name")}
            />
          )}
        </Field>
        <Button type="submit" className="h-10 w-full" disabled={register.isPending}>
          {register.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
      <p className="mt-6 border-t border-border pt-5 text-sm text-muted-foreground">
        Already registered?{" "}
        <Link className="font-medium text-accent hover:underline" to="/login">
          Sign in
        </Link>
      </p>
    </AuthLayout>
  );
}
