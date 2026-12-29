import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { cancelVoiceTranscription, speakText, transcribeVoice } from './core';
import { captureWake } from './wakeCapture';
import { hasDoubleClap, peakLevel } from './clapDetection';
import { spokenWakeCommand } from './wakeWord';

export type WakePhase = 'off' | 'starting' | 'listening' | 'command' | 'transcribing';
type Phase = WakePhase;
export type WakeState = { phase: WakePhase; level: number | null; notice: string; halted: boolean };
type Session = { id: number; capture: AbortController; job: string; timer?: ReturnType<typeof setTimeout>; pending: boolean };

const REARM_DELAY_MS = 1500;
const ACKNOWLEDGEMENT = 'Sim, estou ouvindo.';
const SPEECH_WAIT_MS = 8000;
const wakeReady = (mode: 'word' | 'clap', model: string, hash: string) => mode === 'clap' || (!!model.trim() && /^[a-f0-9]{64}$/i.test(hash.trim()));

type Props = { disabled: boolean; onBusy: (value: boolean) => void; onDraft: (text: string) => void; onCommand: (text: string) => void; autoStart?: boolean; restartToken?: number; onState?: (state: WakeState) => void };

// `autoStart` is the always-on mode: consent, continuous listening and automatic sending default to on and the
// listener opens by itself. Stop, any error or a paused microphone halt it until the user resumes it.
export function WakeListener({ disabled, onBusy, onDraft, onCommand, autoStart = false, restartToken = 0, onState }: Props) {
  const [consent, setConsent] = useState(autoStart), [phase, setPhase] = useState<Phase>('off');
  const [model, setModel] = useState(''), [hash, setHash] = useState(''), [notice, setNotice] = useState('');
  const [mode, setMode] = useState<'word' | 'clap'>('clap');
  const [sendAutomatically, setSendAutomatically] = useState(autoStart);
  const [halted, setHalted] = useState(false);
  const [continuous, setContinuous] = useState(true);
  const [level, setLevel] = useState<number | null>(null);
  const session = useRef<Session | null>(null), sequence = useRef(0);
  const callbacks = useRef({ onBusy, onDraft, onCommand }); callbacks.current = { onBusy, onDraft, onCommand };
  // Settings are locked while a session runs, but the re-arm timer outlives a render: read them here.
  const latest = useRef({ disabled, consent, mode, model, hash, continuous, sendAutomatically });
  latest.current = { disabled, consent, mode, model, hash, continuous, sendAutomatically };
  const alive = useRef(true), rearm = useRef(false), rearmTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // `keep` is only true after a normal end of one listen/command cycle in continuous mode. Every
  // other stop (button, error, hidden window, other operation, unmount) ends continuous listening.
  function stop(message = 'Wake desligado. Microfone liberado.', keep = false, halt = false) {
    if (halt) setHalted(true);
    if (!keep) { rearm.current = false; clearTimeout(rearmTimer.current); }
    const previous = session.current; session.current = null; sequence.current++;
    previous?.capture.abort(); clearTimeout(previous?.timer);
    if (previous?.job) void cancelVoiceTranscription(previous.job).catch(() => {});
    callbacks.current.onBusy(false);
    if (alive.current) { setPhase(keep ? 'starting' : 'off'); setNotice(message); }
  }
  function finish(message: string) {
    if (!rearm.current) { stop(message); return; }
    stop(`${message} Voltando a escutar…`, true);
    clearTimeout(rearmTimer.current);
    rearmTimer.current = setTimeout(() => { if (rearm.current && alive.current && !session.current) void start(true); }, REARM_DELAY_MS);
  }
  useLayoutEffect(() => {
    alive.current = true;
    const hidden = () => { if (document.hidden && !rearm.current) stop('Wake parado: janela oculta.'); };
    const leaving = () => stop();
    document.addEventListener('visibilitychange', hidden); window.addEventListener('pagehide', leaving);
    return () => { alive.current = false; stop(); document.removeEventListener('visibilitychange', hidden); window.removeEventListener('pagehide', leaving); };
  }, []);
  useLayoutEffect(() => { if (disabled) stop('Wake parado: outra operação está ativa.'); }, [disabled]);
  useEffect(() => { setHalted(false); }, [restartToken]);
  useEffect(() => { if (!autoStart) setHalted(false); }, [autoStart]);
  useEffect(() => { onState?.({ phase, level, notice, halted }); }, [phase, level, notice, halted]);
  const current = (value: Session) => alive.current && session.current === value;
  async function command(value: Session) {
    const { sendAutomatically: auto } = latest.current;
    value.capture.abort(); value.capture = new AbortController(); setPhase('command');
    // The microphone is closed while Jarvis answers, so its own voice is never captured.
    setNotice('Palmas detectadas. Respondendo…');
    clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) finish('Captura expirou.'); }, 20000);
    await Promise.race([speakText(ACKNOWLEDGEMENT).catch(() => {}), new Promise(resolve => setTimeout(resolve, SPEECH_WAIT_MS))]);
    if (!current(value)) return;
    // "Fale agora" only after the new capture is open: speaking earlier loses the start of the phrase.
    setNotice('Abrindo o microfone… aguarde “Fale agora”.');
    clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) finish('Captura expirou.'); }, 8000);
    let received = false;
    await captureWake(5, value.capture.signal, wav => {
      if (!current(value) || received) return; received = true; value.capture.abort();
      clearTimeout(value.timer); value.timer = setTimeout(() => { if (current(value)) finish('Transcrição expirou.'); }, 35000);
      setPhase('transcribing'); value.job = crypto.randomUUID();
      void transcribeVoice(Array.from(new Uint8Array(wav)), value.job).then(text => {
        if (!current(value)) return;
        value.job = '';
        const spoken = spokenWakeCommand(text);
        if (text.trim() && !spoken.accepted) {
          callbacks.current.onDraft(text.trim());
          finish('Diga “Jarvis” e o pedido. Sem a palavra de ativação a fala não vira comando; o texto ficou no rascunho.');
          return;
        }
        if (spoken.accepted) { if (auto) callbacks.current.onCommand(spoken.command); else callbacks.current.onDraft(spoken.command); }
        finish(spoken.accepted ? (auto ? 'Transcrição encaminhada para processamento.' : 'Rascunho pronto. Revise e envie manualmente.') : 'Nenhuma fala transcrita.');
      }).catch(error => { if (current(value)) stop(String(error), false, true); });
    }, error => { if (current(value)) stop(String(error), false, true); });
    if (current(value) && !received) setNotice(auto ? 'Fale agora: a transcrição será enviada como comando.' : 'Fale agora: captura de até cinco segundos; revise antes de enviar.');
  }
  async function start(rearmed = false) {
    const cfg = latest.current;
    if (session.current || cfg.disabled || !cfg.consent || !wakeReady(cfg.mode, cfg.model, cfg.hash) || (document.hidden && !rearmed)) return;
    if (!rearmed) rearm.current = cfg.continuous;
    const value: Session = { id: ++sequence.current, capture: new AbortController(), job: '', pending: false };
    session.current = value; callbacks.current.onBusy(true); setPhase('starting'); setLevel(null);
    if (!rearm.current) value.timer = setTimeout(() => { if (current(value)) stop('Limite de um minuto. Ative novamente se desejar.'); }, 60000);
    try {
      await captureWake(3, value.capture.signal, wav => {
        if (!current(value) || value.pending) return; value.pending = true; value.job = crypto.randomUUID();
        if (cfg.mode === 'clap') {
          value.job = '';
          setLevel(Math.round(peakLevel(wav) * 100));
          if (hasDoubleClap(wav)) void command(value).catch(error => { if (current(value)) stop(String(error), false, true); });
          else value.pending = false;
          return;
        }
        void invoke<{ candidate_windows: unknown[] }>('test_wake_engine', { model: cfg.model.trim(), sha256: cfg.hash.trim(), audio: Array.from(new Uint8Array(wav)), jobId: value.job }).then(async result => {
          if (!current(value)) return; value.job = '';
          if (result.candidate_windows.length) await command(value);
          else value.pending = false;
        }).catch(error => { if (current(value)) stop(String(error), false, true); });
      }, error => { if (current(value)) stop(String(error), false, true); }, { clap: cfg.mode === 'clap' });
      if (current(value)) { setPhase('listening'); setNotice(rearm.current ? 'Escuta contínua ligada: microfone aberto até você clicar em Parar.' : 'Escutando localmente por até um minuto. Sem inferências simultâneas.'); }
    } catch (error) { if (current(value)) stop(String(error), false, true); }
  }
  useEffect(() => {
    if (autoStart && !halted && !disabled && phase === 'off' && consent && !session.current && wakeReady(mode, model, hash)) void start();
  }, [autoStart, halted, disabled, phase, consent, mode, model, hash]);
  const ready = !disabled && phase === 'off' && consent && wakeReady(mode, model, hash);
  return <div className="wake-listener"><p role="status">{phase === 'off' ? 'Microfone Wake desligado' : `● WAKE ATIVO${rearm.current ? ' · CONTÍNUO' : ''} · ${phase}`} · {notice}{phase === 'listening' && mode === 'clap' && level !== null ? ` · Pico do microfone: ${level}% (palma ≈ 10% ou mais)` : ''}</p>
    {phase !== 'off' && <button type="button" className="danger" onClick={() => stop(undefined, false, true)}>Parar Wake e liberar microfone</button>}
    <details><summary>Wake Word · opt-in experimental</summary>
    <p>Há falsos disparos e perdas com ruído. Não aprovado para uso diário. Na escuta contínua o microfone fica aberto até você parar, inclusive com a janela minimizada, e volta a escutar depois de cada comando. Sem ela, cada ativação dura até um minuto. Após candidato, captura cinco segundos para transcrição. Por padrão prepara um rascunho; o envio automático é opcional e segue a política de autonomia. Erro de dispositivo ou permissão encerra a escuta; ela não retoma ao reabrir o app.</p>
    <label>Ativação <select disabled={phase !== 'off'} value={mode} onChange={event => setMode(event.target.value as 'word' | 'clap')}><option value="clap">Duas palmas</option><option value="word">Wake Word com modelo local</option></select></label>
    {mode === 'clap' ? <p>Bata duas palmas separadas e espere “Fale agora”. Outros ruídos podem disparar a captura; a palma não confirma ações.</p> : <><label>Modelo Wake local (.json)<input disabled={phase !== 'off'} value={model} maxLength={4096} onChange={event => setModel(event.target.value)} /></label>
    <label>SHA-256 do modelo Wake<input disabled={phase !== 'off'} value={hash} maxLength={64} onChange={event => setHash(event.target.value)} /></label></>}
    <label className="toggle"><input type="checkbox" checked={consent} disabled={phase !== 'off'} onChange={event => setConsent(event.target.checked)} />Autorizo a escuta experimental nesta sessão e a transcrição local após candidato.</label>
    <label className="toggle"><input type="checkbox" checked={continuous} disabled={phase !== 'off'} onChange={event => setContinuous(event.target.checked)} />Escuta contínua: manter o microfone aberto e voltar a escutar após cada comando, sem o limite de um minuto. Só termina em Parar, erro, troca de projeto ou outra operação.</label>
    <label className="toggle"><input type="checkbox" checked={sendAutomatically} disabled={phase !== 'off'} onChange={event => setSendAutomatically(event.target.checked)} />Enviar a fala transcrita automaticamente como comando. A voz não identifica o falante: outras pessoas ou áudio reproduzido podem ser reconhecidos, e erros de transcrição são possíveis. As regras de autonomia e confirmação continuam valendo.</label>
    {phase === 'off' && !consent && <p role="note">Para ativar, marque primeiro a autorização da escuta nesta sessão.</p>}
    <div className="row-actions"><button type="button" disabled={!ready} onClick={() => void start()}>{continuous ? 'Ativar escuta contínua' : 'Ativar Wake por um minuto'}</button></div>
  </details></div>;
}
