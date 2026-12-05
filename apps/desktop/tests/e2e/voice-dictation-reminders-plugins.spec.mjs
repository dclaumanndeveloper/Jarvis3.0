import { test, expect } from '@playwright/test';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.pluginExecuted = false;
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'speech_status') return { ready: true, detail: 'Worker Piper local pronto.' };
        if (command === 'voice_status') return { ready: true, detail: 'Motor ativo: Whisper.cpp local pronto.' };
        if (command === 'transcribe_voice') return 'lembre-me de revisar contratos vírgula ponto final';
        if (command === 'submit_turn') {
          return {
            id: 'turn-1',
            status: 'responded',
            response: {
              id: 'msg-1',
              turn_id: 'turn-1',
              role: 'assistant',
              content: 'Preparei uma proposta para revisão. Nada foi executado.',
              kind: 'deterministic',
            },
            routing: 'proposal',
            context_consumed: false,
            command: {
              approval: {
                approval_id: 'cmd-1',
                proposal_id: 'prop-1',
                summary: 'Executar o plugin teste, comando eco',
              },
              preview: {
                capability: 'plugins',
                action: 'call',
                data: {
                  operation: 'Executar o plugin teste, comando eco',
                  plugin: 'teste',
                  command: 'eco',
                  arguments: { texto: 'oi' },
                  hash: 'abcdef123456',
                  permissions: [],
                  effect: 'Executa código aprovado somente após confirmação.',
                },
              },
              project_id: 'personal',
              expires_in: 300,
            },
          };
        }
        if (command === 'conversation_commands' && args.action === 'confirm') {
          window.pluginExecuted = true;
          return { state: 'dispatched', message: 'Plugin executado.' };
        }
        if (command === 'core_health') return { status: 'ok', capabilities: [] };
        if (command === 'list_projects') return { active_id: 'personal', projects: [{ id: 'personal', name: 'Pessoal' }] };
        if (command === 'conversation_history') return [];
        if (command === 'list_notes') return [];
        if (command === 'list_tasks') return [];
        if (command === 'productivity_summary') return { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 };
        if (command === 'audit_log') return [];
        if (command === 'list_routines') return [];
        if (command === 'local_alerts') return [];
        if (command === 'project_notebook') return { objective: '', description: '', decisions: [], resume_point: '' };
        if (command === 'local_ai_settings') return { enabled: false, url: 'http://127.0.0.1:11434', model: '' };
        if (command === 'ai_providers') return { profiles: [], default_id: '', project_id: 'personal', last_output: null };
        if (command === 'profiles') return { session_open: true, active: { id: 'main', locked: false }, next: { id: 'main' }, profiles: [] };
        if (command === 'local_mcp') return { enabled: false, servers: {}, catalog: {}, busy: false, message: '', validator_available: false, last_call: null };
        if (command === 'usage_insights') return { available: false, total: 0, summary: '', habits: [], sequences: [], failures: [], unconfirmed: [], suggestions: [] };
        if (command === 'self_report') return { available: false, summary: '', indicators: [], actions: [], limits: [] };
        if (command === 'local_agenda') return { items: [] };
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  });
}

test('voice plugin review card requires click confirmation and voice reminder toggle is opt-in', async ({ page }) => {
  test.setTimeout(60_000);
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();

  await page.getByRole('button', { name: /Sistema/ }).click();
  await expect(page.getByLabel('Ler novos lembretes da agenda com voz local (Piper)')).not.toBeChecked();

  await page.getByRole('button', { name: /Conversa/ }).click();
  await page.getByLabel('Mensagem para Jarvis').fill('executar plugin teste comando eco com texto oi');
  await page.getByRole('button', { name: 'Enviar mensagem' }).click();
  await expect(page.getByText('Executar o plugin teste, comando eco', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => window.pluginExecuted)).toBe(false);
  await page.getByRole('button', { name: /Confirmar somente este comando/ }).click();
  expect(await page.evaluate(() => window.pluginExecuted)).toBe(true);
});
