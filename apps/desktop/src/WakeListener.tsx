import { useLayoutEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { cancelVoiceTranscription, transcribeVoice } from './core';
import { captureWake } from './wakeCapture';

type Phase = 'off' | 'starting' | 'listening' | 'command' | 'transcribing';
type Session = { id: number; capture: AbortController; job: string; timer?: ReturnType<typeof setTimeout>; pending: boolean };

export function WakeListener({ disabled, onBusy, onDraft }: { disabled: boolean; onBusy: (value: boolean) => void; onDraft: (text: string) => void }) {
  const [consent, setConsent] = useState(false), [phase, setPhase] = useState<Phase>('off');
  const [model, setModel] = useState(''), [hash, setHash] = useState(''), [notice, setNotice] = useState('');
  const session = useRef<Session | null>(null), sequence = useRef(0);
  const callbacks = useRef({ onBusy, onDraft }); callbacks.current = { onBusy, onDraft };
  const alive = useRef(true);
  function stop(message = 'Wake desligado. Microfone liberado.') {
    const previous = session.current; session.current = null; sequence.current++;
    previous?.capture.abort(); clearTimeout(previous?.timer);
    if (previous?.job) void cancelVoiceTranscription(previous.job).catch(() => {});
    callbacks.current.onBusy(false);
    if (alive.current) { setPhase('off'); setNotice(message); }
  }
  useLayoutEffect(() => {
    alive.current = true;
    const hidden = () => { if (document.hidden) stop('Wake parado: janela oculta.'); };
    const leaving = () => stop();
    document.addEventListener('visibilitychange', hidden); window.addEventListener('pagehide', leaving);
    return () => { alive.current = false; stop(); document.removeEventListener('visibilitychange', hidden); window.removeEventListener('pagehide', leaving); };
  }, []);
  useLayoutEffect(() => { if (disabled) stop('Wake parado: outra operação está ativa.'); }, [disabled]);
  const current = (value: Session) => alive.current && session.current === value;
  async function command(value: Session) {
    value.capture.abort(); value.capture = new AbortController(); setPhase('command');
    setNotice('Candidato detectado. Fale agora: captura de até cinco segundos; nada será enviado.');
    clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) stop('Captura expirou.'); }, 8000);
    let received = false;
    await captureWake(5, value.capture.signal, wav => {
      if (!current(value) || received) return; received = true; value.capture.abort();
      clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) stop('Transcrição expirou.'); }, 35000);
      setPhase('transcribing'); value.job = crypto.randomUUID();
      void transcribeVoice(Array.from(new Uint8Array(wav)), value.job).then(text => {
        if (!current(value)) return;
        value.job = ''; if (text.trim()) callbacks.current.onDraft(text);
        stop(text.trim() ? 'Rascunho pronto. Revise e envie manualmente. Wake desligado.' : 'Nenhuma fala transcrita. Wake desligado.');
      }).catch(error => { if (current(value)) stop(String(error)); });
    }, error => { if (current(value)) stop(String(error)); });
  }
  async function start() {
    if (session.current || disabled || !consent || !model.trim() || !/^[a-f0-9]{64}$/i.test(hash.trim()) || document.hidden) return;
    const value: Session = { id: ++sequence.current, capture: new AbortController(), job: '', pending: false };
    session.current = value; callbacks.current.onBusy(true); setPhase('starting');
    value.timer = setTimeout(() => { if (current(value)) stop('Limite de um minuto. Ative novamente se desejar.'); }, 60000);
    try {
      await captureWake(3, value.capture.signal, wav => {
        if (!current(value) || value.pending) return; value.pending = true; value.job = crypto.randomUUID();
        void invoke<{ candidate_windows: unknown[] }>('test_wake_engine', { model: model.trim(), sha256: hash.trim(), audio: Array.from(new Uint8Array(wav)), jobId: value.job }).then(async result => {
          if (!current(value)) return; value.job = '';
          if (result.candidate_windows.length) await command(value);
          else value.pending = false;
        }).catch(error => { if (current(value)) stop(String(error)); });
      }, error => { if (current(value)) stop(String(error)); });
      if (current(value)) { setPhase('listening'); setNotice('Escutando localmente por até um minuto. Sem inferências simultâneas.'); }
    } catch (error) { if (current(value)) stop(String(error)); }
  }
  return <div className="wake-listener"><p role="status">{phase === 'off' ? 'Microfone Wake desligado' : `● WAKE ATIVO · ${phase}`} · {notice}</p>
    {phase !== 'off' && <button type="button" className="danger" onClick={() => stop()}>Parar Wake e liberar microfone</button>}
    <details><summary>Wake Word · opt-in experimental</summary>
    <p>Há falsos disparos e perdas com ruído. Não aprovado para uso diário. Cada ativação abre o microfone por até um minuto e, após candidato, captura cinco segundos para um rascunho revisável. Não envia nem executa ações. Não retoma sozinho.</p>
    <label>Modelo Wake local (.json)<input disabled={phase !== 'off'} value={model} maxLength={4096} onChange={event => setModel(event.target.value)} /></label>
    <label>SHA-256 do modelo Wake<input disabled={phase !== 'off'} value={hash} maxLength={64} onChange={event => setHash(event.target.value)} /></label>
    <label><input type="checkbox" checked={consent} disabled={phase !== 'off'} onChange={event => setConsent(event.target.checked)} />Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.</label>
    <div className="row-actions"><button type="button" disabled={disabled || phase !== 'off' || !consent || !model.trim() || !/^[a-f0-9]{64}$/i.test(hash.trim())} onClick={() => void start()}>Ativar Wake por um minuto</button></div>
  </details></div>;
}
