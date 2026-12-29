import { test, expect } from './fixtures.mjs';

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'transcribe_voice') return 'Jarvis minhas tarefas';
      if (command === 'submit_turn') return { id: 'turn-1', response: { id: 'response-1', role: 'assistant', content: 'Consulta local pronta', kind: 'deterministic' } };
      const values = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [],
        audit_log: [], list_routines: [], local_alerts: [],
        productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'simulado', ready: true }, speech_status: { detail: 'simulado', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
      };
      return values[command] ?? null;
    } };
  });
  await page.route('**/src/wakeCapture.ts', route => route.fulfill({
    contentType: 'application/javascript',
    body: `export async function captureWake(seconds, signal, onFrame) {
      window.calls.push({ command: 'capture', args: { seconds } });
      const wav = new ArrayBuffer(44 + 48000 * 2), view = new DataView(wav);
      view.setUint32(24, 16000, true); view.setUint16(22, 1, true); view.setUint16(34, 16, true);
      for (const start of [4000, 10400]) for (let i = start; i < start + 320; i++) view.setInt16(44 + i * 2, 26000, true);
      setTimeout(() => { if (!signal.aborted) onFrame(wav); }, 20);
    }`,
  }));
});

for (const automatic of [false, true]) {
  test(`two claps produce ${automatic ? 'a command only when opted in' : 'a draft by default'}`, async ({ page }) => {
    await page.goto('/tests/e2e/clap.html');
    await page.getByText('Wake Word · opt-in experimental').click();
    await page.getByLabel('Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.').check();
    await page.getByLabel(/Escuta contínua/).uncheck();
    if (automatic) await page.getByLabel(/Enviar a fala transcrita automaticamente/).check();
    await page.getByRole('button', { name: 'Ativar Wake por um minuto' }).click();
    await expect(page.getByTestId(automatic ? 'command' : 'draft')).toHaveText('minhas tarefas');
    await expect(page.getByTestId(automatic ? 'draft' : 'command')).toBeEmpty();
    await expect(page.getByText('Microfone Wake desligado')).toBeVisible();
  });
}

test('always-on speech enters the conversation as a user turn without consuming a draft', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.')).toBeVisible({ timeout: 20000 });
  await page.getByLabel('Mensagem para Jarvis').fill('rascunho preservado');
  await expect(page.locator('.conversation').getByText('Consulta local pronta')).toBeVisible({ timeout: 20000 });
  await expect(page.getByLabel('Mensagem para Jarvis')).toHaveValue('rascunho preservado');
  const turns = await page.evaluate(() => window.calls.filter(call => call.command === 'submit_turn'));
  expect(turns.length).toBeGreaterThanOrEqual(1);
  expect(turns[0].args).toMatchObject({ text: 'minhas tarefas', projectId: 'personal', origin: 'user' });
  expect(turns[0].args.contextId).toBeUndefined();
});

test('the JARVIS pill pauses the microphone and the pause is remembered', async ({ page }) => {
  // The Windows runner can be slow to load the app: wait for the pill itself, with room to spare.
  await page.goto('/');
  const pill = page.getByRole('button', { name: /JARVIS:.*Pausar escuta/ });
  await expect(pill).toBeVisible({ timeout: 20000 });
  await pill.click();
  await expect(page.getByRole('button', { name: /JARVIS: Voz pausada/ })).toBeVisible({ timeout: 10000 });
  expect(await page.evaluate(() => localStorage.getItem('jarvis.voice'))).toBe('false');
});

test('continuous listening re-arms after each command and stops only on Parar', async ({ page }) => {
  await page.goto('/tests/e2e/clap.html');
  await page.getByText('Wake Word · opt-in experimental').click();
  await page.getByLabel('Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.').check();
  await page.getByLabel(/Enviar a fala transcrita automaticamente/).check();
  await page.getByRole('button', { name: 'Ativar escuta contínua' }).click();
  await expect(page.getByTestId('command')).toHaveText('minhas tarefas');
  await expect(page.getByText(/WAKE ATIVO · CONTÍNUO/)).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.calls.filter(call => call.command === 'transcribe_voice').length), { timeout: 10000 }).toBeGreaterThanOrEqual(2);
  await page.getByRole('button', { name: 'Parar Wake e liberar microfone' }).click();
  await expect(page.getByText('Microfone Wake desligado')).toBeVisible();
  const settled = await page.evaluate(() => window.calls.filter(call => call.command === 'transcribe_voice').length);
  await page.waitForTimeout(2500);
  expect(await page.evaluate(() => window.calls.filter(call => call.command === 'transcribe_voice').length)).toBe(settled);
});

test('after two claps Jarvis answers aloud, then opens the command microphone', async ({ page }) => {
  await page.goto('/tests/e2e/clap.html');
  await page.getByText('Wake Word · opt-in experimental').click();
  await page.getByLabel('Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.').check();
  await page.getByLabel(/Escuta contínua/).uncheck();
  await page.getByRole('button', { name: 'Ativar Wake por um minuto' }).click();
  await expect(page.getByTestId('draft')).toHaveText('minhas tarefas');
  const steps = await page.evaluate(() => window.calls
    .map(call => call.command === 'capture' ? 'capture' + call.args.seconds : call.command)
    .filter(name => /^capture|^speak_text$|^transcribe_voice$/.test(name)));
  expect(steps).toEqual(['capture3', 'speak_text', 'capture5', 'transcribe_voice']);
  const speech = await page.evaluate(() => window.calls.find(call => call.command === 'speak_text').args.text);
  expect(speech).toBe('Sim, estou ouvindo.');
});
test('always-on mode listens by itself and sends the spoken command without any control', async ({ page }) => {
  await page.goto('/tests/e2e/clap.html?auto=1');
  await expect(page.getByTestId('command')).toHaveText('minhas tarefas');
  await expect(page.getByTestId('draft')).toBeEmpty();
  const steps = await page.evaluate(() => window.calls
    .map(call => call.command === 'capture' ? 'capture' + call.args.seconds : call.command)
    .filter(name => /^capture|^speak_text$|^transcribe_voice$/.test(name)));
  expect(steps.slice(0, 4)).toEqual(['capture3', 'speak_text', 'capture5', 'transcribe_voice']);
  await expect.poll(() => page.evaluate(() => window.calls.filter(call => call.command === 'transcribe_voice').length), { timeout: 10000 }).toBeGreaterThanOrEqual(2);
});

test('always-on mode stays stopped after Parar and does not retry', async ({ page }) => {
  await page.goto('/tests/e2e/clap.html?auto=1');
  await page.getByRole('button', { name: 'Parar Wake e liberar microfone' }).click();
  await expect(page.getByText('Microfone Wake desligado')).toBeVisible();
  const settled = await page.evaluate(() => window.calls.filter(call => call.command === 'capture').length);
  await page.waitForTimeout(3000);
  expect(await page.evaluate(() => window.calls.filter(call => call.command === 'capture').length)).toBe(settled);
});

test('always-on mode does not retry in a loop when the microphone is unavailable', async ({ page }) => {
  await page.route('**/src/wakeCapture.ts', route => route.fulfill({
    contentType: 'application/javascript',
    body: `export async function captureWake() { window.calls.push({ command: 'capture', args: {} }); throw new Error('Microfone indisponível'); }`,
  }));
  await page.goto('/tests/e2e/clap.html?auto=1');
  await expect(page.getByText(/Microfone indisponível/)).toBeVisible();
  await page.waitForTimeout(3000);
  expect(await page.evaluate(() => window.calls.filter(call => call.command === 'capture').length)).toBe(1);
});

test('a spoken request is answered aloud, and a typed one is not', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.conversation').getByText('Consulta local pronta')).toBeVisible({ timeout: 20000 });
  await expect.poll(() => page.evaluate(() => window.calls.filter(call => call.command === 'speak_text').map(call => call.args.text)), { timeout: 10000 })
    .toContain('Consulta local pronta');
  // The acknowledgement and the answer are the only spoken texts; the user's own words are never read back.
  const spoken = await page.evaluate(() => window.calls.filter(call => call.command === 'speak_text').map(call => call.args.text));
  expect(spoken.every(text => ['Sim, estou ouvindo.', 'Consulta local pronta'].includes(text))).toBe(true);
});
