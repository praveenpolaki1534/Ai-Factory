// `npm run lint`: TypeScript's recommended rules, the rules of hooks, no raw HTML, and screens
// built from the design system (no raw form controls or browser pickers outside src/components).
import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import globals from 'globals';
import tseslint from 'typescript-eslint';

// Text from the API is shown as text; rich text only through <SafeHtml> (DOMPurify).
const NO_RAW_HTML = {
  selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
  message: 'Show rich text with <SafeHtml html={...} /> from @/components: it is cleaned with DOMPurify.',
};
// One look for every control: the kit's components carry the heights, states and labels.
const NO_RAW_CONTROLS = {
  selector: 'JSXOpeningElement[name.name=/^(button|input|select|textarea)$/]',
  message:
    'Use the design system (@/components): Button, IconButton, Input, Select, MultiSelect, Combobox, Textarea, Checkbox, Radio, Switch or SearchField, inside a Field.',
};
// The browsers' own pickers look different in each browser and cannot be styled.
const PICKERS = 'date|datetime-local|month|week|time|file|number';
const PICKER_MESSAGE =
  'Use DatePicker, DateRangePicker, MonthPicker, TimePicker, FileDropzone or FileInput, or NumberInput from @/components instead of a browser picker.';
const NO_PICKER_INPUTS = [
  {
    selector: `JSXOpeningElement[name.name='Input'] > JSXAttribute[name.name='type'][value.value=/^(${PICKERS})$/]`,
    message: PICKER_MESSAGE,
  },
  {
    selector: `JSXOpeningElement[name.name='Input'] > JSXAttribute[name.name='type'] > JSXExpressionContainer > Literal[value=/^(${PICKERS})$/]`,
    message: PICKER_MESSAGE,
  },
];
const PASSWORD_MESSAGE = 'Use PasswordInput from @/components: it has the show/hide button and an optional strength meter.';
const NO_PASSWORD_INPUTS = [
  {
    selector: "JSXOpeningElement[name.name='Input'] > JSXAttribute[name.name='type'][value.value='password']",
    message: PASSWORD_MESSAGE,
  },
  {
    selector: "JSXOpeningElement[name.name='Input'] > JSXAttribute[name.name='type'] > JSXExpressionContainer > Literal[value='password']",
    message: PASSWORD_MESSAGE,
  },
];

export default tseslint.config(
  { ignores: ['dist', 'coverage', 'node_modules'] },
  {
    files: ['**/*.{ts,tsx}'],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: { ecmaVersion: 2022, globals: { ...globals.browser, ...globals.node } },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      'no-restricted-syntax': ['error', NO_RAW_HTML, NO_RAW_CONTROLS, ...NO_PICKER_INPUTS, ...NO_PASSWORD_INPUTS],
    },
  },
  // The sign-in pages move to PasswordInput with their own restyle (see design-system.test.ts).
  {
    files: ['src/auth/LoginPage.tsx', 'src/auth/RegisterPage.tsx'],
    rules: { 'no-restricted-syntax': ['error', NO_RAW_HTML, NO_RAW_CONTROLS, ...NO_PICKER_INPUTS] },
  },
  // The design system itself draws the native controls; tests may render bare markup.
  {
    files: ['src/components/**/*.tsx', '**/*.test.tsx', 'src/test/**'],
    rules: { 'no-restricted-syntax': ['error', NO_RAW_HTML] },
  },
  { files: ['src/components/SafeHtml.tsx'], rules: { 'no-restricted-syntax': 'off' } },
);
