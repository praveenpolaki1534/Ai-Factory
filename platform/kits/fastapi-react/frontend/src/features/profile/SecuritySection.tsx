import { LogOut, Monitor, ShieldCheck, Smartphone } from 'lucide-react';
import { useState, type FormEvent } from 'react';

import { ApiError } from '@/api/client';
import { roleLabel } from '@/app/config';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Field,
  Form,
  FormActions,
  FormGrid,
  PasswordInput,
  SkeletonText,
  useFormat,
  useToast,
} from '@/components';
import { describeAgent, useChangePassword, useRevokeOtherSessions, useRevokeSession, useSessions, type Account, type Session } from './api';

const MIN_PASSWORD = 8;

function PasswordCard() {
  const toast = useToast();
  const change = useChangePassword();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [tried, setTried] = useState(false);
  const mismatch = tried && again !== next ? 'The two new passwords are different.' : null;
  const tooShort = tried && next.length < MIN_PASSWORD ? `Use at least ${MIN_PASSWORD} characters.` : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    setError(null);
    if (!current || next.length < MIN_PASSWORD || next !== again) return;
    try {
      await change.mutateAsync({ current_password: current, new_password: next });
      setCurrent('');
      setNext('');
      setAgain('');
      setTried(false);
      toast.success('Your password was changed. Your other sessions were signed out.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Changing the password failed.');
    }
  }

  return (
    <Card>
      <CardHeader title="Password" description="Changing it signs you out everywhere else." />
      <CardBody>
        <Form onSubmit={submit} aria-label="Change password">
          <FormGrid columns={2}>
            <Field label="Current password" required error={error}>
              <PasswordInput autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
            </Field>
          </FormGrid>
          <FormGrid columns={2}>
            <Field label="New password" required error={tooShort}>
              <PasswordInput autoComplete="new-password" showStrength minLength={MIN_PASSWORD} value={next} onChange={(e) => setNext(e.target.value)} />
            </Field>
            <Field label="Repeat the new password" required error={mismatch}>
              <PasswordInput autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
            </Field>
          </FormGrid>
          <FormActions>
            <Button type="submit" loading={change.isPending} disabled={!current || !next || !again}>
              Change password
            </Button>
          </FormActions>
        </Form>
      </CardBody>
    </Card>
  );
}

function SessionRow({ session, onEnd, busy }: { session: Session; onEnd: () => void; busy: boolean }) {
  const { formatRelative, formatDateTime } = useFormat();
  const agent = describeAgent(session.user_agent);
  const Icon = agent.mobile ? Smartphone : Monitor;
  return (
    <li className="session">
      <span className="session-icon">
        <Icon size={20} aria-hidden />
      </span>
      <div className="session-text">
        <p className="session-name">
          {agent.name}
          {session.current ? (
            <Badge tone="success" size="sm" dot>
              This browser
            </Badge>
          ) : null}
        </p>
        <p className="session-meta">
          {[session.ip_address, `active ${formatRelative(session.last_active_at)}`].filter(Boolean).join(' · ')}
        </p>
        <p className="session-meta" title={formatDateTime(session.started_at)}>
          Signed in {formatDateTime(session.started_at, { dateStyle: 'medium', timeStyle: 'short' })}
        </p>
      </div>
      {!session.current ? (
        <Button size="sm" variant="secondary" icon={LogOut} onClick={onEnd} loading={busy}>
          Sign out
        </Button>
      ) : null}
    </li>
  );
}

function SessionsCard() {
  const toast = useToast();
  const sessions = useSessions();
  const revoke = useRevokeSession();
  const revokeOthers = useRevokeOtherSessions();
  const [confirmAll, setConfirmAll] = useState(false);
  const [ending, setEnding] = useState<string | null>(null);
  const others = (sessions.data ?? []).filter((session) => !session.current).length;

  async function end(session: Session) {
    setEnding(session.id);
    try {
      await revoke.mutateAsync(session.id);
      toast.success(`${describeAgent(session.user_agent).name} was signed out.`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : 'Signing out that session failed.');
    } finally {
      setEnding(null);
    }
  }

  return (
    <Card>
      <CardHeader
        title="Where you are signed in"
        description="Browsers and devices with an open session. Sign out any you do not recognise."
        actions={
          others > 0 ? (
            <Button size="sm" variant="secondary" icon={LogOut} onClick={() => setConfirmAll(true)}>
              Sign out everywhere else
            </Button>
          ) : null
        }
      />
      {sessions.isLoading ? (
        <CardBody>
          <SkeletonText lines={3} />
        </CardBody>
      ) : sessions.isError ? (
        <ErrorState message={(sessions.error as Error).message} onRetry={() => sessions.refetch()} />
      ) : sessions.data && sessions.data.length > 0 ? (
        <ul className="session-list" aria-label="Sessions">
          {sessions.data.map((session) => (
            <SessionRow key={session.id} session={session} busy={ending === session.id} onEnd={() => end(session)} />
          ))}
        </ul>
      ) : (
        <EmptyState size="sm" icon={ShieldCheck} title="No other sessions" description="You are signed in on this browser only." />
      )}
      <ConfirmDialog
        open={confirmAll}
        title="Sign out everywhere else?"
        message={`Every other browser and device (${others}) is signed out; this one stays signed in. Open pages there stop working within minutes.`}
        confirmLabel="Sign out everywhere else"
        danger
        busy={revokeOthers.isPending}
        onCancel={() => setConfirmAll(false)}
        onConfirm={async () => {
          try {
            const result = await revokeOthers.mutateAsync();
            toast.success(result.revoked === 1 ? 'One other session was signed out.' : `${result.revoked} other sessions were signed out.`);
          } catch (err) {
            toast.error(err instanceof ApiError ? err.message : 'Signing out the other sessions failed.');
          } finally {
            setConfirmAll(false);
          }
        }}
      />
    </Card>
  );
}

/** Security: the password, the open sessions and the account's facts. */
export function SecuritySection({ account }: { account: Account }) {
  const { formatDateTime } = useFormat();
  return (
    <div className="stack">
      <PasswordCard />
      <SessionsCard />
      <Card>
        <CardHeader title="Account" />
        <CardBody>
          <dl className="account-facts">
            <div>
              <dt>Email</dt>
              <dd>{account.email}</dd>
            </div>
            <div>
              <dt>Role</dt>
              <dd>{roleLabel(account.role)}</dd>
            </div>
            <div>
              <dt>Member since</dt>
              <dd>{formatDateTime(account.created_at, { dateStyle: 'long' })}</dd>
            </div>
            <div>
              <dt>Last sign-in</dt>
              <dd>{account.last_login_at ? formatDateTime(account.last_login_at) : '—'}</dd>
            </div>
          </dl>
          <Alert tone="info">To change your email or role, ask an administrator.</Alert>
        </CardBody>
      </Card>
    </div>
  );
}
