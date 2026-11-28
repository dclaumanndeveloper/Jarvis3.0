/** The view named in "#panel=<view>" when this window is a panel window; "system" never opens alone. */
export function panelView(hash: string, allowed: readonly string[]): string | null {
  const match = /^#panel=([a-z]+)$/.exec(hash);
  return match && allowed.includes(match[1]) && match[1] !== "system" ? match[1] : null;
}
