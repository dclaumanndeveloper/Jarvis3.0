import { test, expect } from './fixtures.mjs';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.ownerEnrolled = true;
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
        if (command === 'owner_voice') {
          const status = { enrolled: window.ownerEnrolled, created_at: window.ownerEnrolled ? '2030-01-10T12:00:00+00:00' : null, problem: null, statement: 'Verificação local e opcional da voz do dono.', consent: 'Confirmo o consentimento para cadastrar a minha voz.', model: 'wespeaker-resnet34-lm', threshold: 0.5, consistency: 0.7, how: 'Cosseno entre vetores.' };
          if (args.action === 'read') return status;
          if (args.action === 'discard') return { message: 'Descartado.' };
          if (args.action === 'delete_preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { title: 'Apagar o cadastro da sua voz', details: ['O modelo numérico é apagado deste computador.'], target: 'x', effect: 'Fica só neste computador.' } };
          if (args.action === 'propose') return { approval_id: 'apr-1', proposal_id: 'p-1', summary: 'Voz do dono: apagar o cadastro da sua voz.' };
        }
        if (command === 'confirm_note') { window.ownerEnrolled = false; return { state: 'confirmed', message: 'Cadastro apagado.' }; }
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

test('owner voice: consent gates recording and deleting goes through review and confirmation', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Abrir navegação' }).click();
  await page.getByRole('button', { name: /Sistema/ }).click();
  await page.getByText('Voz do dono (opcional, só quando você pede)').click();

  await expect(page.getByText(/não prova quem fala/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Verificar se é a minha voz' })).toBeVisible();
  await page.getByRole('button', { name: 'Apagar o cadastro da minha voz' }).click();
  await expect(page.getByRole('heading', { name: 'Apagar o cadastro da sua voz' })).toBeVisible();
  await page.getByRole('button', { name: 'Preparar confirmação' }).click();
  await page.getByRole('button', { name: 'Confirmar' }).click();
  await expect(page.getByText(/Feito: Cadastro apagado/)).toBeVisible();

  // Not enrolled any more: recording stays disabled until consent is ticked, and nothing was recorded.
  const record = page.getByRole('button', { name: /Gravar 3 frases e revisar/ });
  await expect(record).toBeDisabled();
  await page.getByLabel('Confirmo o consentimento para cadastrar a minha voz.').check();
  await expect(record).toBeEnabled();
  const calls = await page.evaluate(() => window.calls.filter(c => c.command === 'owner_voice').map(c => c.args.action));
  expect(calls).not.toContain('enroll_preview');
  expect(calls).not.toContain('verify');
});
