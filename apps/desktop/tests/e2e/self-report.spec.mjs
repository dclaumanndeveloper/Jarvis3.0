import { test, expect } from '@playwright/test';

const report = {
  window: { days: 30, confirmed_events: 9, zone: 'UTC' }, statement: 'Sou um programa. Não tenho experiências, sentimentos nem consciência.',
  reflection: ['Nos últimos 30 dias vejo 9 ações.'], how: 'Calculado agora.',
  functional_state: { dominant: 'frustração', note: 'Indicador, não é um sentimento.', tone_hint: 'Seja direto e ofereça uma alternativa.', states: [{ name: 'frustração', level: 0.66, why: '3 ocorrência(s): ações que falharam.' }] },
  latency: { since: '2030-01-01T00:00:00+00:00', samples: 4, note: 'Fica só na memória.', actions: [{ label: 'criar nota', key: 'notes:create', count: 4, mean_ms: 12.5, p50_ms: 10, p95_ms: 30, max_ms: 31, uncertain: 0, failed: 1 }] },
  self_knowledge: { limits: ['Não sinto nada.'], actions: [{ label: 'criar nota', key: 'notes:create', attempts: 9, confirmed: 6, interval: [0.35, 0.88], verdict: 'resultado misto', how: '6 de 9 confirmadas; entre 35% e 88%.' }] },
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
        project_notebook: { goal: '', decisions: [], next_steps: [] }, self_report: value,
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, report);
});

test('the self report is computed only when asked and shows its arithmetic and its disclaimers', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: 'Visão geral Hoje' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByText('Estado e autoconhecimento do Jarvis').click();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'self_report').length)).toBe(0);
  await page.getByLabel('Período').last().selectOption('14');
  await page.getByRole('button', { name: 'Consultar', exact: true }).click();
  await expect(page.getByText('Estado funcional: frustração')).toBeVisible();
  await expect(page.getByText('Dica de tom sugerida')).toBeVisible();
  await expect(page.getByText('resultado misto')).toBeVisible();
  await expect(page.getByText('Não sinto nada.')).toBeVisible();
  await expect(page.getByText('Tempo de execução das ações')).toBeVisible();
  await expect(page.getByText('30 ms')).toBeVisible();
  const call = await page.evaluate(() => window.calls.find(c => c.command === 'self_report').args);
  expect(call.days).toBe(14);
  expect(call.zone.length).toBeGreaterThan(0);
});
