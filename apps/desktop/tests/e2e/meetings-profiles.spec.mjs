import { test, expect } from '@playwright/test';

const cloudId = 'b'.repeat(32);
const meetingId = 'a'.repeat(32);

function install(page) {
  return page.addInitScript(({ cid, mid }) => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'list_meetings') {
          return {
            meetings: [{
              id: mid,
              title: 'Reunião sintética',
              transcript: 'Ana deve revisar a entrega até 2026-12-01.',
              draft: '',
              created_at: '2030-01-01T00:00:00Z',
            }],
            local_ai_ready: false,
            ollama_profiles: [],
            llama_profiles: [],
            cloud_profiles: [{
              id: cid,
              name: 'OpenAI atas',
              provider: 'openai',
              provider_label: 'OpenAI',
              model: 'gpt-4.1-mini',
              url: 'https://api.openai.com/v1/chat/completions',
            }],
          };
        }
        if (command === 'propose_meeting') {
          return {
            approval_id: 'apr-meet-1',
            proposal_id: 'prop-meet-1',
            summary: 'ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR: enviar transcrição salva.',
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
  }, { cid: cloudId, mid: meetingId });
}

test('meetings never auto-select cloud and require egress alert plus exact transcript review', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.locator('nav').getByRole('button', { name: /Reuniões/ }).click();

  await page.getByLabel('Reunião salva').selectOption(meetingId);
  const profileSelect = page.getByLabel('Modelo para ata e sugestões');
  await expect(profileSelect).toHaveValue('');

  await profileSelect.selectOption(cloudId);
  await expect(page.getByText(/na revisão abaixo você verá a transcrição exata/)).toBeVisible();
  await page.getByRole('button', { name: /Revisar geração de ata com OpenAI \(nuvem\)/ }).click();

  const review = page.locator('.proposal').filter({ hasText: 'Isto envia a transcrição completa' });
  await expect(page.getByRole('alert')).toContainText('para fora do seu computador');
  await expect(review).toContainText('https://api.openai.com/v1/chat/completions');
  await expect(review).toContainText('Ana deve revisar a entrega até 2026-12-01.');

  const confirms = await page.evaluate(() => window.calls.filter(c => c.command === 'confirm_note').length);
  expect(confirms).toBe(0);
});
