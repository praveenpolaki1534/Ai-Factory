import type { FileTree } from "@/api/contract";
import { isMarkdownPath } from "@/features/files/markdown-view";

/** The documents generated at delivery, listed first when the repository has them. */
export const GENERATED_FIRST = [
  "docs/API.md",
  "docs/DATA_MODEL.md",
  "docs/RELEASE_NOTES.md",
  "delivery/RELEASE_REPORT.md",
];
/** The Markdown files of the listed trees: the generated ones first, the rest by path. */
export function markdownDocuments(trees: readonly (FileTree | undefined)[]): string[] {
  const paths = new Set<string>();
  for (const tree of trees) {
    for (const entry of tree?.entries ?? []) {
      if (entry.type === "file" && isMarkdownPath(entry.path)) paths.add(entry.path);
    }
  }
  const first = GENERATED_FIRST.filter((p) => paths.has(p));
  const rest = [...paths].filter((p) => !first.includes(p)).sort((a, b) => a.localeCompare(b));
  return [...first, ...rest];
}
