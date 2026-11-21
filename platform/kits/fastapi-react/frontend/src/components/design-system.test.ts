/**
 * The design system is the only way to draw a control: every screen gets the same heights,
 * labels, states and focus rings. Runs with the unit tests (the `unit_tests` gate), so a screen
 * with a raw <input> or a hard-coded colour fails the build, like a failing test.
 */
const sources = import.meta.glob<string>(['../**/*.tsx', '../**/*.css', '!../components/**', '!../**/*.test.tsx', '!../test/**'], {
  query: '?raw',
  import: 'default',
  eager: true,
});

function code(text: string): string {
  // Comments may name the elements they forbid.
  return text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"])\/\/.*$/gm, '$1');
}

function offenders(pattern: RegExp, files: Record<string, string>): string[] {
  return Object.entries(files)
    .filter(([, text]) => pattern.test(code(text)))
    .map(([path]) => path.replace('../', 'src/'));
}

const LEGACY_TYPES = /\btype=\{?\s*["'`](date|datetime-local|month|week|time|file|number|password)["'`]/;

/** The types of every <Input .../> in `text` that is a browser picker. */
function legacyInputs(text: string): string[] {
  return [...text.matchAll(/<Input\b[\s\S]*?\/>/g)].map((element) => LEGACY_TYPES.exec(element[0])?.[1]).filter((type): type is string => Boolean(type));
}

// The sign-in and sign-up pages (src/auth) are restyled with their own owner; they move to
// PasswordInput then. Nothing else may be listed here.
const LEGACY_ALLOWED: Record<string, string[]> = {
  'src/auth/LoginPage.tsx': ['password'],
  'src/auth/RegisterPage.tsx': ['password'],
};

const screens = Object.fromEntries(Object.entries(sources).filter(([path]) => path.endsWith('.tsx')));
const sheets = Object.fromEntries(
  Object.entries(sources).filter(([path]) => path.endsWith('.css') && !path.startsWith('../styles/')),
);

describe('screens use the design system', () => {
  it('finds the screens to check', () => {
    expect(Object.keys(screens)).toEqual(expect.arrayContaining(['../auth/LoginPage.tsx', '../layout/AppShell.tsx']));
  });

  it('renders no raw <button>, <input>, <select> or <textarea> outside src/components', () => {
    // Button, IconButton, LinkButton, Input, Select, Textarea, Checkbox, Radio, Switch, SearchField.
    expect(offenders(/<(button|input|select|textarea)[\s/>]/, screens)).toEqual([]);
  });

  it('uses no browser picker: dates, times, files, numbers and passwords have their own controls', () => {
    // DatePicker, DateRangePicker, MonthPicker, TimePicker, FileDropzone, FileInput, NumberInput,
    // PasswordInput: the native ones look different in every browser and cannot be styled.
    const found = Object.entries(screens).flatMap(([path, text]) =>
      legacyInputs(code(text))
        .filter((type) => !(LEGACY_ALLOWED[path.replace('../', 'src/')] ?? []).includes(type))
        .map((type) => `${path.replace('../', 'src/')}: <Input type="${type}">`),
    );
    expect(found).toEqual([]);
  });

  it('finds a browser picker however the Input is written', () => {
    expect(legacyInputs('<Input\n  value={x}\n  onChange={(e) => set(e.target.value)}\n  type="date"\n/>')).toEqual(['date']);
    expect(legacyInputs("<Input type={'password'} />")).toEqual(['password']);
    expect(legacyInputs('<Input type="email" /><NumberInput />')).toEqual([]);
  });

  it('hard-codes no colour: every colour is a token (var(--color-...))', () => {
    const literal = /['"`]\s*(#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|rgba?\(\s*\d)/;
    expect(offenders(literal, screens)).toEqual([]);
    expect(offenders(/#(?:[0-9a-fA-F]{3}){1,2}\b|rgba?\(\s*\d/, sheets)).toEqual([]);
  });

  it('sets no control height or font size inline: sizes come from controlSize and the tokens', () => {
    expect(offenders(/style=\{\{[^}]*\b(height|fontSize|padding)\s*:/, screens)).toEqual([]);
  });
});
