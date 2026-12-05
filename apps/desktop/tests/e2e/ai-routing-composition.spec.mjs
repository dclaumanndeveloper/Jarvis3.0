import { test, expect } from '@playwright/test';

const localId = 'a'.repeat(32);
const cloudId = 'b'.repeat(32);

function install(page) {
  return page.addInitScript(({ lid, cid }) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'ai_providers') {
          if (args.action === 'read') {
            return {
              profiles: [
                { id: lid, name: 'Qwen Local', provider: 'llama_cpp', model: 'qwen2.5-coder', url: 'http://127.0.0.1:8080' },
                { id: cid, name: 'OpenAI Revisor', provider: 'openai', model: 'gpt-4.1-mini', url: 'https://api.openai.com/v1/chat/completions' },
              ],
              default_id: '',
              project_id: 'personal',
              last_output: {
                id: 'out-1',
                profile_id: lid,
                profile_name: 'Qwen Local',
                profile_label: 'llama.cpp · qwen2.5-coder',
                provider: 'llama_cpp',
                model: 'qwen2.5-coder',
                text: 'Saída da Etapa 1 pronta para revisão.',
              },
            };
          }
          if (args.action === 'status') return { busy: false, job: null };
          if (args.action === 'suggest_route') {
            return {
              task_kind: args.parameters.task_kind,
              suggested_profile_id: lid,
              suggested_label: 'Qwen Local · llama.cpp (qwen2.5-coder)',
              provider: 'llama_cpp',
              cloud: false,
              requires_cloud_review: false,
              sensitive_local_only: false,
              reason: 'Perfil local priorizado.',
              notice: 'Sugestão determinística somente leitura; nenhum perfil é trocado ou enviado automaticamente.',
            };
          }
          if (args.action === 'preview' && args.parameters.action === 'compose') {
            return {
              request_id: 'req-compose-1',
              payload_hash: 'h'.repeat(64),
              expires_in: 300,
              preview: {
                action: 'compose',
                profile: { id: cid, name: 'OpenAI Revisor', provider: 'openai', model: 'gpt-4.1-mini', url: 'https://api.openai.com/v1/chat/completions' },
                endpoint: 'https://api.openai.com/v1/chat/completions',
                source_label: args.parameters.source_label,
                text: `Composição Etapa 2 (revisão crítica):\n---\n${args.parameters.source_text}\n---`,
                system: 'Responda em português.',
                max_output_tokens: 1024,
                effect: 'ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR: envia à nuvem após confirmar.',
              },
            };
          }
        }
        if (command === 'plan_assistant') {
          if (args.action === 'read') {
            return {
              state: 'idle',
              busy: false,
              message: 'Nenhuma geração iniciada.',
              draft: null,
              local_ai_ready: false,
              ollama_profiles: [],
              llama_profiles: [{ id: lid, name: 'Qwen Local', model: 'qwen2.5-coder' }],
              cloud_profiles: [{ id: cid, name: 'OpenAI Plano', provider: 'openai', provider_label: 'OpenAI', model: 'gpt-4.1-mini', url: 'https://api.openai.com/v1/chat/completions' }],
            };
          }
          if (args.action === 'suggest_tools') {
            return {
              goal: args.parameters.goal,
              suggestions: [{ server: 'files', tool: 'read_doc', score: 5, matched_terms: ['doc'], reason: 'Termos relacionados no catálogo: doc' }],
              notice: 'Sugestão determinística somente leitura; revise e marque as ferramentas manualmente.',
            };
          }
        }
        if (command === 'execution_plans' && args.action === 'read') {
          return {
            plans: [],
            mcp: { enabled: true, validator_available: true, busy: false, message: 'Pronto', catalog: { files: { tools: [{ name: 'read_doc', inputSchema: {} }] } }, last_call: null },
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
          local_agenda: { items: [], timezone: 'UTC', paused: false },
          external_calendars: { accounts: {}, busy: false },
        };
        if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
        return responses[command];
      },
    };
  }, { lid: localId, cid: cloudId });
}

test('routing suggestion, tool suggestion, and Stage 2 composition never auto-send or auto-execute', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();

  await page.locator('nav').getByRole('button', { name: /Conversa/ }).click();
  await page.getByRole('button', { name: 'Sugerir perfil (não envia)' }).click();
  await expect(page.getByText(/Perfil local priorizado/)).toBeVisible();
  await page.getByRole('button', { name: 'Aplicar sugestão ao seletor' }).click();
  await expect(page.getByLabel('Destino da conversa')).toHaveValue(localId);

  await page.getByText('Compor com outro perfil (Etapa 2 revisada)').click();
  await page.getByRole('button', { name: /Usar última resposta confirmada/ }).click();
  await page.getByLabel('Perfil da Etapa 2').selectOption(cloudId);
  await page.getByRole('button', { name: 'Revisar Etapa 2 (composição)' }).click();
  await expect(page.getByRole('alert')).toContainText('para fora do seu computador');

  const confirms = await page.evaluate(() => window.calls.filter(c => c.command === 'confirm_note').length);
  expect(confirms).toBe(0);
});
