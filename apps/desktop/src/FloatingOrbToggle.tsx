import { useState } from "react";
import { invoke } from "@tauri-apps/api/core";

/** Opens or closes the floating orb window. Opening only draws the sphere; it starts no microphone, camera or capture. */
export function FloatingOrbToggle() {
  const [open, setOpen] = useState(false), [notice, setNotice] = useState("");
  async function toggle() {
    setNotice("");
    try {
      if (open) { await invoke("close_orb_window"); setOpen(false); }
      else { await invoke("open_orb_window"); setOpen(true); }
    } catch (failure) { setNotice(String(failure)); }
  }
  return <div className="floating-orb-toggle">
    <button type="button" className="secondary" aria-pressed={open} onClick={() => void toggle()}>{open ? "Fechar orb flutuante" : "Abrir orb flutuante"}</button>
    <small>Uma janela pequena, sempre no topo, que só mostra a orb se mexendo. Arraste para mover; clique duas vezes para fechar.</small>
    {notice && <p role="alert">{notice}</p>}
  </div>;
}
