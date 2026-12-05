import { test, expect } from '@playwright/test';

const cloudId = 'b'.repeat(32);

function install(page) {
  return page.addInitScript((id) => {
    window.calls = [];
    const status = {
      state: 'idle',
      busy: false,
      message: 'Nenhuma consulta externa iniciada.',
      settings: { enabled: true, endpoint: '' },
      configuration_error: null,
      result: null,
      local_ai_ready: false,
      llama_profiles: [],
      ollama_profiles: [],
      cloud_profiles: [{
        id,
        name: 'OpenAI pesquisa',
        provider: 'openai',
        provider_label: 'OpenAI',
        model: 'gpt-4.1-mini',
        url: 'https://api.openai.com/v1/chat/completions',
      }],
      synthesis_available: true,
      read_sources: [{
        source_id: 'src-1',
        url: 'https://example.org/artigo',
        title: 'Artigo de teste',
        text: 'Conteúdo sintético exato da página lida.',
        truncated: false,
        retrieved_at: '2030-01-01T00:00:00Z',
      }],
      synthesis: null,
    };
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'web_research') {
          if (args.action === 'read') return structuredClone(status);
          if (args.action === 'synthesis_preview') {
            return {
              kind: 'synthesize',
              engine: 'cloud',
              cloud: true,
              provider: 'openai',
              provider_label: 'OpenAI',
              profile_name: 'OpenAI pesquisa',
              key: 'somente no cofre do sistema deste projeto (nunca exibida)',
              effect: 'ENVIA os textos selecionados PARA FORA DO SEU COMPUTADOR.',
              request_id: 'req-cloud-res',
              payload_hash: 'h'.repeat(64),
              destination: 'https://api.openai.com/v1/chat/completions',
              expires_in: 300,
              question: args.parameters.question,
              criteria: null,
              sources: status.read_sources.map((s) => ({ ...s, label: 'S1' })),
              identity: { name: 'gpt-4.1-mini', digest: 'd'.repeat(64) },
            };
          }
          if (args.action === 'propose') {
            return {
              approval_id: 'apr-res-1',
              proposal_id: 'prop-res-1',
              summary: 'Enviar textos revisados PARA FORA DO COMPUTADOR.',
            };
          }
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
  }, cloudId);
}

test('cloud profile is never auto-selected in research and shows egress alert plus exact source text before send', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Pesquisa/ }).click();

  const select = page.getByLabel('Modelo da síntese');
  await expect(select).toHaveValue('');
  await page.getByRole('checkbox', { name: /Artigo de teste/ }).check();
  await expect(page.getByRole('button', { name: /Revisar textos e envio/ })).toBeDisabled();

  await select.selectOption(cloudId);
  await expect(page.getByText(/alerta antes de qualquer envio/)).toBeVisible();
  await page.getByRole('button', { name: /Revisar textos e envio/ }).click();

  const review = page.getByRole('complementary', { name: 'Prévia da síntese em nuvem' });
  await expect(review.getByRole('alert')).toContainText('para fora do seu computador');
  await expect(review).toContainText('https://api.openai.com/v1/chat/completions');
  await expect(review).toContainText('somente no cofre do sistema deste projeto');
  await expect(review).toContainText('Conteúdo sintético exato da página lida.');

  const confirms = await page.evaluate(() => window.calls.filter(c => c.command === 'confirm_note').length);
  expect(confirms).toBe(0);
});
