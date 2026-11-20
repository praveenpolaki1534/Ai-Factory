import { useEffect, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/api/client';
import { roleLabel } from '@/app/config';
import { useAuth } from '@/auth/AuthContext';
import { Badge, Button, Card, CardBody, CardHeader, Field, Form, FormActions, FormGrid, Input, PageHeader, useToast } from '@/components';

export function ProfilePage() {
  const { user, refresh } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(user?.full_name ?? '');
  const [savingName, setSavingName] = useState(false);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [savingPassword, setSavingPassword] = useState(false);

  useEffect(() => setName(user?.full_name ?? ''), [user?.full_name]);
  if (!user) return null;

  async function saveName(event: FormEvent) {
    event.preventDefault();
    setSavingName(true);
    try {
      await api.patch('/auth/me', { full_name: name });
      await refresh();
      toast.success('Your name was saved.');
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : 'Saving failed.');
    } finally {
      setSavingName(false);
    }
  }

  async function changePassword(event: FormEvent) {
    event.preventDefault();
    setSavingPassword(true);
    setPasswordError(null);
    try {
      await api.post('/auth/change-password', { current_password: current, new_password: next });
      setCurrent('');
      setNext('');
      toast.success('Your password was changed.');
    } catch (err) {
      setPasswordError(err instanceof ApiError ? err.message : 'Changing the password failed.');
    } finally {
      setSavingPassword(false);
    }
  }

  return (
    <>
      <PageHeader title="Profile" description="Your account and how you sign in." />
      <div className="stack">
        <Card>
          <CardHeader
            title="Your details"
            description="Your name is shown to the people you work with."
            actions={<Badge tone="info">{roleLabel(user.role)}</Badge>}
          />
          <CardBody>
            <Form onSubmit={saveName}>
              <FormGrid columns={2}>
                <Field label="Email" hint="Ask an administrator to change it.">
                  <Input value={user.email} disabled readOnly />
                </Field>
                <Field label="Full name" required>
                  <Input autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} required />
                </Field>
              </FormGrid>
              <FormActions>
                <Button type="submit" loading={savingName} disabled={!name.trim() || name === user.full_name}>
                  Save details
                </Button>
              </FormActions>
            </Form>
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Password" description="Use a password you do not use anywhere else." />
          <CardBody>
            <Form onSubmit={changePassword}>
              <FormGrid columns={2}>
                <Field label="Current password" required error={passwordError}>
                  <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
                </Field>
                <Field label="New password" required hint="At least 8 characters.">
                  <Input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
                </Field>
              </FormGrid>
              <FormActions>
                <Button type="submit" loading={savingPassword} disabled={!current || next.length < 8}>
                  Change password
                </Button>
              </FormActions>
            </Form>
          </CardBody>
        </Card>
      </div>
    </>
  );
}
