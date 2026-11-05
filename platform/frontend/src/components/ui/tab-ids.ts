/** Ids that tie a tab to its panel (`aria-controls` / `aria-labelledby`). */
export function tabPanelId(prefix: string, id: string): string {
  return `${prefix}-panel-${id}`;
}

export function tabId(prefix: string, id: string): string {
  return `${prefix}-tab-${id}`;
}
