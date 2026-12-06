// Picks the one figure a reply is about ("R$ 4,01", "3 tarefas", "15h", "82%") so a card can show it large.
// Pure text handling: the reply stays untrusted data and is only displayed, never interpreted.
const UNITS = "tarefas?|eventos?|reuni(?:ão|ões)|compromissos?|lembretes?|notas?|minutos?|min|horas?|dias?|mensagens?";
const FIGURE = new RegExp(String.raw`(R\$\s?\d[\d.]*(?:,\d+)?|\d+(?:[.,]\d+)?\s?(?:%|°C|h(?![a-zà-ú])|(?:${UNITS})(?![a-zà-ú])))`, "i");

export function highlightOf(text: string): { value: string; rest: string } | null {
  const match = FIGURE.exec(text);
  if (!match) return null;
  const value = match[1].replace(/\s+/g, " ").trim();
  const rest = `${text.slice(0, match.index)}${text.slice(match.index + match[1].length)}`.replace(/\s{2,}/g, " ").replace(/\s+([.,;:!?])/g, "$1").trim();
  return { value, rest };
}

export function sourceLabel(kind: string | undefined): string {
  switch (kind) {
    case "local_ai_context": return "IA local · contexto confirmado";
    case "cloud_ai": return "IA cloud · envio revisado";
    case "local_ai": return "IA local";
    default: return "Resposta local";
  }
}

export function clip(text: string, limit: number): string {
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}
