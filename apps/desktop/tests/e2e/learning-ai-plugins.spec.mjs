import { test, expect } from '@playwright/test';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.drafted = null;
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'learning') {
          if (args.action === 'read') {
            return {
              mode: 'reviewed_learning_and_approved_plugins_only',
              pending_reviews: 0,
              max_pending_reviews: 3,
              preference_candidates: [
                {
                  id: 'tone_direct',
                  title: 'Ajustar tom de estilo para direto',
                  why: 'Baseado em contagens de auditoria; altera apenas estilo.',
                  patch: { tone: 'direto' },
                },
              ],
              gap_candidates: [
                {
                  id: 'resumo_agenda',
                  file: 'resumo_agenda',
                  name: 'Resumo da Agenda',
                  reason: 'Organizar compromissos locais.',
                  target_folder: 'plugin_drafts',
                },
              ],
              approved_plugins: [
                {
                  id: 'clima',
                  name: 'Clima',
                  description: 'Consulta o clima.',
                  sha256: 'a'.repeat(64),
                  permissions: [],
                  commands: [{ name: 'atual', description: 'Mostra cidade', parameters: [] }],
                },
              ],
              drafted_plugin_call: window.drafted,
              profile_options: {
                local_ai_ready: true,
                ollama_profiles: [],
                llama_profiles: [],
                cloud_profiles: [],
              },
              policy_notes: ['Seleção aceita somente plugins já aprovados por hash.'],
            };
          }
          if (args.action === 'suggest_plugins') {
            return {
              goal: args.parameters.goal,
              approved_only: true,
              auto_executed: false,
              suggestions: [
                {
                  plugin: 'clima',
                  plugin_name: 'Clima',
                  command: 'atual',
                  description: 'Mostra cidade',
                  score: 1,
                  matched_terms: ['clima'],
                  sha256: 'a'.repeat(64),
                },
              ],
            };
          }
          if (args.action === 'preview') {
            return {
              request_id: 'req-learn-1',
              payload_hash: 'l'.repeat(64),
              expires_in: 300,
              summary: 'Consultar IA para sugerir plugin aprovado (somente rascunho; sem executar).',
              preview: {
                kind: args.parameters.action,
                effect: 'Gera apenas rascunho não confiável; requer confirmação separada para executar.',
                sent_text: 'Objetivo: clima',
              },
            };
          }
          if (args.action === 'propose') {
            return {
              approval_id: 'apr-learn-1',
              proposal_id: 'p-learn-1',
              summary: 'Consultar IA para sugerir plugin aprovado (somente rascunho; sem executar).',
            };
          }
        }
        if (command === 'confirm_note') {
          window.drafted = {
            plugin: 'clima',
            command: 'atual',
            arguments: { cidade: 'Recife' },
            rationale: 'Plugin aprovado compatível.',
            sha256: 'a'.repeat(64),
            untrusted_model_output: true,
            auto_executed: false,
            via_cloud: false,
          };
          return {
            state: 'confirmed',
            message: 'Sugestão de plugin validada como dado não confiável; confirme a execução separadamente.',
          };
        }
        if (command === 'core_health') return { status: 'ok', capabilities: [] };
        if (command === 'list_projects') return { active_id: 'personal', projects: [{ id: 'personal', name: 'Pessoal' }] };
        if (command === 'conversation_history') return [];
        if (command === 'list_notes') return [];
        if (command === 'list_tasks') return [];
        if (command === 'productivity_summary') return { open: 0, overdue: 0, due_today: 0, due_next_7_days: 0, completed: 0 };
        if (command === 'local_alerts') return [];
        if (command === 'list_routines') return [];
        if (command === 'audit_log') return [];
        if (command === 'get_memory_settings') return { retention: 25 };
        if (command === 'voice_status') return { enabled: false, detail: 'off', available: false, reason: '' };
        if (command === 'speech_status') return { available: false, detail: 'off', engine: 'none', voice_reminders: false };
        if (command === 'local_mcp') return { enabled: false, servers: {}, catalog: {}, busy: false, message: '', validator_available: false, last_call: null };
        if (command === 'list_schedules') return { items: [], overdue: [] };
        if (command === 'local_agenda') return { items: [] };
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  });
}

test('aprendizado proposto sugere plugin aprovado apenas como rascunho e exige revisão separada para executar', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.locator('nav').getByRole('button', { name: /Sistema/ }).click();
  await page.getByText(/Aprendizado proposto e seleção revisada de plugins/).click();
  await page.getByLabel('Objetivo para escolher plugin aprovado').fill('ver clima');
  await page.getByRole('button', { name: 'Propor chamada com IA' }).click();
  await expect(page.getByRole('region', { name: 'Confirmação de aprendizado' })).toBeVisible();
  await page.getByRole('button', { name: 'Confirmar proposta' }).click();
  await expect(page.getByRole('region', { name: 'Rascunho de chamada por IA' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Preparar execução do plugin' })).toBeVisible();
});
