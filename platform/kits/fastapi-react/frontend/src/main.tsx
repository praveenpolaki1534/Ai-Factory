import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';

import App from './App';
import { applyDensity, applyTheme, storedDensity, storedTheme } from './app/theme';
import { AuthProvider } from './auth/AuthContext';
import { ToastProvider } from './components';
import './styles/fonts';
import './styles/tokens.css';
import './styles/theme.css';
import './styles/base.css';
import './styles/components.css';
import './styles/forms.css';
import './styles/layout.css';
import './styles/signature.css';
import './styles/auth.css';
// The UI style's surfaces (Look and feel page), after the components and layout it restyles.
import './styles/style.css';

applyTheme(storedTheme());
applyDensity(storedDensity());

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, retry: 1, refetchOnWindowFocus: false } },
});

createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <ToastProvider>
          <AuthProvider>
            <App />
          </AuthProvider>
        </ToastProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
