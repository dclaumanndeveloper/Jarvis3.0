import { useState } from "react";
import { invoke } from "@tauri-apps/api/core";
export { panelView } from "./panelWindow";

type Monitor = { index: number; name: string; width: number; height: number; x: number; y: number; main: boolean };

/** Opens the current view in its own window, on the screen you pick. Nothing else changes. */
export function OpenInWindow({ view }: { view: string }) {
  const [monitors, setMonitors] = useState<Monitor[] | null>(null), [monitor, setMonitor] = useState(""), [notice, setNotice] = useState("");
  if (view === "system") return null;
  async function load() {
    try { const list = await invoke<Monitor[]>("list_monitors"); setMonitors(list); setMonitor(String(list.find(item => !item.main)?.index ?? list[0]?.index ?? "")); }
    catch (failure) { setNotice(String(failure)); }
  }
  async function open() {
    setNotice("");
    try { await invoke<string>("open_panel_window", { view, monitor: monitor === "" ? null : Number(monitor) }); setNotice("Painel aberto em outra janela."); }
    catch (failure) { setNotice(String(failure)); }
  }
  return <details className="panel-window"><summary onClick={() => { if (!monitors) void load(); }}>Abrir em outra janela</summary>
    {monitors && <div className="inline-form">
      <label>Tela<select value={monitor} onChange={event => setMonitor(event.target.value)}>{monitors.map(item => <option key={item.index} value={item.index}>{item.name} · {item.width}×{item.height}{item.main ? " (esta)" : ""}</option>)}</select></label>
      <button type="button" onClick={() => void open()}>Abrir esta vista</button>
    </div>}
    <small>Até 4 janelas, uma por vista. Cada uma mostra os mesmos dados e as mesmas revisões; nada é duplicado nem executado ao abrir.</small>
    {notice && <p role="status">{notice}</p>}
  </details>;
}
