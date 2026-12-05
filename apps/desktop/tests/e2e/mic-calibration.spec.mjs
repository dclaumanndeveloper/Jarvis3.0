import { test, expect } from '@playwright/test';

// The browser's synthetic microphone exercises the real capture path (worklet included) without hardware.
test.use({ permissions: ['microphone'], launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } });

const answers = {
  core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
  list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
  voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
  list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
};

async function open(page, denyMicrophone = false, shortCaptures = 0) {
  await page.addInitScript(([values, deny, short]) => {
    window.mediaCalls = 0;
    // The always-on listener would also open the microphone on the conversation screen; keep it paused here.
    localStorage.setItem('jarvis.voice', 'false');
    // Simulates an audio clock that lags the wall clock: the first `short` captures deliver only 0.8 s of audio.
    if (short) {
      const Real = window.AudioWorkletNode;
      let captures = 0;
      window.AudioWorkletNode = class extends Real {
        constructor(context, name, options) {
          super(context, name, options);
          const index = captures++;
          const port = this.port;
          Object.defineProperty(port, 'onmessage', { configurable: true, set: handler => {
            port.addEventListener('message', event => handler(index < short && event.data.samples ? { data: { samples: event.data.samples.slice(0, 13056) } } : event));
            port.start();
          } });
        }
      };
    }
    const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      window.mediaCalls++;
      if (deny) throw new DOMException('negado', 'NotAllowedError');
      return real(constraints);
    };
    window.__TAURI_INTERNALS__ = { invoke: async command => (command in values ? values[command] : null) };
  }, [answers, denyMicrophone, shortCaptures]);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Sistema/ }).first().click();
  await page.getByText('Calibração do microfone — medir ruído e nível da voz').click();
}

test('opening the panel never touches the microphone', async ({ page }) => {
  await open(page);
  await expect(page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ })).toBeEnabled();
  await expect(page.getByRole('button', { name: /2\. Medir a minha voz/ })).toBeDisabled();
  await expect(page.getByText(/nada é gravado, guardado ou enviado/)).toBeVisible();
  expect(await page.evaluate(() => window.mediaCalls)).toBe(0);
});

test('a denied microphone is explained and nothing is left running', async ({ page }) => {
  await open(page, true);
  await page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ }).click();
  await expect(page.locator('section[aria-labelledby="mic-title"]').getByRole('alert')).toContainText('O microfone foi negado');
  expect(await page.evaluate(() => window.mediaCalls)).toBe(1);
  await expect(page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Cancelar' })).toHaveCount(0);
});

test('the real capture path produces numbers and a verdict, then the voice step unlocks', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ }).click();
  await expect(page.getByText(/Medindo o ambiente/)).toBeVisible();
  await expect(page.getByRole('table', { name: 'Medições' })).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole('row', { name: /Ambiente/ })).toContainText('dBFS');
  await expect(page.getByRole('button', { name: /2\. Medir a minha voz/ })).toBeEnabled();
  await page.getByRole('button', { name: /2\. Medir a minha voz/ }).click();
  await expect(page.getByRole('row', { name: /Voz/ })).toContainText('dBFS', { timeout: 15000 });
  await expect(page.getByRole('heading', { level: 3 })).toBeVisible();
  // Two measurements; each may be taken a second time when the audio clock lags (see the tests below).
  const calls = await page.evaluate(() => window.mediaCalls);
  expect(calls).toBeGreaterThanOrEqual(2);
  expect(calls).toBeLessThanOrEqual(4);
});

test('a capture that holds too little audio is measured again once and then gives a verdict', async ({ page }) => {
  await open(page, false, 1);
  await page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ }).click();
  await expect(page.getByRole('table', { name: 'Medições' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('heading', { level: 3 })).toBeVisible();
  await expect(page.locator('section[aria-labelledby="mic-title"]').getByRole('alert')).toHaveCount(0);
  expect(await page.evaluate(() => window.mediaCalls)).toBe(2);
});

test('a capture that stays too short says so instead of showing numbers without a verdict', async ({ page }) => {
  await open(page, false, 2);
  await page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ }).click();
  await expect(page.locator('section[aria-labelledby="mic-title"]').getByRole('alert')).toContainText('Captura curta demais', { timeout: 20000 });
  await expect(page.getByRole('heading', { level: 3 })).toHaveCount(0);
  expect(await page.evaluate(() => window.mediaCalls)).toBe(2);
});

test('cancelling stops the measurement and keeps nothing', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: /1\. Medir o ruído do ambiente/ }).click();
  await page.getByRole('button', { name: 'Cancelar' }).click();
  await expect(page.locator('section[aria-labelledby="mic-title"]').getByRole('alert')).toContainText('Medição cancelada. Nada foi guardado.');
  await expect(page.getByRole('table', { name: 'Medições' })).toHaveCount(0);
});
