/** Path helpers: glob matching for task `owned_paths` and Monaco language ids. */

const cache = new Map<string, RegExp>();

/**
 * `backend/app/orders/**` and `backend/tests/test_orders*.py` style globs (08 §A7.2).
 * `**` spans directories, `*` and `?` stay inside one segment.
 */
export function globToRegExp(glob: string): RegExp {
  const cached = cache.get(glob);
  if (cached) return cached;
  let source = "";
  for (let i = 0; i < glob.length; i += 1) {
    const char = glob.charAt(i);
    if (char === "*") {
      if (glob.charAt(i + 1) === "*") {
        const slash = glob.charAt(i + 2) === "/";
        source += slash ? "(?:.*/)?" : ".*";
        i += slash ? 2 : 1;
      } else {
        source += "[^/]*";
      }
    } else if (char === "?") {
      source += "[^/]";
    } else {
      source += char.replace(/[.+^${}()|[\]\\]/g, "\\$&");
    }
  }
  const regex = new RegExp(`^${source}$`);
  cache.set(glob, regex);
  return regex;
}

export function matchesGlob(path: string, glob: string): boolean {
  return globToRegExp(glob).test(path);
}

/** Whether files under `dir` may match `glob` (used to mark folders in the tree). */
export function dirMayMatch(dir: string, glob: string): boolean {
  if (!dir) return true;
  const fixed = glob.split(/[*?]/)[0] ?? "";
  const prefix = `${dir}/`;
  return fixed.startsWith(prefix) || prefix.startsWith(fixed);
}

export function baseName(path: string): string {
  const index = path.lastIndexOf("/");
  return index < 0 ? path : path.slice(index + 1);
}

export function parentPath(path: string): string {
  const index = path.lastIndexOf("/");
  return index < 0 ? "" : path.slice(0, index);
}

const BY_EXTENSION: Record<string, string> = {
  ts: "typescript",
  tsx: "typescript",
  mts: "typescript",
  cts: "typescript",
  js: "javascript",
  jsx: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  json: "json",
  md: "markdown",
  markdown: "markdown",
  py: "python",
  php: "php",
  java: "java",
  kt: "kotlin",
  kts: "kotlin",
  cs: "csharp",
  go: "go",
  rs: "rust",
  rb: "ruby",
  sql: "sql",
  html: "html",
  htm: "html",
  vue: "html",
  css: "css",
  scss: "scss",
  less: "less",
  yml: "yaml",
  yaml: "yaml",
  xml: "xml",
  sh: "shell",
  bash: "shell",
  ps1: "powershell",
  toml: "ini",
  ini: "ini",
  env: "ini",
  graphql: "graphql",
  gql: "graphql",
  swift: "swift",
  dart: "dart",
  scala: "scala",
  c: "c",
  h: "c",
  cpp: "cpp",
  hpp: "cpp",
};

const API_LANGUAGES: Record<string, string> = {
  python: "python",
  typescript: "typescript",
  javascript: "javascript",
  php: "php",
  java: "java",
  go: "go",
  rust: "rust",
  csharp: "csharp",
  "c#": "csharp",
  ruby: "ruby",
  sql: "sql",
  json: "json",
  yaml: "yaml",
  markdown: "markdown",
  html: "html",
  css: "css",
  shell: "shell",
  bash: "shell",
  dockerfile: "dockerfile",
  kotlin: "kotlin",
};

/** Monaco language id from the API's `language` field, else the file name. */
export function languageFor(path: string, apiLanguage?: string | null): string {
  const fromApi = apiLanguage ? API_LANGUAGES[apiLanguage.toLowerCase()] : undefined;
  if (fromApi) return fromApi;
  const name = baseName(path).toLowerCase();
  if (name === "dockerfile" || name.startsWith("dockerfile.")) return "dockerfile";
  if (name === "makefile") return "makefile";
  if (name.startsWith(".env")) return "ini";
  const dot = name.lastIndexOf(".");
  if (dot < 0) return "plaintext";
  return BY_EXTENSION[name.slice(dot + 1)] ?? "plaintext";
}
