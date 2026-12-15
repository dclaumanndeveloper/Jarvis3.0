import type { Effort } from "./orbStates";

/** Event the main window emits and the floating orb window listens to. */
export const ORB_EVENT = "orb-state";

export type OrbMode = "idle" | "listen" | "think" | "speak";
/** Only what the sphere needs to move: no text, no ids, nothing the user said. */
export type OrbSnapshot = { mode: OrbMode; energy: number; effort?: Effort; tools: number; alertKey: number; wakeBeat: boolean };

export const IDLE_SNAPSHOT: OrbSnapshot = { mode: "idle", energy: 0, tools: 0, alertKey: 0, wakeBeat: false };

/** True when this window is the floating orb ("#orb"). */
export function isOrbHash(hash: string): boolean {
  return hash === "#orb";
}

const MODES: readonly string[] = ["idle", "listen", "think", "speak"];
const EFFORTS: readonly string[] = ["easy", "normal", "hard"];

/** Validates an event payload; anything unexpected gives null so the orb keeps its last good state. */
export function parseOrbSnapshot(value: unknown): OrbSnapshot | null {
  if (typeof value !== "object" || value === null) return null;
  const raw = value as Record<string, unknown>;
  if (typeof raw.mode !== "string" || !MODES.includes(raw.mode)) return null;
  if (typeof raw.energy !== "number" || !Number.isFinite(raw.energy)) return null;
  if (typeof raw.tools !== "number" || !Number.isFinite(raw.tools)) return null;
  if (typeof raw.alertKey !== "number" || !Number.isFinite(raw.alertKey)) return null;
  const effort = typeof raw.effort === "string" && EFFORTS.includes(raw.effort) ? (raw.effort as Effort) : undefined;
  return {
    mode: raw.mode as OrbMode,
    energy: Math.max(0, Math.min(1, raw.energy)),
    effort,
    tools: Math.max(0, Math.min(8, Math.round(raw.tools))),
    alertKey: Math.max(0, Math.round(raw.alertKey)),
    wakeBeat: raw.wakeBeat === true,
  };
}

/** Energy moves with the microphone level; rounding keeps the main window from emitting 60 events a second. */
export function sameSnapshot(a: OrbSnapshot, b: OrbSnapshot): boolean {
  return a.mode === b.mode && Math.round(a.energy * 10) === Math.round(b.energy * 10) && a.effort === b.effort
    && a.tools === b.tools && a.alertKey === b.alertKey && a.wakeBeat === b.wakeBeat;
}
