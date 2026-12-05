import { test, expect } from '@playwright/test';

const account = (label, extra = {}) => ({ connected: true, label, writable: true, client_id: 'cid', snapshot: null, catalog: null, ...extra });
const catalog = { catalog_id: 'c1', partial: false, calendars: [
  { id: 'AAMkDEFAULT=', name: 'Calendário', default: true, can_edit: true },
  { id: 'AAMkTEAM=', name: 'Equipe', default: false, can_edit: false },
  { id: 'AAMkSHARED=', name: 'Compartilhado', default: false, can_edit: true },
] };
const status = {
  busy: false, message: 'Sem acesso externo ao iniciar.', configuration_error: null, auth_provider: null, operations: [],
  accounts: { google: account('g@example.invalid'), outlook: account('o@example.invalid', { catalog }) },
};

function install(page) {
  return page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'external_calendars') {
        if (args.action === 'read') return value;
        if (args.action === 'discard') return { message: 'ok' };
        if (args.action === 'preview') {
          const p = args.parameters;
          const found = p.calendar ? (value.accounts.outlook.catalog.calendars.find(c => c.id === p.calendar) ?? { id: p.calendar, name: p.calendar }) : null;
          return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { provider: p.provider, action: p.action, account: 'conta@example.invalid',
            calendar: found && { id: found.id, name: found.name, can_edit: found.can_edit },
            spec: p.action === 'create' ? { title: p.title, body: p.body, location: p.location, start: p.start, end: p.end } : undefined,
            query: p.action === 'list' ? { start: '2030-01-01T00:00:00Z', end: '2030-01-02T00:00:00Z' } : undefined } };
        }
        throw new Error(`external_calendars ${args.action}`);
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
}

async function open(page, provider) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Tarefas/ }).first().click();
  await page.getByText('Calendários externos — Google Calendar e Outlook').click();
  await page.getByRole('button', { name: provider === 'outlook' ? /Outlook/ : /Google/, pressed: undefined }).first().click();
}
const preview = page => page.evaluate(() => window.calls.filter(c => c.args && c.args.action === 'preview').map(c => c.args.parameters));
const effects = page => page.evaluate(() => window.calls.filter(c => c.command === 'external_calendars' && !['read', 'preview', 'discard'].includes(c.args.action)).length);

test('outlook: the listed calendar is chosen and sent by id, only as a reviewed read when readonly', async ({ page }) => {
  await install(page);
  await open(page, 'outlook');
  const select = page.getByLabel(/Calendário de destino/);
  await expect(select.locator('option')).toHaveText(['Calendário principal', 'Equipe (só leitura)', 'Compartilhado (editável)']);
  await select.selectOption('AAMkTEAM=');
  await expect(page.getByRole('button', { name: 'Revisar criação do evento' })).toBeDisabled();
  await page.getByRole('button', { name: 'Revisar consulta deste período' }).click();
  await expect(page.getByText(/calendário “Equipe” \(somente consulta\)/)).toBeVisible();
  const sent = (await preview(page))[0];
  expect(sent.calendar).toBe('AAMkTEAM=');
  expect(sent.action).toBe('list');
  expect(await effects(page)).toBe(0);
});

test('outlook: editable secondary calendar stages reviewed create without dispatching', async ({ page }) => {
  await install(page);
  await open(page, 'outlook');
  await page.getByLabel(/Calendário de destino/).selectOption('AAMkSHARED=');
  await page.getByLabel('Título do evento').fill('Reunião compartilhada');
  await page.getByRole('button', { name: 'Revisar criação do evento' }).click();
  await expect(page.getByText(/calendário secundário\/compartilhado “Compartilhado” \(escrita revisada\)/)).toBeVisible();
  const sent = (await preview(page))[0];
  expect(sent.calendar).toBe('AAMkSHARED=');
  expect(sent.action).toBe('create');
  expect(await effects(page)).toBe(0);
});

test('outlook: listing the calendars is its own reviewed, read-only step', async ({ page }) => {
  await install(page);
  await open(page, 'outlook');
  await page.getByRole('button', { name: 'Revisar lista de calendários da conta' }).click();
  await expect(page.getByRole('heading', { name: /Listar calendários/ })).toBeVisible();
  await expect(page.getByText(/só leitura\. O resultado fica em memória por cinco minutos/)).toBeVisible();
  expect((await preview(page))[0].action).toBe('calendars');
  expect(await effects(page)).toBe(0);
});

test('google: a typed calendar id is optional and defaults to the principal calendar', async ({ page }) => {
  await install(page);
  await open(page, 'google');
  await expect(page.getByRole('button', { name: 'Revisar lista de calendários da conta' })).toBeVisible();
  await page.getByRole('button', { name: 'Revisar consulta deste período' }).click();
  expect((await preview(page))[0].calendar).toBe('');
  await page.getByRole('button', { name: /Descartar/ }).first().click().catch(() => {});
  await page.getByLabel(/ID de outro calendário/).fill('equipe@group.calendar.google.com');
  await page.getByRole('button', { name: 'Revisar consulta deste período' }).click();
  const all = await preview(page);
  expect(all[all.length - 1].calendar).toBe('equipe@group.calendar.google.com');
  expect(await effects(page)).toBe(0);
});
