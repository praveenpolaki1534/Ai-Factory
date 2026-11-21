import { useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';

import { ApiError } from '@/api/client';
import { APP_NAME } from '@/app/config';
import { Alert, Button, Field, Form, Input } from '@/components';

import { useAuth } from './AuthContext';
import { AuthLayout } from './AuthLayout';
import { PasswordInput } from './PasswordInput';

// The frame is shared with the sign-up page; importing it from here keeps older code working.
export { AuthLayout } from './AuthLayout';

/**
 * Sign in. The session lasts (the refresh cookie) until the person signs out, so there is no
 * "Remember me"; the kit sends no email, so there is no password reset link either: add both
 * with the features that make them real.
 */
export function LoginPage() {
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? '/';
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={from} replace />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Signing in failed. Check the connection and try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title="Sign in" subtitle={`Welcome back to ${APP_NAME}.`}>
      <Form onSubmit={submit} aria-busy={busy || undefined}>
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Field label="Email" required>
          <Input
            type="email"
            controlSize="lg"
            autoComplete="email"
            inputMode="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </Field>
        <Field label="Password" required>
          <PasswordInput controlSize="lg" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </Field>
        <Button type="submit" size="lg" loading={busy} disabled={!email || !password} block>
          Sign in
        </Button>
      </Form>
      <p className="auth-switch">
        New to {APP_NAME}? <Link to="/sign-up">Create an account</Link>
      </p>
    </AuthLayout>
  );
}
