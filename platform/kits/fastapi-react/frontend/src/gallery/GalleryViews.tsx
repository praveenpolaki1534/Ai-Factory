import { ArrowDownRight, ArrowUpRight, CalendarDays, IndianRupee, Plus, Receipt, Send, Wallet } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts';

import { APP_NAME } from '@/app/config';
import { AuthLayout } from '@/auth/AuthLayout';
import {
  Avatar,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Combobox,
  DatePicker,
  DateRangePicker,
  Field,
  FileDropzone,
  Form,
  FormGrid,
  FormSection,
  Input,
  MultiSelect,
  NumberInput,
  PageHeader,
  PasswordInput,
  Select,
  StatCard,
  TimePicker,
  type DateRange,
  type SelectOption,
} from '@/components';
import { CHART_AXIS, CHART_COLORS, CHART_GRID, CHART_TOOLTIP } from '@/styles/charts';

/*
 * The gallery's full pages: the sign-in and sign-up pages as the project draws them (its own
 * layout, illustration and points from src/auth/brand.ts) and a dashboard with charts in the
 * style's palette. Sample figures only: a fixture, never a screen of the application.
 */

export function GalleryAuth({ signUp = false }: { signUp?: boolean }) {
  const [email, setEmail] = useState('asha@example.com');
  const [password, setPassword] = useState('');
  const submit = (event: FormEvent) => event.preventDefault();
  return signUp ? (
    <AuthLayout title="Create your account" subtitle={`Join ${APP_NAME} in a minute.`}>
      <Form onSubmit={submit}>
        <Field label="Full name" required>
          <Input controlSize="lg" defaultValue="Asha Rao" />
        </Field>
        <Field label="Email" required>
          <Input controlSize="lg" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Password" required hint="At least 8 characters.">
          <PasswordInput controlSize="lg" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Button type="submit" size="lg" block>
          Create account
        </Button>
      </Form>
      <p className="auth-switch">
        Already have an account? <a href="#sign-in">Sign in</a>
      </p>
    </AuthLayout>
  ) : (
    <AuthLayout title="Sign in" subtitle={`Welcome back to ${APP_NAME}.`}>
      <Form onSubmit={submit}>
        <Field label="Email" required>
          <Input controlSize="lg" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Password" required>
          <PasswordInput controlSize="lg" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Button type="submit" size="lg" block>
          Sign in
        </Button>
      </Form>
      <p className="auth-switch">
        New to {APP_NAME}? <a href="#sign-up">Create an account</a>
      </p>
    </AuthLayout>
  );
}

const MONTHS = [
  { month: 'Jun', invoiced: 92, paid: 74 },
  { month: 'Jul', invoiced: 108, paid: 90 },
  { month: 'Aug', invoiced: 101, paid: 96 },
  { month: 'Sep', invoiced: 126, paid: 104 },
  { month: 'Oct', invoiced: 138, paid: 121 },
  { month: 'Nov', invoiced: 160, paid: 133 },
];

const BUYERS = [
  { buyer: 'Asha Traders', share: 48 },
  { buyer: 'Kaveri Foods', share: 31 },
  { buyer: 'Northwind', share: 22 },
  { buyer: 'Meera Textiles', share: 17 },
];

const ACTIVITY = [
  { who: 'Asha Traders', what: 'paid INV-0101', amount: '₹ 48,200', tone: 'success' as const, status: 'Paid' },
  { who: 'Kaveri Foods', what: 'viewed INV-0103', amount: '₹ 12,750', tone: 'info' as const, status: 'Viewed' },
  { who: 'Meera Textiles', what: 'disputed INV-0099', amount: '₹ 96,000', tone: 'danger' as const, status: 'Disputed' },
  { who: 'Northwind Retail', what: 'was sent INV-0102', amount: '₹ 3,480', tone: 'warning' as const, status: 'Due' },
];

export function GalleryDashboard() {
  return (
    <>
      <PageHeader
        title="Good morning, Asha"
        description={`Here is what is happening in ${APP_NAME} this month.`}
        actions={
          <>
            <Button variant="secondary" icon={CalendarDays}>
              November
            </Button>
            <Button icon={Plus}>New invoice</Button>
          </>
        }
      />
      <div className="grid grid-stats">
        <StatCard label="Invoiced this month" value="₹ 1,60,430" icon={IndianRupee} hint="12% more than October" />
        <StatCard label="Collected" value="₹ 1,33,050" icon={Wallet} tone="success" />
        <StatCard label="Awaiting payment" value="7" icon={Send} tone="warning" />
        <StatCard label="Registered" value="41" icon={Receipt} tone="info" />
      </div>
      <div className="grid grid-2">
        <Card>
          <CardHeader title="Invoiced and collected" description="Thousands of rupees, last six months." />
          <CardBody>
            <div className="gallery-chart">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={MONTHS} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
                  <CartesianGrid {...CHART_GRID} />
                  <XAxis dataKey="month" {...CHART_AXIS} />
                  <YAxis {...CHART_AXIS} />
                  <ChartTooltip {...CHART_TOOLTIP} />
                  <Area
                    type="monotone"
                    dataKey="invoiced"
                    stroke={CHART_COLORS[0]}
                    strokeWidth={2.5}
                    fill={CHART_COLORS[0]}
                    fillOpacity={0.18}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="paid"
                    stroke={CHART_COLORS[1]}
                    strokeWidth={2.5}
                    fill={CHART_COLORS[1]}
                    fillOpacity={0.12}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Top buyers" description="Share of this month's invoices." />
          <CardBody>
            <div className="gallery-chart">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={BUYERS} layout="vertical" margin={{ top: 0, right: 8, left: 24, bottom: 0 }}>
                  <CartesianGrid {...CHART_GRID} horizontal={false} vertical />
                  <XAxis type="number" {...CHART_AXIS} />
                  <YAxis type="category" dataKey="buyer" width={96} {...CHART_AXIS} />
                  <ChartTooltip {...CHART_TOOLTIP} />
                  <Bar dataKey="share" fill={CHART_COLORS[2]} radius={[0, 6, 6, 0]} barSize={18} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardBody>
        </Card>
      </div>
      <Card>
        <CardHeader title="Recent activity" description="What your buyers did today." />
        <ul className="gallery-activity">
          {ACTIVITY.map((item) => (
            <li key={item.what}>
              <Avatar name={item.who} size={32} />
              <span>
                <strong>{item.who}</strong> {item.what}
              </span>
              <span className="num">{item.amount}</span>
              <Badge tone={item.tone} dot>
                {item.status}
              </Badge>
              {item.tone === 'success' ? (
                <ArrowUpRight size={16} aria-label="In" />
              ) : (
                <ArrowDownRight size={16} aria-label="Out" />
              )}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}

const TERMS: SelectOption[] = [
  { value: 'now', label: 'Due on receipt', description: 'Payment expected today' },
  { value: '15', label: 'Net 15', description: 'Within 15 days' },
  { value: '30', label: 'Net 30', description: 'Within 30 days' },
  { value: '45', label: 'Net 45', description: 'Within 45 days' },
];

const LABELS: SelectOption[] = [
  { value: 'export', label: 'Export', color: 'var(--color-info)' },
  { value: 'urgent', label: 'Urgent', color: 'var(--color-danger)' },
  { value: 'recurring', label: 'Recurring', color: 'var(--color-success)' },
  { value: 'b2b', label: 'B2B', color: 'var(--color-warning)' },
];

const CARRIERS = ['Blue Dart', 'Delhivery', 'DTDC', 'Ecom Express', 'India Post', 'Shadowfax', 'XpressBees'];

/** The design system's pickers in a real form: terms, labels, carrier, dates, amounts, files. */
export function GalleryPaymentForm() {
  const [terms, setTerms] = useState('30');
  const [labels, setLabels] = useState<string[]>(['export', 'urgent']);
  const [carrier, setCarrier] = useState<string | null>('Delhivery');
  const [due, setDue] = useState('2026-12-21');
  const [deliveryWindow, setDeliveryWindow] = useState<DateRange | null>({ from: '2026-11-24', to: '2026-11-28' });
  const [slot, setSlot] = useState('10:30');
  const [amount, setAmount] = useState<number | null>(48200);
  const [discount, setDiscount] = useState<number | null>(5);
  const [files, setFiles] = useState<File[]>([]);
  return (
    <Card>
      <CardHeader title="Payment and delivery" description="Selects, pickers, numbers and a drop zone on the same grid." />
      <CardBody>
        <Form onSubmit={(event: FormEvent) => event.preventDefault()}>
          <FormSection title="Payment" description="When and how much the buyer pays.">
            <FormGrid columns={3}>
              <Field label="Payment terms">
                <Select value={terms} options={TERMS} onValueChange={setTerms} />
              </Field>
              <Field label="Due date">
                <DatePicker value={due} onChange={setDue} />
              </Field>
              <Field label="Amount" required>
                <NumberInput prefix="₹" precision={2} min={0} value={amount} onChange={setAmount} />
              </Field>
              <Field label="Discount">
                <NumberInput suffix="%" min={0} max={100} value={discount} onChange={setDiscount} />
              </Field>
              <Field label="Labels" span={2}>
                <MultiSelect value={labels} options={LABELS} onChange={setLabels} placeholder="Add labels" />
              </Field>
            </FormGrid>
          </FormSection>
          <FormSection title="Delivery" description="Who carries it and when it arrives.">
            <FormGrid columns={3}>
              <Field label="Carrier">
                <Combobox value={carrier} onChange={setCarrier} options={CARRIERS.map((c) => ({ value: c, label: c }))} placeholder="Search carriers" />
              </Field>
              <Field label="Delivery window">
                <DateRangePicker value={deliveryWindow} onChange={setDeliveryWindow} />
              </Field>
              <Field label="Pick-up time">
                <TimePicker value={slot} onChange={setSlot} min="08:00" max="20:00" />
              </Field>
              <Field label="Proof of delivery" span="full" hint="Photos or a PDF, up to 5 MB each.">
                <FileDropzone accept="image/*,.pdf" maxSize={5 * 1024 * 1024} multiple maxFiles={3} value={files} onChange={setFiles} />
              </Field>
            </FormGrid>
          </FormSection>
        </Form>
      </CardBody>
    </Card>
  );
}
