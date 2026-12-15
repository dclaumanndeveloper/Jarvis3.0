import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { getSpeechStatus } from "./core";
import { FloatingOrbToggle } from "./FloatingOrbToggle";

type Props = { speaking: boolean; onSpeak: (text: string, voice?: string) => Promise<void> | void; onClose: () => void; onOpenSettings: () => void };
type VoiceEntry = { id: string; asset: string; label: string; installed: boolean; selected: boolean };
type CatalogFile = { file: string; host: string; sha256: string };
type Catalog = { voice: { asset: string; name: string; files: CatalogFile[] }[] };

const SAMPLE = "Olá. Eu sou o Jarvis. Esta é a minha voz.";

// Where the file lives is the user's own local data: only the file name is shown, never the full path.
const baseName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? "";

// "Voz do Jarvis": the fixed list of Piper voices Jarvis knows how to install, which one is in use, a sample button per
// installed voice, and a download that is only started after the user reviews the host and the pinned SHA-256.
export function VoiceModal({ speaking, onSpeak, onClose, onOpenSettings }: Props) {
  const [ready, setReady] = useState<boolean | null>(null);
  const [detail, setDetail] = useState("Verificando a voz local…");
  const [voice, setVoice] = useState("");
  const [voices, setVoices] = useState<VoiceEntry[]>([]);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [pending, setPending] = useState<VoiceEntry | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const close = useRef<HTMLButtonElement>(null);
  const alive = useRef(true);
  const refresh = useCallback(async () => {
    const [list, settings] = await Promise.all([
      invoke<VoiceEntry[] | null>("piper_voices").catch(() => null),
      invoke<{ piper_model?: string }>("voice_preferences", { action: "read" }).catch(() => null),
    ]);
    if (!alive.current) return;
    setVoices(Array.isArray(list) ? list : []);
    setVoice(baseName(settings?.piper_model ?? ""));
  }, []);
  useEffect(() => {
    alive.current = true;
    void getSpeechStatus().then(status => { if (alive.current) { setReady(status.ready); setDetail(status.detail); } }).catch(() => { if (alive.current) { setReady(false); setDetail("Não foi possível verificar a voz local."); } });
    void refresh();
    close.current?.focus();
    return () => { alive.current = false; };
  }, [refresh]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function review(item: VoiceEntry) {
    setNotice("");
    try {
      const next = catalog ?? await invoke<Catalog>("model_catalog");
      if (!alive.current) return;
      setCatalog(next); setPending(item);
    } catch (failure) { if (alive.current) setNotice(String(failure)); }
  }
  async function download(item: VoiceEntry) {
    setBusy(true); setNotice("Baixando e conferindo pelo SHA-256. Isso pode levar alguns minutos.");
    try {
      await invoke("download_voice_asset", { asset: item.asset });
      if (!alive.current) return;
      setPending(null); setNotice(`${item.label}: download conferido. Use "Usar" para escolher essa voz.`);
      await refresh();
    } catch (failure) { if (alive.current) setNotice(String(failure)); }
    finally { if (alive.current) setBusy(false); }
  }
  async function use(item: VoiceEntry) {
    setNotice("");
    try { await invoke("select_piper_voice", { voice: item.id }); if (alive.current) setNotice(`${item.label}: em uso.`); await refresh(); }
    catch (failure) { if (alive.current) setNotice(String(failure)); }
  }
  const review_files = pending ? catalog?.voice.find(item => item.asset === pending.asset)?.files ?? [] : [];
  const known = voices.some(item => item.selected);

  return <div className="voice-modal-backdrop" onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="voice-modal" role="dialog" aria-modal="true" aria-labelledby="voice-modal-title">
      <header><h2 id="voice-modal-title">Configurações · Voz do Jarvis</h2><button ref={close} type="button" className="quiet-button" aria-label="Fechar configurações de voz" onClick={onClose}>×</button></header>
      <ul className="voice-list" aria-label="Vozes disponíveis">
        {voices.map(item => <li key={item.id} className={`voice-item${item.selected ? " selected" : ""}`}>
          <span><strong>{item.label}</strong><small>{item.selected ? (ready ? "Em uso · pronta" : "Em uso · indisponível") : item.installed ? "Instalada" : "Não instalada"}</small></span>
          <span className="voice-actions">
            {item.installed && <button type="button" aria-label={`Ouvir ${item.label}`} disabled={!ready || speaking} onClick={() => void onSpeak(SAMPLE, item.selected ? undefined : item.id)}>{speaking ? "Falando…" : "Ouvir"}</button>}
            {item.installed && !item.selected && <button type="button" className="secondary" aria-label={`Usar ${item.label}`} onClick={() => void use(item)}>Usar</button>}
            {!item.installed && <button type="button" className="secondary" aria-label={`Baixar ${item.label}`} disabled={busy || !!pending} onClick={() => void review(item)}>Baixar</button>}
          </span>
        </li>)}
        {(voices.length === 0 || (!known && voice)) && <li className={`voice-item${voice ? " selected" : ""}`}>
          <span><strong>{voice || "Nenhuma voz configurada"}</strong><small>{voice ? (ready ? "Em uso · pronta" : "Em uso · indisponível") : "Escolha uma voz Piper em Sistema."}</small></span>
          <span className="voice-actions"><button type="button" disabled={!ready || speaking} onClick={() => void onSpeak(SAMPLE)}>{speaking ? "Falando…" : "Ouvir"}</button></span>
        </li>}
      </ul>
      {pending && <aside className="proposal" aria-label="Revisão do download">
        <h3>Baixar {pending.label}?</h3>
        <ul>{review_files.map(file => <li key={file.file}><strong>{file.file}</strong> de {file.host}<br /><small>SHA-256 esperado: {file.sha256}</small></li>)}</ul>
        <p>Usa a internet e o disco e confere cada arquivo pelo hash antes de aceitar. Nenhum arquivo é executado.</p>
        <div className="row-actions"><button type="button" disabled={busy} onClick={() => void download(pending)}>Confirmar download</button><button type="button" className="secondary" disabled={busy} onClick={() => setPending(null)}>Cancelar</button></div>
      </aside>}
      {notice && <p role="status">{notice}</p>}
      <p role="status">{detail}</p>
      <p className="voice-modal-note">Nada é baixado sem a sua confirmação nesta tela ou no painel Sistema.</p>
      <FloatingOrbToggle />
      <div className="row-actions"><button type="button" className="secondary" onClick={onOpenSettings}>Abrir configurações de voz</button><button type="button" className="secondary" onClick={onClose}>Fechar</button></div>
    </div>
  </div>;
}
