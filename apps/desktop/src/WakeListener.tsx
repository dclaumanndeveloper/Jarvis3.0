import { useLayoutEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { cancelVoiceTranscription, transcribeVoice } from './core';
import { captureWake } from './wakeCapture';
import { hasDoubleClap } from './clapDetection';

type Phase = 'off' | 'starting' | 'listening' | 'command' | 'transcribing';
type Session = { id: number; capture: AbortController; job: string; timer?: ReturnType<typeof setTimeout>; pending: boolean };

export function WakeListener({ disabled, onBusy, onDraft, onCommand }: { disabled: boolean; onBusy: (value: boolean) => void; onDraft: (text: string) => void; onCommand: (text: string) => void }) {
  const [consent, setConsent] = useState(false), [phase, setPhase] = useState<Phase>('off');
  const [model, setModel] = useState(''), [hash, setHash] = useState(''), [notice, setNotice] = useState('');
  const [mode, setMode] = useState<'word' | 'clap'>('clap');
  const [sendAutomatically, setSendAutomatically] = useState(false);
  const session = useRef<Session | null>(null), sequence = useRef(0);
  const callbacks = useRef({ onBusy, onDraft, onCommand }); callbacks.current = { onBusy, onDraft, onCommand };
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
    setNotice(sendAutomatically ? 'Candidato detectado. Fale agora: a transcrição será enviada como comando.' : 'Candidato detectado. Fale agora: captura de até cinco segundos; revise antes de enviar.');
    clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) stop('Captura expirou.'); }, 8000);
    let received = false;
    await captureWake(5, value.capture.signal, wav => {
      if (!current(value) || received) return; received = true; value.capture.abort();
      clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) stop('Transcrição expirou.'); }, 35000);
      setPhase('transcribing'); value.job = crypto.randomUUID();
      void transcribeVoice(Array.from(new Uint8Array(wav)), value.job).then(text => {
        if (!current(value)) return;
        value.job = '';
        if (text.trim()) { if (sendAutomatically) callbacks.current.onCommand(text.trim()); else callbacks.current.onDraft(text); }
        stop(text.trim() ? (sendAutomatically ? 'Transcrição encaminhada para processamento. Wake desligado.' : 'Rascunho pronto. Revise e envie manualmente. Wake desligado.') : 'Nenhuma fala transcrita. Wake desligado.');
      }).catch(error => { if (current(value)) stop(String(error)); });
    }, error => { if (current(value)) stop(String(error)); });
  }
  async function start() {
    if (session.current || disabled || !consent || (mode === 'word' && (!model.trim() || !/^[a-f0-9]{64}$/i.test(hash.trim()))) || document.hidden) return;
    const value: Session = { id: ++sequence.current, capture: new AbortController(), job: '', pending: false };
    session.current = value; callbacks.current.onBusy(true); setPhase('starting');
    value.timer = setTimeout(() => { if (current(value)) stop('Limite de um minuto. Ative novamente se desejar.'); }, 60000);
    try {
      await captureWake(3, value.capture.signal, wav => {
        if (!current(value) || value.pending) return; value.pending = true; value.job = crypto.randomUUID();
        if (mode === 'clap') {
          value.job = '';
          if (hasDoubleClap(wav)) void command(value).catch(error => { if (current(value)) stop(String(error)); });
          else value.pending = false;
          return;
        }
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
    <p>Há falsos disparos e perdas com ruído. Não aprovado para uso diário. Cada ativação abre o microfone por até um minuto e, após candidato, captura cinco segundos para transcrição. Por padrão prepara um rascunho; o envio automático é opcional e segue a política de autonomia. Não retoma sozinho.</p>
    <label>Ativação <select disabled={phase !== 'off'} value={mode} onChange={event => setMode(event.target.value as 'word' | 'clap')}><option value="clap">Duas palmas</option><option value="word">Wake Word com modelo local</option></select></label>
    {mode === 'clap' ? <p>Bata duas palmas separadas e espere “Fale agora”. Outros ruídos podem disparar a captura; a palma não confirma ações.</p> : <><label>Modelo Wake local (.json)<input disabled={phase !== 'off'} value={model} maxLength={4096} onChange={event => setModel(event.target.value)} /></label>
    <label>SHA-256 do modelo Wake<input disabled={phase !== 'off'} value={hash} maxLength={64} onChange={event => setHash(event.target.value)} /></label></>}
    <label><input type="checkbox" checked={consent} disabled={phase !== 'off'} onChange={event => setConsent(event.target.checked)} />Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.</label>
    <label><input type="checkbox" checked={sendAutomatically} disabled={phase !== 'off'} onChange={event => setSendAutomatically(event.target.checked)} />Enviar a fala transcrita automaticamente como comando. A voz não identifica o falante: outras pessoas ou áudio reproduzido podem ser reconhecidos, e erros de transcrição são possíveis. As regras de autonomia e confirmação continuam valendo.</label>
    <div className="row-actions"><button type="button" disabled={disabled || phase !== 'off' || !consent || (mode === 'word' && (!model.trim() || !/^[a-f0-9]{64}$/i.test(hash.trim())))} onClick={() => void start()}>Ativar Wake por um minuto</button></div>
  </details></div>;
}
