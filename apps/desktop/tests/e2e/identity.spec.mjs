import { test, expect } from '@playwright/test';

const base = { version: 1, name: 'Jarvis', tone: 'neutro', traits: { curioso: 70, preciso: 80, protetor: 75, eficiente: 80, 'empático': 65, 'crítico': 50 }, values: ['Ser honesto.'], limits: ['Não finjo sentimentos.'], about: '' };
const status = {
  identity: base, default: base, saved: false, problem: '', preface: 'Nome do assistente: Jarvis. Tom: neutro e claro.',
  statement: 'Esta é uma descrição que você escreve e edita. Não são sentimentos nem consciência.',
  tones: { neutro: 'neutro e claro', direto: 'direto e objetivo' },
  traits: { curioso: 'explora', preciso: 'exato', protetor: 'avisa', eficiente: 'direto', 'empático': 'reconhece', 'crítico': 'questiona' },
  limits: { name: 40, item: 100, items: 6, about: 400, preface: 1500 },
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'identity') {
        if (args.action === 'read') return value;
        if (args.action === 'preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { changes: [{ field: 'name', before: 'Jarvis', after: args.parameters.identity.name }], preface: `Nome do assistente: ${args.parameters.identity.name}`, target: '/p/identity.json', effect: 'Grava o perfil. Nenhuma permissão muda.' } };
        throw new Error(`identity ${args.action}`);
      }
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, status);
});

test('editing the identity only reviews it; nothing is written before a confirmation', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Identidade do Jarvis — nome, tom, valores e limites').click();
  await page.getByLabel('Nome', { exact: true }).fill('Ana');
  await page.getByLabel('Tom').selectOption('direto');
  await page.getByRole('button', { name: 'Revisar alterações' }).click();
  await expect(page.getByText('Salvar a identidade')).toBeVisible();
  const call = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(call.identity.name).toBe('Ana');
  expect(call.identity.tone).toBe('direto');
  const writes = await page.evaluate(() => window.calls.filter(c => c.command === 'identity' && !['read', 'preview'].includes(c.args.action)).length);
  expect(writes).toBe(0);
});
