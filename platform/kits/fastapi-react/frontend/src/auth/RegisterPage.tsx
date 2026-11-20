import { useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';

import { ApiError } from '@/api/client';
import { APP_NAME } from '@/app/config';
import { Alert, Button, Field, Form, Input } from '@/components';

import { useAuth } from './AuthContext';
import { AuthLayout } from './LoginPage';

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
      setError(err instanceof ApiError ? err.message : 'Creating the account failed. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title="Create your account" subtitle={`Join ${APP_NAME}.`}>
      <Form onSubmit={submit}>
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Field label="Full name" required>
          <Input autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
        </Field>
        <Field label="Email" required>
          <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </Field>
        <Field
          label="Password"
          required
          hint={`At least ${MIN_PASSWORD} characters.`}
          error={short ? `Use at least ${MIN_PASSWORD} characters.` : null}
        >
          <Input
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </Field>
        <Button
          type="submit"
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
