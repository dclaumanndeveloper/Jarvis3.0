import { test, expect } from '@playwright/test';

const remoteEvent = {
  id: 'ev-rem-1',
  title: 'Evento externo novo',
  body: '',
  location: '',
  start: '2030-01-01T14:00:00Z',
  end: '2030-01-01T15:00:00Z',
  etag: '"v1"',
  editable: true,
  series_editable: false,
  master_editable: false,
  reason: '',
  rsvp: null,
};

const status = {
  busy: false,
  message: 'Sem acesso externo ao iniciar.',
  configuration_error: null,
  auth_provider: null,
  operations: [],
  accounts: {
    google: {
      connected: true,
      label: 'g@example.invalid',
      writable: true,
      client_id: 'cid',
      catalog: null,
      series: null,
      snapshot: {
        snapshot_id: 'snap-rec-1',
        partial: false,
        calendar: null,
        query: { start: '2030-01-01T00:00:00Z', end: '2030-01-02T00:00:00Z' },
        events: [remoteEvent],
      },
    },
    outlook: {
      connected: false,
      label: 'Nenhuma conta carregada',
      writable: false,
      client_id: '',
      snapshot: null,
      catalog: null,
      series: null,
    },
  },
};

const report = {
  provider: 'google',
  snapshot_id: 'snap-rec-1',
  partial: false,
  read_only: true,
  calendar: null,
  counts: { matched: 0, conflicts: 1, remote_only: 1, local_only: 1 },
  matched: [],
  conflicts: [{
    kind: 'horario_diferente',
    reason: 'Mesmo título em horários diferentes; nada é sobrescrito automaticamente.',
    remote: { id: 'ev-conf', title: 'Revisão', start: '2030-01-01T10:00:00Z', end: '2030-01-01T11:00:00Z', all_day: false },
    local: { id: 'loc-conf', message: 'Revisão', due: 1893502800, due_iso: '2030-01-01T13:00:00+00:00', zone: 'UTC', recurring: false },
  }],
  remote_only: [{
    remote: { id: 'ev-rem-1', title: 'Evento externo novo', start: '2030-01-01T14:00:00Z', end: '2030-01-01T15:00:00Z', all_day: false },
    can_import: true,
    reason: '',
    suggested_local: { message: 'Evento externo novo', local: '2030-01-01T14:00:00', zone: 'UTC', fold: 0, weekdays: [] },
  }],
  local_only: [{
    local: { id: 'loc-1', message: 'Compromisso local', due: 1893517200, due_iso: '2030-01-01T17:00:00+00:00', zone: 'UTC', recurring: false },
    recurring: false,
    can_export: true,
    reason: '',
    suggested_spec: { title: 'Compromisso local', body: '', location: '', start: '2030-01-01T17:00:00', end: '2030-01-01T18:00:00', zone: 'UTC', fold: 0, end_fold: 0 },
  }],
};

function install(page) {
  return page.addInitScript(([value, reconcileData]) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'external_calendars') {
          if (args.action === 'read') return value;
          if (args.action === 'reconcile') return reconcileData;
          if (args.action === 'discard') return { message: 'ok' };
          if (args.action === 'preview') {
            const p = args.parameters;
            return {
              request_id: 'r-cal',
              payload_hash: 'h-cal',
              expires_in: 300,
              preview: {
                provider: p.provider,
                action: p.action,
                account: 'g@example.invalid',
                calendar: null,
                spec: { title: p.title, body: p.body, location: p.location, start: p.start, end: p.end },
                zone: p.zone,
              },
            };
          }
          throw new Error(`external_calendars ${args.action}`);
        }
        if (command === 'local_agenda') {
          if (args.action === 'preview') {
            return {
              draft_id: 'ag-1',
              draft_hash: 'agh-1',
              summary: 'Agenda local: create em UTC.',
              due_iso: '2030-01-01T14:00:00+00:00',
              item: { spec: args.parameters.parameters.spec },
            };
          }
          if (args.action === 'discard') return { ok: true };
          throw new Error(`local_agenda ${args.action}`);
        }
        const responses = {
          core_health: { status: 'ok', capabilities: [] },
          conversation_history: [],
          list_notes: [],
          list_tasks: [],
          audit_log: [],
          list_routines: [],
          local_alerts: [],
          productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
          voice_status: { detail: 'Synthetic', ready: false },
          speech_status: { detail: 'Synthetic', ready: false },
          list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        };
        if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
        return responses[command];
      },
    };
  }, [status, report]);
}

async function open(page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Tarefas/ }).first().click();
  await page.getByText('Calendários externos — Google Calendar e Outlook').click();
}

const writes = page => page.evaluate(() => window.calls.filter(c =>
  (c.command === 'external_calendars' && !['read', 'reconcile', 'preview', 'discard'].includes(c.args.action)) ||
  (c.command === 'local_agenda' && !['read', 'preview', 'discard'].includes(c.args.action)) ||
  c.command === 'confirm_note'
).length);

test('reconcile compares read-only, highlights conflicts, and stages reviewed import/export without applying', async ({ page }) => {
  await install(page);
  await open(page);
  await page.getByRole('button', { name: 'Comparar com a agenda local (somente leitura)' }).click();
  await expect(page.getByText(/0 correspondente\(s\) · 1 conflito\(s\) · 1 só no calendário externo · 1 só na agenda local/)).toBeVisible();
  await expect(page.getByText(/Conflitos nunca são sobrescritos automaticamente/)).toBeVisible();
  expect(await writes(page)).toBe(0);

  await page.getByRole('button', { name: 'Revisar importação para a agenda local' }).click();
  await expect(page.getByRole('heading', { name: 'Revisar importação para a agenda local' })).toBeVisible();
  expect(await writes(page)).toBe(0);

  await page.getByRole('button', { name: 'Descartar revisão da agenda' }).click();
  await page.getByRole('button', { name: 'Revisar envio para o calendário externo' }).click();
  await expect(page.getByRole('heading', { name: /Criar evento/ })).toBeVisible();
  const calPreview = await page.evaluate(() => window.calls.find(c => c.command === 'external_calendars' && c.args.action === 'preview').args.parameters);
  expect(calPreview).toMatchObject({ action: 'create', title: 'Compromisso local', start: '2030-01-01T17:00:00', end: '2030-01-01T18:00:00', zone: 'UTC' });
  expect(await writes(page)).toBe(0);
});
