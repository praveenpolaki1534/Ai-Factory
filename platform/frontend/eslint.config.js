import js from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import prettier from "eslint-config-prettier";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

export default defineConfig([
  globalIgnores(["dist", "coverage", "playwright-report", "test-results", "src/api/schema.gen.ts"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.strictTypeChecked,
      tseslint.configs.stylisticTypeChecked,
      reactHooks.configs.flat["recommended-latest"],
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  {
    // The 3D office mutates three.js objects (materials, camera, controls, buffers) inside
    // useFrame callbacks and effects: that is React Three Fiber's intended imperative model,
    // which the React Compiler immutability analysis cannot express. Scoped to the scene only;
    // every other hooks rule still applies.
    files: ["src/features/office/scene/**/*.{ts,tsx}"],
    rules: { "react-hooks/immutability": "off" },
  },
  prettier,
]);
