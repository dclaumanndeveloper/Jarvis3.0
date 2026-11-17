import { useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { setGlobalPushToTalk } from "./core";
import { createPushToTalkGate } from "./globalPushToTalk";

// Opt-in for this session only: nothing is registered at startup, F8 is taken from
// other applications only while this is on, and the recording follows the same
// reviewed path as the "Segure para falar" button (the text is a draft, never sent).
export function GlobalPushToTalk({ available, onPress, onRelease }: { available: boolean; onPress: () => void; onRelease: () => void }) {
  const [enabled, setEnabled] = useState(false);
  const [notice, setNotice] = useState("");
  const handlers = useRef({ onPress, onRelease });
  handlers.current = { onPress, onRelease };

  useEffect(() => { if (!available && enabled) setEnabled(false); }, [available, enabled]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    const gate = createPushToTalkGate(() => handlers.current.onPress(), () => handlers.current.onRelease());
    (async () => {
      try {
        await setGlobalPushToTalk(true);
        const off = await listen<string>("global-ptt", event => gate.handle(event.payload));
        if (cancelled) off(); else unlisten = off;
      } catch (error) {
        if (!cancelled) { setEnabled(false); setNotice(`Não foi possível ativar o F8 global: ${String(error)}`); }
      }
    })();
    return () => {
      cancelled = true;
      unlisten?.();
      gate.release();
      void setGlobalPushToTalk(false).catch(() => undefined);
    };
  }, [enabled]);

  return <div className="global-ptt">
    <label className="toggle"><input type="checkbox" checked={enabled} disabled={!available} onChange={event => { setNotice(""); setEnabled(event.target.checked); }} /> F8 global (segurar para falar)</label>
    <small>{enabled ? "F8 ligado em qualquer janela, só nesta sessão. Segure para gravar e solte para transcrever; o texto vira rascunho para revisar." : "Desligado. Ligar reserva a tecla F8 para o Jarvis até você desligar ou fechar o app. Exige o microfone local ativo."}</small>
    {notice && <p role="alert">{notice}</p>}
  </div>;
}
