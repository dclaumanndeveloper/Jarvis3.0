import { test, expect } from './fixtures.mjs';

const id = 'a'.repeat(32);
test.beforeEach(async ({ page }) => {
  await page.route('**/*', route => new URL(route.request().url()).origin === 'http://127.0.0.1:5179' ? route.continue() : route.abort());
  await page.addInitScript(() => {
    const id = 'a'.repeat(32);
    const config = { project_id: 'personal', profiles: [{ id, name: 'Cloud teste', provider: 'openai', model: 'test-model', url: 'https://api.openai.com/v1/chat/completions' }], default_id: location.search.includes('default') ? id : '' };
    let review, messages = [], job = null;
    window.aiCalls = [];
    Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia: async () => { throw Error('No hardware'); } } });
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.aiCalls.push({ command, args });
      if (command === 'ai_providers') {
        const p = args.parameters;
        if (args.action === 'cancel') { if (job?.id === p.job_id) job = { ...job, state: 'completed', receipt: { state: 'uncertain', message: 'Cancelada; pode ter chegado ao provedor. Não repita automaticamente.' } }; return { busy: false, job }; }
        if (args.action === 'status') {
          if (job?.state === 'running' && !location.search.includes('hold')) {
            if (review.action === 'save') config.profiles.push({ id: 'b'.repeat(32), name: review.name, model: review.model, url: review.url, provider: review.provider });
            if (review.action === 'chat') messages = [{ id: 'user1', turn_id: 't1', role: 'user', kind: 'deterministic', content: review.text }, { id: 'assistant1', turn_id: 't1', role: 'assistant', kind: 'cloud_ai', content: 'Resposta cloud fictícia' }];
            job = { ...job, state: 'completed', receipt: { state: 'confirmed', message: 'Operação fictícia confirmada.' } };
          }
          return { busy: job?.state === 'running', job };
        }
        if (args.action === 'read') {
          if (location.search.includes('refresh_failed') && window.aiCalls.some(c => c.command === 'confirm_note')) throw Error('Synthetic refresh failure after confirmed operation');
          return structuredClone(config);
        }
        if (args.action === 'discard') return { message: 'discarded' };
        if (args.action === 'preview') {
          review = { ...p };
          return { request_id: 'synthetic-review', payload_hash: 'f'.repeat(64), expires_in: 300, preview: {
            action: p.action, profile: p.action === 'save' ? { name: p.name, provider: p.provider, model: p.model, url: p.url } : config.profiles[0],
            text: p.text, system: 'Synthetic system', key: p.key ? 'substituir no cofre' : 'manter chave', endpoint: p.url || config.profiles[0].url,
          } };
        }
        if (args.action === 'propose') return { approval_id: 'synthetic-approval', proposal_id: 'synthetic-proposal', summary: 'Synthetic operation' };
      }
      if (command === 'confirm_note') {
        if (location.search.includes('lost')) throw Error('Synthetic lost response');
        job = { id: 'synthetic-job', action: review.action, state: 'running', receipt: null };
        return { state: 'dispatched', job_id: job.id, message: 'Operação iniciada; aguarde o recibo final.' };
      }
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: messages,
        list_notes: [], list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
        productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic: disabled', ready: false }, speech_status: { detail: 'Synthetic: disabled', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
        profiles: { active: { id: 'main', name: 'Principal' }, next: { id: 'main', name: 'Principal' }, profiles: [{ id: 'main', name: 'Principal' }], restart_required: false, external_core: false, message: '' },
      };
      if (!(command in responses)) throw Error('Unsupported synthetic IPC');
      return structuredClone(responses[command]);
    } };
  });
});

test('profile review clears the API key and never exposes it in the preview', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Sistema/ }).click();
  await page.getByText('Cadastrar perfil', { exact: true }).click();
  await page.getByLabel('Nome do perfil', { exact: true }).fill('Cloud nova');
  await page.getByRole('combobox', { name: 'Provedor', exact: true }).selectOption('openai');
  await page.getByLabel('Modelo exato', { exact: true }).fill('test-model');
  const key = page.getByLabel('Chave de API — somente no cofre');
  await key.fill('sk-synthetic-browser-secret');
  await page.getByRole('button', { name: 'Revisar cadastro do perfil', exact: true }).click();
  await expect(page.getByRole('complementary', { name: 'Revisão do provedor de IA' })).toBeVisible();
  await expect(key).toHaveValue('');
  await expect(page.locator('body')).not.toContainText('sk-synthetic-browser-secret');
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(0);
  await page.getByRole('button', { name: 'Preparar confirmação de IA', exact: true }).click();
  await page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Editar perfil Cloud nova', exact: true })).toBeVisible();
});

async function prepareChat(page, query = '') {
  await page.goto('/' + query);
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Conversa/ }).click();
  await page.getByRole('combobox', { name: 'Destino da conversa', exact: true }).selectOption(id);
  await page.getByRole('textbox', { name: 'Mensagem para o provedor selecionado', exact: true }).fill('Explique fotossíntese');
  await page.getByRole('button', { name: 'Revisar envio ao modelo', exact: true }).click();
  await expect(page.getByRole('complementary', { name: 'Revisão do provedor de IA' })).toContainText('Explique fotossíntese');
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(0);
  await page.getByRole('button', { name: 'Preparar confirmação de IA', exact: true }).click();
}

test('cloud conversation requires the reviewed send and labels the returned text', async ({ page }) => {
  await prepareChat(page);
  await page.getByRole('complementary', { name: 'Revisão do provedor de IA' }).screenshot({ path: '../../.artifacts/e2e/provider-review.png' });
  await page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true }).click();
  await expect(page.locator('.conversation').getByText('Resposta cloud fictícia', { exact: true })).toBeVisible();
  await expect(page.locator('.conversation').getByText('IA cloud · envio revisado', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(1);
});

test('lost cloud response blocks a second confirmation', async ({ page }) => {
  await prepareChat(page, '?lost');
  const confirm = page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true });
  await confirm.click();
  await expect(confirm).toBeDisabled();
  await expect(page.getByText(/Resposta perdida\. A operação pode ter ocorrido/)).toBeVisible();
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(1);
});

test('a confirmed send remains confirmed when refreshing the panel fails', async ({ page }) => {
  await prepareChat(page, '?refresh_failed');
  await page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true }).click();
  await expect(page.locator('.conversation').getByText('Resposta cloud fictícia', { exact: true })).toBeVisible();
  await expect(page.getByText(/Operação confirmada, mas o painel não pôde ser atualizado/)).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Mensagem para o provedor selecionado', exact: true })).toHaveValue('');
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(1);
});

test('a saved cloud default never submits automatically or uses the legacy send', async ({ page }) => {
  await page.goto('/?default');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Conversa/ }).click();
  await expect(page.getByRole('combobox', { name: 'Destino da conversa', exact: true })).toHaveValue(id);
  await expect(page.getByRole('button', { name: 'Enviar mensagem', exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note' || c.command === 'submit_turn').length)).toBe(0);
});

test('an in-flight generation can be cancelled without retrying it', async ({ page }) => {
  await prepareChat(page, '?hold');
  await page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Projeto ativo', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Cancelar operação de IA', exact: true }).click();
  await expect(page.getByText(/Cancelada; pode ter chegado/)).toBeVisible();
  expect(await page.evaluate(() => window.aiCalls.filter(c => c.command === 'confirm_note').length)).toBe(1);
});

test('a new voice draft survives completion of the reviewed message', async ({ page }) => {
  await page.goto('/tests/e2e/providerDraft.html');
  await page.getByRole('combobox', { name: 'Destino da conversa', exact: true }).selectOption(id);
  await page.getByRole('button', { name: 'Revisar envio ao modelo', exact: true }).click();
  await page.getByRole('button', { name: 'Simular nova transcrição', exact: true }).click();
  await page.getByRole('button', { name: 'Preparar confirmação de IA', exact: true }).click();
  await page.getByRole('button', { name: 'Confirmar somente esta operação de IA', exact: true }).click();
  const draft = page.getByRole('textbox', { name: 'Mensagem para o provedor selecionado', exact: true });
  await expect(draft).toBeEnabled();
  await expect(draft).toHaveValue('Nova mensagem ditada e ainda não enviada');
});
