import { test, expect } from '@playwright/test';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.savedSettings = {
      stt_engine: 'whisper_cpp',
      whisper_cli: '',
      whisper_model: '',
      vosk_model: '',
      vosk_python: '',
      faster_whisper_model: '',
      faster_whisper_python: '',
      piper_cli: '',
      piper_model: '',
      vad_enabled: false,
      vad_model: '',
    };
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'voice_preferences') {
          if (args.action === 'read') return window.savedSettings;
          if (args.action === 'validate') {
            return {
              stt: `Motor ativo: ${args.settings.stt_engine} validado.`,
              whisper: 'Whisper opcional.',
              piper: 'Piper pronto.',
            };
          }
          if (args.action === 'save') {
            window.savedSettings = { ...window.savedSettings, ...args.settings };
            return window.savedSettings;
          }
        }
        if (command === 'transcribe_voice') return 'lembre-me de revisar a entrega';
        if (command === 'voice_status') return { ready: true, detail: `Motor ativo: ${window.savedSettings.stt_engine}` };
        if (command === 'speech_status') return { ready: false, detail: 'Piper ausente.' };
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
        if (['proactive', 'autonomy', 'legacy_import'].includes(command)) throw new Error('Indisponível no teste');
        throw new Error(`IPC não simulado: ${command}`);
      },
    };
  });
}

test('switches between whisper_cpp, vosk and faster_whisper without implicit send', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Sistema/ }).click();

  const select = page.getByLabel('Motor de transcrição local (STT)');
  await select.selectOption('vosk');
  await page.getByLabel('Pasta do modelo Vosk (caminho absoluto)').fill('C:/models/vosk-pt');
  await page.locator('.voice-settings').getByRole('button', { name: 'Salvar e aplicar' }).click();
  await expect(page.getByText('Preferências salvas e aplicadas.')).toBeVisible();

  await select.selectOption('faster_whisper');
  await page.getByLabel('Pasta do modelo faster-whisper (com model.bin)').fill('C:/models/fw-small');
  await page.locator('.voice-settings').getByRole('button', { name: 'Validar arquivos' }).click();
  await expect(page.getByText(/faster_whisper validado/)).toBeVisible();

  const turns = await page.evaluate(() => window.calls.filter(c => c.command === 'submit_turn'));
  expect(turns).toHaveLength(0);
});
