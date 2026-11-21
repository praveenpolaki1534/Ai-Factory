import { Building2, CheckCircle2, CircleDashed, Clock3, Columns3, Filter, LayoutList, Plus, Receipt, Search, Truck } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import {
  AvatarUpload,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Combobox,
  CommandMenu,
  CommandMenuButton,
  DatePicker,
  DateRangePicker,
  Drawer,
  EmptyState,
  Field,
  FileDropzone,
  FileInput,
  FormGrid,
  MonthPicker,
  MultiSelect,
  NumberInput,
  PasswordInput,
  Popover,
  Progress,
  SegmentedControl,
  Select,
  StatusPill,
  Stepper,
  TimePicker,
  useToast,
  type DateRange,
  type SelectOption,
} from '@/components';

/*
 * The controls of the design system with sample data (a fixture, never a screen of the
 * application): every select, picker and upload in its states, for checking a style against.
 */

const STATUSES: SelectOption[] = [
  { value: 'draft', label: 'Draft', color: 'var(--color-text-faint)', description: 'Not sent to the portal yet' },
  { value: 'pending', label: 'Pending IRN', color: 'var(--color-warning)', description: 'Waiting for the e-invoice number' },
  { value: 'registered', label: 'Registered', color: 'var(--color-success)', description: 'Has its IRN and QR code' },
  { value: 'rejected', label: 'Rejected', color: 'var(--color-danger)', description: 'The portal refused it' },
];

const STATES: SelectOption[] = [
  'Andhra Pradesh',
  'Assam',
  'Bihar',
  'Delhi',
  'Goa',
  'Gujarat',
  'Haryana',
  'Karnataka',
  'Kerala',
  'Madhya Pradesh',
  'Maharashtra',
  'Odisha',
  'Punjab',
  'Rajasthan',
  'Tamil Nadu',
  'Telangana',
  'Uttar Pradesh',
  'West Bengal',
].map((state) => ({ value: state, label: state }));

const TAGS: SelectOption[] = [
  { value: 'export', label: 'Export', icon: Truck },
  { value: 'b2b', label: 'B2B', icon: Building2 },
  { value: 'recurring', label: 'Recurring', icon: Clock3 },
  { value: 'urgent', label: 'Urgent', color: 'var(--color-danger)' },
  { value: 'paid', label: 'Paid', color: 'var(--color-success)' },
];

const BUYERS = ['Asha Traders', 'Kaveri Foods', 'Northwind Retail', 'Meera Textiles', 'Lotus Pharma', 'Indus Motors', 'Sagar Exports'];

function Sample({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader title={title} description={description} />
      <CardBody>{children}</CardBody>
    </Card>
  );
}

/** An empty-state drawing in the theme's colours (currentColor), no fixed colour. */
function InvoicesIllustration() {
  return (
    <svg viewBox="0 0 200 120" role="presentation">
      <rect x="40" y="14" width="96" height="92" rx="10" fill="currentColor" opacity="0.12" />
      <rect x="58" y="28" width="96" height="84" rx="10" fill="currentColor" opacity="0.22" />
      <rect x="70" y="44" width="56" height="6" rx="3" fill="currentColor" opacity="0.6" />
      <rect x="70" y="58" width="72" height="6" rx="3" fill="currentColor" opacity="0.35" />
      <rect x="70" y="72" width="40" height="6" rx="3" fill="currentColor" opacity="0.35" />
      <circle cx="152" cy="34" r="16" fill="currentColor" />
      <path d="M145 34h14M152 27v14" stroke="var(--color-on-primary)" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

export function ControlsGallery() {
  const toast = useToast();
  const [status, setStatus] = useState('pending');
  const [state, setState] = useState('Karnataka');
  const [tags, setTags] = useState<string[]>(['export', 'urgent']);
  const [buyer, setBuyer] = useState<string | null>('Kaveri Foods');
  const [date, setDate] = useState('2026-11-21');
  const [range, setRange] = useState<DateRange | null>({ from: '2026-11-01', to: '2026-11-21' });
  const [month, setMonth] = useState('2026-11');
  const [time, setTime] = useState('09:30');
  const [amount, setAmount] = useState<number | null>(48200);
  const [rate, setRate] = useState<number | null>(18);
  const [quantity, setQuantity] = useState<number | null>(3);
  const [password, setPassword] = useState('Kaveri-2026');
  const [files, setFiles] = useState<File[]>([]);
  const [view, setView] = useState<'list' | 'board'>('list');
  const [step, setStep] = useState('items');
  const [drawer, setDrawer] = useState(false);
  const [commands, setCommands] = useState(false);
  const [photo, setPhoto] = useState<string | null>(null);

  return (
    <section className="gallery-controls" aria-label="Controls">
      <div className="grid grid-2">
        <Sample title="Selects" description="A list in a popover, a sheet on a phone; search from eight options.">
          <FormGrid columns={2}>
            <Field label="Status" hint="Options with a colour and a description.">
              <Select value={status} options={STATUSES} onValueChange={setStatus} />
            </Field>
            <Field label="Place of supply" hint="A long list gets a search box.">
              <Select value={state} options={STATES} onValueChange={setState} clearable />
            </Field>
            <Field label="Tags" span="full">
              <MultiSelect value={tags} options={TAGS} onChange={setTags} placeholder="Add tags" />
            </Field>
            <Field label="Buyer" hint="Type to find: a Combobox, local or from the server.">
              <Combobox value={buyer} onChange={setBuyer} options={BUYERS.map((b) => ({ value: b, label: b }))} placeholder="Search buyers" />
            </Field>
            <Field label="Disabled" hint="With an error, the border turns red." error="Choose a status.">
              <Select options={STATUSES} disabled placeholder="Not editable" />
            </Field>
          </FormGrid>
        </Sample>
        <Sample title="Dates and times" description="Typed in the person's format or picked; ISO values.">
          <FormGrid columns={2}>
            <Field label="Invoice date">
              <DatePicker value={date} onChange={setDate} max="2026-12-31" />
            </Field>
            <Field label="Delivery time">
              <TimePicker value={time} onChange={setTime} min="08:00" max="20:00" />
            </Field>
            <Field label="Statement month">
              <MonthPicker value={month} onChange={setMonth} clearable />
            </Field>
            <Field label="Period">
              <DateRangePicker value={range} onChange={setRange} />
            </Field>
          </FormGrid>
        </Sample>
      </div>

      <div className="grid grid-2">
        <Sample title="Numbers and passwords">
          <FormGrid columns={3}>
            <Field label="Amount">
              <NumberInput prefix="₹" precision={2} min={0} value={amount} onChange={setAmount} />
            </Field>
            <Field label="GST rate">
              <NumberInput suffix="%" min={0} max={28} value={rate} onChange={setRate} />
            </Field>
            <Field label="Quantity">
              <NumberInput stepper min={1} precision={0} value={quantity} onChange={setQuantity} />
            </Field>
            <Field label="New password" span="full">
              <PasswordInput showStrength value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" />
            </Field>
          </FormGrid>
        </Sample>
        <Sample title="Files and photos">
          <div className="gallery-stack gallery-stretch">
            <Field label="Supporting documents" hint="Drop several files, or browse.">
              <FileDropzone accept="image/*,.pdf" maxSize={5 * 1024 * 1024} multiple maxFiles={5} value={files} onChange={setFiles} />
            </Field>
            <Field label="Signed copy">
              <FileInput accept=".pdf" maxSize={5 * 1024 * 1024} />
            </Field>
            <AvatarUpload
              name="Asha Rao"
              src={photo}
              onUpload={(file) => setPhoto(URL.createObjectURL(file))}
              onRemove={() => setPhoto(null)}
            />
          </div>
        </Sample>
      </div>

      <div className="grid grid-2">
        <Sample title="Views, states and progress">
          <div className="gallery-stack">
            <div className="gallery-row">
              <SegmentedControl
                label="View"
                value={view}
                onChange={setView}
                options={[
                  { value: 'list', label: 'List', icon: LayoutList },
                  { value: 'board', label: 'Board', icon: Columns3 },
                ]}
              />
              <SegmentedControl
                label="Group by"
                size="sm"
                value="week"
                onChange={() => undefined}
                options={[
                  { value: 'day', label: 'Day' },
                  { value: 'week', label: 'Week' },
                  { value: 'month', label: 'Month' },
                ]}
              />
            </div>
            <div className="gallery-row">
              <StatusPill tone="success">Registered</StatusPill>
              <StatusPill tone="warning" pulse>
                Syncing
              </StatusPill>
              <Badge tone="primary" variant="solid">
                12
              </Badge>
              <Badge tone="danger" variant="outline" icon={CircleDashed}>
                Overdue
              </Badge>
              <Badge tone="info" size="sm">
                New
              </Badge>
              <Badge tone="success" icon={CheckCircle2}>
                Paid
              </Badge>
            </div>
            <Progress label="Importing invoices" value={64} showValue />
            <Progress label="Uploading" size="sm" tone="success" value={92} />
            <Progress label="Waiting for the portal" size="sm" />
          </div>
        </Sample>
        <Sample title="Steps, panels and quick navigation">
          <div className="gallery-stack gallery-stretch">
            <Stepper
              current={step}
              onStepClick={setStep}
              steps={[
                { key: 'buyer', label: 'Buyer' },
                { key: 'items', label: 'Items', description: '3 lines' },
                { key: 'tax', label: 'Tax' },
                { key: 'review', label: 'Review' },
              ]}
            />
            <div className="gallery-row">
              <Button variant="secondary" onClick={() => setStep('review')}>
                Next step
              </Button>
              <Button variant="secondary" icon={Receipt} onClick={() => setDrawer(true)}>
                Open a drawer
              </Button>
              <Popover label="Filters" trigger={<Button variant="secondary" icon={Filter}>Filters</Button>}>
                {(close) => (
                  <div className="gallery-stack gallery-popover">
                    <Field label="Status">
                      <Select options={STATUSES} defaultValue="registered" />
                    </Field>
                    <Button size="sm" onClick={close}>
                      Apply filters
                    </Button>
                  </div>
                )}
              </Popover>
              <CommandMenuButton onClick={() => setCommands(true)} />
            </div>
          </div>
        </Sample>
      </div>

      <Card>
        <EmptyState
          illustration={<InvoicesIllustration />}
          title="No invoices this month"
          description="Invoices you create or import appear here, with their IRN status."
          secondaryAction={
            <Button variant="secondary" icon={Search}>
              Find an invoice
            </Button>
          }
          action={<Button icon={Plus}>New invoice</Button>}
        />
      </Card>

      <Drawer
        open={drawer}
        title="INV-0104 · Asha Traders"
        description="A drawer: a record's details beside its list."
        onClose={() => setDrawer(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setDrawer(false)}>
              Close
            </Button>
            <Button onClick={() => setDrawer(false)}>Save</Button>
          </>
        }
      >
        <FormGrid columns={1}>
          <Field label="Status">
            <Select value={status} options={STATUSES} onValueChange={setStatus} />
          </Field>
          <Field label="Due date">
            <DatePicker value={date} onChange={setDate} />
          </Field>
        </FormGrid>
      </Drawer>
      <CommandMenu
        open={commands}
        onOpenChange={setCommands}
        hotkey={false}
        items={[
          { key: 'invoices', label: 'Invoices', icon: Receipt, group: 'Go to', onSelect: () => toast.info('Invoices') },
          { key: 'buyers', label: 'Buyers', icon: Building2, group: 'Go to', onSelect: () => toast.info('Buyers') },
          { key: 'new', label: 'New invoice', icon: Plus, group: 'Actions', onSelect: () => toast.info('New invoice') },
        ]}
      />
    </section>
  );
}
