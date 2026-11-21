import type { LucideIcon } from 'lucide-react';
import { History, Image, KeyRound, LogIn, LogOut, Settings2, ShieldAlert, ShieldCheck, UserCog, UserPen, UserPlus } from 'lucide-react';
import { useState } from 'react';

import { roleLabel } from '@/app/config';
import { Card, CardHeader, EmptyState, ErrorState, Pagination, SkeletonText, useFormat } from '@/components';
import { describeAgent, useActivity, type ActivityEvent } from './api';

const SIZE = 20;

const FIELD_NAMES: Record<string, string> = {
  full_name: 'full name',
  display_name: 'display name',
  job_title: 'job title',
  phone: 'phone',
  timezone: 'time zone',
  locale: 'language',
  date_format: 'date format',
  number_format: 'number format',
  theme: 'theme',
  density: 'density',
};

function fields(detail: Record<string, unknown>): string {
  const list = Array.isArray(detail.fields) ? (detail.fields as string[]) : [];
  const names = [...new Set(list.map((field) => (field.startsWith('notifications.') ? 'email notifications' : (FIELD_NAMES[field] ?? field))))];
  return names.length ? names.join(', ') : 'details';
}

/** What happened, in a sentence, with an icon; unknown actions are shown by their name. */
export function describeEvent(event: ActivityEvent): { icon: LucideIcon; text: string; warning?: boolean } {
  const who = event.actor ? event.actor.full_name : null;
  const ended = Number(event.detail.sessions_ended ?? 0);
  switch (event.action) {
    case 'auth.signed_in':
      return { icon: LogIn, text: 'You signed in' };
    case 'auth.sign_in_failed':
      return { icon: ShieldAlert, text: 'A sign-in with a wrong password was refused', warning: true };
    case 'auth.signed_up':
      return { icon: UserPlus, text: 'You created your account' };
    case 'auth.signed_out':
      return { icon: LogOut, text: 'You signed out' };
    case 'auth.password_changed':
      return { icon: KeyRound, text: ended ? `You changed your password; ${ended} other session${ended === 1 ? ' was' : 's were'} signed out` : 'You changed your password' };
    case 'auth.sessions_revoked':
      return { icon: ShieldCheck, text: `You signed out everywhere else (${ended} session${ended === 1 ? '' : 's'})` };
    case 'auth.session_revoked':
      return { icon: ShieldCheck, text: 'You signed out another session' };
    case 'account.profile_updated':
      return { icon: UserPen, text: `You changed your ${fields(event.detail)}` };
    case 'account.preferences_updated':
      return { icon: Settings2, text: `You changed your ${fields(event.detail)}` };
    case 'account.avatar_changed':
      return { icon: Image, text: 'You changed your photo' };
    case 'account.avatar_removed':
      return { icon: Image, text: 'You removed your photo' };
    case 'users.role_changed':
      return { icon: UserCog, text: `${who ?? 'An administrator'} changed your role to ${roleLabel(String(event.detail.role ?? ''))}`, warning: true };
    case 'users.deactivated':
      return { icon: UserCog, text: `${who ?? 'An administrator'} deactivated your account`, warning: true };
    case 'users.reactivated':
      return { icon: UserCog, text: `${who ?? 'An administrator'} reactivated your account` };
    default:
      return { icon: History, text: event.action };
  }
}

/** Activity: the account's recent sign-ins and changes, newest first. */
export function ActivitySection() {
  const [page, setPage] = useState(1);
  const activity = useActivity(page, SIZE);
  const { formatDateTime, formatRelative } = useFormat();
  return (
    <Card>
      <CardHeader title="Recent activity" description="Sign-ins and changes to your account. Something you do not recognise? Change your password." />
      {activity.isLoading ? (
        <div className="activity-loading">
          <SkeletonText lines={5} />
        </div>
      ) : activity.isError ? (
        <ErrorState message={(activity.error as Error).message} onRetry={() => activity.refetch()} />
      ) : activity.data && activity.data.items.length > 0 ? (
        <>
          <ol className="activity-list" aria-label="Activity">
            {activity.data.items.map((event) => {
              const { icon: Icon, text, warning } = describeEvent(event);
              const where = [event.user_agent ? describeAgent(event.user_agent).name : null, event.ip_address].filter(Boolean).join(' · ');
              return (
                <li key={event.id} className={warning ? 'activity-item activity-warning' : 'activity-item'}>
                  <span className="activity-icon">
                    <Icon size={16} aria-hidden />
                  </span>
                  <div className="activity-text">
                    <p>{text}</p>
                    {where ? <p className="activity-meta">{where}</p> : null}
                  </div>
                  <time className="activity-time" dateTime={event.created_at} title={formatDateTime(event.created_at)}>
                    {formatRelative(event.created_at)}
                  </time>
                </li>
              );
            })}
          </ol>
          <Pagination page={page} size={SIZE} total={activity.data.total} onChange={setPage} />
        </>
      ) : (
        <EmptyState size="sm" icon={History} title="No activity yet" description="Sign-ins and changes to your account will be listed here." />
      )}
    </Card>
  );
}
