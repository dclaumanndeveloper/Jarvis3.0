import { test, expect } from './fixtures.mjs';

function install(page, { voice }) {
  return page.addInitScript(enabled => {
    localStorage.setItem('jarvis.voice', String(enabled));
    window.__calls = []; window.__rec = [];
    const values = {
      core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [], list_routines: [], local_alerts: [],
      productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
      voice_status: { detail: 'simulado', ready: false }, speech_status: { detail: 'Worker Piper local pronto.', ready: true },
      voice_preferences: { piper_model: ['C:', 'Users', 'alguem', 'voices', 'pt_BR-faber-medium.onnx'].join(String.fromCharCode(92)) },
      transcribe_voice: { text: '', language: 'pt' },
      list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
    };
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => { window.__calls.push({ command, args }); return values[command] ?? null; } };
    if (enabled) {
      navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {}, onended: null }] });
      window.MediaRecorder = class { constructor() { window.__rec.push('new'); } start() { window.__rec.push('start'); } stop() { window.__rec.push('stop'); this.onstop?.(); } };
    }
  }, voice);
}

test('the voice dialog shows only the configured voice file name and plays a sample on request', async ({ page }) => {
  await install(page, { voice: false });
  await page.goto('/');
  await page.getByRole('button', { name: 'Voz do Jarvis' }).click();
  const dialog = page.getByRole('dialog', { name: /Voz do Jarvis/ });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('list', { name: 'Vozes disponíveis' })).toContainText('pt_BR-faber-medium.onnx');
  await expect(dialog).not.toContainText('alguem');
  expect(await page.evaluate(() => window.__calls.filter(call => call.command === 'speak_text').length)).toBe(0);
  await dialog.getByRole('button', { name: 'Ouvir' }).click();
  await expect.poll(() => page.evaluate(() => window.__calls.filter(call => call.command === 'speak_text').map(call => call.args.text))).toEqual(['Olá. Eu sou o Jarvis. Esta é a minha voz.']);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test('holding Space records and releasing it stops; typing a space in the composer does not record', async ({ page }) => {
  await install(page, { voice: true });
  // An always-on listener that really holds the microphone (it stays "busy" until the app disables it), the default state.
  await page.route('**/src/wakeCapture.ts', route => route.fulfill({ contentType: 'application/javascript', body: 'export async function captureWake() {}' }));
  await page.goto('/');
  await expect(page.getByRole('button', { name: /^JARVIS:/ })).toBeVisible({ timeout: 20000 });
  await page.getByLabel('Mensagem para Jarvis').click();
  await page.keyboard.type('a b');
  expect(await page.evaluate(() => window.__rec.length)).toBe(0);
  await page.locator('body').click({ position: { x: 5, y: 300 } });
  await expect(page.getByRole('button', { name: /^JARVIS: Escutando/ })).toBeVisible({ timeout: 20000 });
  await page.keyboard.down('Space');
  await expect.poll(() => page.evaluate(() => window.__rec)).toContain('start');
  await page.keyboard.up('Space');
  await expect.poll(() => page.evaluate(() => window.__rec)).toContain('stop');
});
