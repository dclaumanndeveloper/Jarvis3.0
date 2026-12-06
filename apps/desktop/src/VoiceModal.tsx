import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { getSpeechStatus } from "./core";

type Props = { speaking: boolean; onSpeak: (text: string) => Promise<void> | void; onClose: () => void; onOpenSettings: () => void };

const SAMPLE = "Olá. Eu sou o Jarvis. Esta é a minha voz.";

// Where the file lives is the user's own local data: only the file name is shown, never the full path.
const baseName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? "";

// "Voz do Jarvis": which Piper voice is configured, whether it is ready, and a button to hear it.
// Choosing another voice means downloading files, which only happens from the System panel with the user's approval.
export function VoiceModal({ speaking, onSpeak, onClose, onOpenSettings }: Props) {
  const [ready, setReady] = useState<boolean | null>(null);
  const [detail, setDetail] = useState("Verificando a voz local…");
  const [voice, setVoice] = useState("");
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    let alive = true;
    void getSpeechStatus().then(status => { if (alive) { setReady(status.ready); setDetail(status.detail); } }).catch(() => { if (alive) { setReady(false); setDetail("Não foi possível verificar a voz local."); } });
    void invoke<{ piper_model?: string }>("voice_preferences", { action: "read" }).then(settings => { if (alive) setVoice(baseName(settings.piper_model ?? "")); }).catch(() => undefined);
    close.current?.focus();
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return <div className="voice-modal-backdrop" onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="voice-modal" role="dialog" aria-modal="true" aria-labelledby="voice-modal-title">
      <header><h2 id="voice-modal-title">Configurações · Voz do Jarvis</h2><button ref={close} type="button" className="quiet-button" aria-label="Fechar configurações de voz" onClick={onClose}>×</button></header>
      <ul className="voice-list" aria-label="Vozes disponíveis">
        <li className={`voice-item${voice ? " selected" : ""}`}>
          <span><strong>{voice || "Nenhuma voz configurada"}</strong><small>{voice ? (ready ? "Em uso · pronta" : "Em uso · indisponível") : "Escolha uma voz Piper em Sistema."}</small></span>
          <button type="button" disabled={!ready || speaking} onClick={() => void onSpeak(SAMPLE)}>{speaking ? "Falando…" : "Ouvir"}</button>
        </li>
      </ul>
      <p role="status">{detail}</p>
      <p className="voice-modal-note">Vozes novas exigem baixar arquivos. Isso só acontece no painel Sistema, com a sua autorização.</p>
      <div className="row-actions"><button type="button" className="secondary" onClick={onOpenSettings}>Abrir configurações de voz</button><button type="button" className="secondary" onClick={onClose}>Fechar</button></div>
    </div>
  </div>;
}
