/** How a Markdown file shows in the editor: rendered, as source, or both side by side. */
export type MarkdownView = "preview" | "source" | "split";

const STORAGE_KEY = "aifp.files.markdown-view";
const VIEWS: readonly MarkdownView[] = ["preview", "source", "split"];

export function isMarkdownPath(path: string): boolean {
  return /\.(md|markdown|mdown|mkd)$/i.test(path);
}

/** The reader's last choice; Preview when nothing is stored or storage is unavailable. */
export function readMarkdownView(): MarkdownView {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return VIEWS.find((v) => v === stored) ?? "preview";
  } catch {
    return "preview";
  }
}

export function storeMarkdownView(view: MarkdownView) {
  try {
    window.localStorage.setItem(STORAGE_KEY, view);
  } catch {
    // Private windows and blocked storage: the choice lasts until the file is closed.
  }
}
