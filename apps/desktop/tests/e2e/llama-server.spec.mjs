import { test, expect } from '@playwright/test';

const GIB = 2 ** 30;
const base = {
  state: 'stopped', message: '', pid: null, port: null, model: null, alias: null, url: null, started_at: null, log: [],
  models: [{ name: 'qwen.gguf', size: 4 * GIB }], defaults: { port: 8080, context: 4096, threads: 4 },
  limits: { port: [1024, 65535] }, orphan: null, notice: 'O llama-server lê o arquivo do modelo em código nativo.',
};

function install(page, status) {
  return page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'llama_server') {
        if (args.action === 'read') return value;
        if (args.action === 'preview') {
          const p = args.parameters;
          return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: {
            command: [p.binary, '-m', '/p/models/qwen.gguf', '--host', '127.0.0.1', '--port', String(p.port ?? 8080)], binary: p.binary, binary_size: 1048576,
            binary_sha256: 'b'.repeat(64), model: p.model, model_size: 4 * 2 ** 30, model_sha256: 'a'.repeat(64), alias: 'qwen', url: 'http://127.0.0.1:8080',
            port: 8080, threads: 4, context: 4096, gpu_layers: p.gpu_layers ?? null, effect: 'Inicia o programa acima, sem shell, só em 127.0.0.1. Nada inicia sozinho.' } };
        }
        if (args.action === 'stop') return { message: 'llama-server (PID 1) encerrado.' };
        throw new Error(`llama_server ${args.action}`);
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
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Servidor llama.cpp local — iniciar e parar o llama-server').click();
}
const effects = page => page.evaluate(() => window.calls.filter(c => c.command === 'llama_server' && !['read', 'preview'].includes(c.args.action)).length);

test('starting only reviews the exact command; nothing runs before a confirmation', async ({ page }) => {
  await install(page, base);
  await open(page);
  await page.getByLabel(/Caminho completo do llama-server/).fill('/usr/local/bin/llama-server');
  await page.getByText('Opções (os valores padrão servem para começar)').click();
  await page.getByLabel(/Camadas na GPU/).fill('20');
  await page.getByRole('button', { name: 'Revisar início' }).click();
  await expect(page.getByRole('heading', { name: 'Comando exato' })).toBeVisible();
  await expect(page.getByText('--host')).toBeVisible();
  await expect(page.getByText('Nada inicia sozinho.')).toBeVisible();
  await expect(page.getByText('20 camadas na GPU')).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent).toEqual({ action: 'start', binary: '/usr/local/bin/llama-server', model: 'qwen.gguf', gpu_layers: 20 });
  expect(await effects(page)).toBe(0);
});

test('a running server can be stopped with one click and shows how to register the profile', async ({ page }) => {
  await install(page, { ...base, state: 'ready', pid: 1, port: 8080, model: 'qwen.gguf', alias: 'qwen', url: 'http://127.0.0.1:8080', log: ['carregado'] });
  await open(page);
  await expect(page.getByText('Pronto', { exact: true })).toBeVisible();
  await expect(page.getByText(/cadastre um perfil/)).toBeVisible();
  await page.getByRole('button', { name: 'Parar o servidor' }).click();
  await expect(page.getByText('llama-server (PID 1) encerrado.')).toBeVisible();
  const stops = await page.evaluate(() => window.calls.filter(c => c.command === 'llama_server' && c.args.action === 'stop').length);
  expect(stops).toBe(1);
});

test('an orphan record is only a warning that can be forgotten', async ({ page }) => {
  await install(page, { ...base, orphan: { pid: 99, port: 8080, model: 'qwen.gguf' } });
  await open(page);
  await expect(page.getByText(/Pode haver um llama-server de uma sessão anterior/)).toBeVisible();
  await expect(page.getByText(/não encerra processos que não iniciou/)).toBeVisible();
});
