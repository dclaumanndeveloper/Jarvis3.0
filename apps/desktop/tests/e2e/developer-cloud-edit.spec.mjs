import { test, expect } from '@playwright/test';

const cloudId = 'b'.repeat(32);

function install(page) {
  return page.addInitScript((id) => {
    window.calls = [];
    const status = {
      git_ready: true,
      message: 'Git encontrado.',
      folder: 'C:\\dados\\developer_worktrees',
      sessions: [{
        id: 'abc123def456',
        repository: 'C:\\repo',
        branch: 'jarvis/dev-abc123def456',
        worktree: 'C:\\dados\\developer_worktrees\\abc123def456',
        base: '1'.repeat(40),
        created_at: '2026-11-23T00:00:00+00:00',
        available: true,
      }],
      invalid_records: 0,
      proposals: [],
      local_ai_ready: false,
      llama_profiles: [],
      cloud_profiles: [{
        id,
        name: 'OpenAI código',
        provider: 'openai',
        provider_label: 'OpenAI',
        model: 'gpt-4.1-mini',
        url: 'https://api.openai.com/v1/chat/completions',
      }],
      runs: [],
      commits: [],
      python: 'python',
    };
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'developer') {
          if (args.action === 'read') return structuredClone(status);
          if (args.action === 'preview' && args.parameters.action === 'prepare_edit') {
            return {
              request_id: 'req-cloud-1',
              payload_hash: 'h'.repeat(64),
              expires_in: 300,
              preview: {
                kind: 'edit_generate',
                branch: 'jarvis/dev-abc123def456',
                worktree: 'C:\\dados\\developer_worktrees\\abc123def456',
                instruction: args.parameters.instruction,
                model: 'gpt-4.1-mini',
                engine: 'cloud',
                cloud: true,
                provider: 'openai',
                provider_label: 'OpenAI',
                profile_name: 'OpenAI código',
                endpoint: 'https://api.openai.com/v1/chat/completions',
                key: 'somente no cofre do sistema deste projeto (nunca exibida)',
                files: [{
                  path: 'src/app.ts',
                  size: 20,
                  sha256: 'deadbeef1234',
                  text: 'export const v = 1;\n',
                }],
                effect: 'ENVIA o texto exato destes 1 arquivo(s) e a instrução PARA FORA DO SEU COMPUTADOR.',
              },
            };
          }
          if (args.action === 'propose') {
            return {
              approval_id: 'apr-cloud-1',
              proposal_id: 'prop-1',
              summary: 'Modo Desenvolvedor (NUVEM): enviar o conteúdo exato para fora do computador.',
            };
          }
        }
        if (command === 'confirm_note') {
          status.proposals.push({
            id: 'edit-1',
            session_id: 'abc123def456',
            branch: 'jarvis/dev-abc123def456',
            instruction: 'atualizar',
            files: ['src/app.ts'],
            expires_in: 900,
          });
          return {
            id: 'rcpt-1',
            state: 'confirmed',
            message: 'Proposta gerada pelo provedor cloud OpenAI (gpt-4.1-mini) para 1 arquivo(s).',
          };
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

test('cloud profile is never auto-selected and review renders egress alert plus exact file text before send', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Desenvolvedor/ }).click();

  const editButton = page.getByRole('button', { name: 'Editar com IA' });
  await expect(editButton).toBeEnabled();
  await editButton.click();

  const modelSelect = page.getByLabel('Modelo');
  await expect(modelSelect).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Revisar envio ao modelo' })).toBeDisabled();

  await page.getByLabel('Arquivos').fill('src/app.ts');
  await page.getByLabel('Instrução').fill('trocar versão para 2');
  await modelSelect.selectOption(cloudId);
  await expect(page.getByText(/revisará o conteúdo exato de cada arquivo/)).toBeVisible();

  await page.getByRole('button', { name: 'Revisar envio ao modelo' }).click();
  const review = page.getByRole('complementary', { name: 'Revisão do modo Desenvolvedor' });
  await expect(review.getByRole('alert')).toContainText('para fora do seu computador');
  await expect(review).toContainText('https://api.openai.com/v1/chat/completions');
  await expect(review).toContainText('somente no cofre do sistema deste projeto');
  await expect(review).toContainText('export const v = 1;');

  const confirmsBefore = await page.evaluate(() => window.calls.filter(c => c.command === 'confirm_note').length);
  expect(confirmsBefore).toBe(0);

  await page.getByRole('button', { name: 'Preparar confirmação' }).click();
  await page.getByRole('button', { name: 'Confirmar' }).click();
  await expect(page.getByText('Propostas geradas')).toBeVisible();
  await expect(page.getByText('src/app.ts')).toBeVisible();
});
