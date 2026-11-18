import { ShieldAlert } from 'lucide-react';
import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';

import { EmptyState, Spinner } from '@/components';

import { useAuth } from './AuthContext';

/** Shows its children to a signed-in user (with one of `roles`, when given); otherwise the
 * sign-in page, or a "no access" message. */
export function RequireAuth({ children, roles }: { children: ReactNode; roles?: readonly string[] }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return (
      <div className="page-loading">
        <Spinner size={28} />
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  if (roles && !roles.includes(user.role)) {
    return (
      <EmptyState
        icon={ShieldAlert}
        title="No access"
        description="Your role does not give access to this page. Ask an administrator if you need it."
      />
    );
  }
  return <>{children}</>;
}
