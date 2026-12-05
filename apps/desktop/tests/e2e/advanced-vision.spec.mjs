import { test, expect } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'local_vision' && args.action === 'read') return { state: 'idle', busy: false, message: 'Nenhuma análise iniciada.', settings: { enabled: true, url: 'http://127.0.0.1:11434', model: 'visual' }, configuration_error: null, result: null };
      if (command === 'local_vision' && args.action === 'discard') return { message: 'Descartado.' };
      if (command === 'face_identity' && args.action === 'read') return { people: [{ id: 'a'.repeat(16), label: 'Diego', created_at: '2030-01-10T12:00:00+00:00' }], problem: '', statement: 'Identificação facial local e opcional.', consent: 'Confirmo o consentimento.', limits: { people: 5, samples: 3, label: 40 }, threshold: 0.92, how: 'LBP uniforme.' };
      if (command === 'face_identity' && args.action === 'discard') return { message: 'Descartado.' };
      if (command === 'face_identity' && args.action === 'preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { title: 'Apagar todos os modelos faciais', details: ['Remove o arquivo inteiro.'], target: 'x', effect: 'Fica só neste computador.' } };
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' }, project_notebook: { goal: '', decisions: [], next_steps: [] },
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  });
});

test('advanced vision opens nothing on its own and face removal needs a reviewed confirmation', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: 'Visão Imagem revisada, análise local' }).click();
  await expect(page.getByText('Visão contínua (opcional, com limite de tempo)')).toBeVisible();
  await expect(page.locator('.capture-indicator')).toHaveCount(0);
  await expect(page.getByText('Diego')).toBeVisible();
  await page.getByRole('button', { name: 'Apagar todos os modelos faciais' }).click();
  await expect(page.getByRole('button', { name: 'Preparar confirmação' })).toBeVisible();
  const commands = await page.evaluate(() => window.calls.map(c => `${c.command}:${c.args?.action ?? ''}`));
  expect(commands.filter(name => name.startsWith('confirm_') || name.includes(':identify') || name.includes(':window_capture'))).toEqual([]);
});
