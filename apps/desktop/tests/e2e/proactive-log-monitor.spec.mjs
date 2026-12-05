import { test, expect } from '@playwright/test';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'proactive') {
          if (args.action === 'read') {
            return {
              project_id: 'personal',
              mode: 'reviewed_proposals_only',
              background_loops: false,
              pending_reviews: 0,
              max_pending_reviews: 3,
              log_monitor: {
                generated_at: '2026-11-26T20:00:00Z',
                mode: 'on_demand_metadata_only',
                background_loops: false,
                personal_text_read: false,
                severity: 'attention',
                counts: {
                  events_24h: 4,
                  events_7d: 10,
                  confirmed_24h: 3,
                  failed_24h: 1,
                  uncertain_24h: 0,
                  uncertain_total: 0,
                  tasks_open: 2,
                  tasks_overdue: 1,
                  tasks_due_today: 0,
                  inbox_pending: 1,
                  focus_state: 'none',
                  agenda_due: 0,
                  plans_active: 0,
                  agent_active: 0,
                  plugins_approved: 1,
                  plugins_attention: 0,
                  degraded_capabilities: [],
                  system_alerts: 0,
                },
                signals: [
                  { id: 'audit_24h', label: 'Auditoria (24h)', severity: 'attention', detail: '4 eventos: 3 confirmados, 1 falha.' },
                ],
              },
              candidates: [
                {
                  id: 'inbox_operational_digest',
                  title: 'Registrar resumo operacional na caixa de produtividade',
                  why: '4 eventos em 24h, 1 tarefa vencida.',
                  target_capability: 'productivity',
                  target_action: 'inbox_add',
                  priority: 'alta',
                  eligible: true,
                  blocked_reason: '',
                  requires_confirmation: true,
                  auto_executed: false,
                },
              ],
              policy_notes: ['O monitor de logs lê somente contadores e horários sob consulta.'],
            };
          }
          if (args.action === 'preview') {
            return {
              request_id: 'req-proactive-1',
              payload_hash: 'p'.repeat(64),
              expires_in: 300,
              summary: 'Aplicar sugestão proativa “Resumo operacional dos logs”.',
              preview: {
                candidate_id: 'inbox_operational_digest',
                title: 'Resumo operacional dos logs',
                target: 'productivity:inbox_add',
                severity: 'attention',
                digest_body: 'Severidade: attention · Eventos 24h: 4',
              },
            };
          }
          if (args.action === 'propose') {
            return {
              approval_id: 'apr-proactive-1',
              proposal_id: 'prop-1',
              summary: 'Aplicar sugestão proativa “Resumo operacional dos logs”.',
            };
          }
          if (args.action === 'discard') {
            return { message: 'Revisões proativas descartadas.' };
          }
        }
        if (command === 'confirm_note') {
          return { state: 'confirmed', message: 'Produtividade atualizada no projeto.' };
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
        if (command === 'project_notebook') return { objective: '', next_step: '', decisions: [] };
        if (command === 'local_mcp') return { servers: [] };
        if (command === 'list_schedules') return { items: [], overdue: [] };
        if (command === 'local_agenda') return { items: [] };
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  });
}

test('monitor de logs e política proativa exigem revisão e confirmação antes de aplicar candidato', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: 'Visão geral Hoje' }).click();
  await page.getByText(/Monitor operacional de logs/).click();
  await expect(page.getByText(/Registrar resumo operacional na caixa de produtividade/)).toBeVisible();
  await page.getByRole('button', { name: 'Revisar sugestão' }).first().click();
  await expect(page.getByRole('region', { name: 'Confirmação proativa' })).toBeVisible();
  await page.getByRole('button', { name: 'Confirmar sugestão' }).click();
  await expect(page.getByText('Produtividade atualizada no projeto.')).toBeVisible();
});
