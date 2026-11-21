import { useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';

import { ApiError } from '@/api/client';
import { APP_NAME } from '@/app/config';
import { Alert, Button, Field, Form, Input, PasswordInput } from '@/components';

import { useAuth } from './AuthContext';
import { AuthLayout } from './AuthLayout';

const MIN_PASSWORD = 8;

export function RegisterPage() {
  const { user, register } = useAuth();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to="/" replace />;
  const short = password.length > 0 && password.length < MIN_PASSWORD;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await register(fullName, email, password);
      navigate('/', { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Creating the account failed. Check the connection and try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title="Create your account" subtitle={`Join ${APP_NAME} in a minute.`}>
      <Form onSubmit={submit} aria-busy={busy || undefined}>
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Field label="Full name" required>
          <Input controlSize="lg" autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
        </Field>
        <Field label="Email" required>
          <Input
            controlSize="lg"
            type="email"
            autoComplete="email"
            inputMode="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </Field>
        <Field
          label="Password"
          required
          hint={`At least ${MIN_PASSWORD} characters.`}
          error={short ? `Use at least ${MIN_PASSWORD} characters.` : null}
        >
          <PasswordInput
            controlSize="lg"
            showStrength
            minLength={MIN_PASSWORD}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </Field>
        <Button
          type="submit"
          size="lg"
          loading={busy}
          disabled={!fullName || !email || password.length < MIN_PASSWORD}
          block
        >
          Create account
        </Button>
      </Form>
      <p className="auth-switch">
        Already have an account? <Link to="/login">Sign in</Link>
      </p>
    </AuthLayout>
  );
}
