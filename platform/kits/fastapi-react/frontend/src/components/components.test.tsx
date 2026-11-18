import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { Button, DataTable, Field, Input, Pagination } from '.';

describe('the design system', () => {
  it('disables a button while it is busy', () => {
    render(<Button loading>Save</Button>);
    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
  });

  it('links a field to its label and its error', () => {
    render(
      <Field label="Email" error="Enter an email address">
        <Input />
      </Field>,
    );
    const input = screen.getByLabelText('Email');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAccessibleDescription('Enter an email address');
  });

  it('shows an empty state instead of an empty table', () => {
    render(<DataTable columns={[{ key: 'name', header: 'Name' }]} rows={[]} rowKey={() => 'x'} />);
    expect(screen.getByText('Nothing here yet')).toBeInTheDocument();
  });

  it('pages through results', async () => {
    const pages: number[] = [];
    render(<Pagination page={1} size={20} total={45} onChange={(p) => pages.push(p)} />);
    expect(screen.getByText('Page 1 of 3')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(pages).toEqual([2]);
  });
});
