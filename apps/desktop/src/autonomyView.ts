// Autonomia por nível (docs/AUTONOMY.md): helpers puros do painel, testáveis sem navegador.
// A política mora no core; este arquivo só lê o estado e monta pedidos que o core valida de novo.

export type AutonomyGroup = { id: string; level: number; label: string; enabled: boolean; cap_per_hour: number; used_last_hour: number };
export type AutonomyLedgerEntry = { at: string; level: number; group: string; capability: string; action: string; state: string; summary: string };
export type AutonomyStatus = {
  enabled: boolean; persisted: boolean; note: string; groups: AutonomyGroup[]; cap_range: [number, number];
  ledger: AutonomyLedgerEntry[]; always_confirm: string[];
};
export type RateLimitUsage = {
  key: string; used_minute: number; limit_minute: number; used_hour: number; limit_hour: number;
  limited: boolean; retry_after_s: number;
};
export type RateLimitStatus = {
  defaults: { per_minute: number; per_hour: number };
  overrides: Record<string, { per_minute: number; per_hour: number }>;
  ranges: { per_minute: [number, number]; per_hour: [number, number] };
  persisted: boolean; note: string; usage: RateLimitUsage[];
};

export const STATE_LABELS: Record<string, string> = {
  confirmed: "feito", dispatched: "iniciado, ainda não confirmado", failed: "não concluído", uncertain: "incerto — confira antes de repetir",
};

export function headline(status: AutonomyStatus): string {
  if (!status.enabled) return "Autonomia parada: tudo pede confirmação.";
  const on = status.groups.filter(group => group.level === 2 && group.enabled).length;
  return on ? `Autonomia ligada: nível 1 e ${on} ${on === 1 ? "grupo" : "grupos"} do nível 2.` : "Autonomia ligada: só o nível 1.";
}

export function warnings(status: AutonomyStatus): string[] {
  const result: string[] = [];
  if (!status.persisted) result.push("Não consegui gravar a escolha no disco; ao reiniciar volta a anterior.");
  if (status.note) result.push(status.note);
  for (const group of status.groups) {
    if (status.enabled && group.enabled && group.used_last_hour >= group.cap_per_hour) result.push(`${group.label}: teto por hora atingido; volta a pedir confirmação.`);
  }
  return result;
}

// A cap typed by the person, or null when it is outside the range the core accepts.
export function parseCap(raw: string, [min, max]: [number, number]): number | null {
  if (!/^\d{1,3}$/.test(raw.trim())) return null;
  const value = Number(raw.trim());
  return value >= min && value <= max ? value : null;
}

// Only fields that changed travel to the core, which checks them again.
export function settingsChange(status: AutonomyStatus, groups: Record<string, boolean>, caps: Record<string, number>) {
  const change: { groups?: Record<string, boolean>; caps?: Record<string, number> } = {};
  for (const group of status.groups) {
    if (group.level === 2 && group.id in groups && groups[group.id] !== group.enabled) (change.groups ??= {})[group.id] = groups[group.id];
    if (group.id in caps && caps[group.id] !== group.cap_per_hour) (change.caps ??= {})[group.id] = caps[group.id];
  }
  return change;
}

export function localTime(iso: string): string {
  const moment = new Date(iso);
  return Number.isNaN(moment.getTime()) ? "" : moment.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

// Where the Conversa draft came from. Text copied from outside (a Telegram message) stays
// "external" until the box is emptied: editing it does not make the request yours.
export type DraftOrigin = "user" | "external";
export function draftOrigin(current: DraftOrigin, nextText: string, copiedFromOutside = false): DraftOrigin {
  if (copiedFromOutside) return "external";
  return nextText.trim() === "" ? "user" : current;
}

// Same words as the Tauri layer: a released panel run was stopped before anything happened.
export const AUTONOMY_CHANGED = "A autonomia mudou antes de executar; nada foi feito. Prepare de novo e confirme.";
export const autonomyChanged = (error: unknown) => String(error).includes(AUTONOMY_CHANGED);
