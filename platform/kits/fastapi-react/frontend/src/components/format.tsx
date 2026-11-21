import { createContext, useContext, useMemo, type ReactNode } from 'react';

import { datePattern, formatPattern, parseIso, type DatePattern } from './dates';

/** The person's regional formats (Account > Profile); empty fields follow the browser. */
export interface FormatPreferences {
  locale?: string | null;
  timeZone?: string | null;
  /** "dd/mm/yyyy", "mm/dd/yyyy", "yyyy-mm-dd" or "d mmm yyyy". */
  dateFormat?: string | null;
  /** "1,234.56", "1.234,56", "1 234,56" or "12,34,567.89". */
  numberFormat?: string | null;
}

const NUMBER_LOCALES: Record<string, string> = {
  '1,234.56': 'en-US',
  '1.234,56': 'de-DE',
  '1 234,56': 'fr-FR',
  '12,34,567.89': 'en-IN',
};

const FormatContext = createContext<FormatPreferences>({});

/**
 * Gives every component below it the person's formats: the date pickers, `useFormat()`'s
 * formatDate and formatNumber. The layout wraps the signed-in pages in one.
 */
export function FormatProvider({ value, children }: { value: FormatPreferences; children: ReactNode }) {
  const memo = useMemo(
    () => ({ locale: value.locale, timeZone: value.timeZone, dateFormat: value.dateFormat, numberFormat: value.numberFormat }),
    [value.locale, value.timeZone, value.dateFormat, value.numberFormat],
  );
  return <FormatContext.Provider value={memo}>{children}</FormatContext.Provider>;
}

function browserLocale(): string {
  return (typeof navigator !== 'undefined' && navigator.language) || 'en-US';
}

function supported(locale: string | null | undefined): string | undefined {
  if (!locale) return undefined;
  try {
    return Intl.DateTimeFormat.supportedLocalesOf([locale]).length ? locale : undefined;
  } catch {
    return undefined;
  }
}

export interface Formats {
  locale: string;
  timeZone: string | undefined;
  numberLocale: string;
  datePattern: DatePattern;
  /** A calendar date ("2026-11-21") in the person's date format. */
  formatDay: (iso: string | null | undefined) => string;
  /** A moment (ISO date-time, Date or epoch ms) in the person's time zone: "21 Nov 2026, 14:05". */
  formatDateTime: (value: string | number | Date | null | undefined, options?: Intl.DateTimeFormatOptions) => string;
  /** "3 minutes ago", "in 2 days". */
  formatRelative: (value: string | number | Date | null | undefined) => string;
  formatNumber: (value: number | null | undefined, options?: Intl.NumberFormatOptions) => string;
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 24 * 3600],
  ['month', 30 * 24 * 3600],
  ['week', 7 * 24 * 3600],
  ['day', 24 * 3600],
  ['hour', 3600],
  ['minute', 60],
  ['second', 1],
];

/** The formats to show dates and numbers with, from the nearest FormatProvider. */
export function useFormat(): Formats {
  const prefs = useContext(FormatContext);
  return useMemo(() => {
    const locale = supported(prefs.locale) ?? browserLocale();
    const timeZone = prefs.timeZone || undefined;
    const numberLocale = (prefs.numberFormat && NUMBER_LOCALES[prefs.numberFormat]) || locale;
    const pattern = datePattern(locale, prefs.dateFormat);
    const toDate = (value: string | number | Date) => (value instanceof Date ? value : new Date(value));
    return {
      locale,
      timeZone,
      numberLocale,
      datePattern: pattern,
      formatDay: (iso) => {
        if (!iso || !parseIso(iso)) return '';
        return prefs.dateFormat ? formatPattern(iso, pattern, locale) : new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date(`${iso}T00:00:00Z`));
      },
      formatDateTime: (value, options) => {
        if (value === null || value === undefined || value === '') return '';
        const date = toDate(value);
        if (Number.isNaN(date.getTime())) return '';
        try {
          return new Intl.DateTimeFormat(locale, { timeZone, ...(options ?? { dateStyle: 'medium', timeStyle: 'short' }) }).format(date);
        } catch {
          return date.toLocaleString(locale);
        }
      },
      formatRelative: (value) => {
        if (value === null || value === undefined || value === '') return '';
        const seconds = (toDate(value).getTime() - Date.now()) / 1000;
        if (Number.isNaN(seconds)) return '';
        const format = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' });
        for (const [unit, size] of UNITS) {
          if (Math.abs(seconds) >= size || unit === 'second') return format.format(Math.round(seconds / size), unit);
        }
        return '';
      },
      formatNumber: (value, options) =>
        value === null || value === undefined || Number.isNaN(value) ? '' : new Intl.NumberFormat(numberLocale, options).format(value),
    };
  }, [prefs.locale, prefs.timeZone, prefs.dateFormat, prefs.numberFormat]);
}
