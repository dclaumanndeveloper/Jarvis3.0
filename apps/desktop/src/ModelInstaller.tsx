import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type VoiceAsset = { asset: string; name: string; where: string; files: { file: string; host: string; sha256: string }[] };
type Catalog = { voice: VoiceAsset[]; others: { id: string; name: string; engine: string; how: string }[]; how: string };

/** One list of every model; a voice download starts only after confirming exactly what will be fetched. */
export function ModelInstaller() {
  const [catalog, setCatalog] = useState<Catalog | null>(null), [pending, setPending] = useState<VoiceAsset | null>(null);
  const [configured, setConfigured] = useState<Record<string, string>>({}), [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  async function refresh() {
    try {
      const [next, settings] = await Promise.all([invoke<Catalog>("model_catalog"), invoke<Record<string, string>>("voice_preferences", { action: "read", settings: null }).catch(() => ({}))]);
      if (mounted.current) { setCatalog(next); setConfigured(settings as Record<string, string>); }
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
  }
  useEffect(() => { mounted.current = true; void refresh(); return () => { mounted.current = false; }; }, []);
  async function install(asset: VoiceAsset) {
    setBusy(true); setNotice("Baixando e conferindo pelo SHA-256. Isso pode levar alguns minutos.");
    try {
      const result = await invoke<{ paths: Record<string, string> }>("download_voice_asset", { asset: asset.asset });
      if (mounted.current) { setPending(null); setNotice(asset.asset === "owner_voice_model" ? `${asset.name}: download conferido pelo SHA-256. Ainda não há tela nem uso no app para este modelo.` : `${asset.name}: download conferido. Para usar, revise e salve os caminhos em Sistema → Voz: ${Object.values(result.paths ?? {}).join(", ")}`); }
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }
  const key = (asset: string) => asset.startsWith("piper_model") ? "piper_model" : ({ piper: "piper_cli", whisper_model: "whisper_model", piper_model: "piper_model", vad_model: "vad_model" } as Record<string, string>)[asset];
  return <section aria-labelledby="models-title">
    <h3 id="models-title">Instalador de modelos</h3>
    {catalog && <p>{catalog.how}</p>}
    {notice && <p role="status">{notice}</p>}
    {catalog && <div className="table-scroll"><table><caption>Arquivos de voz com origem e hash fixos</caption>
      <thead><tr><th scope="col">Modelo</th><th scope="col">Onde é usado</th><th scope="col">Estado</th><th scope="col">Instalar</th></tr></thead>
      <tbody>{catalog.voice.map(item => <tr key={item.asset}><th scope="row">{item.name}</th><td>{item.where}</td><td>{configured[key(item.asset)] ? "Configurado" : "Não configurado"}</td><td><button type="button" className="secondary small" disabled={busy || !!pending} onClick={() => setPending(item)}>Revisar download</button></td></tr>)}</tbody></table></div>}
    {pending && <aside className="proposal" aria-label="Revisão do download"><h4>Baixar {pending.name}?</h4>
      <ul>{pending.files.map(file => <li key={file.file}><strong>{file.file}</strong> de {file.host}<br /><small>SHA-256 esperado: {file.sha256}</small></li>)}</ul>
      <p>Usa a internet e o disco, grava na pasta de recursos de voz do Jarvis e confere cada arquivo pelo hash antes de aceitar. Nenhum arquivo é executado. Só no Windows x64.</p>
      <div className="row-actions"><button type="button" disabled={busy} onClick={() => void install(pending)}>Confirmar download</button><button type="button" className="secondary" disabled={busy} onClick={() => setPending(null)}>Cancelar</button></div>
    </aside>}
    {catalog && <><h4>Outros motores</h4><ul>{catalog.others.map(item => <li key={item.id}><strong>{item.name}</strong> ({item.engine}): {item.how}</li>)}</ul></>}
  </section>;
}
