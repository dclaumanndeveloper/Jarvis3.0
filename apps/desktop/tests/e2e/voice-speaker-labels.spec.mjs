import { test, expect } from '@playwright/test';

const meetingId = 'a'.repeat(32);

function install(page) {
  return page.addInitScript(({ mid }) => {
    window.calls = [];
    window.meetings = [
      {
        id: mid,
        title: 'Daily local',
        transcript: '[Locutor 1] Olá equipe.\n[Locutor 2] Tudo certo.',
        draft: '',
        created_at: '2026-11-26T12:00:00Z',
        speaker_labels: { 'Locutor 1': 'Ana' },
      },
    ];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'list_meetings') {
          return {
            meetings: window.meetings,
            local_ai_ready: false,
            ollama_profiles: [],
            llama_profiles: [],
            cloud_profiles: [],
          };
        }
        if (command === 'propose_meeting') {
          return {
            approval_id: 'apr-relabel-1',
            proposal_id: 'prop-1',
            summary: 'Atualizar rótulos locais de locutores na reunião.',
          };
        }
        if (command === 'confirm_note') {
          window.meetings[0].speaker_labels = { 'Locutor 1': 'Ana', 'Locutor 2': 'Carlos' };
          return { state: 'confirmed', message: 'Rótulos locais de locutores atualizados.' };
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
        if (command === 'voice_status') return { ready: true, detail: 'Motor ativo: Whisper.cpp local pronto.' };
        if (command === 'speech_status') return { ready: false, detail: 'Piper ausente.' };
        if (command === 'project_notebook') return { objective: '', description: '', decisions: [], resume_point: '' };
        if (command === 'usage_insights') return { available: false, total: 0, summary: '', habits: [], sequences: [], failures: [], unconfirmed: [], suggestions: [] };
        if (command === 'self_report') return { available: false, summary: '', indicators: [], actions: [], limits: [] };
        if (command === 'local_agenda') return { items: [] };
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  }, { mid: meetingId });
}

test('opt-in speaker labels and reviewed relabel in meetings without biometric claims', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Reuniões/ }).click();

  await expect(page.getByText(/agrupamento acústico aproximado, sem identificação biométrica/)).toBeVisible();
  await page.getByLabel('Reunião salva').selectOption(meetingId);
  await page.getByText('Rótulos locais de locutores (apelidos desta reunião)').click();
  await page.getByRole('textbox', { name: 'Locutor 2' }).fill('Carlos');
  await page.getByRole('button', { name: 'Revisar rótulos de locutores' }).click();
  await page.getByRole('button', { name: 'Confirmar' }).click();
  await expect(page.getByText('Rótulos locais de locutores atualizados.')).toBeVisible();
});
