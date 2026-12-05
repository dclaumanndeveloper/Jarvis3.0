import { useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauri } from "@tauri-apps/api/core";

export function WindowControls() {
  const [error, setError] = useState("");
  if (!isTauri()) return null;
  const window = getCurrentWindow();
  async function run(action: () => Promise<void>) {
    try { await action(); setError(""); } catch { setError("Não foi possível alterar a janela."); }
  }
  return <div className="window-bar">
    <div className="window-drag" data-tauri-drag-region aria-label="Arraste para mover a janela">JARVIS <span>3.0</span></div>
    {error && <span className="window-error" role="alert">{error}</span>}
    <div className="window-controls">
      <button className="quiet-button" type="button" aria-label="Alternar tela cheia" title="Alternar tela cheia" onClick={() => void run(async () => window.setFullscreen(!await window.isFullscreen()))}>⛶</button>
      <button className="quiet-button" type="button" aria-label="Minimizar" title="Minimizar" onClick={() => void run(() => window.minimize())}>−</button>
      <button className="quiet-button" type="button" aria-label="Maximizar ou restaurar" title="Maximizar ou restaurar" onClick={() => void run(() => window.toggleMaximize())}>□</button>
      <button className="quiet-button window-close" type="button" aria-label="Fechar" title="Fechar" onClick={() => void run(() => window.close())}>×</button>
    </div>
  </div>;
}
