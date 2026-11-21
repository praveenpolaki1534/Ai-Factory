import { Download, FileText, IndianRupee, LayoutDashboard, Pencil, Plus, Receipt, Send, Settings, Trash2, Users } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { APP_LOGO, APP_NAME } from '@/app/config';
import { authDesign } from '@/auth/design';

import {
  Alert,
  Avatar,
  Badge,
  Brand,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  DataTable,
  DatePicker,
  EmptyState,
  ErrorState,
  Field,
  Form,
  FormActions,
  FormGrid,
  FormSection,
  IconButton,
  Input,
  LoadingState,
  Menu,
  MenuItem,
  MenuSeparator,
  Modal,
  NavGroup,
  NavItem,
  PageHeader,
  Pagination,
  RadioGroup,
  SearchField,
  Select,
  Sidebar,
  SkeletonText,
  StatCard,
  Switch,
  Tabs,
  Textarea,
  Toolbar,
  ToolbarSpacer,
  Tooltip,
  useToast,
  type Column,
  type Tone,
} from '@/components';

import { ControlsGallery } from './ControlsGallery';
import { GalleryAuth, GalleryDashboard, GalleryPaymentForm } from './GalleryViews';

/** The gallery's pages (?view=): every component, or one full page to check a style against. */
export type GalleryView = 'components' | 'auth' | 'signup' | 'dashboard' | 'form' | 'table';

/*
 * The style gallery: one page with every component of the design system, drawn in the
 * project's theme and UI style, to check alignment, states and contrast against. Sample
 * content only, clearly a fixture: it is not a screen of the application and ships in no build.
 */

interface SampleInvoice {
  number: string;
  buyer: string;
  status: string;
  tone: Tone;
  amount: string;
}

const INVOICES: SampleInvoice[] = [
  { number: 'INV-0104', buyer: 'Asha Traders', status: 'Registered', tone: 'success', amount: '₹ 48,200.00' },
  { number: 'INV-0103', buyer: 'Kaveri Foods', status: 'Pending IRN', tone: 'warning', amount: '₹ 12,750.00' },
  { number: 'INV-0102', buyer: 'Northwind Retail', status: 'Draft', tone: 'neutral', amount: '₹ 3,480.00' },
  { number: 'INV-0101', buyer: 'Meera Textiles', status: 'Rejected', tone: 'danger', amount: '₹ 96,000.00' },
];

const STATES = ['Karnataka', 'Maharashtra', 'Tamil Nadu', 'Delhi'];

function InvoiceForm({ id, actions }: { id?: string; actions?: ReactNode }) {
  const [supply, setSupply] = useState('intra');
  return (
    <Form id={id} onSubmit={(event) => event.preventDefault()}>
      <FormSection title="Buyer" description="Who the invoice is for, as registered for GST.">
        <FormGrid columns={2}>
          <Field label="Buyer name" required>
            <Input defaultValue="Asha Traders" />
          </Field>
          <Field label="GSTIN" hint="15 characters, from the buyer's registration.">
            <Input defaultValue="29ABCDE1234F1Z5" />
          </Field>
          <Field label="State" required>
            <Select defaultValue="Karnataka">
              {STATES.map((state) => (
                <option key={state}>{state}</option>
              ))}
            </Select>
          </Field>
          <Field label="Place of supply, when it differs from the buyer's state" error="Choose the place of supply.">
            <Select defaultValue="">
              <option value="">Choose a state</option>
              {STATES.map((state) => (
                <option key={state}>{state}</option>
              ))}
            </Select>
          </Field>
          <Field label="Billing address" span="full">
            <Textarea defaultValue="14, 2nd Cross, Indiranagar, Bengaluru 560038" />
          </Field>
        </FormGrid>
      </FormSection>
      <FormSection title="Invoice" description="Numbers and dates printed on the invoice.">
        <FormGrid columns={3}>
          <Field label="Invoice number" required>
            <Input defaultValue="INV-0105" />
          </Field>
          <Field label="Invoice date" required>
            <DatePicker defaultValue="2026-11-21" />
          </Field>
          <Field label="Due date" optional>
            <DatePicker />
          </Field>
          <RadioGroup
            label="Supply type"
            inline
            span="full"
            value={supply}
            onChange={setSupply}
            options={[
              { value: 'intra', label: 'Within the state' },
              { value: 'inter', label: 'Between states' },
              { value: 'export', label: 'Export' },
            ]}
          />
          <Checkbox label="Send a copy to the buyer by email" description="To the address on their profile." defaultChecked />
        </FormGrid>
      </FormSection>
      {actions ? <FormActions>{actions}</FormActions> : null}
    </Form>
  );
}

const COLUMNS: Column<SampleInvoice>[] = [
  { key: 'number', header: 'Invoice', render: (row) => <strong>{row.number}</strong> },
  {
    key: 'buyer',
    header: 'Buyer',
    render: (row) => (
      <span className="cell-person">
        <Avatar name={row.buyer} size={28} />
        <span>{row.buyer}</span>
      </span>
    ),
  },
  {
    key: 'status',
    header: 'Status',
    render: (row) => (
      <Badge tone={row.tone} dot>
        {row.status}
      </Badge>
    ),
  },
  { key: 'amount', header: 'Amount', align: 'right', render: (row) => <span className="num">{row.amount}</span> },
  {
    key: 'actions',
    header: '',
    width: 64,
    align: 'right',
    render: (row) => (
      <Menu label={`Actions for ${row.number}`} size="sm">
        <MenuItem icon={Pencil}>Edit</MenuItem>
        <MenuItem icon={Download}>Download PDF</MenuItem>
        <MenuSeparator />
        <MenuItem icon={Trash2} danger>
          Delete
        </MenuItem>
      </Menu>
    ),
  },
];

function InvoiceList({
  tab,
  setTab,
  search,
  setSearch,
  page,
  setPage,
}: {
  tab: string;
  setTab: (tab: string) => void;
  search: string;
  setSearch: (value: string) => void;
  page: number;
  setPage: (page: number) => void;
}) {
  return (
  <Card>
    <Tabs
      label="Invoice lists"
      value={tab}
      onChange={setTab}
      tabs={[
        { key: 'all', label: 'All', count: 4 },
        { key: 'pending', label: 'Pending IRN', count: 1 },
        { key: 'drafts', label: 'Drafts' },
      ]}
    />
    <Toolbar>
      <SearchField value={search} onChange={setSearch} label="Search invoices" placeholder="Search by number or buyer" />
      <Select aria-label="Filter by status" defaultValue="">
        <option value="">All statuses</option>
        <option>Registered</option>
        <option>Pending IRN</option>
      </Select>
      <Select aria-label="Filter by period" defaultValue="month">
        <option value="month">This month</option>
        <option value="quarter">This quarter</option>
      </Select>
      <ToolbarSpacer />
      <Button variant="secondary" icon={Download}>
        Download CSV
      </Button>
    </Toolbar>
    <DataTable label="Invoices" columns={COLUMNS} rows={INVOICES} rowKey={(row) => row.number} />
    <Pagination page={page} size={4} total={18} onChange={setPage} />
  </Card>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader title={title} />
      <CardBody>{children}</CardBody>
    </Card>
  );
}

export function StyleGallery({ dialogOpen = false, view = 'components' }: { dialogOpen?: boolean; view?: GalleryView }) {
  if (view === 'auth' || view === 'signup') return <GalleryAuth signUp={view === 'signup'} />;
  return <GalleryShell dialogOpen={dialogOpen} view={view} />;
}

const NAV_ICONS = [LayoutDashboard, Receipt, Users, FileText, Send, IndianRupee];

function GalleryShell({ dialogOpen, view }: { dialogOpen: boolean; view: GalleryView }) {
  const toast = useToast();
  const [dialog, setDialog] = useState(dialogOpen);
  const [tab, setTab] = useState('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [notify, setNotify] = useState(true);

  return (
    <div className="shell">
      <Sidebar brand={<Brand name={APP_NAME} logo={APP_LOGO} />}>
        <NavGroup>
          <NavItem to="/" label="Dashboard" icon={LayoutDashboard} />
          {authDesign()
            .modules.slice(0, 5)
            .map((name, index) => (
              <NavItem key={name} to={`/m${index}`} label={name} icon={NAV_ICONS[(index + 1) % NAV_ICONS.length]} />
            ))}
        </NavGroup>
        <NavGroup label="Administration">
          <NavItem to="/settings" label="Settings" icon={Settings} />
        </NavGroup>
      </Sidebar>
      <div className="main">
        <header className="topbar">
          <span className="topbar-title">{view === 'components' ? 'Style gallery' : APP_NAME}</span>
          <div className="topbar-spacer" />
          <Tooltip content="Every component, in this project's theme and style">
            <IconButton icon={FileText} label="About this page" />
          </Tooltip>
        </header>
        <main className="content" key={view}>
          {view === 'dashboard' ? <GalleryDashboard /> : null}
          {view === 'form' ? (
            <>
              <PageHeader title="New invoice" description="A two- and three-column form on one grid." back={{ to: '/', label: 'Invoices' }} />
              <Card>
                <CardBody>
                  <InvoiceForm
                    actions={
                      <>
                        <Button variant="ghost">Save as draft</Button>
                        <Button variant="secondary">Cancel</Button>
                        <Button type="submit">Create invoice</Button>
                      </>
                    }
                  />
                </CardBody>
              </Card>
              <GalleryPaymentForm />
            </>
          ) : null}
          {view === 'table' ? (
            <>
              <PageHeader
                title="Invoices"
                description="Every invoice of this financial year."
                actions={
                  <Button icon={Plus} onClick={() => setDialog(true)}>
                    New invoice
                  </Button>
                }
              />
              <InvoiceList tab={tab} setTab={setTab} search={search} setSearch={setSearch} page={page} setPage={setPage} />
            </>
          ) : null}
          {view === 'components' ? (
          <>
          <PageHeader
            title="Invoices"
            description="A sample page: the page header, stat cards, a form, a list and a dialog."
            actions={
              <>
                <Button variant="secondary" icon={Download}>
                  Export
                </Button>
                <Button icon={Plus} onClick={() => setDialog(true)}>
                  New invoice
                </Button>
              </>
            }
          />
          <div className="grid grid-stats">
            <StatCard label="Invoiced this month" value="₹ 1,60,430" icon={IndianRupee} hint="Sample value" />
            <StatCard label="Pending IRN" value="3" icon={Send} tone="warning" />
            <StatCard label="Registered" value="41" icon={Receipt} tone="success" />
          </div>

          <Card>
            <CardHeader title="New invoice" description="A two- and three-column form on one grid." />
            <CardBody>
              <InvoiceForm
                actions={
                  <>
                    <Button variant="ghost">Save as draft</Button>
                    <Button variant="secondary">Cancel</Button>
                    <Button type="submit">Create invoice</Button>
                  </>
                }
              />
            </CardBody>
          </Card>

          <InvoiceList tab={tab} setTab={setTab} search={search} setSearch={setSearch} page={page} setPage={setPage} />

          <ControlsGallery />

          <div className="grid grid-2">
            <Section title="Buttons">
              <div className="gallery-row">
                <Button>Primary</Button>
                <Button variant="secondary">Secondary</Button>
                <Button variant="ghost">Ghost</Button>
                <Button variant="danger">Delete</Button>
              </div>
              <div className="gallery-row">
                <Button size="sm">Small</Button>
                <Button size="md">Medium</Button>
                <Button size="lg">Large</Button>
                <Button loading>Saving</Button>
                <Button disabled>Disabled</Button>
              </div>
              <div className="gallery-row">
                <Input aria-label="Small input" controlSize="sm" placeholder="Small input" />
                <Button size="sm" variant="secondary">
                  Small
                </Button>
              </div>
              <div className="gallery-row">
                <Input aria-label="Medium input" placeholder="Medium input" />
                <Button variant="secondary">Medium</Button>
                <IconButton icon={Pencil} label="Edit" />
              </div>
            </Section>
            <Section title="Choices and feedback">
              <div className="gallery-stack">
                <Switch label="Email me when an invoice is rejected" checked={notify} onChange={(event) => setNotify(event.target.checked)} />
                <Checkbox label="Round totals to the nearest rupee" />
                <div className="gallery-row">
                  <Badge tone="success" dot>
                    Registered
                  </Badge>
                  <Badge tone="warning" dot>
                    Pending IRN
                  </Badge>
                  <Badge tone="danger" dot>
                    Rejected
                  </Badge>
                  <Badge tone="info">Export</Badge>
                  <Badge>Draft</Badge>
                </div>
                <Alert tone="info" title="The portal is in sandbox mode">
                  Invoices get test IRNs until you connect the live portal.
                </Alert>
                <Alert tone="danger">The IRN request failed: the GSTIN is not active.</Alert>
                <Button variant="secondary" onClick={() => toast.success('Invoice INV-0104 was registered.')}>
                  Show a toast
                </Button>
              </div>
            </Section>
          </div>

          <div className="grid grid-2">
            <Card>
              <EmptyState
                icon={Receipt}
                title="No invoices yet"
                description="Create the first invoice; it appears here once saved."
                action={
                  <Button icon={Plus} onClick={() => setDialog(true)}>
                    New invoice
                  </Button>
                }
              />
            </Card>
            <Card>
              <ErrorState message="The invoices could not be loaded. Check the connection and try again." onRetry={() => undefined} />
            </Card>
            <Card>
              <LoadingState label="Loading the invoices" />
            </Card>
            <Card>
              <CardBody>
                <SkeletonText lines={4} />
              </CardBody>
            </Card>
          </div>
          </>
          ) : null}
        </main>
      </div>

      <Modal
        open={dialog}
        size="lg"
        title="New invoice"
        description="The same form in a dialog: a full-height sheet on a phone."
        onClose={() => setDialog(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setDialog(false)}>
              Cancel
            </Button>
            <Button type="submit" form="gallery-invoice">
              Create invoice
            </Button>
          </>
        }
      >
        <InvoiceForm id="gallery-invoice" />
      </Modal>
    </div>
  );
}
