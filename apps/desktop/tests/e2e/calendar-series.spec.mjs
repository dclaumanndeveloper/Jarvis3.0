import { test, expect } from '@playwright/test';

const occurrence = { id: 'inst-1', title: 'Treino semanal', body: '', location: '', start: '2030-01-01T09:00:00Z', end: '2030-01-01T10:00:00Z', etag: '"v1"', editable: false, series_editable: true, series: { master_id: 'm1' }, reason: 'Somente evento simples.', rsvp: null };
const master = { id: 'm1', title: 'Treino semanal', body: 'Texto da série', location: 'Sala 1', start: '2030-01-01T09:00:00Z', end: '2030-01-01T10:00:00Z', etag: '"v1"', editable: false, series_editable: false, master_editable: true, series: null, recurrence: 'RRULE:FREQ=WEEKLY;BYDAY=MO', reason: '', rsvp: null };
const status = {
  busy: false, message: 'Sem acesso externo ao iniciar.', configuration_error: null, auth_provider: null, operations: [],
  accounts: {
    google: { connected: true, label: 'g@example.invalid', writable: true, client_id: 'cid', catalog: null, series: null, snapshot: { snapshot_id: 's1', partial: false, calendar: null, query: { start: '2030-01-01T00:00:00Z', end: '2030-01-02T00:00:00Z' }, events: [occurrence] } },
    outlook: { connected: false, label: 'Nenhuma conta carregada', writable: false, client_id: '', snapshot: null, catalog: null, series: null },
  },
};

function install(page, withSeries = false) {
  return page.addInitScript(([value, withSeries, master]) => {
    if (withSeries) value.accounts.google.series = { series_id: 'ser1', occurrence_id: 'inst-1', master };
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'external_calendars') {
        if (args.action === 'read') return value;
        if (args.action === 'discard') return { message: 'ok' };
        if (args.action === 'preview') {
          const p = args.parameters;
          const bySeries = p.series_id !== undefined;
          return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { provider: 'google', action: p.action, account: 'g@example.invalid', scope: p.action === 'series' ? undefined : bySeries ? 'series' : 'occurrence',
            original: bySeries ? master : value.accounts.google.snapshot.events[0], spec: { title: p.title, body: p.body, location: p.location, start: p.start ?? master.start, end: p.end ?? master.end }, zone: p.zone } };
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
  }, [status, withSeries, master]);
}

async function open(page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Tarefas/ }).first().click();
  await page.getByText('Calendários externos — Google Calendar e Outlook').click();
}
const effects = page => page.evaluate(() => window.calls.filter(c => c.command === 'external_calendars' && !['read', 'preview', 'discard'].includes(c.args.action)).length);

test('an occurrence can be edited but never deleted, and the review says it is only that occurrence', async ({ page }) => {
  await install(page);
  await open(page);
  await expect(page.getByText(/Ocorrência de uma série recorrente: só esta ocorrência pode ser alterada/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Revisar exclusão do evento' })).toBeDisabled();
  await page.getByRole('button', { name: 'Selecionar esta ocorrência para editar (UTC)' }).click();
  await page.getByLabel('Título do evento').fill('Treino semanal (sala 2)');
  await page.getByRole('button', { name: 'Revisar alteração do evento' }).click();
  await expect(page.getByText('Altera SOMENTE esta ocorrência da série.')).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent).toMatchObject({ action: 'update', event_id: 'inst-1', snapshot_id: 's1', title: 'Treino semanal (sala 2)' });
  expect(await effects(page)).toBe(0);
});

test('reading the series is its own reviewed step and the series edit only carries text', async ({ page }) => {
  await install(page);
  await open(page);
  await page.getByRole('button', { name: 'Revisar leitura da série (para editá-la ou excluí-la)' }).click();
  await expect(page.getByText(/Lê o evento-mestre da série/)).toBeVisible();
  const read = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(read).toMatchObject({ action: 'series', event_id: 'inst-1', snapshot_id: 's1' });
  expect(await effects(page)).toBe(0);
});

test('a read series shows its rule read-only and sends only title, description and location', async ({ page }) => {
  await install(page, true);
  await open(page);
  await expect(page.getByText('RRULE:FREQ=WEEKLY;BYDAY=MO')).toBeVisible();
  await expect(page.getByText(/não será alterado/).first()).toBeVisible();
  await page.getByLabel('Título da série').fill('Treino semanal (nova sala)');
  await page.getByRole('button', { name: 'Revisar alteração da série (só texto)' }).click();
  await expect(page.getByText(/Altera TODA a série recorrente/)).toBeVisible();
  const sent = await page.evaluate(() => window.calls.filter(c => c.args && c.args.action === 'preview').pop().args.parameters);
  expect(Object.keys(sent).sort()).toEqual(['action', 'body', 'location', 'project_id', 'provider', 'series_id', 'title']);
  expect(sent).toMatchObject({ series_id: 'ser1', title: 'Treino semanal (nova sala)', body: 'Texto da série', location: 'Sala 1' });
  expect(await effects(page)).toBe(0);
});
