// Phase 16.4: a visible countdown for timers ("criar timer 5 minutos"), which are agenda reminders.
// Pure helpers so the logic is testable without a browser; the panel only reads the agenda.

export type AgendaItem = { id: string; status: string; due_iso: string; spec: { message: string } };
export type Timer = { id: string; label: string; due: number; remaining: number };

const TIMER = /^Temporizador de \d{1,4} (?:segundo|minuto|hora)s?$/;
const HORIZON = 24 * 3600 * 1000;

export function activeTimers(items: AgendaItem[], now: number): Timer[] {
  return items
    .filter(item => item.status === "scheduled" && TIMER.test(item.spec.message))
    .map(item => ({ id: item.id, label: item.spec.message, due: Date.parse(item.due_iso) }))
    .filter(item => Number.isFinite(item.due) && item.due > now - 60_000 && item.due - now <= HORIZON)
    .map(item => ({ ...item, remaining: Math.max(0, item.due - now) }))
    .sort((a, b) => a.due - b.due);
}

export function formatRemaining(ms: number): string {
  const total = Math.ceil(ms / 1000), hours = Math.floor(total / 3600), minutes = Math.floor((total % 3600) / 60), seconds = total % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  return hours ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${pad(minutes)}:${pad(seconds)}`;
}

/** Timers seen running whose item has since been delivered, or whose due time passed while still
 * scheduled. A cancelled or removed one never counts. Each id is announced at most once. */
export function finished(seen: Map<string, Timer>, items: AgendaItem[], now: number, announced: Set<string>): Timer[] {
  const ended: Timer[] = [];
  for (const [id, timer] of seen) {
    const item = items.find(entry => entry.id === id);
    const done = item && ((item.status === "scheduled" && timer.due <= now) || ["completed", "delivered"].includes(item.status));
    if (done && !announced.has(id)) { announced.add(id); ended.push(timer); }
    if (done || !item || item.status === "cancelled") seen.delete(id);
  }
  return ended;
}

/** Three short beeps made on the spot; no file, no network. Returns false when audio is unavailable. */
export function beep(Context: typeof AudioContext | undefined = globalThis.AudioContext): boolean {
  if (!Context) return false;
  try {
    const context = new Context();
    [0, 0.35, 0.7].forEach(offset => {
      const tone = context.createOscillator(), gain = context.createGain();
      tone.frequency.value = 880; gain.gain.value = 0.15;
      tone.connect(gain); gain.connect(context.destination);
      tone.start(context.currentTime + offset); tone.stop(context.currentTime + offset + 0.2);
    });
    setTimeout(() => void context.close(), 1500);
    return true;
  } catch { return false; }
}
