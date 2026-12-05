import { test, expect } from '@playwright/test';

const status = {
  results: [], busy: false, folder: '/p/plugins', drafts_folder: '/p/plugin_drafts', drafts: [], plugins: [], ignored_files: 0,
  approvals_ok: true, limits: { max_source: 65536, max_approved: 50 }, permissions: { network: 'Acessar a rede', write_files: 'Gravar arquivos' },
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'plugins') {
        if (args.action === 'read') return value;
        if (args.action === 'preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { kind: 'draft', name: 'clima', sha256: 'a'.repeat(64), size: 321, target: '/p/plugin_drafts/clima.py', permission_labels: { network: 'Acessar a rede' }, source: 'PLUGIN = {...}\n\ndef clima(cidade):\n    raise NotImplementedError()', effect: 'Cria o arquivo clima.py na pasta de rascunhos.' } };
        throw new Error(`plugins ${args.action}`);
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

test('a draft is only reviewed from the form; nothing is created before a confirmation', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Plugins — código de terceiros aprovado por arquivo').click();
  await page.getByText('Criar rascunho de plugin').click();
  await page.getByLabel('Nome do arquivo (sem .py)').fill('clima');
  await page.getByLabel('Comando (nome)').fill('clima');
  await page.getByLabel('Comando (descrição)').fill('Clima de uma cidade.');
  await page.getByLabel('Acessar a rede').check();
  await page.getByRole('button', { name: 'Adicionar parâmetro' }).click();
  await page.getByLabel('Parâmetro', { exact: true }).fill('cidade');
  await page.getByRole('button', { name: 'Revisar rascunho' }).click();
  await expect(page.getByText('Criar rascunho clima')).toBeVisible();
  await expect(page.getByText('NotImplementedError()')).toBeVisible();
  const call = await page.evaluate(() => window.calls.find(c => c.args && c.args.action === 'preview').args.parameters);
  expect(call.action).toBe('draft');
  expect(call.manifest.permissions).toEqual(['network']);
  expect(call.manifest.commands[0].parameters[0].name).toBe('cidade');
  const writes = await page.evaluate(() => window.calls.filter(c => c.command === 'plugins' && !['read', 'preview'].includes(c.args.action)).length);
  expect(writes).toBe(0);
});
