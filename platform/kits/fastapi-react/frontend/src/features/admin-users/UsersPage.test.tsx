import { screen } from '@testing-library/react';

import App from '@/App';
import { ADMIN_USER, mockApi, renderApp } from '@/test/utils';

const MEMBER = { ...ADMIN_USER, id: '00000000-0000-4000-8000-000000000002', email: 'grace@example.com', full_name: 'Grace Hopper', role: 'member' };

describe('user administration', () => {
  it('lists the users for an administrator', async () => {
    mockApi({
      'GET /auth/me': ADMIN_USER,
      'GET /users': { items: [ADMIN_USER, MEMBER], total: 2, page: 1, size: 20 },
    });
    renderApp(<App />, { route: '/admin/users', token: 'token' });
    expect(await screen.findByText('Grace Hopper')).toBeInTheDocument();
    expect(screen.getByText('grace@example.com')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /users/i })).toHaveClass('nav-link-active');
  });

  it('keeps other roles out', async () => {
    mockApi({ 'GET /auth/me': MEMBER });
    renderApp(<App />, { route: '/admin/users', token: 'token' });
    expect(await screen.findByText('No access')).toBeInTheDocument();
  });
});
