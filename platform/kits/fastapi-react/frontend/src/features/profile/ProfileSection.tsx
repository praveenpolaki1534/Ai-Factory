import { useEffect, useMemo, useState, type FormEvent } from 'react';

import { ApiError, apiAssetUrl } from '@/api/client';
import {
  Alert,
  AvatarUpload,
  Button,
  Card,
  CardBody,
  Combobox,
  Field,
  Form,
  FormActions,
  FormGrid,
  FormSection,
  Input,
  Select,
  useToast,
  type SelectOption,
} from '@/components';
import { datePatternExample, numberExample } from './examples';
import { useRemoveAvatar, useUpdateProfile, useUploadAvatar, type Account, type ProfileChanges } from './api';
import { browserLocale, browserTimeZone, DATE_FORMATS, localeOptions, NUMBER_FORMATS, timeZoneOptions } from './regional';

type Draft = Required<{ [K in keyof ProfileChanges]: string }>;

function draftOf(account: Account): Draft {
  return {
    full_name: account.full_name,
    display_name: account.display_name ?? '',
    job_title: account.job_title ?? '',
    phone: account.phone ?? '',
    timezone: account.timezone ?? '',
    locale: account.locale ?? '',
    date_format: account.date_format ?? '',
    number_format: account.number_format ?? '',
  };
}

/** The same check as the server's (E.164 once spaces, dashes and brackets are dropped). */
export function phoneError(value: string): string | null {
  if (!value.trim()) return null;
  const number = value.replace(/[\s\-.()]/g, '').replace(/^00/, '+');
  return /^\+[1-9]\d{6,14}$/.test(number) ? null : 'Enter the number with its country code, such as +91 98765 43210.';
}

/** Profile: picture, name, how to reach the person, and the formats dates and numbers use. */
export function ProfileSection({ account }: { account: Account }) {
  const toast = useToast();
  const save = useUpdateProfile();
  const upload = useUploadAvatar();
  const removeAvatar = useRemoveAvatar();
  const [draft, setDraft] = useState<Draft>(() => draftOf(account));
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);

  useEffect(() => setDraft(draftOf(account)), [account]);

  const original = useMemo(() => draftOf(account), [account]);
  const changed = (Object.keys(draft) as (keyof Draft)[]).filter((key) => draft[key].trim() !== original[key].trim());
  const nameError = touched && !draft.full_name.trim() ? 'Enter your full name.' : null;
  const phoneProblem = touched ? phoneError(draft.phone) : null;

  const zones = useMemo(() => timeZoneOptions(), []);
  const locales = useMemo(() => localeOptions(), []);
  const automaticLocale = browserLocale();
  const preview = draft.locale || automaticLocale;
  const dateOptions: SelectOption[] = [
    { value: '', label: 'Automatic', description: `From the language: ${datePatternExample(preview, null)}` },
    ...DATE_FORMATS.map((format) => ({ value: format, label: format, description: datePatternExample(preview, format) })),
  ];
  const numberOptions: SelectOption[] = [
    { value: '', label: 'Automatic', description: `From the language: ${numberExample(preview, null)}` },
    ...NUMBER_FORMATS.map((format) => ({ value: format, label: format, description: numberExample(preview, format) })),
  ];

  function set<K extends keyof Draft>(key: K, value: string) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    setError(null);
    if (!draft.full_name.trim() || phoneError(draft.phone)) return;
    const changes = Object.fromEntries(changed.map((key) => [key, draft[key].trim() || null])) as ProfileChanges;
    try {
      await save.mutateAsync(changes);
      setTouched(false);
      toast.success('Your profile was saved.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Saving failed. Try again.');
    }
  }

  return (
    <Card>
      <CardBody>
        <Form onSubmit={submit} aria-label="Profile">
          {error ? <Alert tone="danger">{error}</Alert> : null}
          <FormSection title="Photo" description="Shown beside your name in the app." aside>
            <AvatarUpload
              name={account.display_name || account.full_name}
              src={apiAssetUrl(account.avatar_url)}
              onUpload={async (file) => {
                try {
                  await upload.mutateAsync(file);
                  toast.success('Your photo was updated.');
                } catch (err) {
                  throw new Error(err instanceof ApiError ? err.message : 'The photo could not be uploaded.');
                }
              }}
              onRemove={async () => {
                await removeAvatar.mutateAsync();
                toast.success('Your photo was removed.');
              }}
            />
          </FormSection>
          <FormSection title="Personal details" description="How you are named and reached by the people you work with." aside>
            <FormGrid columns={2}>
              <Field label="Full name" required error={nameError}>
                <Input autoComplete="name" value={draft.full_name} onChange={(e) => set('full_name', e.target.value)} />
              </Field>
              <Field label="Display name" optional hint="A shorter name, shown in menus and lists.">
                <Input autoComplete="nickname" value={draft.display_name} maxLength={100} onChange={(e) => set('display_name', e.target.value)} />
              </Field>
              <Field label="Job title" optional>
                <Input autoComplete="organization-title" value={draft.job_title} maxLength={100} onChange={(e) => set('job_title', e.target.value)} />
              </Field>
              <Field label="Phone" optional hint="With the country code: +91 98765 43210." error={phoneProblem}>
                <Input type="tel" autoComplete="tel" inputMode="tel" value={draft.phone} onChange={(e) => set('phone', e.target.value)} />
              </Field>
              <Field label="Email" hint="Ask an administrator to change it." span="full">
                <Input value={account.email} readOnly />
              </Field>
            </FormGrid>
          </FormSection>
          <FormSection title="Language and region" description="How dates, times and numbers are shown to you. Automatic follows this browser." aside>
            <FormGrid columns={2}>
              <Field label="Time zone" hint={draft.timezone ? undefined : `Automatic: ${browserTimeZone().replace(/_/g, ' ')}.`}>
                <Combobox
                  value={draft.timezone || null}
                  options={zones}
                  placeholder={`Automatic (${browserTimeZone().replace(/_/g, ' ')})`}
                  onChange={(value) => set('timezone', value ?? '')}
                />
              </Field>
              <Field label="Language for formats" hint="Screens stay in their language; this sets dates and numbers.">
                <Select
                  value={draft.locale}
                  options={[{ value: '', label: 'Automatic', description: `This browser: ${automaticLocale}` }, ...locales]}
                  onValueChange={(value) => set('locale', value)}
                />
              </Field>
              <Field label="Date format">
                <Select value={draft.date_format} options={dateOptions} onValueChange={(value) => set('date_format', value)} />
              </Field>
              <Field label="Number format">
                <Select value={draft.number_format} options={numberOptions} onValueChange={(value) => set('number_format', value)} />
              </Field>
            </FormGrid>
          </FormSection>
          <FormActions>
            <Button variant="secondary" disabled={changed.length === 0 || save.isPending} onClick={() => setDraft(original)}>
              Discard changes
            </Button>
            <Button type="submit" loading={save.isPending} disabled={changed.length === 0}>
              Save profile
            </Button>
          </FormActions>
        </Form>
      </CardBody>
    </Card>
  );
}
