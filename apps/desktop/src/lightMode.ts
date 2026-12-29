const KEY = "jarvis.light";

export function lightModeEnabled(): boolean {
  try { return localStorage.getItem(KEY) === "true"; } catch { return false; }
}

export function setLightMode(enabled: boolean): void {
  try { localStorage.setItem(KEY, String(enabled)); } catch { /* ignore quota */ }
}

export function pollIntervalMs(light: boolean, normal: number): number {
  return light ? Math.max(normal * 6, 30_000) : normal;
}
