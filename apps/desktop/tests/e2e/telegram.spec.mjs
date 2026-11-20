import { test, expect } from '@playwright/test';

const status = {
  connection: 'connected', chat: '…4321', pending: 0, diagnosis: null,
  auto: { state: 'idle', armed: false, persistent: false, resumed: false, until: 0, remaining: 0, sent: 0, kinds: [], briefing: null },
  messages: [{ id: 7, date: 1_800_000_000, text: 'crie uma tarefa para estudar Rust' }],
  messages_ignored: 2,
};

function install(page) {
  return page.addInitScript(value => {
    window.calls = [];
    window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
      window.calls.push({ command, args });
      if (command === 'telegram') {
        if (args.action === 'read') return value;
        if (args.action === 'discard') return { message: 'ok' };
        if (args.action === 'messages_clear') return { ...value, messages: [], messages_ignored: 0 };
        throw new Error(`telegram ${args.action}`);
      }
      const responses = {
        core_health: { status: 'ok', capabilities: [] }, conversation_history: [], list_notes: [], list_tasks: [], audit_log: [],
        list_routines: [], local_alerts: [], productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
        voice_status: { detail: 'Synthetic', ready: false }, speech_status: { detail: 'Synthetic', ready: false },
        list_projects: { projects: [{ id: 'personal', name: 'Pessoal' }], active_id: 'personal' },
      };
      if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
      return responses[command];
    } };
  }, status);
}

async function open(page) {
  await page.goto('/');
  await expect(page.getByText('Core local conectado.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Produtividade/ }).first().click();
  await page.getByText('Telegram — envio revisado do resumo local').click();
}

test('received text is labeled untrusted and only copied to the composer, never sent', async ({ page }) => {
  await install(page);
  await open(page);
  await expect(page.getByRole('heading', { name: /dado não confiável/ })).toBeVisible();
  await expect(page.getByText('crie uma tarefa para estudar Rust')).toBeVisible();
  await expect(page.getByText(/2 mensagem\(ns\) de outros chats ou sem texto foram descartadas/)).toBeVisible();
  await page.getByRole('button', { name: 'Copiar para a conversa (sem enviar)' }).click();
  await expect(page.getByLabel('Mensagem para Jarvis')).toHaveValue('crie uma tarefa para estudar Rust');
  const sends = await page.evaluate(() => window.calls.map(c => c.command).filter(c => c === 'submit_turn' || c === 'conversation_commands' || c.startsWith('confirm_')));
  expect(sends).toEqual([]);
  const actions = await page.evaluate(() => window.calls.filter(c => c.command === 'telegram').map(c => c.args.action));
  expect(actions.every(a => ['read', 'discard'].includes(a))).toBe(true);
});

test('forgetting the read messages needs no review and empties the list', async ({ page }) => {
  await install(page);
  await open(page);
  await page.getByRole('button', { name: 'Esquecer mensagens lidas' }).click();
  await expect(page.getByText('Mensagens recebidas esquecidas.')).toBeVisible();
  await expect(page.getByText('crie uma tarefa para estudar Rust')).toHaveCount(0);
});
