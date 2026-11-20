import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';

import { ToastProvider } from '@/components';
import '@/styles/fonts';
import '@/styles/tokens.css';
import '@/styles/theme.css';
import '@/styles/base.css';
import '@/styles/components.css';
import '@/styles/forms.css';
import '@/styles/layout.css';
import '@/styles/style.css';
import './gallery.css';

import { StyleGallery } from './StyleGallery';

const params = new URLSearchParams(window.location.search);
document.documentElement.dataset.theme = params.get('mode') === 'dark' ? 'dark' : 'light';

createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <ToastProvider>
        <StyleGallery dialogOpen={params.get('dialog') === 'open'} />
      </ToastProvider>
    </MemoryRouter>
  </StrictMode>,
);
