import { test, expect } from './fixtures.mjs';

test.beforeEach(async ({ page }) => {
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    return url.hostname === '127.0.0.1' ? route.continue() : route.abort();
  });
  await page.addInitScript(() => {
    window.calls = [];
    window.microphoneRequests = 0;
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: {
      getUserMedia: async () => { window.microphoneRequests++; throw new Error('Real devices forbidden in this test'); },
    } });
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'conversation_commands') {
        if (location.search.includes('uncertain')) throw new Error('Synthetic lost response');
        return { state: 'confirmed', message: 'Synthetic receipt', history_recorded: true };
      }
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [],
        list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
        productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic: disabled', ready: false },
        speech_status: { detail: 'Synthetic: disabled', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  });
});

test('startup with the voice paused loads the project without requesting effects or microphone', async ({ page }) => {
  // Voice is always on by default (see WAKE_OPT_IN.md); a paused microphone must stay untouched.
  await page.addInitScript(() => localStorage.setItem('jarvis.voice', 'false'));
  await page.goto('/');
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Conversa', exact: true, level: 1 })).toBeVisible();
  // There is no hamburger menu: the palette is the way to every screen, and it only opens on request.
  await expect(page.getByRole('button', { name: 'Abrir navegação' })).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: 'Ir para' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Ir para uma tela' }).click();
  await expect(page.getByRole('dialog', { name: 'Ir para' }).getByRole('option', { name: /Visão geral/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Ir para' })).toHaveCount(0);
  expect(await page.evaluate(() => window.calls.some(c => /confirm|transcribe|submit|capture/.test(c.command)))).toBe(false);
  expect(await page.evaluate(() => window.microphoneRequests)).toBe(0);
});

for (const action of ['confirm', 'discard']) {
  test(`review requires explicit ${action} and sends one approval`, async ({ page }) => {
    await page.goto('/tests/e2e/review.html');
    expect(await page.evaluate(() => window.calls.length)).toBe(0);
    await page.getByRole('button', { name: action === 'confirm' ? 'Confirmar somente este comando' : 'Descartar comando', exact: true }).click();
    await expect(page.getByText('Revisão encerrada')).toBeVisible();
    expect(await page.evaluate(() => window.calls)).toEqual([{ command: 'conversation_commands', args: { action, approvalId: 'synthetic-approval', projectId: 'synthetic' } }]);
  });
}

test('lost confirmation cannot be retried', async ({ page }) => {
  await page.goto('/tests/e2e/review.html?uncertain');
  const confirm = page.getByRole('button', { name: 'Confirmar somente este comando', exact: true });
  await confirm.click();
  await expect(confirm).toBeDisabled();
  await expect(page.getByRole('status')).toContainText('Não há nova tentativa automática');
  expect(await page.evaluate(() => window.calls.length)).toBe(1);
});
