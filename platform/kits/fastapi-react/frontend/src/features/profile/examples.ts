// Examples beside the format choices: today and a large number, written each way.
const NUMBER_LOCALES: Record<string, string> = {
  '1,234.56': 'en-US',
  '1.234,56': 'de-DE',
  '1 234,56': 'fr-FR',
  '12,34,567.89': 'en-IN',
};

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

/** Today written in `format` ("dd/mm/yyyy"...), or as the locale writes it when there is none. */
export function datePatternExample(locale: string, format: string | null): string {
  const now = new Date();
  const [d, m, y] = [now.getDate(), now.getMonth() + 1, now.getFullYear()];
  try {
    switch (format) {
      case 'dd/mm/yyyy':
        return `${pad(d)}/${pad(m)}/${y}`;
      case 'mm/dd/yyyy':
        return `${pad(m)}/${pad(d)}/${y}`;
      case 'yyyy-mm-dd':
        return `${y}-${pad(m)}-${pad(d)}`;
      case 'd mmm yyyy':
        return `${d} ${new Intl.DateTimeFormat(locale, { month: 'short' }).format(now)} ${y}`;
      default:
        return new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(now);
    }
  } catch {
    return now.toDateString();
  }
}

/** 1234567.89 written in `format`, or as the locale writes it. */
export function numberExample(locale: string, format: string | null): string {
  try {
    return new Intl.NumberFormat((format && NUMBER_LOCALES[format]) || locale, { minimumFractionDigits: 2 }).format(1234567.89);
  } catch {
    return '1,234,567.89';
  }
}
