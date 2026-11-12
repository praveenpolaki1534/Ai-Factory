/** Agent transcript helpers (13 §2.12). */

/** The text of a stored message: `{text}`, content blocks with text, or the JSON itself. */
export function messageText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    const parts = content.map((block: unknown) =>
      typeof block === "object" &&
      block !== null &&
      "text" in block &&
      typeof block.text === "string"
        ? block.text
        : JSON.stringify(block, null, 2),
    );
    return parts.join("\n\n");
  }
  if (typeof content === "object" && content !== null) {
    if (
      "text" in content &&
      typeof content.text === "string" &&
      Object.keys(content).length === 1
    ) {
      return content.text;
    }
    if ("truncated" in content && "head" in content && typeof content.head === "string") {
      return `${content.head}\n… (cut: the stored message is longer than 64 KiB)`;
    }
  }
  return JSON.stringify(content, null, 2);
}
