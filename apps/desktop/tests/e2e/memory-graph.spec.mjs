import { test, expect } from '@playwright/test';

const graph = {
  nodes: [
    { id: 'n1', source: 'note', title: 'Viagem para Curitiba', degree: 2, group: 0 },
    { id: 't1', source: 'task', title: 'Orçamento da viagem', degree: 1, group: 0 },
    { id: 'c1', source: 'conversation', title: 'Dúvida', degree: 1, group: 0 },
    { id: 'n2', source: 'note', title: '<b>Receita</b> de bolo', degree: 0, group: 1 },
  ],
  edges: [
    { a: 'n1', b: 't1', score: 2.2, terms: ['hotel', 'viagem', 'orçamento'] },
    { a: 'n1', b: 'c1', score: 1.5, terms: ['curitiba', 'viagem'] },
  ],
  groups: [3, 1],
  stats: { nodes: 4, edges: 2, linked: 3, isolated: 1 },
  note: 'Ligações por palavras em comum, não por significado. Nada é gravado, enviado a um modelo ou alterado.',
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'memory_graph') return value;
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        list_memory: [], get_memory_settings: { conversation_retention: 100 }, search_memory: [],
        memory_maintenance: { counts: {}, excluded: 0, conversation_retention: 100, frozen: false, can_rollback: false, snapshot_at: null },
        semantic_memory: { settings: { enabled: false, model: '', url: '' }, state: 'disabled', indexed: 0, message: '' },
      };
      if (!(command in responses)) return null;
      return responses[command];
    } };
  }, graph);
});

async function open(page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Memória/ }).first().click();
  await page.getByText('Mapa de relações — itens que falam das mesmas coisas').click();
}

test('nothing is computed until the user asks, then the map and an accessible list appear', async ({ page }) => {
  await open(page);
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'memory_graph').length)).toBe(0);
  await page.getByRole('button', { name: 'Montar mapa' }).click();
  await expect(page.getByText('4 itens, 2 ligações, 3 com ligação e 1 sem nenhuma.')).toBeVisible();
  await expect(page.getByRole('img', { name: /Mapa com 4 itens e 2 ligações/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /Nota: Viagem para Curitiba — 2 ligações/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /sem ligações/ })).toBeVisible();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'memory_graph').length)).toBe(1);
});

test('selecting an item lists what links to it and the shared words; titles are shown as text', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: 'Montar mapa' }).click();
  await page.getByRole('button', { name: /Nota: Viagem para Curitiba/ }).click();
  await expect(page.getByText(/Tarefa: Orçamento da viagem — palavras em comum: hotel, viagem, orçamento/)).toBeVisible();
  await expect(page.getByText(/Conversa: Dúvida — palavras em comum: curitiba, viagem/)).toBeVisible();
  await expect(page.getByRole('button', { name: /<b>Receita<\/b> de bolo/ })).toBeVisible();
  expect(await page.locator('b', { hasText: 'Receita' }).count()).toBe(0);
});
