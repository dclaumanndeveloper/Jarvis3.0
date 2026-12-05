import { test as base, expect } from '@playwright/test';

// The history drawer of the conversation screen is closed by default; most specs drive controls that live in it,
// so they start with it open (the app remembers the choice in localStorage).
export const test = base.extend({
  page: async ({ page }, use) => {
    await page.addInitScript(() => { try { localStorage.setItem('jarvis.history', 'open'); } catch { /* opaque origin */ } });
    await use(page);
  },
});
export { expect };
