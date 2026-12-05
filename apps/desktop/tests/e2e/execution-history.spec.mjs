import { test, expect } from '@playwright/test';

const history = {
  window: { days: 30, zone: 'America/Sao_Paulo', total: 2 },
  counts: { confirmed: 1, failed: 0, uncertain: 1, dispatched: 0 },
  entries: [
    { id: 'r2', occurred_at: '2030-01-10T12:00:00+00:00', local_time: '10/01/2030 09:00', origin: 'conversation', origin_label: 'Conversa', action: 'Silenciar ou reativar o som', key: 'media:set_mute', state: 'uncertain', state_label: 'incerta — confira antes de repetir', executed: true, message: 'Executor interrompido.' },
    { id: 'r1', occurred_at: '2030-01-10T11:00:00+00:00', local_time: '10/01/2030 08:00', origin: 'panel', origin_label: 'Painel', action: 'Criar nota', key: 'notes:create', state: 'confirmed', state_label: 'confirmada', executed: true, message: 'Nota local salva.' },
  ],
  truncated: false, how: 'Lido agora do registro local.',
};
const undo = { entries: [{ label: 'Excluir a nota que você acabou de criar', minutes_left: 12, origin: 'panel' }], ttl_minutes: 15, depth: 5 };

test.beforeEach(async ({ page }) => {
  await page.addInitScript(([value, list]) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        project_notebook: { goal: '', decisions: [], next_steps: [] }, execution_history: value, undo_entries: list,
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, [history, undo]);
});

test('history is read only when asked, with filters, and undo stays a reviewed step in Conversa', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.')).toBeVisible();
  await page.getByRole('button', { name: 'Visão geral Hoje' }).click();
  await page.getByText('Histórico de execução e desfazer').click();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'execution_history').length)).toBe(0);
  await page.getByLabel('Dias do histórico').selectOption('30');
  await page.getByLabel('Resultado').selectOption('uncertain');
  await page.getByLabel('Origem').selectOption('panel');
  await page.getByRole('button', { name: 'Consultar histórico' }).click();
  await expect(page.getByText('Há ações incertas.')).toBeVisible();
  await expect(page.getByRole('table').getByText('Criar nota')).toBeVisible();
  await expect(page.getByText('Excluir a nota que você acabou de criar')).toBeVisible();
  const call = await page.evaluate(() => window.calls.find(c => c.command === 'execution_history').args);
  expect(call).toMatchObject({ days: 30, outcome: 'uncertain', origin: 'panel', skipped: false });
  expect(call.zone.length).toBeGreaterThan(0);
  const commands = await page.evaluate(() => window.calls.map(c => c.command));
  expect(commands.filter(name => name.startsWith('confirm_') || name === 'submit_turn')).toEqual([]);
});
