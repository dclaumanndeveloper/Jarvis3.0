import { test, expect } from '@playwright/test';

const report = {
  window: { days: 30, confirmed_events: 12, zone: 'America/Sao_Paulo' }, enough_data: true, how: 'Calculado agora, só nomes de ação.',
  top: [{ label: 'criar nota', key: 'notes:create', count: 8, confirmed: 7, dispatched: 0, failed: 1, uncertain: 0 }],
  insights: { routines: [{ title: 'Criar nota por volta das 08h em 5 dias diferentes', detail: 'Em 6 dia(s).', suggestion: 'agende todo dia às 08:00 ...' }], sequences: [], friction: [], abandoned: [] },
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        project_notebook: { goal: '', decisions: [], next_steps: [] }, usage_insights: value,
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, report);
});

test('patterns are computed only when asked, with the chosen period and the local time zone', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: 'Visão geral Hoje' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByText('Padrões do seu histórico').click();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'usage_insights').length)).toBe(0);
  await page.locator('details').filter({ hasText: 'Padrões do seu histórico' }).getByLabel('Período').selectOption('60');
  await page.getByRole('button', { name: 'Calcular padrões' }).click();
  await expect(page.getByText('Criar nota por volta das 08h')).toBeVisible();
  await expect(page.getByRole('table').getByText('criar nota')).toBeVisible();
  const call = await page.evaluate(() => window.calls.find(c => c.command === 'usage_insights').args);
  expect(call.days).toBe(60);
  expect(call.zone.length).toBeGreaterThan(0);
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'usage_insights').length)).toBe(1);
});
