import { test, expect } from '@playwright/test';

const base = {
  supported: true, running: false, message: '', problem: '', started_at: null, today: [], today_total: 0, days: [],
  limits: { interval: 5, idle_after: 120, max_hours: 12, keep_days: 90, max_apps: 200 },
  recorded: { yes: 'o nome do programa em foco e os segundos que ficou em foco, por dia', no: 'títulos de janela, nomes de arquivos ou páginas, pastas, conteúdo, teclas, capturas de tela ou o que você faz dentro de cada programa' },
};

function install(page, status) {
  return page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'screen_time') {
        if (args.action === 'read') return value;
        if (args.action === 'preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: args.parameters.action === 'erase'
          ? { kind: 'erase', target: '/p/screen-time.json', days: 3, effect: 'Apaga todos os registros de tempo de tela. Não tem desfazer.' }
          : { kind: 'start', target: '/p/screen-time.json', effect: 'Liga o registro. Não anota título de janela. Nada é enviado.' } };
        if (args.action === 'stop') return { message: 'Registro parado e salvo.' };
        throw new Error(`screen_time ${args.action}`);
      }
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
      };
      return command in responses ? responses[command] : null;
    } };
  }, status);
}

async function open(page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Tempo de tela — programas em foco por dia').click();
}
const effects = page => page.evaluate(() => window.calls.filter(c => c.command === 'screen_time' && !['read', 'preview'].includes(c.args.action)).length);

test('turning it on only reviews what is recorded; nothing starts before a confirmation', async ({ page }) => {
  await install(page, base);
  await open(page);
  await expect(page.getByText(/Nunca\s+anota títulos de janela/)).toBeVisible();
  await expect(page.getByText('Registro desligado')).toBeVisible();
  await page.getByRole('button', { name: 'Ligar o registro…' }).click();
  await expect(page.getByRole('heading', { name: 'Ligar o registro' })).toBeVisible();
  await expect(page.getByText(/Não anota título de janela/)).toBeVisible();
  expect(await effects(page)).toBe(0);
});

test('a running registration shows today and stops with one click', async ({ page }) => {
  await install(page, { ...base, running: true, today_total: 3900, today: [{ app: 'chrome.exe', seconds: 3000 }, { app: 'code.exe', seconds: 900 }], days: [{ day: '2030-01-01', total: 7200 }, { day: '2030-01-02', total: 3900 }] });
  await open(page);
  await expect(page.getByText('Registro ligado')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Hoje: 1 h 05 min' })).toBeVisible();
  await expect(page.getByRole('row', { name: /chrome\.exe 50 min/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Apagar todos os registros…' })).toBeDisabled();
  await page.getByRole('button', { name: 'Parar o registro' }).click();
  await expect(page.getByText('Registro parado e salvo.')).toBeVisible();
  expect(await page.evaluate(() => window.calls.filter(c => c.command === 'screen_time' && c.args.action === 'stop').length)).toBe(1);
});

test('erasing is reviewed first and is only offered when there is something to erase', async ({ page }) => {
  await install(page, { ...base, days: [{ day: '2030-01-02', total: 600 }] });
  await open(page);
  await page.getByRole('button', { name: 'Apagar todos os registros…' }).click();
  await expect(page.getByRole('heading', { name: 'Apagar todos os registros' })).toBeVisible();
  await expect(page.getByText(/3 dia\(s\) de registros/)).toBeVisible();
  expect(await effects(page)).toBe(0);
});

test('where there is no reader it says so and offers nothing', async ({ page }) => {
  await install(page, { ...base, supported: false });
  await open(page);
  await expect(page.getByText('O tempo de tela só funciona no Windows.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Ligar o registro…' })).toHaveCount(0);
});
