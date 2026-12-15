import { test, expect } from './fixtures.mjs';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis.voice', 'false');
    const values = {
      core_health: { status: 'ok', capabilities: [] },
      conversation_history: [], list_notes: [], list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
      productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
      voice_status: { detail: 'simulado', ready: true }, speech_status: { detail: 'simulado', ready: false },
      list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
    };
    window.__TAURI_INTERNALS__ = { invoke: async command => values[command] ?? null };
  });
});

test('Ctrl+K opens "Ir para", filters by typing and opens the chosen screen with Enter', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.')).toBeVisible({ timeout: 20000 });
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Ir para' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('option')).toHaveCount(13);
  await page.getByLabel('Buscar tela').fill('nota');
  await expect(dialog.getByRole('option')).toHaveCount(1);
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('heading', { name: 'Nova nota' })).toBeVisible();
});

test('the discreet button opens it, arrows pick, and Escape closes without navigating', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.')).toBeVisible({ timeout: 20000 });
  await page.getByRole('button', { name: 'Ir para uma tela' }).click();
  const dialog = page.getByRole('dialog', { name: 'Ir para' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('ArrowDown');
  await expect(dialog.getByRole('option').nth(1)).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(page.getByLabel('Mensagem para Jarvis')).toBeVisible();
});

test('every screen that only the menu reaches can be opened from the palette', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.')).toBeVisible({ timeout: 20000 });
  for (const name of ['Sistema', 'Pesquisa', 'Memória', 'Reuniões', 'Saúde']) {
    await page.keyboard.press('Control+k');
    await page.getByLabel('Buscar tela').fill(name);
    await page.keyboard.press('Enter');
    await expect(page.locator('.topbar h1')).toHaveText(name);
  }
});
