import { test, expect } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.__feedbackState = {
      version: 1,
      project_id: "personal",
      total: 0,
      up: 0,
      down: 0,
      by_message: {},
    };
    window.__ipcCalls = [];
    window.__TAURI_INTERNALS__ = {
      invoke: async (command, args) => {
        window.__ipcCalls.push({ command, args });
        if (command === "response_feedback") {
          if (args.action === "status") return window.__feedbackState;
          if (args.action === "record") {
            const { message_id, verdict, reason } = args.payload;
            const prev = window.__feedbackState.by_message[message_id];
            if (prev?.verdict === "up") window.__feedbackState.up--;
            if (prev?.verdict === "down") window.__feedbackState.down--;
            if (!prev) window.__feedbackState.total++;
            window.__feedbackState.by_message[message_id] = {
              verdict,
              reason: reason ?? "",
              updated_at: "2026-11-28T20:00:00+00:00",
            };
            if (verdict === "up") window.__feedbackState.up++;
            else window.__feedbackState.down++;
            return window.__feedbackState;
          }
        }
        const responses = {
          core_health: { status: "ok", capabilities: [] },
          conversation_history: [
            {
              id: "msg-a-1",
              turn_id: "turn-1",
              role: "assistant",
              content: "Resposta local pronta.",
              kind: "deterministic",
            },
          ],
          list_notes: [],
          list_tasks: [],
          audit_log: [],
          list_routines: [],
          local_alerts: [],
          productivity_summary: { open: 0, completed: 0, overdue: 0, due_today: 0, due_next_7_days: 0 },
          voice_status: { detail: "Synthetic", ready: false },
          speech_status: { detail: "Synthetic", ready: false },
          list_projects: { projects: [{ id: "personal", name: "Pessoal" }], active_id: "personal" },
        };
        if (!(command in responses)) throw new Error(`Unexpected IPC: ${command}`);
        return responses[command];
      },
    };
  });
});

test("records explicit thumbs up and thumbs down feedback without altering conversation text", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Abrir navegação" }).click();
  await page.getByRole("button", { name: /Conversa/ }).click();
  await expect(page.locator(".conversation").getByText("Resposta local pronta.")).toBeVisible();

  const upButton = page.getByRole("button", { name: /Útil/ });
  const downButton = page.getByRole("button", { name: /Não útil/ });
  await expect(upButton).toHaveAttribute("aria-pressed", "false");

  await upButton.click();
  await expect(upButton).toHaveAttribute("aria-pressed", "true");

  await downButton.click();
  await expect(downButton).toHaveAttribute("aria-pressed", "true");
  await expect(upButton).toHaveAttribute("aria-pressed", "false");

  const reasonBox = page.getByLabel("Motivo opcional do feedback negativo");
  await reasonBox.fill("Faltou detalhe objetivo");
  await page.getByRole("button", { name: "Salvar motivo" }).click();

  const recordCalls = await page.evaluate(() =>
    window.__ipcCalls.filter((item) => item.command === "response_feedback" && item.args.action === "record"),
  );
  expect(recordCalls.length).toBe(3);
  expect(recordCalls.at(-1).args.payload).toEqual({
    message_id: "msg-a-1",
    verdict: "down",
    reason: "Faltou detalhe objetivo",
  });
});
