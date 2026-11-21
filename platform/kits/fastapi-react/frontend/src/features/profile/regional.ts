import type { SelectOption } from '@/components';

// Browsers (CLDR) still answer some zones by their old IANA names; people search the new ones.
const RENAMED: Record<string, string> = {
  'Asia/Calcutta': 'Asia/Kolkata',
  'Asia/Saigon': 'Asia/Ho_Chi_Minh',
  'Asia/Katmandu': 'Asia/Kathmandu',
  'Asia/Rangoon': 'Asia/Yangon',
  'Europe/Kiev': 'Europe/Kyiv',
  'America/Godthab': 'America/Nuuk',
  'Atlantic/Faeroe': 'Atlantic/Faroe',
  'Pacific/Truk': 'Pacific/Chuuk',
  'Pacific/Ponape': 'Pacific/Pohnpei',
  'Pacific/Enderbury': 'Pacific/Kanton',
  'America/Buenos_Aires': 'America/Argentina/Buenos_Aires',
  'America/Indianapolis': 'America/Indiana/Indianapolis',
  'America/Louisville': 'America/Kentucky/Louisville',
  'Africa/Asmera': 'Africa/Asmara',
};

/** A zone by its current IANA name ("Asia/Calcutta" -> "Asia/Kolkata"). */
export function modernZone(zone: string): string {
  return RENAMED[zone] ?? zone;
}

/** The browser's own time zone and language: what "Automatic" means. */
export function browserTimeZone(): string {
  try {
    return modernZone(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
  } catch {
    return 'UTC';
  }
}

export function browserLocale(): string {
  return (typeof navigator !== 'undefined' && navigator.language) || 'en-US';
}

function offsetOf(zone: string, now: Date): string {
  try {
    const part = new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'shortOffset' })
      .formatToParts(now)
      .find((p) => p.type === 'timeZoneName');
    return (part?.value ?? '').replace('GMT', 'UTC') || 'UTC';
  } catch {
    return '';
  }
}

let zones: SelectOption[] | null = null;

/** Every IANA time zone the browser knows, grouped by region, with its offset now. */
export function timeZoneOptions(): SelectOption[] {
  if (zones) return zones;
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
  const list = supported ? supported('timeZone') : [browserTimeZone(), 'UTC'];
  const names = [...new Set(['UTC', ...list.map(modernZone)])];
  const now = new Date();
  zones = names.map((zone) => {
    const [region, ...rest] = zone.split('/');
    return {
      value: zone,
      label: zone.replace(/_/g, ' '),
      description: offsetOf(zone, now),
      group: rest.length ? region : 'Other',
    };
  });
  zones.sort((a, b) => (a.group ?? '').localeCompare(b.group ?? '') || a.label.localeCompare(b.label));
  return zones;
}

const LOCALES = [
  'en-US',
  'en-GB',
  'en-IN',
  'en-AU',
  'en-CA',
  'hi-IN',
  'bn-IN',
  'mr-IN',
  'ta-IN',
  'te-IN',
  'fr-FR',
  'de-DE',
  'es-ES',
  'es-MX',
  'pt-BR',
  'it-IT',
  'nl-NL',
  'pl-PL',
  'tr-TR',
  'ar-AE',
  'ja-JP',
  'ko-KR',
  'zh-CN',
  'id-ID',
];

/** Languages and regions to format dates and numbers in, each in its own name and in English. */
export function localeOptions(): SelectOption[] {
  return LOCALES.map((locale) => {
    let own = locale;
    let english = locale;
    try {
      own = new Intl.DisplayNames([locale], { type: 'language' }).of(locale) ?? locale;
      english = new Intl.DisplayNames(['en'], { type: 'language' }).of(locale) ?? locale;
    } catch {
      // Intl.DisplayNames missing: the tag itself
    }
    return { value: locale, label: own.charAt(0).toUpperCase() + own.slice(1), description: english === own ? locale : `${english} · ${locale}` };
  });
}

export const DATE_FORMATS = ['dd/mm/yyyy', 'mm/dd/yyyy', 'yyyy-mm-dd', 'd mmm yyyy'] as const;
export const NUMBER_FORMATS = ['1,234.56', '1.234,56', '1 234,56', '12,34,567.89'] as const;
