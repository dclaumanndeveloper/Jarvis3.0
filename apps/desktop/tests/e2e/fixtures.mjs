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

// The stage has no menu button: every screen is reached through the "Ir para…" palette (Ctrl+K). `filter` is the
// text typed into the search box; the first match is opened, so pass enough of the label to make it the first one.
export async function goTo(page, filter) {
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Ir para' });
  await expect(dialog).toBeVisible();
  await page.getByLabel('Buscar tela').fill(filter);
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
}
