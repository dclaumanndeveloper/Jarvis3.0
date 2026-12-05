import { test, expect } from '@playwright/test';

const event = (id, rsvp) => ({ id, title: `Evento ${id}`, body: 'Texto externo', location: '', start: '2030-01-01T09:00:00Z', end: '2030-01-01T10:00:00Z', etag: '"v1"', editable: false, reason: 'Somente evento simples.', rsvp });
const status = {
  busy: false, message: 'Sem acesso externo ao iniciar.', configuration_error: null, auth_provider: null, operations: [],
  accounts: {
    google: { connected: true, label: 'conta@example.invalid', writable: true, client_id: 'cid', snapshot: { snapshot_id: 's1', partial: false, query: { start: '2030-01-01T00:00:00Z', end: '2030-01-02T00:00:00Z' },
      events: [event('convite', { status: 'needsAction', can_respond: true }), event('aceito', { status: 'accepted', can_respond: true }), event('simples', null)] } },
    outlook: { connected: false, label: 'Nenhuma conta carregada', writable: false, client_id: '', snapshot: null },
  },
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
          return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { provider: 'google', action: 'respond', account: 'conta@example.invalid',
            response: p.response, notify: p.notify, original: value.accounts.google.snapshot.events.find(e => e.id === p.event_id) } };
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

async function open(page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Tarefas/ }).first().click();
  await page.getByText('Calendários externos — Google Calendar e Outlook').click();
}
const effects = page => page.evaluate(() => window.calls.filter(c => c.command === 'external_calendars' && !['read', 'preview', 'discard'].includes(c.args.action)).length);

test('an invitation shows only my own answer and offers the other answers, with notification off by default', async ({ page }) => {
  await install(page);
  await open(page);
  await expect(page.getByText(/Convite recebido · sua resposta: sem resposta/)).toBeVisible();
  await expect(page.getByText(/Convite recebido · sua resposta: aceito/)).toBeVisible();
  const notify = page.getByLabel(/Avisar o organizador/).first();
  await expect(notify).not.toBeChecked();
  // The current answer is not offered again; the plain event has no answer buttons.
  await expect(page.getByRole('button', { name: 'Revisar resposta: aceito' })).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Revisar resposta: recusado' })).toHaveCount(2);
  await expect(page.getByText('Evento simples').first()).toBeVisible();
});

test('answering is only reviewed first: exact answer, notify flag and no effect call', async ({ page }) => {
  await install(page);
  await open(page);
  await page.getByLabel(/Avisar o organizador/).first().check();
  await page.getByRole('button', { name: 'Revisar resposta: recusado' }).first().click();
  await expect(page.getByText(/Responder como recusado/)).toBeVisible();
  await expect(page.getByText(/O organizador será avisado/)).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent).toEqual({ event_id: 'convite', snapshot_id: 's1', response: 'declined', notify: true, project_id: 'personal', provider: 'google', action: 'respond' });
  expect(await effects(page)).toBe(0);
});

test('without the notify choice the review says no notification is requested', async ({ page }) => {
  await install(page);
  await open(page);
  await page.getByRole('button', { name: 'Revisar resposta: talvez' }).first().click();
  await expect(page.getByText(/Nenhuma notificação será pedida ao organizador/)).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent.notify).toBe(false);
  expect(sent.response).toBe('tentative');
});
