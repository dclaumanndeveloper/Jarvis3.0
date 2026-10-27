import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Settings = { enabled: boolean; url: string; model: string; detail: string };
export function LocalAISettings({ onSaved }: { onSaved: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    invoke<Settings>("local_ai_settings", { action: "read", parameters: null }).then(value => { if (active) setSettings(value); }).catch(error => { if (active) setNotice(String(error)); });
    return () => { active = false; };
  }, []);
  async function run(action: "save" | "test") {
    if (!settings || busy) return;
    setBusy(true);
    try {
      if (action === "test") {
        const result = await invoke<{ models: string[]; selected_available: boolean; detail: string }>("local_ai_settings", { action, parameters: settings });
        setModels(result.models);
        setNotice(result.selected_available ? result.detail : "Ollama conectado. Selecione um modelo instalado na lista.");
      } else {
        const saved = await invoke<Settings>("local_ai_settings", { action, parameters: settings });
        setSettings(saved); setNotice(`Preferências salvas. ${saved.detail}`); await onSaved();
      }
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  return <section><h2>IA local · Ollama</h2><p>Configure uma vez. As preferências serão carregadas automaticamente ao abrir o Jarvis.</p>
    {settings && <><label className="toggle"><input type="checkbox" checked={settings.enabled} disabled={busy} onChange={event => setSettings({ ...settings, enabled: event.target.checked })} />Ativar IA local</label>
      <label>Endereço local<input value={settings.url} disabled={busy} maxLength={300} onChange={event => { setSettings({ ...settings, url: event.target.value }); setModels([]); }} /></label>
      <label>Modelo<input list="ollama-models" value={settings.model} disabled={busy} maxLength={120} onChange={event => setSettings({ ...settings, model: event.target.value })} /><datalist id="ollama-models">{models.map(model => <option key={model} value={model} />)}</datalist></label>
      <div className="row-actions"><button disabled={busy} onClick={() => void run("test")}>Testar conexão e listar modelos</button><button disabled={busy} onClick={() => void run("save")}>{busy ? "Aguarde…" : "Salvar e aplicar"}</button></div>
      {models.length > 0 && <label>Modelos instalados<select value={models.includes(settings.model) ? settings.model : ""} disabled={busy} onChange={event => setSettings({ ...settings, model: event.target.value })}><option value="" disabled>Selecione</option>{models.map(model => <option key={model} value={model}>{model}</option>)}</select></label>}
    </>}<p role="status">{notice}</p>
  </section>;
}
