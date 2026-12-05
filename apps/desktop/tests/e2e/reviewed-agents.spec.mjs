import { test, expect } from '@playwright/test';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.sessions = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'agents') {
          if (args.action === 'read') {
            return {
              sessions: window.sessions,
              draft_plan: null,
              limits: { max_steps: 6, min_budget_minutes: 5, max_budget_minutes: 60, max_sessions: 30 },
              modes: { project_workflow: 'Sequência de ações do projeto', research_multihop: 'Pesquisa em sub-perguntas', code_review: 'Análise estruturada' },
              step_kinds: { checkpoint_note: 'Registrar nota local', create_task: 'Criar tarefa local' },
              profile_options: { local_ai_ready: false, ollama_profiles: [], llama_profiles: [], cloud_profiles: [] },
              telemetry: { sessions_total: window.sessions.length, active_sessions: window.sessions.filter(s => s.state === 'active').length, completed_sessions: 0, cancelled_sessions: 0, completed_steps: 0, uncertain_steps: 0, average_step_ms: 0 },
            };
          }
          if (args.action === 'preview') {
            return {
              request_id: 'req-agent-1',
              payload_hash: 'h'.repeat(64),
              expires_in: 300,
              preview: {
                kind: args.parameters.action,
                effect: 'Cria apenas o plano revisável com etapas pendentes.',
                steps: args.parameters.steps ?? [],
              },
            };
          }
          if (args.action === 'propose') {
            return { approval_id: 'apr-agent-1', proposal_id: 'p-1', summary: 'Agente revisado: criar plano' };
          }
        }
        if (command === 'confirm_note') {
          window.sessions = [
            {
              id: 's1'.padEnd(32, '0'),
              title: 'Plano teste',
              goal: 'Validar',
              mode: 'project_workflow',
              max_steps: 4,
              time_budget_minutes: 20,
              remaining_seconds: 1200,
              state: 'active',
              revision: 1,
              steps: [
                { id: 'st1', kind: 'checkpoint_note', title: 'Passo 1', parameters: { content: 'ok' }, state: 'pending', output: '', note: '', receipt_state: '', duration_ms: null },
              ],
            },
          ];
          return { state: 'confirmed', message: 'Plano de agente criado com todas as etapas pendentes para confirmação individual.' };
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
        if (command === 'voice_status') return { ready: false, detail: '' };
        if (command === 'speech_status') return { ready: false, detail: '' };
        if (command === 'list_schedules') return { schedules: [] };
        if (command === 'project_notebook') return { objective: '', description: '', decisions: [], resume_point: '' };
        if (command === 'local_agenda') return { items: [] };
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  });
}

test('multi-step reviewed agent plan stays visible and pending until confirmed per step', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Tarefas/ }).click();
  await page.getByText('Agentes revisados de vários passos — plano visível, teto e confirmação por passo').click();

  await page.getByLabel('Título da sessão').fill('Plano teste');
  await page.getByLabel('Objetivo geral').fill('Validar etapas revisadas');
  await page.getByLabel('Título da etapa').fill('Passo de teste');
  await page.getByLabel('Conteúdo / pergunta / título da tarefa').fill('Nota de teste');
  await page.getByRole('button', { name: 'Adicionar etapa' }).click();
  await page.getByRole('listitem').filter({ hasText: 'Registrar diagnóstico inicial' }).getByRole('button', { name: 'Remover' }).click();
  await page.getByRole('button', { name: 'Revisar criação do plano' }).click();
  await page.getByRole('button', { name: 'Preparar confirmação' }).click();
  await page.getByRole('button', { name: 'Confirmar somente esta ação' }).click();

  await expect(page.getByRole('button', { name: 'Revisar próximo passo (1/1)' })).toBeVisible();
});
