// `npm run lint`: TypeScript's recommended rules, the rules of hooks, and no raw HTML.
import js from '@eslint/js';
import reactHooks from 'eslint-plugin-react-hooks';
import globals from 'globals';
import tseslint from 'typescript-eslint';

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
      // Text from the API is shown as text; rich text only through <SafeHtml> (DOMPurify).
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: 'Show rich text with <SafeHtml html={...} /> from @/components: it is cleaned with DOMPurify.',
        },
      ],
    },
  },
  { files: ['src/components/SafeHtml.tsx'], rules: { 'no-restricted-syntax': 'off' } },
);
