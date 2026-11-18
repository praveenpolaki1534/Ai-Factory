import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { SafeHtml } from './SafeHtml';

describe('SafeHtml', () => {
  it('keeps the formatting and drops what would run', () => {
    const { container } = render(
      <SafeHtml
        html={
          '<p onclick="steal()">Read <strong>chapter 2</strong></p><script>alert(1)</script>' +
          '<img src="x" onerror="alert(1)"><a href="javascript:alert(1)">bad</a>' +
          '<a href="https://example.com" target="_blank">good</a><iframe src="https://evil.example"></iframe>'
        }
      />,
    );
    const html = container.innerHTML;
    expect(container.querySelector('strong')?.textContent).toBe('chapter 2');
    for (const gone of ['onclick', '<script', 'onerror', 'javascript:', '<iframe']) {
      expect(html).not.toContain(gone);
    }
    const link = container.querySelector('a[href="https://example.com"]');
    expect(link?.getAttribute('rel')).toBe('noopener noreferrer');
  });

  it('shows nothing for an empty value', () => {
    const { container } = render(<SafeHtml html={null} />);
    expect(container.firstElementChild?.innerHTML).toBe('');
  });
});
