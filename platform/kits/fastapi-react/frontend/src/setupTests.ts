import '@testing-library/jest-dom/vitest';

import { cleanup, configure } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

// The tests run in build sandboxes that share a machine with other builds: the default 1 s for
// findBy*/waitFor made a busy sandbox fail tests whose screens were fine ("Unable to find …").
configure({ asyncUtilTimeout: 5000 });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});
