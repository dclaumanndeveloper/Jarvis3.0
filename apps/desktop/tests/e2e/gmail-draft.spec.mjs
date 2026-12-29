import { test, expect, goTo } from './fixtures.mjs';

function install(page) {
  return page.addInitScript(() => {
    window.calls = [];
    window.gmail = { connected: false, connecting: false };
    window.savedSettings = { stt_engine: 'whisper_cpp', whisper_cli: '', whisper_model: '', vosk_model: '', vosk_python: '', faster_whisper_model: '', faster_whisper_python: '', piper_cli: '', piper_model: '', vad_enabled: false, vad_model: '' };
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.calls.push({ command, args });
        if (command === 'gmail_draft') {
          const g = window.gmail;
          const status = () => ({
            connected: g.connected, connecting: g.connecting, auth_pending: g.connecting, message: '',
            connect_note: 'Ao conectar, o Google mostra a permissão «gmail.compose».',
            effect: 'Cria UM rascunho na sua conta do Gmail. Nada é enviado.',
            statement: 'Só cria rascunho. Enviar continua sendo um passo seu, no Gmail.',
            limits: { recipients: 5, subject: 200, body: 20000 },
          });
          if (args.action === 'read') return status();
          if (args.action === 'discard') return { message: 'Descartado.' };
          if (args.action === 'connect') { g.connecting = true; setTimeout(() => { g.connecting = false; g.connected = true; }, 300); return { message: 'Login aberto no navegador do sistema. Autorize e volte ao Jarvis.' }; }
          if (args.action === 'disconnect') { g.connected = false; return { message: 'Conta desconectada. A autorização foi revogada no Google.' }; }
          if (args.action === 'preview') return { request_id: 'r', payload_hash: 'h', expires_in: 300, preview: { ...args.parameters.draft, effect: 'Cria UM rascunho. Nada é enviado.' } };
          if (args.action === 'propose') return { approval_id: 'apr-1', proposal_id: 'p-1', summary: 'Gmail: criar rascunho «Reunião»; não envia.' };
        }
        if (command === 'voice_preferences' && args.action === 'read') return window.savedSettings;
        if (command === 'confirm_note') return { state: 'confirmed', message: 'Rascunho criado no Gmail. Revise e envie pelo próprio Gmail.' };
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

const actions = page => page.evaluate(() => window.calls.filter(c => c.command === 'gmail_draft').map(c => c.args.action));

test('gmail draft: nothing is requested until Conectar, and no send path exists', async ({ page }) => {
  await install(page);
  await page.goto('/');
  await goTo(page, 'Memória');
  await page.getByText(/Rascunho no Gmail — só cria o rascunho/).click();

  await expect(page.getByText('Só cria rascunho. Enviar continua sendo um passo seu, no Gmail.')).toBeVisible();
  const connect = page.getByRole('button', { name: 'Conectar ao Gmail' });
  await expect(connect).toBeDisabled();
  await expect(page.getByLabel(/Segredo do cliente/)).toHaveAttribute('type', 'password');
  // The panel only reads its state (it may remount while the project loads); nothing asks Google for anything.
  expect((await actions(page)).filter(action => !['read', 'discard'].includes(action))).toEqual([]);
  await expect(page.getByRole('button', { name: /enviar/i })).toHaveCount(0);

  await page.getByLabel(/Client ID do app Desktop/).fill('123456-teste.apps.googleusercontent.com');
  await connect.click();
  expect(await actions(page)).toContain('connect');
  await expect(page.getByText(/Conta conectada/)).toBeVisible({ timeout: 8000 });
  const sent = await page.evaluate(() => window.calls.find(c => c.args?.action === 'connect').args.parameters);
  expect(sent).toEqual({ client_id: '123456-teste.apps.googleusercontent.com', client_secret: '' });
});

test('gmail draft: the draft is reviewed, then confirmed, and the account can be disconnected', async ({ page }) => {
  await install(page);
  await page.addInitScript(() => { window.gmail.connected = true; });
  await page.goto('/');
  await goTo(page, 'Memória');
  await page.getByText(/Rascunho no Gmail — só cria o rascunho/).click();

  const review = page.getByRole('button', { name: 'Revisar rascunho' });
  await expect(review).toBeDisabled();
  await page.getByLabel(/Para/).fill('ana@exemplo.com, bia@exemplo.com');
  await page.getByLabel('Assunto').fill('Reunião');
  await page.getByLabel('Texto').fill('Podemos falar amanhã?');
  await review.click();
  await expect(page.getByRole('heading', { name: 'Revisar rascunho' })).toBeVisible();
  await expect(page.getByText('ana@exemplo.com, bia@exemplo.com')).toBeVisible();
  expect(await actions(page)).not.toContain('propose');
  await page.getByRole('button', { name: 'Preparar confirmação' }).click();
  expect(await page.evaluate(() => window.calls.some(c => c.command === 'confirm_note'))).toBe(false);
  await page.getByRole('button', { name: 'Criar rascunho no Gmail' }).click();
  await expect(page.getByText(/Feito: Rascunho criado no Gmail/)).toBeVisible();
  const draft = await page.evaluate(() => window.calls.find(c => c.args?.action === 'preview').args.parameters.draft);
  expect(draft.to).toEqual(['ana@exemplo.com', 'bia@exemplo.com']);

  await page.getByRole('button', { name: 'Desconectar a conta' }).click();
  await expect(page.getByText(/Conta desconectada/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Conectar ao Gmail' })).toBeVisible();
});
