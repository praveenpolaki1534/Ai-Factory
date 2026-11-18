import { features, navFor } from './features';

describe('the feature registry', () => {
  it('picks up every feature folder by itself', () => {
    expect(features.map((f) => f.key)).toEqual(expect.arrayContaining(['admin-users', 'dashboard', 'profile']));
  });

  it('shows each role only its own entries, in order', () => {
    const admin = navFor('admin').map((item) => item.label);
    expect(admin[0]).toBe('Dashboard');
    expect(admin).toContain('Users');
    expect(navFor('someone-else').map((item) => item.label)).not.toContain('Users');
  });
});
