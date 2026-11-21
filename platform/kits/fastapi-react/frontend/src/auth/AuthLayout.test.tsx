import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import App from '@/App';
import { json, mockApi, renderApp } from '@/test/utils';

import { AuthLayout } from './AuthLayout';
import { AUTH_BRAND } from './brand';
import { authDesign } from './design';
import { MOTIFS } from './illustrations';
import type { AuthDesign } from './types';

const DESIGN: AuthDesign = {
  layout: 'collage',
  motif: 'cafe',
  headline: 'Your café, open before you are.',
  points: [{ title: 'Orders', detail: 'Take orders ahead of the rush' }, { title: 'Loyalty' }],
  modules: ['Orders', 'Menu', 'Loyalty'],
};

describe('the sign-in pages', () => {
  it('show the app’s own headline, value points and illustration in the style’s layout', () => {
    const { container } = render(
      <AuthLayout title="Sign in" subtitle="Welcome back." design={DESIGN}>
        <p>form</p>
      </AuthLayout>,
    );
    const page = container.querySelector('.auth');
    expect(page).toHaveAttribute('data-layout', 'collage');
    expect(page).toHaveAttribute('data-motif', 'cafe');
    expect(screen.getByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByText('Your café, open before you are.')).toBeInTheDocument();
    const points = screen.getByRole('list', { name: /what .* does/i });
    expect(within(points).getAllByRole('listitem')).toHaveLength(2);
    expect(within(points).getByText('Take orders ahead of the rush')).toBeInTheDocument();
    // The collage previews the app with its real module names; decorative, hidden from readers.
    expect(container.querySelector('.auth-preview')).toHaveAttribute('aria-hidden', 'true');
    expect(container.querySelector('.auth-preview')).toHaveTextContent('Menu');
    expect(container.querySelector('svg.ill')).toHaveAttribute('data-motif', 'cafe');
  });

  it('have an illustration for every motif and fall back to the highlights', () => {
    expect(MOTIFS).toEqual(expect.arrayContaining(['finance', 'calendar', 'health', 'cafe', 'events', 'books', 'generic']));
    const design = authDesign({ ...AUTH_BRAND, points: [], modules: [] });
    expect(design.points.length).toBeGreaterThan(0);
    expect(design.modules).toEqual(design.points.map((point) => point.title));
  });

  it('show and hide the password without a second element labelled Password', async () => {
    mockApi({ 'POST /auth/refresh': json({ detail: 'The session has expired; sign in again' }, 401) });
    renderApp(<App />, { route: '/login' });
    const password = await screen.findByLabelText(/password/i);
    expect(password).toHaveAttribute('type', 'password');
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(password).toHaveAttribute('type', 'text');
    await userEvent.click(screen.getByRole('button', { name: 'Hide' }));
    expect(password).toHaveAttribute('type', 'password');
  });

  it('keep the sign-up page at /sign-up with its own form', async () => {
    mockApi({ 'POST /auth/refresh': json({ detail: 'The session has expired; sign in again' }, 401) });
    renderApp(<App />, { route: '/sign-up' });
    expect(await screen.findByRole('heading', { name: 'Create your account' })).toBeInTheDocument();
    expect(screen.getByLabelText(/full name/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create account' })).toBeDisabled();
  });
});
