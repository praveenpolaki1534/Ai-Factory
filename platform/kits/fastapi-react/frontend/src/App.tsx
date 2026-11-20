import { FileQuestion } from 'lucide-react';
import { Route, Routes } from 'react-router-dom';

import { features } from '@/app/features';
import { LoginPage } from '@/auth/LoginPage';
import { RegisterPage } from '@/auth/RegisterPage';
import { RequireAuth } from '@/auth/RequireAuth';
import { EmptyState, LinkButton } from '@/components';
import { AppShell } from '@/layout/AppShell';

function NotFound() {
  return (
    <EmptyState
      icon={FileQuestion}
      title="Page not found"
      description="The page you opened does not exist."
      action={<LinkButton to="/">Go to the dashboard</LinkButton>}
    />
  );
}

/**
 * The routes: sign-in pages, then every feature's screens inside the signed-in layout. Features
 * register themselves (src/app/features.ts): adding a screen never means editing this file.
 * The kit's own pages are /login and /sign-up; every other path, /register included, is free for
 * the application's screens (these routes match first).
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/sign-up" element={<RegisterPage />} />
      <Route
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        {features.flatMap((feature) =>
          feature.routes.map((route) => (
            <Route
              key={`${feature.key}:${route.path}`}
              path={route.path}
              element={route.roles ? <RequireAuth roles={route.roles}>{route.element}</RequireAuth> : route.element}
            />
          )),
        )}
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
