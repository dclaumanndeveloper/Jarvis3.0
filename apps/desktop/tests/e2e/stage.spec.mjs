import { test, expect } from './fixtures.mjs';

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

test('the user bubble, the highlighted figure and the context cards sit around the sphere', async ({ page }) => {
  await page.goto('/');
  const bubble = page.getByLabel('O que você pediu');
  await expect(bubble).toBeVisible({ timeout: 20000 });
  await expect(bubble).toContainText('minhas tarefas');
  await expect(bubble).toContainText('Resposta local');
  const cards = page.getByRole('list', { name: 'Contexto do momento' });
  await expect(cards).toBeVisible();
  // The figure of the reply is shown large and the rest becomes the caption.
  const reply = cards.getByRole('listitem').filter({ hasText: 'Resposta' });
  await expect(reply.locator('.stage-value')).toHaveText('3 tarefas');
  await expect(reply).toContainText('Você tem abertas.');
  const tasks = cards.getByRole('listitem').filter({ hasText: 'Tarefas abertas' });
  await expect(tasks.locator('.stage-value')).toHaveText('3');
  await expect(tasks).toContainText('2 para hoje · 1 atrasadas');
});

test('"Voz e contexto" is a collapsed drawer', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('list', { name: 'Contexto do momento' })).toBeVisible({ timeout: 20000 });
  const drawer = page.locator('details.context-drawer');
  await expect(drawer).not.toHaveAttribute('open', '');
  await expect(page.getByRole('button', { name: 'Segure para falar' })).toBeHidden();
  await drawer.getByText('Voz e contexto').click();
  await expect(page.getByRole('button', { name: 'Segure para falar' })).toBeVisible();
});

test('the stage is one screen without scroll and the history drawer opens on demand', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('jarvis.history', 'closed'));
  await page.goto('/');
  await expect(page.getByRole('list', { name: 'Contexto do momento' })).toBeVisible({ timeout: 20000 });
  for (const size of [{ width: 1280, height: 800 }, { width: 480, height: 900 }]) {
    await page.setViewportSize(size);
    const overflow = await page.evaluate(() => ({ y: document.documentElement.scrollHeight - innerHeight, x: document.documentElement.scrollWidth - innerWidth }));
    expect(overflow.y).toBeLessThanOrEqual(0);
    expect(overflow.x).toBeLessThanOrEqual(0);
  }
  const toggle = page.getByRole('button', { name: 'Abrir histórico' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await toggle.click();
  await expect(page.getByRole('button', { name: 'Fechar histórico' })).toHaveAttribute('aria-expanded', 'true');
});
