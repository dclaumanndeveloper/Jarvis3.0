import test from "node:test";
import assert from "node:assert/strict";
import { appendDictationDraft, formatDictationText } from "../src/voiceDictation.ts";
import { isAgendaReminderItem, selectRemindersToSpeak } from "../src/voiceReminders.ts";

test("dictation formats spoken pt-BR punctuation only when enabled and appends safely", () => {
  const spoken = "olá equipe vírgula revisar entregas ponto final nova linha próximo passo dois pontos testar tudo ponto de interrogação";
  const formatted = formatDictationText(spoken, true);
  assert.equal(formatted, "Olá equipe, revisar entregas.\nPróximo passo: testar tudo?");
  const literal = formatDictationText("revisar   texto   vírgula ", false);
  assert.equal(literal, "revisar texto vírgula");
  assert.equal(appendDictationDraft("Rascunho:", "nova frase."), "Rascunho: nova frase.");
  assert.throws(() => appendDictationDraft("a".repeat(9995), "123456"), /excede o limite/);
});

test("voice reminders record baseline without speaking old items and never repeat spoken IDs", () => {
  const existing = { id: "r1", title: "Lembrete: antigo", body: "tomar café", state: "open", visible: true };
  const arrived = { id: "r2", title: "Lembrete: água", body: "beber água agora", state: "open", visible: true };
  const resolved = { id: "r3", title: "Lembrete: feito", body: "já foi", state: "resolved", visible: false };
  assert.equal(isAgendaReminderItem(existing), true);
  assert.equal(isAgendaReminderItem(resolved), false);

  const first = selectRemindersToSpeak([existing, resolved], null, new Set());
  assert.deepEqual(first.toSpeak, []);
  assert.ok(first.nextBaseline.has("r1"));

  const second = selectRemindersToSpeak([existing, arrived, resolved], first.nextBaseline, first.nextSpoken);
  assert.equal(second.toSpeak.length, 1);
  assert.equal(second.toSpeak[0].id, "r2");
  assert.match(second.toSpeak[0].speech, /Lembrete: água\. beber água agora/);

  const third = selectRemindersToSpeak([existing, arrived], second.nextBaseline, second.nextSpoken);
  assert.deepEqual(third.toSpeak, []);
});
