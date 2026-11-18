import { CalendarDays, Clock, ShieldCheck, Sparkles } from 'lucide-react';

import { APP_NAME, roleLabel } from '@/app/config';
import { useAuth } from '@/auth/AuthContext';
import { Card, CardBody, CardHeader, PageHeader, StatCard } from '@/components';

function date(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleDateString(undefined, { dateStyle: 'medium' }) : '—';
}

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
}

/** The home page. Features add their own summaries here as the application grows. */
export function DashboardPage() {
  const { user } = useAuth();
  const first = user?.full_name.split(' ')[0] ?? '';
  return (
    <>
      <PageHeader title={`${greeting()}, ${first}`} description={`Here is what is happening in ${APP_NAME}.`} />
      <div className="grid grid-stats">
        <StatCard label="Your role" value={user ? roleLabel(user.role) : '—'} icon={ShieldCheck} tone="primary" />
        <StatCard label="Member since" value={date(user?.created_at)} icon={CalendarDays} tone="info" />
        <StatCard label="Last sign-in" value={date(user?.last_login_at)} icon={Clock} tone="success" />
      </div>
      <Card>
        <CardHeader title="Getting started" description="Everything you can do is in the menu on the left." />
        <CardBody>
          <p className="muted">
            <Sparkles size={16} aria-hidden /> New sections appear in the menu as they become available to your role.
          </p>
        </CardBody>
      </Card>
    </>
  );
}
