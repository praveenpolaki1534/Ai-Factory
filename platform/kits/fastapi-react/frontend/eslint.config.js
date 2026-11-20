// `npm run lint`: TypeScript's recommended rules, the rules of hooks, no raw HTML, and screens
// built from the design system (no raw form controls outside src/components).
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
    'Use the design system (@/components): Button, IconButton, Input, Select, Textarea, Checkbox, Radio, Switch or SearchField, inside a Field.',
};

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
      'no-restricted-syntax': ['error', NO_RAW_HTML, NO_RAW_CONTROLS],
    },
  },
  // The design system itself draws the native controls; tests may render bare markup.
  {
    files: ['src/components/**/*.tsx', '**/*.test.tsx', 'src/test/**'],
    rules: { 'no-restricted-syntax': ['error', NO_RAW_HTML] },
  },
  { files: ['src/components/SafeHtml.tsx'], rules: { 'no-restricted-syntax': 'off' } },
);
