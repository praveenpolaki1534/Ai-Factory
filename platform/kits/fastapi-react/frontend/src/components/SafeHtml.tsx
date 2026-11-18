import DOMPurify from 'dompurify';
import { useMemo } from 'react';

// A link that opens a new tab must not give that page a handle on this one.
DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A' && node.getAttribute('target') === '_blank') {
    node.setAttribute('rel', 'noopener noreferrer');
  }
});

export interface SafeHtmlProps {
  /** Rich text from the API (lesson content, instructions, descriptions...). */
  html: string | null | undefined;
  className?: string;
  as?: 'div' | 'span' | 'section' | 'article';
}

/**
 * Shows rich text, cleaned again in the browser (DOMPurify): no script, event handler, iframe
 * or `javascript:` link runs, whatever the server sent. This is the only place the app sets HTML:
 * never use `dangerouslySetInnerHTML` anywhere else (the linter refuses it).
 *
 *   <SafeHtml html={lesson.content} className="prose" />
 */
export function SafeHtml({ html, className, as: Tag = 'div' }: SafeHtmlProps) {
  const clean = useMemo(
    () => DOMPurify.sanitize(html ?? '', { USE_PROFILES: { html: true }, ADD_ATTR: ['target'] }),
    [html],
  );
  return <Tag className={className} dangerouslySetInnerHTML={{ __html: clean }} />;
}
