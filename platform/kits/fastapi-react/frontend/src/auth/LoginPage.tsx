import { Check } from 'lucide-react';
import { useState, type FormEvent, type ReactNode } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';

import { ApiError } from '@/api/client';
import { APP_HIGHLIGHTS, APP_LOGO, APP_NAME, APP_TAGLINE } from '@/app/config';
import { Alert, Button, Field, Form, Input } from '@/components';

import { useAuth } from './AuthContext';

/** The brand panel beside the sign-in form: who the product is for and what it does. */
function BrandPanel() {
  return (
    <section className="auth-brand" aria-hidden>
      <div className="auth-brand-head">
        <img className="brand-logo" src={APP_LOGO} alt="" />
        <span>{APP_NAME}</span>
      </div>
      <div className="auth-brand-body">
        <h2>{APP_TAGLINE}</h2>
        <ul className="auth-highlights">
          {APP_HIGHLIGHTS.map((line) => (
            <li key={line}>
              <span className="auth-check">
                <Check size={14} strokeWidth={2.5} />
              </span>
              {line}
            </li>
          ))}
        </ul>
      </div>
      <p className="auth-brand-foot">
        © {new Date().getFullYear()} {APP_NAME}
      </p>
    </section>
  );
}

export function AuthLayout({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <div className="auth-page">
      <BrandPanel />
      <main className="auth-main">
        <div className="auth-card">
          <div className="auth-head">
            {/* On a phone the brand panel is hidden: the logo and name sit above the title. */}
            <div className="auth-mobile-brand" aria-hidden>
              <img className="brand-logo" src={APP_LOGO} alt="" />
              <span>{APP_NAME}</span>
            </div>
            <h1>{title}</h1>
            <p className="auth-subtitle">{subtitle}</p>
          </div>
          {children}
        </div>
      </main>
    </div>
  );
}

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
      setError(err instanceof ApiError ? err.message : 'Signing in failed. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title="Sign in" subtitle={`Welcome back to ${APP_NAME}.`}>
      <Form onSubmit={submit}>
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Field label="Email" required>
          <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </Field>
        <Field label="Password" required>
          <Input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </Field>
        <Button type="submit" loading={busy} disabled={!email || !password} block>
          Sign in
        </Button>
      </Form>
      <p className="auth-switch">
        New here? <Link to="/sign-up">Create an account</Link>
      </p>
    </AuthLayout>
  );
}
