import { test, expect } from './fixtures.mjs';

function install(page) {
  return page.addInitScript(() => {
    window.__calls = [];
    const values = {
      core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
      productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
      voice_status: { detail: 'simulado', ready: false }, speech_status: { detail: 'Worker Piper local pronto.', ready: true },
      voice_preferences: {}, piper_voices: [], model_catalog: { how: '', others: [], voice: [] },
      list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
    };
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => { window.__calls.push({ command, args }); return values[command] ?? null; }, transformCallback: () => 1 };
  });
}

test('the floating orb window draws only the sphere, with no menus, and closes on double click', async ({ page }) => {
  await install(page);
  await page.goto('/#orb');
  const orb = page.getByRole('img', { name: /Jarvis flutuante/ });
  await expect(orb).toBeVisible();
  await expect(page.getByRole('navigation')).toHaveCount(0);
  await expect(page.getByRole('button')).toHaveCount(0);
  expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe('rgba(0, 0, 0, 0)');
  expect(await page.evaluate(() => window.__calls.map(call => call.command).filter(name => name === 'core_health' || name === 'submit_turn').length)).toBe(0);
  await orb.dblclick();
  await expect.poll(() => page.evaluate(() => window.__calls.filter(call => call.command === 'close_orb_window').length)).toBe(1);
});

test('the voice dialog opens and closes the floating orb through its own commands', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Voz do Jarvis' }).click();
  const dialog = page.getByRole('dialog', { name: /Voz do Jarvis/ });
  await dialog.getByRole('button', { name: 'Abrir orb flutuante' }).click();
  await expect(dialog.getByRole('button', { name: 'Fechar orb flutuante' })).toHaveAttribute('aria-pressed', 'true');
  await dialog.getByRole('button', { name: 'Fechar orb flutuante' }).click();
  await expect(dialog.getByRole('button', { name: 'Abrir orb flutuante' })).toBeVisible();
  const names = await page.evaluate(() => window.__calls.map(call => call.command).filter(name => name.endsWith('orb_window')));
  expect(names).toEqual(['open_orb_window', 'close_orb_window']);
});
