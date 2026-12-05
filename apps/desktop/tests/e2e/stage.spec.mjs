import { test, expect } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis.voice', 'false');
    const values = {
      core_health: { status: 'ok', capabilities: [] },
      conversation_history: [
        { id: 'u1', role: 'user', content: 'minhas tarefas', kind: 'user', created_at: '2026-12-05T10:00:00Z' },
        { id: 'a1', role: 'assistant', content: 'Você tem 3 tarefas abertas.', kind: 'deterministic', created_at: '2026-12-05T10:00:01Z' },
      ],
      list_notes: [], list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
      productivity_summary: { open: 3, completed: 1, overdue: 1, due_today: 2, due_next_7_days: 0 },
      voice_status: { detail: 'simulado', ready: true }, speech_status: { detail: 'simulado', ready: false },
      list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
    };
    window.__TAURI_INTERNALS__ = { invoke: async command => values[command] ?? null };
  });
});

test('context cards float beside the sphere and "Voz e contexto" is a collapsed drawer', async ({ page }) => {
  await page.goto('/');
  const cards = page.getByRole('list', { name: 'Contexto do momento' });
  await expect(cards).toBeVisible({ timeout: 20000 });
  await expect(cards.getByText('Última resposta')).toBeVisible();
  await expect(cards.getByText('Você tem 3 tarefas abertas.')).toBeVisible();
  await expect(cards.getByText('3 abertas · 2 para hoje · 1 atrasadas')).toBeVisible();
  const drawer = page.locator('details.context-drawer');
  await expect(drawer).not.toHaveAttribute('open', '');
  await expect(page.getByRole('button', { name: 'Segure para falar' })).toBeHidden();
  await drawer.getByText('Voz e contexto').click();
  await expect(page.getByRole('button', { name: 'Segure para falar' })).toBeVisible();
});
