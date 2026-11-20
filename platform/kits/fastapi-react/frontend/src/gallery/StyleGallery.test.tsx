import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

import { ToastProvider } from '@/components';

import { StyleGallery } from './StyleGallery';

function renderGallery(dialogOpen = false) {
  return render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <ToastProvider>
        <StyleGallery dialogOpen={dialogOpen} />
      </ToastProvider>
    </MemoryRouter>,
  );
}

describe('the style gallery', () => {
  it('draws a form, a list and the feedback states with the design system', () => {
    renderGallery();
    expect(screen.getByRole('heading', { level: 1, name: 'Invoices' })).toBeInTheDocument();
    expect(screen.getAllByLabelText(/Buyer name/)[0]).toHaveClass('input');
    expect(screen.getByRole('table', { name: 'Invoices' })).toBeInTheDocument();
    expect(screen.getByRole('radiogroup', { name: 'Supply type' })).toBeInTheDocument();
    expect(screen.getByText('No invoices yet')).toBeInTheDocument();
  });

  it('opens the form in a dialog', async () => {
    renderGallery();
    await userEvent.click(screen.getAllByRole('button', { name: 'New invoice' })[0]);
    const dialog = screen.getByRole('dialog', { name: 'New invoice' });
    expect(within(dialog).getByLabelText(/Buyer name/)).toHaveFocus();
  });
});
