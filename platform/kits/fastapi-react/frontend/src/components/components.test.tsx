import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Pencil } from 'lucide-react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';

import {
  Button,
  Checkbox,
  DataTable,
  Field,
  FormGrid,
  IconButton,
  Input,
  Menu,
  MenuItem,
  Modal,
  Pagination,
  RadioGroup,
  Select,
  Switch,
  Tabs,
  Tooltip,
} from '.';

describe('the design system', () => {
  it('disables a button while it is busy, keeping its name', () => {
    render(<Button loading>Save</Button>);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('sizes buttons and inputs with the shared control heights', () => {
    render(
      <>
        <Button size="sm">Small</Button>
        <Button size="lg">Large</Button>
        <Input aria-label="Dense" controlSize="sm" />
      </>,
    );
    expect(screen.getByRole('button', { name: 'Small' })).toHaveClass('btn', 'btn-sm');
    expect(screen.getByRole('button', { name: 'Large' })).toHaveClass('btn-lg');
    expect(screen.getByRole('textbox', { name: 'Dense' })).toHaveClass('input', 'input-sm');
  });

  it('names an icon button by its label', () => {
    render(<IconButton icon={Pencil} label="Edit invoice" />);
    expect(screen.getByRole('button', { name: 'Edit invoice' })).toBeInTheDocument();
  });

  it('links a field to its label and its error', () => {
    render(
      <Field label="Email" error="Enter an email address" required>
        <Input />
      </Field>,
    );
    const input = screen.getByLabelText(/Email/);
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-required', 'true');
    expect(input).toHaveAccessibleDescription('Enter an email address');
  });

  it('links a select to its label and a hint', () => {
    render(
      <Field label="State" hint="Where the buyer is registered.">
        <Select defaultValue="KA">
          <option value="KA">Karnataka</option>
          <option value="MH">Maharashtra</option>
        </Select>
      </Field>,
    );
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveAccessibleDescription('Where the buyer is registered.');
  });

  it('lays fields out on a grid, with spans', () => {
    const { container } = render(
      <FormGrid columns={3}>
        <Field label="Buyer name">
          <Input />
        </Field>
        <Field label="Address" span="full">
          <Input />
        </Field>
      </FormGrid>,
    );
    expect(container.firstElementChild).toHaveClass('form-grid', 'form-grid-3');
    expect(screen.getByLabelText('Address').closest('.field')).toHaveClass('field-span-full');
  });

  it('toggles a checkbox and a switch by their labels', async () => {
    render(
      <>
        <Checkbox label="Send a copy by email" />
        <Switch label="Round totals" />
      </>,
    );
    await userEvent.click(screen.getByText('Send a copy by email'));
    expect(screen.getByRole('checkbox', { name: 'Send a copy by email' })).toBeChecked();
    await userEvent.click(screen.getByRole('switch', { name: 'Round totals' }));
    expect(screen.getByRole('switch', { name: 'Round totals' })).toBeChecked();
  });

  it('picks one option of a radio group', async () => {
    function Supply() {
      const [value, setValue] = useState('intra');
      return (
        <RadioGroup
          label="Supply type"
          value={value}
          onChange={setValue}
          options={[
            { value: 'intra', label: 'Within the state' },
            { value: 'inter', label: 'Between states' },
          ]}
        />
      );
    }
    render(<Supply />);
    expect(screen.getByRole('radiogroup', { name: 'Supply type' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('radio', { name: 'Between states' }));
    expect(screen.getByRole('radio', { name: 'Between states' })).toBeChecked();
  });

  it('opens a menu, moves with the arrow keys and runs the chosen item', async () => {
    const chosen: string[] = [];
    render(
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Menu label="Actions for INV-104">
          <MenuItem onSelect={() => chosen.push('edit')}>Edit</MenuItem>
          <MenuItem onSelect={() => chosen.push('delete')} danger>
            Delete
          </MenuItem>
        </Menu>
      </MemoryRouter>,
    );
    const trigger = screen.getByRole('button', { name: 'Actions for INV-104' });
    await userEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('menuitem', { name: 'Edit' })).toHaveFocus();
    await userEvent.keyboard('{ArrowDown}{Enter}');
    expect(chosen).toEqual(['delete']);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('closes a menu with Escape', async () => {
    render(
      <Menu label="More">
        <MenuItem>Export</MenuItem>
      </Menu>,
    );
    await userEvent.click(screen.getByRole('button', { name: 'More' }));
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('moves between tabs with the arrow keys', async () => {
    function View() {
      const [tab, setTab] = useState('details');
      return (
        <Tabs
          label="Invoice sections"
          value={tab}
          onChange={setTab}
          tabs={[
            { key: 'details', label: 'Details' },
            { key: 'lines', label: 'Lines', count: 3 },
          ]}
        />
      );
    }
    render(<View />);
    await userEvent.click(screen.getByRole('tab', { name: 'Details' }));
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Lines 3' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Lines 3' })).toHaveFocus();
  });

  it('describes a control with its tooltip', () => {
    render(
      <Tooltip content="Downloads the signed JSON">
        <Button>Download</Button>
      </Tooltip>,
    );
    expect(screen.getByRole('button', { name: 'Download' })).toHaveAccessibleDescription('Downloads the signed JSON');
  });

  it('keeps the focus inside a dialog and closes it with Escape', async () => {
    const closed: boolean[] = [];
    render(
      <Modal open title="Add a buyer" onClose={() => closed.push(true)} footer={<Button>Save buyer</Button>}>
        <Field label="Buyer name">
          <Input />
        </Field>
      </Modal>,
    );
    expect(screen.getByRole('dialog', { name: 'Add a buyer' })).toBeInTheDocument();
    expect(screen.getByLabelText('Buyer name')).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole('button', { name: 'Save buyer' })).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(closed).toEqual([true]);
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
