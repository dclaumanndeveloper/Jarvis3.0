import { test, expect } from '@playwright/test';

const now = Date.now() / 1000;
const contact = (layer, id, label, lat, lon, detail) => ({ id, layer, label, lat, lon, observed_at: now - 30, detail, source: 'Synthetic' });
const status = {
  sources: { earthquakes: { name: 'USGS', host: 'x', sends: 'x', scope: 'terremotos globais nas últimas 24 h' }, satellites: { name: 'ISS', host: 'x', sends: 'x', scope: 'posição da ISS' }, flights: { name: 'adsb.lol', host: 'x', sends: 'x', scope: 'voos' } },
  layers: {
    earthquakes: { status: 'ok', fetched_at: now - 60, source: 'USGS', center: null, stale: false, contacts: [contact('earthquakes', 'q1', 'Brasília', -15.8, -47.9, 'Magnitude 4.5')] },
    satellites: { status: 'ok', fetched_at: now - 60, source: 'ISS', center: null, stale: true, contacts: [contact('satellites', '25544', 'ISS', 20, 10, 'Altitude 420 km')] },
  },
  center: null, busy: false, max_contacts: 500,
};

test.beforeEach(async ({ page }) => {
  await page.route('**/*', route => (new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort()));
  await page.addInitScript(statusValue => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        geo: statusValue,
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, status);
});

test('the globe draws, selection works and nothing is requested without a review', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'geo').length)).toBe(0);
  await page.getByRole('button', { name: /Olho de Deus/ }).click();
  await expect(page.getByRole('heading', { name: 'Olho de Deus — dados públicos, só sob revisão' })).toBeVisible();
  const globe = page.getByRole('img', { name: /Globo: 2 de 2 contato\(s\) visíveis/ });
  await expect(globe).toBeVisible();
  await page.waitForTimeout(800); // the outline loads as its own chunk
  const painted = await globe.evaluate(canvas => {
    const context = canvas.getContext('2d');
    const size = canvas.width, sample = (x, y) => Array.from(context.getImageData(Math.floor(x * size), Math.floor(y * size), 1, 1).data);
    return { ocean: sample(0.5, 0.5), corner: sample(0.01, 0.01), land: Array.from({ length: 40 }, (_, i) => sample(0.2 + (i % 8) * 0.08, 0.2 + Math.floor(i / 8) * 0.12)) };
  });
  expect(painted.corner[3]).toBe(0);
  expect(painted.ocean[3]).toBeGreaterThan(0);
  expect(painted.land.some(([r, g, b, a]) => a > 0 && g > r && g > b), 'some land pixels are greenish').toBe(true);
  await expect(page.getByRole('table')).toHaveCount(2);
  await expect(page.getByText(/consultados há \d+ (s|min|h)/).first()).toBeVisible();
  await expect(page.getByText('dados antigos').first()).toBeVisible();
  await page.getByRole('button', { name: 'Ver no globo' }).first().click();
  await expect(page.getByRole('status').filter({ hasText: 'Brasília' })).toBeVisible();
  await page.getByRole('button', { name: 'Limpar seleção' }).click();
  await expect(page.getByText('Clique num ponto', { exact: false })).toBeVisible();
  await globe.focus();
  await page.keyboard.press('ArrowRight');
  const geoActions = () => page.evaluate(() => window.calls.filter(c => c.command === 'geo').map(c => c.args.action));
  const before = await geoActions();
  await page.waitForTimeout(2500);
  const after = await geoActions();
  expect(after.every(action => action === 'read'), `only reads: ${after}`).toBe(true);
  expect(after.length, 'no automatic polling: the number of calls does not grow with time').toBe(before.length);
});

test('reviewing is the only way to ask for a refresh and shows what leaves the computer', async ({ page }) => {
  await page.addInitScript(() => {
    const original = window.__TAURI_INTERNALS__.invoke;
    window.__TAURI_INTERNALS__.invoke = async (command, args) => {
      if (command === 'geo' && args.action === 'preview') {
        return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { layers: [{ layer: 'flights', source: 'adsb.lol', host: 'api.adsb.lol', url: 'https://api.adsb.lol/v2/point/-15.80000/-47.90000/250', scope: 'voos', sends: 'as coordenadas escolhidas' }], center: [-15.8, -47.9], effect: 'Consulta cada fonte acima, uma vez.' } };
      }
      return original(command, args);
    };
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Olho de Deus/ }).click();
  await page.getByLabel(/Voos/).check();
  await page.getByRole('button', { name: 'Revisar consulta' }).click();
  await expect(page.getByText('https://api.adsb.lol/v2/point/-15.80000/-47.90000/250')).toBeVisible();
  await expect(page.getByText('Envia: as coordenadas escolhidas')).toBeVisible();
  const calls = await page.evaluate(() => window.calls.filter(c => c.command === 'geo').map(c => c.args.action));
  expect(calls).not.toContain('propose');
  await page.getByRole('button', { name: 'Descartar revisão' }).click();
});

test('the center can be chosen from a city list or by clicking the globe, with no network action', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Olho de Deus/ }).click();
  await page.getByLabel(/Voos/).check();
  await page.getByLabel('Cidade').selectOption('Helsinque');
  await expect(page.getByLabel('Latitude')).toHaveValue('60.17');
  await expect(page.getByLabel('Longitude')).toHaveValue('24.94');
  await page.getByRole('button', { name: 'Escolher no globo' }).click();
  const globe = page.getByRole('img', { name: /Globo/ });
  const box = await globe.boundingBox();
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  expect(Math.abs(Number(await page.getByLabel('Latitude').inputValue()) - 60.17)).toBeLessThan(1.5);
  expect(Math.abs(Number(await page.getByLabel('Longitude').inputValue()) - 24.94)).toBeLessThan(1.5);
  await expect(page.getByRole('button', { name: 'Escolher no globo' })).toBeVisible();
  const actions = await page.evaluate(() => window.calls.filter(c => c.command === 'geo').map(c => c.args.action));
  expect(actions.every(action => action === 'read'), `only reads: ${actions}`).toBe(true);
});

test('zoom, hidden layers, filter and order only change the view, never ask the network', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Olho de Deus/ }).click();
  const globe = page.getByRole('img', { name: /Globo/ });
  await expect(globe).toHaveAttribute('aria-label', /de 2 contato/);
  await page.getByRole('checkbox', { name: 'Terremotos' }).last().uncheck();
  await expect(globe).toHaveAttribute('aria-label', /de 1 contato/);
  await expect(page.getByRole('table')).toHaveCount(2);
  await page.getByRole('button', { name: 'Aproximar' }).click();
  await expect(page.getByRole('button', { name: 'Afastar' })).toBeEnabled();
  await page.getByRole('button', { name: 'Zerar vista' }).click();
  await expect(page.getByRole('button', { name: 'Afastar' })).toBeDisabled();
  await page.getByLabel('Filtrar').fill('bras');
  await expect(page.getByText('após o filtro').first()).toBeVisible();
  await page.getByLabel('Ordem').selectOption('name');
  const actions = await page.evaluate(() => window.calls.filter(c => c.command === 'geo').map(c => c.args.action));
  expect(actions.every(action => action === 'read'), `only reads: ${actions}`).toBe(true);
});
