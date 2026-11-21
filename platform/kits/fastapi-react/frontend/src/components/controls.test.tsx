import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter, useLocation } from 'react-router-dom';

import {
  Button,
  Combobox,
  CommandMenu,
  DatePicker,
  DateRangePicker,
  Drawer,
  Field,
  FileDropzone,
  FileInput,
  FormatProvider,
  Modal,
  MonthPicker,
  MultiSelect,
  NumberInput,
  PasswordInput,
  Popover,
  SegmentedControl,
  Select,
  Stepper,
  TimePicker,
  passwordStrength,
  type DateRange,
  type SelectOption,
} from '.';

const STATES: SelectOption[] = [
  { value: 'KA', label: 'Karnataka' },
  { value: 'KL', label: 'Kerala' },
  { value: 'MH', label: 'Maharashtra', description: 'Mumbai, Pune' },
  { value: 'TN', label: 'Tamil Nadu' },
];
const MANY: SelectOption[] = [
  'Andhra Pradesh',
  'Assam',
  'Bihar',
  'Goa',
  'Gujarat',
  'Karnataka',
  'Kerala',
  'Maharashtra',
  'Punjab',
  'Tamil Nadu',
].map((label) => ({ value: label.slice(0, 3).toUpperCase(), label }));

describe('Select', () => {
  it('is a combobox named by its Field, opened and chosen from with the keyboard', async () => {
    const changes: string[] = [];
    function Form() {
      const [state, setState] = useState('KA');
      return (
        <Field label="State" hint="Where the buyer is registered.">
          <Select
            value={state}
            options={STATES}
            onChange={(event) => {
              changes.push(event.target.value);
              setState(event.target.value);
            }}
          />
        </Field>
      );
    }
    render(<Form />);
    const trigger = screen.getByRole('combobox', { name: 'State' });
    expect(trigger).toHaveAccessibleDescription('Where the buyer is registered.');
    expect(trigger).toHaveTextContent('Karnataka');
    trigger.focus();
    await userEvent.keyboard('{ArrowDown}');
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    const listbox = screen.getByRole('listbox', { name: 'State' });
    // The chosen option is highlighted first; arrows move the highlight, focus stays on the control.
    expect(trigger).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Karnataka' }).id);
    await userEvent.keyboard('{ArrowDown}{ArrowDown}');
    expect(trigger).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: /Maharashtra/ }).id);
    expect(trigger).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(changes).toEqual(['MH']);
    expect(trigger).toHaveTextContent('Maharashtra');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('moves to the first or last option with Home and End, and selects by typing', async () => {
    const onValueChange = vi.fn();
    render(<Select aria-label="State" options={STATES} onValueChange={onValueChange} />);
    const trigger = screen.getByRole('combobox', { name: 'State' });
    expect(trigger).toHaveTextContent('Choose…');
    trigger.focus();
    await userEvent.keyboard('{End}');
    const listbox = screen.getByRole('listbox');
    expect(trigger).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Tamil Nadu' }).id);
    await userEvent.keyboard('{Home}');
    expect(trigger).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Karnataka' }).id);
    await userEvent.keyboard('ke');
    expect(trigger).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Kerala' }).id);
    // Space continues a typed search within half a second; Enter chooses.
    await userEvent.keyboard('{Enter}');
    expect(onValueChange).toHaveBeenCalledWith('KL', expect.objectContaining({ label: 'Kerala' }));
  });

  it('closes with Escape without changing the value, and inside a dialog leaves the dialog open', async () => {
    const closed = vi.fn();
    const onValueChange = vi.fn();
    render(
      <Modal open title="Buyer" onClose={closed}>
        <Field label="State">
          <Select defaultValue="TN" options={STATES} onValueChange={onValueChange} />
        </Field>
      </Modal>,
    );
    const trigger = screen.getByRole('combobox', { name: 'State' });
    await userEvent.click(trigger);
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    await userEvent.keyboard('{ArrowUp}{Escape}');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(closed).not.toHaveBeenCalled();
    expect(onValueChange).not.toHaveBeenCalled();
    expect(trigger).toHaveTextContent('Tamil Nadu');
    await userEvent.keyboard('{Escape}');
    expect(closed).toHaveBeenCalledTimes(1);
  });

  it('keeps working with <option> children and a placeholder option, as the native select did', async () => {
    function Legacy() {
      const [role, setRole] = useState('');
      return (
        <>
          <Select aria-label="Filter by role" value={role} onChange={(event) => setRole(event.target.value)}>
            <option value="">All roles</option>
            <option value="admin">Admin</option>
            <option value="member">Member</option>
          </Select>
          <output>{role || 'none'}</output>
        </>
      );
    }
    render(<Legacy />);
    const trigger = screen.getByRole('combobox', { name: 'Filter by role' });
    expect(trigger).toHaveTextContent('All roles');
    await userEvent.click(trigger);
    await userEvent.click(screen.getByRole('option', { name: 'Member' }));
    expect(screen.getByText('member')).toBeInTheDocument();
    expect(trigger).toHaveTextContent('Member');
  });

  it('takes part in a native form: name, value and required', async () => {
    render(
      <form aria-label="Invoice">
        <Field label="State" required>
          <Select name="state" required options={STATES} />
        </Field>
      </form>,
    );
    const form = screen.getByRole('form', { name: 'Invoice' }) as HTMLFormElement;
    expect(form.checkValidity()).toBe(false);
    await userEvent.click(screen.getByRole('combobox', { name: 'State' }));
    await userEvent.click(screen.getByRole('option', { name: 'Kerala' }));
    expect(new FormData(form).get('state')).toBe('KL');
    expect(form.checkValidity()).toBe(true);
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveAttribute('aria-required', 'true');
  });

  it('gets a search box for a long list, which filters as the person types', async () => {
    const onValueChange = vi.fn();
    render(<Select aria-label="State" options={MANY} onValueChange={onValueChange} />);
    await userEvent.click(screen.getByRole('combobox', { name: 'State' }));
    const search = screen.getByRole('combobox', { name: 'Search State' });
    expect(search).toHaveFocus();
    await userEvent.keyboard('ka');
    const listbox = screen.getByRole('listbox');
    expect(within(listbox).getAllByRole('option').map((option) => option.textContent)).toEqual(['Karnataka']);
    await userEvent.keyboard('{Enter}');
    expect(onValueChange).toHaveBeenCalledWith('KAR', expect.anything());
    await userEvent.click(screen.getByRole('combobox', { name: 'State' }));
    await userEvent.keyboard('zzz');
    expect(screen.getByText('No matches')).toBeInTheDocument();
  });

  it('is cleared with its × or the Delete key when clearable', async () => {
    const onValueChange = vi.fn();
    render(<Select aria-label="State" clearable defaultValue="KA" options={STATES} onValueChange={onValueChange} />);
    await userEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onValueChange).toHaveBeenLastCalledWith('', undefined);
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveTextContent('Choose…');
  });
});

describe('MultiSelect', () => {
  it('chooses several values as chips, removes the last with Backspace and submits each', async () => {
    const onChange = vi.fn();
    render(
      <form aria-label="Filters">
        <Field label="Tags">
          <MultiSelect name="tags" options={STATES} onChange={onChange} />
        </Field>
      </form>,
    );
    const input = screen.getByRole('combobox', { name: 'Tags' });
    await userEvent.click(input);
    await userEvent.click(screen.getByRole('option', { name: 'Kerala' }));
    expect(screen.getByRole('listbox')).toBeInTheDocument(); // stays open while choosing
    await userEvent.keyboard('tam{Enter}');
    expect(onChange).toHaveBeenLastCalledWith(['KL', 'TN'], expect.any(Array));
    expect(screen.getByRole('button', { name: 'Remove Kerala' })).toBeInTheDocument();
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).getAll('tags')).toEqual(['KL', 'TN']);
    await userEvent.clear(input);
    await userEvent.keyboard('{Backspace}');
    expect(onChange).toHaveBeenLastCalledWith(['KL'], expect.any(Array));
    expect(input).toHaveAccessibleDescription('1 chosen: Kerala');
  });
});

describe('Combobox', () => {
  it('filters as the person types and chooses with the arrows and Enter', async () => {
    const onChange = vi.fn();
    render(
      <Field label="Time zone">
        <Combobox options={MANY} onChange={onChange} />
      </Field>,
    );
    const input = screen.getByRole('combobox', { name: 'Time zone' });
    await userEvent.type(input, 'ma');
    const options = within(screen.getByRole('listbox')).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual(['Maharashtra']);
    await userEvent.keyboard('{Enter}');
    expect(onChange).toHaveBeenCalledWith('MAH', expect.objectContaining({ label: 'Maharashtra' }));
    expect(input).toHaveValue('Maharashtra');
  });

  it('puts the chosen text back when the person leaves with text that matches nothing', async () => {
    render(
      <>
        <Combobox aria-label="State" defaultValue="GOA" options={MANY} />
        <Button>Next</Button>
      </>,
    );
    const input = screen.getByRole('combobox', { name: 'State' });
    expect(input).toHaveValue('Goa');
    await userEvent.clear(input);
    await userEvent.type(input, 'Atlantis');
    await userEvent.tab();
    expect(input).toHaveValue('Goa');
  });

  it('loads its options from the server for what was typed', async () => {
    const loadOptions = vi.fn(async (query: string) => STATES.filter((s) => s.label.toLowerCase().startsWith(query.toLowerCase())));
    const onChange = vi.fn();
    render(<Combobox aria-label="Customer" loadOptions={loadOptions} debounceMs={0} onChange={onChange} />);
    await userEvent.type(screen.getByRole('combobox', { name: 'Customer' }), 'k');
    expect(await screen.findByRole('option', { name: 'Kerala' })).toBeInTheDocument();
    expect(loadOptions).toHaveBeenLastCalledWith('k', expect.any(AbortSignal));
    await userEvent.keyboard('{ArrowDown}{Enter}');
    expect(onChange).toHaveBeenCalledWith('KL', expect.objectContaining({ label: 'Kerala' }));
  });
});

describe('the date pickers', () => {
  it('reads a typed date in the person format and keeps ISO text as the value', async () => {
    const onChange = vi.fn();
    render(
      <FormatProvider value={{ locale: 'en-GB' }}>
        <Field label="Invoice date">
          <DatePicker onChange={onChange} />
        </Field>
      </FormatProvider>,
    );
    const input = screen.getByRole('textbox', { name: 'Invoice date' });
    expect(input).toHaveAttribute('placeholder', 'dd/mm/yyyy');
    await userEvent.type(input, '21/11/2026{Enter}');
    expect(onChange).toHaveBeenCalledWith('2026-11-21');
    expect(input).toHaveValue('21/11/2026');
    await userEvent.clear(input);
    await userEvent.type(input, '31/02/2026');
    await userEvent.tab();
    expect(input).toHaveAttribute('aria-invalid', 'true');
  });

  it('opens a calendar on the chosen day, moved through with the arrow keys', async () => {
    const onChange = vi.fn();
    render(
      <FormatProvider value={{ locale: 'en-GB', dateFormat: 'yyyy-mm-dd' }}>
        <DatePicker aria-label="Due date" defaultValue="2026-11-21" max="2026-11-30" onChange={onChange} />
      </FormatProvider>,
    );
    expect(screen.getByRole('textbox', { name: 'Due date' })).toHaveValue('2026-11-21');
    await userEvent.click(screen.getByRole('button', { name: /Change the date, Saturday,? 21 November 2026/ }));
    const dialog = screen.getByRole('dialog', { name: 'Choose a date' });
    expect(within(dialog).getByRole('button', { name: /^Saturday,? 21 November 2026$/ })).toHaveFocus();
    await userEvent.keyboard('{ArrowRight}{ArrowDown}');
    expect(within(dialog).getByRole('button', { name: /^Sunday,? 29 November 2026$/ })).toHaveFocus();
    expect(within(dialog).getByRole('button', { name: /^Tuesday,? 1 December 2026$/ })).toBeDisabled();
    await userEvent.keyboard('{Enter}');
    expect(onChange).toHaveBeenCalledWith('2026-11-29');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Due date' })).toHaveFocus();
  });

  it('chooses a month from a year grid', async () => {
    const onChange = vi.fn();
    render(
      <FormatProvider value={{ locale: 'en-GB' }}>
        <MonthPicker aria-label="Period" defaultValue="2026-11" onChange={onChange} />
      </FormatProvider>,
    );
    const trigger = screen.getByRole('button', { name: 'Period' });
    expect(trigger).toHaveTextContent('November 2026');
    await userEvent.click(trigger);
    expect(screen.getByRole('button', { name: 'November 2026' })).toHaveFocus();
    await userEvent.keyboard('{ArrowRight}{PageDown}{Enter}');
    expect(onChange).toHaveBeenCalledWith('2027-12');
  });

  it('chooses a range with two clicks', async () => {
    let chosen: DateRange | null = null;
    render(
      <FormatProvider value={{ locale: 'en-GB' }}>
        <DateRangePicker aria-label="Period" defaultValue={{ from: '2026-11-02', to: '2026-11-03' }} presets={false} onChange={(range) => (chosen = range)} />
      </FormatProvider>,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Period' }));
    await userEvent.click(screen.getByRole('button', { name: /^Thursday,? 12 November 2026$/ }));
    await userEvent.click(screen.getByRole('button', { name: /^Tuesday,? 10 November 2026$/ }));
    expect(chosen).toEqual({ from: '2026-11-10', to: '2026-11-12' });
  });

  it('lists times every 15 minutes in the locale clock', async () => {
    const onChange = vi.fn();
    render(
      <FormatProvider value={{ locale: 'en-GB' }}>
        <TimePicker aria-label="Start" min="09:00" max="10:00" onChange={onChange} />
      </FormatProvider>,
    );
    await userEvent.click(screen.getByRole('combobox', { name: 'Start' }));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['09:00', '09:15', '09:30', '09:45', '10:00']);
    await userEvent.click(screen.getByRole('option', { name: '09:30' }));
    expect(onChange).toHaveBeenCalledWith('09:30');
  });
});

describe('file uploads', () => {
  const pdf = () => new File(['%PDF-1.7'], 'invoice.pdf', { type: 'application/pdf' });

  it('takes a file through the real input, lists it and removes it', async () => {
    const onChange = vi.fn();
    render(
      <Field label="Signed invoice">
        <FileDropzone accept=".pdf" maxSize={5 * 1024 * 1024} onChange={onChange} />
      </Field>,
    );
    const input = screen.getByLabelText('Signed invoice');
    expect(input).toHaveAccessibleDescription('PDF · up to 5 MB');
    await userEvent.upload(input, pdf());
    expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ name: 'invoice.pdf' })]);
    expect(screen.getByText('invoice.pdf')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Remove invoice.pdf' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('refuses a file of the wrong type or size, and says why', async () => {
    const onReject = vi.fn();
    render(<FileDropzone aria-label="Photos" accept="image/*" maxSize={10} multiple onReject={onReject} />);
    const big = new File(['x'.repeat(20)], 'big.png', { type: 'image/png' });
    fireEvent.drop(screen.getByLabelText('Photos').closest('.dropzone') as HTMLElement, {
      dataTransfer: { files: [pdf(), big], types: ['Files'] },
    });
    expect(onReject).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent('invoice.pdf is not a Images file.');
    expect(screen.getByRole('alert')).toHaveTextContent('big.png is larger than 10 B.');
  });

  it('shows the chosen file in the compact input', async () => {
    render(
      <Field label="Attachment">
        <FileInput />
      </Field>,
    );
    expect(screen.getByText('No file chosen')).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText('Attachment'), pdf());
    expect(screen.getByText('invoice.pdf')).toBeInTheDocument();
  });
});

describe('number and password inputs', () => {
  it('reads a number in the person format, steps with the arrows and keeps within min and max', async () => {
    const onChange = vi.fn();
    render(
      <FormatProvider value={{ numberFormat: '1,234.56' }}>
        <Field label="Price">
          <NumberInput prefix="₹" precision={2} min={0} max={5000} step={10} onChange={onChange} />
        </Field>
      </FormatProvider>,
    );
    const input = screen.getByRole('spinbutton', { name: 'Price' });
    await userEvent.type(input, '1,234.5');
    await userEvent.tab();
    expect(onChange).toHaveBeenLastCalledWith(1234.5);
    expect(input).toHaveValue('1,234.50');
    input.focus();
    await userEvent.keyboard('{ArrowUp}');
    expect(onChange).toHaveBeenLastCalledWith(1244.5);
    await userEvent.clear(input);
    await userEvent.type(input, '99999');
    await userEvent.tab();
    expect(onChange).toHaveBeenLastCalledWith(5000);
    expect(screen.getByText('₹')).toBeInTheDocument();
  });

  it('shows and hides a password and rates a new one', async () => {
    function NewPassword() {
      const [value, setValue] = useState('');
      return (
        <Field label="New password">
          <PasswordInput showStrength value={value} onChange={(event) => setValue(event.target.value)} />
        </Field>
      );
    }
    render(<NewPassword />);
    const input = screen.getByLabelText('New password');
    expect(input).toHaveAttribute('type', 'password');
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(input).toHaveAttribute('type', 'text');
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveAttribute('aria-controls', input.id);
    await userEvent.type(input, 'Tr0ub4dor&3-horse');
    expect(screen.getByText('Strong')).toBeInTheDocument();
    expect(passwordStrength('password123').label).toBe('Weak');
    expect(passwordStrength('short').label).toBe('Too short');
  });
});

describe('segmented control, stepper and command menu', () => {
  it('switches the view with a click and the arrow keys', async () => {
    function View() {
      const [view, setView] = useState<'list' | 'board'>('list');
      return (
        <SegmentedControl
          label="View"
          value={view}
          onChange={setView}
          options={[
            { value: 'list', label: 'List' },
            { value: 'board', label: 'Board' },
          ]}
        />
      );
    }
    render(<View />);
    await userEvent.click(screen.getByRole('radio', { name: 'Board' }));
    expect(screen.getByRole('radio', { name: 'Board' })).toBeChecked();
    await userEvent.keyboard('{ArrowLeft}');
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
  });

  it('marks the current step and lets people go back to a completed one', async () => {
    const onStepClick = vi.fn();
    render(
      <Stepper
        current="items"
        onStepClick={onStepClick}
        steps={[
          { key: 'details', label: 'Details' },
          { key: 'items', label: 'Items' },
          { key: 'review', label: 'Review' },
        ]}
      />,
    );
    expect(screen.getByText('Items', { selector: '.stepper-label' }).closest('li')).toHaveAttribute('aria-current', 'step');
    await userEvent.click(screen.getByRole('button', { name: /Details/ }));
    expect(onStepClick).toHaveBeenCalledWith('details');
    expect(screen.queryByRole('button', { name: /Review/ })).not.toBeInTheDocument();
  });

  it('opens with Ctrl+K, finds a page and goes there', async () => {
    function Where() {
      return <p>at {useLocation().pathname}</p>;
    }
    function App() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <CommandMenu
            open={open}
            onOpenChange={setOpen}
            items={[
              { key: 'dash', label: 'Dashboard', to: '/', group: 'Go to' },
              { key: 'inv', label: 'Invoices', to: '/invoices', group: 'Go to', keywords: ['bills'] },
            ]}
          />
          <Where />
        </>
      );
    }
    render(
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <App />
      </MemoryRouter>,
    );
    await userEvent.keyboard('{Control>}k{/Control}');
    const search = screen.getByRole('combobox', { name: 'Search pages and actions' });
    expect(search).toHaveFocus();
    await userEvent.keyboard('bills');
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['Invoices']);
    await userEvent.keyboard('{Enter}');
    expect(screen.getByText('at /invoices')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('popover and drawer', () => {
  it('moves the focus into a popover and back to its button on Escape', async () => {
    render(
      <Popover label="Filters" trigger={<Button>Filters</Button>}>
        <Field label="Status">
          <Select options={STATES} />
        </Field>
      </Popover>,
    );
    const button = screen.getByRole('button', { name: 'Filters' });
    await userEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Filters' })).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('slides a drawer in with the focus inside, and closes it with Escape', async () => {
    const onClose = vi.fn();
    render(
      <Drawer open title="Invoice INV-0104" onClose={onClose}>
        <p>Buyer: Asha Traders</p>
        <Button>Save note</Button>
      </Drawer>,
    );
    expect(screen.getByRole('dialog', { name: 'Invoice INV-0104' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save note' })).toHaveFocus();
    act(() => {
      fireEvent.keyDown(document, { key: 'Escape' });
    });
    expect(onClose).toHaveBeenCalled();
  });
});
