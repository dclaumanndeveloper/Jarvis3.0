import { test, expect } from '@playwright/test';

const llamaId = 'a'.repeat(32);

function install(page) {
  return page.addInitScript((lid) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'local_vision') {
          if (args.action === 'read') {
            return {
              state: 'idle',
              busy: false,
              message: 'Nenhuma análise iniciada.',
              settings: { enabled: true, url: 'http://127.0.0.1:11434', model: 'visual' },
              configuration_error: null,
              model_error: null,
              ollama_profiles: [],
              llama_profiles: [{ id: lid, name: 'GGUF Visão', model: 'qwen2.5-vl' }],
              cloud_blocked: true,
              blocked_cloud_count: 1,
              result: null,
            };
          }
          if (args.action === 'discard') return { message: 'Descartado.' };
        }
        if (command === 'face_identity') {
          if (args.action === 'read') return { people: [], problem: '', statement: 'Identificação facial local e opcional.', consent: 'Consinto.', limits: { people: 5, samples: 3, label: 40 }, threshold: 0.92, how: 'LBP.' };
          if (args.action === 'discard') return { message: 'Descartado.' };
        }
        if (command === 'semantic_memory') {
          if (args.action === 'read') {
            return {
              busy: false,
              configured: true,
              message: 'Busca semântica pronta.',
              done: 0,
              total: 0,
              count: 2,
              frozen: false,
              settings: { enabled: true, url: 'http://127.0.0.1:11434', model: 'nomic-embed-text' },
              ollama_profiles: [],
              llama_profiles: [{ id: lid, name: 'GGUF Embed', model: 'nomic-embed' }],
              cloud_blocked: true,
              blocked_cloud_count: 1,
              results: [],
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
          list_memory: [],
          memory_maintenance: { counts: {}, total: 0, excluded: 0, conversation_retention: 100, frozen: false, snapshot_at: null, can_rollback: false },
          memory_graph: { nodes: [], edges: [], notice: '' },
        };
        if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
        return responses[command];
      },
    };
  }, llamaId);
}

test('vision and semantic memory expose only local profiles and explain cloud refusal', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();

  await page.locator('nav').getByRole('button', { name: 'Visão Imagem revisada, análise local' }).click();
  await expect(page.getByText(/Perfis em nuvem \(1\) ficam bloqueados na Visão/)).toBeVisible();
  const visionSelect = page.getByLabel('Perfil local de IA (nuvem recusada)');
  await expect(visionSelect).toHaveValue('');
  await visionSelect.selectOption(llamaId);
  await expect(visionSelect).toHaveValue(llamaId);

  await page.locator('nav').getByRole('button', { name: /Memória/ }).click();
  await page.getByText('Busca por significado — embeddings locais opcionais').click();
  await expect(page.getByText(/Perfis em nuvem \(1\) ficam bloqueados em embeddings/)).toBeVisible();
  const semanticSelect = page.getByLabel('Perfil local de IA para embeddings (nuvem recusada)');
  await expect(semanticSelect).toHaveValue('');
  await semanticSelect.selectOption(llamaId);
  await expect(semanticSelect).toHaveValue(llamaId);
});
