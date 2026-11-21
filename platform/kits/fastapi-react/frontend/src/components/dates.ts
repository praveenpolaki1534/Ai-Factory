/**
 * Calendar dates without a time zone, for the date pickers. A date is its ISO text
 * ("2026-11-21", a month "2026-11"), as native date inputs and the API exchange them; the
 * arithmetic runs on UTC midnights, so no daylight-saving change ever moves a day.
 */

export type Ymd = { y: number; m: number; d: number }; // m: 1-12

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
const ISO_MONTH = /^(\d{4})-(\d{2})$/;

function pad(value: number, width = 2): string {
  return String(value).padStart(width, '0');
}

export function daysInMonth(y: number, m: number): number {
  return new Date(Date.UTC(y, m, 0)).getUTCDate();
}

export function isValidYmd({ y, m, d }: Ymd): boolean {
  return y >= 1 && y <= 9999 && m >= 1 && m <= 12 && d >= 1 && d <= daysInMonth(y, m);
}

/** "2026-11-21" -> {y, m, d}; null for anything else (an impossible date included). */
export function parseIso(value: string | null | undefined): Ymd | null {
  const match = ISO_DATE.exec(value ?? '');
  if (!match) return null;
  const ymd = { y: Number(match[1]), m: Number(match[2]), d: Number(match[3]) };
  return isValidYmd(ymd) ? ymd : null;
}

export function toIso({ y, m, d }: Ymd): string {
  return `${pad(y, 4)}-${pad(m)}-${pad(d)}`;
}

/** "2026-11" -> {y, m}; null otherwise. */
export function parseIsoMonth(value: string | null | undefined): { y: number; m: number } | null {
  const match = ISO_MONTH.exec(value ?? '');
  if (!match) return null;
  const m = Number(match[2]);
  return m >= 1 && m <= 12 ? { y: Number(match[1]), m } : null;
}

export function toIsoMonth(y: number, m: number): string {
  return `${pad(y, 4)}-${pad(m)}`;
}

export function toDate({ y, m, d }: Ymd): Date {
  return new Date(Date.UTC(y, m - 1, d));
}

function fromDate(date: Date): Ymd {
  return { y: date.getUTCFullYear(), m: date.getUTCMonth() + 1, d: date.getUTCDate() };
}

/** Today in the person's own calendar (their device's time zone, or `timeZone`). */
export function today(timeZone?: string): string {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
  const get = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  return toIso({ y: get('year'), m: get('month'), d: get('day') });
}

export function addDays(iso: string, days: number): string {
  const ymd = parseIso(iso);
  if (!ymd) return iso;
  const date = toDate(ymd);
  date.setUTCDate(date.getUTCDate() + days);
  return toIso(fromDate(date));
}

/** The same day `months` later, on the month's last day when it is shorter (31 Jan + 1 = 28 Feb). */
export function addMonths(iso: string, months: number): string {
  const ymd = parseIso(iso);
  if (!ymd) return iso;
  const index = ymd.y * 12 + (ymd.m - 1) + months;
  const y = Math.floor(index / 12);
  const m = (index % 12) + 1;
  return toIso({ y, m, d: Math.min(ymd.d, daysInMonth(y, m)) });
}

export function startOfMonth(iso: string): string {
  const ymd = parseIso(iso);
  return ymd ? toIso({ ...ymd, d: 1 }) : iso;
}

export function endOfMonth(iso: string): string {
  const ymd = parseIso(iso);
  return ymd ? toIso({ ...ymd, d: daysInMonth(ymd.y, ymd.m) }) : iso;
}

/** 0 = Sunday ... 6 = Saturday. */
export function weekday(iso: string): number {
  const ymd = parseIso(iso);
  return ymd ? toDate(ymd).getUTCDay() : 0;
}

/** ISO texts compare as dates. */
export function clampIso(iso: string, min?: string, max?: string): string {
  if (min && iso < min) return min;
  if (max && iso > max) return max;
  return iso;
}

// Regions whose weeks start on Sunday (where Intl.Locale has no week information).
const SUNDAY_REGIONS = new Set(['US', 'CA', 'MX', 'BR', 'JP', 'IN', 'IL', 'PH', 'KR', 'TW', 'HK', 'ZA', 'AU', 'SA', 'PK']);

/** The first day of the week in `locale`: 0 Sunday, 1 Monday, 6 Saturday. */
export function firstDayOfWeek(locale: string): number {
  try {
    const info = new Intl.Locale(locale) as Intl.Locale & {
      weekInfo?: { firstDay: number };
      getWeekInfo?: () => { firstDay: number };
    };
    const week = info.getWeekInfo?.() ?? info.weekInfo;
    if (week) return week.firstDay % 7;
    const region = info.maximize().region;
    return region && SUNDAY_REGIONS.has(region) ? 0 : 1;
  } catch {
    return 1;
  }
}

/** The 42 days (six weeks) a month's calendar shows, from the first day of its first week. */
export function monthGrid(month: string, firstDay: number): string[] {
  const first = startOfMonth(month);
  const lead = (weekday(first) - firstDay + 7) % 7;
  const start = addDays(first, -lead);
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
}

export function weekdayNames(locale: string, firstDay: number, width: 'short' | 'narrow' | 'long' = 'short'): string[] {
  const format = new Intl.DateTimeFormat(locale, { weekday: width, timeZone: 'UTC' });
  // 2023-01-01 was a Sunday.
  return Array.from({ length: 7 }, (_, i) => format.format(new Date(Date.UTC(2023, 0, 1 + ((firstDay + i) % 7)))));
}

export function monthNames(locale: string, width: 'short' | 'long' = 'long'): string[] {
  const format = new Intl.DateTimeFormat(locale, { month: width, timeZone: 'UTC' });
  return Array.from({ length: 12 }, (_, i) => format.format(new Date(Date.UTC(2023, i, 1))));
}

export function formatIso(iso: string, locale: string, options: Intl.DateTimeFormatOptions): string {
  const ymd = parseIso(iso);
  return ymd ? new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' }).format(toDate(ymd)) : '';
}

/** How a date is written and typed: the order of day, month and year and what separates them. */
export interface DatePattern {
  order: ('d' | 'm' | 'y')[];
  separator: string;
  /** Months by name ("21 Nov 2026") instead of numbers. */
  monthName?: boolean;
}

/** The pattern of a preference (Account > Profile: "dd/mm/yyyy"...), else the locale's own. */
export function datePattern(locale: string, preference?: string | null): DatePattern {
  switch (preference) {
    case 'dd/mm/yyyy':
      return { order: ['d', 'm', 'y'], separator: '/' };
    case 'mm/dd/yyyy':
      return { order: ['m', 'd', 'y'], separator: '/' };
    case 'yyyy-mm-dd':
      return { order: ['y', 'm', 'd'], separator: '-' };
    case 'd mmm yyyy':
      return { order: ['d', 'm', 'y'], separator: ' ', monthName: true };
    default:
      break;
  }
  try {
    const parts = new Intl.DateTimeFormat(locale, { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'UTC' }).formatToParts(
      new Date(Date.UTC(2026, 10, 21)),
    );
    const order = parts
      .filter((part) => part.type === 'day' || part.type === 'month' || part.type === 'year')
      .map((part) => (part.type === 'day' ? 'd' : part.type === 'month' ? 'm' : 'y')) as DatePattern['order'];
    const literal = parts.find((part) => part.type === 'literal')?.value.trim() || '/';
    return order.length === 3 ? { order, separator: literal.length === 1 ? literal : '/' } : { order: ['d', 'm', 'y'], separator: '/' };
  } catch {
    return { order: ['d', 'm', 'y'], separator: '/' };
  }
}

/** "dd/mm/yyyy": the pattern as a placeholder. */
export function patternHint(pattern: DatePattern): string {
  const names = { d: pattern.monthName ? 'd' : 'dd', m: pattern.monthName ? 'mmm' : 'mm', y: 'yyyy' };
  return pattern.order.map((part) => names[part]).join(pattern.separator);
}

export function formatPattern(iso: string, pattern: DatePattern, locale: string): string {
  const ymd = parseIso(iso);
  if (!ymd) return '';
  const months = pattern.monthName ? monthNames(locale, 'short') : null;
  const values = {
    d: pattern.monthName ? String(ymd.d) : pad(ymd.d),
    m: months ? months[ymd.m - 1] : pad(ymd.m),
    y: pad(ymd.y, 4),
  };
  return pattern.order.map((part) => values[part]).join(pattern.separator);
}

/**
 * A typed date in `pattern` ("21/11/2026", "21.11.26", "21 nov 2026"), or ISO ("2026-11-21").
 * Two-digit years are 20xx. Returns ISO text, or null when it is not a date.
 */
export function parseTyped(input: string, pattern: DatePattern, locale: string): string | null {
  const value = input.trim();
  if (!value) return null;
  const iso = parseIso(value);
  if (iso) return toIso(iso);
  const tokens = value.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  if (tokens.length !== 3) return null;
  const months = monthNames(locale, 'short').map((name) => name.toLowerCase().replace(/\.$/, ''));
  const longMonths = monthNames(locale, 'long').map((name) => name.toLowerCase());
  const english = monthNames('en', 'short').map((name) => name.toLowerCase());
  const named = tokens.findIndex((token) => /\p{L}/u.test(token));
  let order = pattern.order;
  if (named >= 0) {
    // "Nov 21 2026" or "21 Nov 2026": the word is the month wherever it is.
    const rest = order.filter((part) => part !== 'm');
    order = [...rest];
    order.splice(named, 0, 'm');
  }
  const parts: Partial<Ymd> = {};
  for (let i = 0; i < 3; i += 1) {
    const token = tokens[i].toLowerCase();
    const kind = order[i];
    if (kind === 'm' && /\p{L}/u.test(token)) {
      const index = [months, longMonths, english].map((list) => list.findIndex((name) => name.startsWith(token.slice(0, 3)))).find((at) => at >= 0);
      if (index === undefined || index < 0) return null;
      parts.m = index + 1;
    } else if (/^\d+$/.test(token)) {
      const number = Number(token);
      if (kind === 'y') parts.y = token.length <= 2 ? 2000 + number : number;
      else parts[kind] = number;
    } else {
      return null;
    }
  }
  const ymd = { y: parts.y ?? 0, m: parts.m ?? 0, d: parts.d ?? 0 };
  return isValidYmd(ymd) ? toIso(ymd) : null;
}
