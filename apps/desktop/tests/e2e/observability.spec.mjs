import { test, expect } from '@playwright/test';

const report = {
  stages: {
    turns: 3, slowest_stage: 'respond',
    stages: [
      { stage: 'receive', label: 'Receber e registrar o turno', count: 3, mean_ms: 1, p50_ms: 1, p95_ms: 2, max_ms: 2 },
      { stage: 'respond', label: 'Gerar a resposta', count: 3, mean_ms: 120, p50_ms: 80, p95_ms: 300, max_ms: 300 },
    ],
    paths: [{ path: 'local_ai', label: 'IA local', count: 3, mean_ms: 121, p50_ms: 81, p95_ms: 302, max_ms: 302 }],
    how: 'Cada turno marca o início e o fim de cada etapa.',
  },
  breakers: {
    open: 1, how: 'Um disjuntor abre depois de falhas seguidas.',
    breakers: [{ name: 'local_ai_conversation', label: 'IA local da Conversa', enforced: true, state: 'open', consecutive_failures: 3, threshold: 3, cooldown_s: 60, retry_in_s: 42, successes: 0, failures: 3, opens: 1, skipped: 2, changed_at: '2030-01-10T12:00:00+00:00' }],
  },
  events: {
    total: 2, kept: 2, dropped: 0, last_hour: 2, severity: 'watch', levels: { info: 0, warning: 2, error: 0 },
    top_codes: [{ code: 'breaker.local_ai_conversation_open', count: 1 }, { code: 'history.invalid_history_request', count: 1 }],
    recent: [{ at: '2030-01-10T12:00:00+00:00', level: 'warning', source: 'breaker', code: 'local_ai_conversation_open' }],
    how: 'Só nível, origem e código.',
  },
  note: 'Calculada só quando você consulta.',
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript((value) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        project_notebook: { goal: '', decisions: [], next_steps: [] }, observability: value,
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, report);
});

test('observability is read only when asked and shows stages, breakers and the own log by code', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: 'Visão geral Hoje' }).click();
  await expect(page.getByText('Core local conectado.')).toBeVisible();
  await page.getByText('Observabilidade do Jarvis').click();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'observability').length)).toBe(0);
  await page.getByRole('button', { name: 'Consultar observabilidade' }).click();
  await expect(page.getByRole('table', { name: 'Duração por etapa, em milissegundos' }).getByText('Gerar a resposta')).toBeVisible();
  await expect(page.getByRole('table', { name: 'Estado dos disjuntores' }).getByText('nova tentativa em 42 s')).toBeVisible();
  await expect(page.getByText('history.invalid_history_request')).toBeVisible();
  const commands = await page.evaluate(() => window.calls.map(c => c.command));
  expect(commands.filter(name => name.startsWith('confirm_') || name === 'submit_turn')).toEqual([]);
});
