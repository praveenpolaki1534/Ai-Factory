import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import App from '@/App';
import { ADMIN_USER, json, mockApi, renderApp } from '@/test/utils';

// The page loads on first use (lazyPage): the first look waits for it.
const PAGE = { timeout: 15_000 };

const ACCOUNT = {
  id: ADMIN_USER.id,
  email: ADMIN_USER.email,
  role: 'admin',
  created_at: '2026-01-05T10:00:00Z',
  last_login_at: '2026-11-20T09:30:00Z',
  full_name: 'Ada Lovelace',
  display_name: null,
  job_title: null,
  phone: null,
  avatar_url: null,
  timezone: null,
  locale: null,
  date_format: null,
  number_format: null,
  theme: 'light',
  density: 'comfortable',
  notifications: [
    { key: 'security', label: 'Security alerts', description: 'A sign-in from a new browser.', enabled: true },
    { key: 'digest', label: 'Weekly summary', description: 'One email a week.', enabled: false },
  ],
};

describe('the account area', { timeout: 30_000 }, () => {
  it('saves the profile with only the fields that changed', async () => {
    const sent: unknown[] = [];
    mockApi({
      'GET /auth/me': ADMIN_USER,
      'GET /account': ACCOUNT,
      'PATCH /account/profile': (body: unknown) => {
        sent.push(body);
        return { ...ACCOUNT, ...(body as object) };
      },
    });
    renderApp(<App />, { route: '/profile', token: 'token' });
    expect(await screen.findByRole('heading', { level: 1, name: 'Your account' }, PAGE)).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Profile' })).toHaveAttribute('aria-selected', 'true');
    const save = screen.getByRole('button', { name: 'Save profile' });
    expect(save).toBeDisabled();

    await userEvent.type(screen.getByLabelText(/Job title/), 'Analyst');
    await userEvent.type(screen.getByLabelText(/Phone/), '98765');
    await userEvent.click(save);
    // The phone is checked before anything is sent.
    expect(await screen.findByText(/with its country code/)).toBeInTheDocument();
    expect(sent).toEqual([]);

    await userEvent.clear(screen.getByLabelText(/Phone/));
    await userEvent.type(screen.getByLabelText(/Phone/), '+91 98765 43210');
    await userEvent.click(screen.getByRole('combobox', { name: 'Date format' }));
    await userEvent.click(screen.getByRole('option', { name: /dd\/mm\/yyyy/ }));
    await userEvent.click(save);
    expect(await screen.findByText('Your profile was saved.')).toBeInTheDocument();
    expect(sent).toEqual([{ job_title: 'Analyst', phone: '+91 98765 43210', date_format: 'dd/mm/yyyy' }]);
  });

  it('changes the theme and email notifications at once', async () => {
    const sent: unknown[] = [];
    mockApi({
      'GET /auth/me': ADMIN_USER,
      'GET /account': ACCOUNT,
      'PATCH /account/preferences': (body: unknown) => {
        sent.push(body);
        const changes = body as { theme?: string };
        return { ...ACCOUNT, ...(changes.theme ? { theme: changes.theme } : {}) };
      },
    });
    renderApp(<App />, { route: '/profile/preferences', token: 'token' });
    await userEvent.click(await screen.findByRole('radio', { name: 'Dark' }, PAGE));
    expect(await screen.findByText('The theme was changed.')).toBeInTheDocument();
    expect(document.documentElement.dataset.theme).toBe('dark');
    await userEvent.click(screen.getByRole('switch', { name: /Weekly summary/ }));
    expect(sent).toEqual([{ theme: 'dark' }, { notifications: { digest: true } }]);
  });

  it('lists the sessions and signs out another one', async () => {
    const ended: string[] = [];
    mockApi({
      'GET /auth/me': ADMIN_USER,
      'GET /account': ACCOUNT,
      'GET /auth/sessions': [
        {
          id: 'mine',
          started_at: '2026-11-20T09:30:00Z',
          last_active_at: '2026-11-21T08:00:00Z',
          expires_at: '2026-12-04T08:00:00Z',
          ip_address: '10.0.0.4',
          user_agent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36',
          current: true,
        },
        {
          id: 'phone',
          started_at: '2026-11-18T19:00:00Z',
          last_active_at: '2026-11-19T07:00:00Z',
          expires_at: '2026-12-03T07:00:00Z',
          ip_address: '10.0.0.9',
          user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Mobile Safari/604.1',
          current: false,
        },
      ],
      'DELETE /auth/sessions/phone': () => {
        ended.push('phone');
        return json(null, 204);
      },
    });
    renderApp(<App />, { route: '/profile/security', token: 'token' });
    const list = await screen.findByRole('list', { name: 'Sessions' }, PAGE);
    expect(within(list).getByText('Chrome on Windows')).toBeInTheDocument();
    expect(within(list).getByText('This browser')).toBeInTheDocument();
    expect(within(list).getByText('Safari on iPhone')).toBeInTheDocument();
    await userEvent.click(within(list).getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByText('Safari on iPhone was signed out.')).toBeInTheDocument();
    expect(ended).toEqual(['phone']);
  });

  it('shows the recent activity in sentences', async () => {
    mockApi({
      'GET /auth/me': ADMIN_USER,
      'GET /account': ACCOUNT,
      'GET /account/activity': {
        items: [
          {
            id: '2',
            action: 'users.role_changed',
            created_at: '2026-11-21T08:00:00Z',
            ip_address: null,
            user_agent: null,
            detail: { role: 'accountant' },
            actor: { id: '9', full_name: 'Grace Hopper' },
          },
          {
            id: '1',
            action: 'auth.sign_in_failed',
            created_at: '2026-11-20T08:00:00Z',
            ip_address: '10.0.0.9',
            user_agent: 'Mozilla/5.0 (X11; Linux x86_64) Firefox/133.0',
            detail: {},
            actor: null,
          },
        ],
        total: 2,
        limit: 20,
        offset: 0,
      },
    });
    renderApp(<App />, { route: '/profile/activity', token: 'token' });
    expect(await screen.findByText('Grace Hopper changed your role to Accountant', {}, PAGE)).toBeInTheDocument();
    expect(screen.getByText('A sign-in with a wrong password was refused')).toBeInTheDocument();
    expect(screen.getByText('Firefox on Linux · 10.0.0.9')).toBeInTheDocument();
  });
});
