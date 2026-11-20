import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import App from '@/App';
import { ADMIN_USER, json, mockApi, renderApp } from '@/test/utils';

describe('signing in', () => {
  it('opens the dashboard after a successful sign-in', async () => {
    mockApi({ 'POST /auth/login': { access_token: 'token', token_type: 'bearer', user: ADMIN_USER } });
    renderApp(<App />, { route: '/login' });
    await userEvent.type(screen.getByLabelText(/email/i), 'ada@example.com');
    await userEvent.type(screen.getByLabelText(/password/i), 'Correct-Horse-9');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('heading', { level: 1, name: /Ada/ })).toBeInTheDocument();
  });

  it('shows why a sign-in failed', async () => {
    mockApi({ 'POST /auth/login': json({ detail: 'Wrong email or password' }, 401) });
    renderApp(<App />, { route: '/login' });
    await userEvent.type(screen.getByLabelText(/email/i), 'ada@example.com');
    await userEvent.type(screen.getByLabelText(/password/i), 'nope');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong email or password');
  });

  it('links to the sign-up page at /sign-up', async () => {
    mockApi({ 'POST /auth/refresh': json({ detail: 'The session has expired; sign in again' }, 401) });
    renderApp(<App />, { route: '/login' });
    await userEvent.click(await screen.findByRole('link', { name: 'Create an account' }));
    expect(await screen.findByRole('heading', { name: 'Create your account' })).toBeInTheDocument();
  });

  it('sends a signed-out person to the sign-in page', async () => {
    mockApi({ 'POST /auth/refresh': json({ detail: 'The session has expired; sign in again' }, 401) });
    renderApp(<App />, { route: '/admin/users' });
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('restores the session from the refresh cookie after a reload', async () => {
    mockApi({
      'POST /auth/refresh': { access_token: 'token', token_type: 'bearer', expires_in: 900, user: ADMIN_USER },
    });
    renderApp(<App />, { route: '/' });
    expect(await screen.findByRole('heading', { level: 1, name: /Ada/ })).toBeInTheDocument();
  });

  it('signs out on the server too', async () => {
    const fetchMock = mockApi({
      'POST /auth/refresh': { access_token: 'token', token_type: 'bearer', expires_in: 900, user: ADMIN_USER },
      'POST /auth/logout': json(null, 204),
    });
    renderApp(<App />, { route: '/' });
    await screen.findByRole('heading', { level: 1, name: /Ada/ });
    await userEvent.click(screen.getByRole('button', { name: /Ada Lovelace/ }));
    await userEvent.click(screen.getByRole('menuitem', { name: /sign out/i }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/auth/logout'))).toBe(true);
  });
});
