/** Palavra de ativação falada após as palmas. Não usa biometria. */

const WAKE = /\b(?:ei\s+)?jarvis\b/i;

export function spokenWakeCommand(transcript: string): { accepted: boolean; command: string } {
  const text = transcript.replace(/\s+/g, " ").trim();
  if (!text) return { accepted: false, command: "" };
  const match = WAKE.exec(text);
  if (!match) return { accepted: false, command: "" };
  const command = (text.slice(0, match.index) + text.slice(match.index + match[0].length))
    .replace(/^[\s,.:;!?-]+|[\s,.:;!?-]+$/g, "")
    .trim();
  return { accepted: command.length > 0, command };
}
