import { test, expect } from '@playwright/test';

const GIB = 2 ** 30;
const status = {
  models: [{ name: 'qwen.gguf', size: 4 * GIB, modified: 1, sha256: 'ab'.repeat(32) }],
  partials: ['resto.gguf.part'],
  job: { state: 'idle', name: '', copied: 0, total: 0, message: '' },
  folder: '/p/models',
  limits: { min_size: 1048576, max_size: 64 * GIB, margin: GIB, name: 96 },
  notice: 'Um cabeçalho GGUF válido não prova que o modelo é seguro. O Jarvis não carrega nem executa o arquivo.',
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'gguf') {
        if (args.action === 'read') return value;
        if (args.action === 'preview') {
          const p = args.parameters;
          return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: p.action === 'remove'
            ? { kind: 'remove', name: p.name, size: 4294967296, target: `/p/models/${p.name}`, effect: 'Apaga este arquivo. Não tem desfazer.' }
            : { kind: 'import', name: 'tiny.gguf', size: 2147483648, source: p.path, header: { version: 3, tensors: 2, metadata: 5 }, target: '/p/models/tiny.gguf', free: 10737418240, effect: 'Copia o arquivo. Nada é enviado pela rede.' } };
        }
        throw new Error(`gguf ${args.action}`);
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

async function open(page) {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Modelos GGUF locais — importar e apagar arquivos .gguf').click();
}
const writes = page => page.evaluate(() => window.calls.filter(c => c.command === 'gguf' && !['read', 'preview'].includes(c.args.action)).length);

test('importing only reviews the file; nothing is copied before a confirmation', async ({ page }) => {
  await open(page);
  await expect(page.getByText('qwen.gguf')).toBeVisible();
  await expect(page.getByText('resto.gguf.part')).toBeVisible();
  await page.getByLabel('Caminho completo do arquivo .gguf').fill('/home/voce/tiny.gguf');
  await page.getByRole('button', { name: 'Revisar importação' }).click();
  await expect(page.getByRole('heading', { name: 'Importar modelo' })).toBeVisible();
  await expect(page.getByText('versão 3, 2 tensores, 5 metadados')).toBeVisible();
  await expect(page.getByText('Nada é enviado pela rede.')).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent).toEqual({ action: 'import', path: '/home/voce/tiny.gguf' });
  expect(await writes(page)).toBe(0);
});

test('removing a model or a leftover also only reviews it first', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: 'Apagar…' }).first().click();
  await expect(page.getByRole('heading', { name: 'Apagar modelo' })).toBeVisible();
  await expect(page.getByText('Não tem desfazer.')).toBeVisible();
  const sent = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(sent).toEqual({ action: 'remove', name: 'qwen.gguf' });
  expect(await writes(page)).toBe(0);
});
