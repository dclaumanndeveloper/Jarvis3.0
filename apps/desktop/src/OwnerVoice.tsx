import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { cancelVoiceTranscription, confirmNote, type NoteProposal } from "./core";
import { captureMicrophone, samplesToWav } from "./microphoneCapture";
import { wavToSamples } from "./micCalibration";
import { CLIP_SECONDS, PHRASES, explainMicrophone, joinChunks, trimClip, wavBytes } from "./ownerVoiceClip";

type Status = { enrolled: boolean; created_at: string | null; problem: string | null; statement: string; consent: string; model: string; threshold: number; consistency: number; how: string };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { title: string; details: string[]; consent?: string; target: string; effect: string } };
type Verdict = { match: boolean; similarity: number; threshold: number; message: string; note: string };

/** Opens the microphone for CLIP_SECONDS, releases it, and returns the clip as WAV bytes (memory only). */
async function recordClip(signal: AbortSignal, onLeft: (left: number) => void): Promise<number[]> {
  const chunks: Float32Array[] = [];
  let failure: unknown = null;
  const release = await captureMicrophone(async audio => { chunks.push(wavToSamples(audio)); }, error => { failure = error; });
  const started = Date.now();
  try {
    while (!signal.aborted && !failure && Date.now() - started < CLIP_SECONDS * 1000) {
      onLeft(Math.max(1, Math.ceil(CLIP_SECONDS - (Date.now() - started) / 1000)));
      await new Promise(done => setTimeout(done, 150));
    }
  } finally { onLeft(0); await release(); }
  signal.throwIfAborted();
  if (failure) throw failure;
  return wavBytes(samplesToWav(trimClip(joinChunks(chunks)), 16000));
}

export function OwnerVoicePanel() {
  const [status, setStatus] = useState<Status | null>(null), [consent, setConsent] = useState(false);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [verdict, setVerdict] = useState<Verdict | null>(null), [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const [left, setLeft] = useState(0), [step, setStep] = useState(0);
  const mounted = useRef(false), abort = useRef<AbortController | null>(null), job = useRef<string | null>(null);
  const api = <T,>(action: string, extra: object = {}) => invoke<T>("owner_voice", { action, ...extra });
  async function refresh() { try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); } catch { if (mounted.current) setNotice("Não foi possível consultar a voz do dono."); } }
  useEffect(() => { mounted.current = true; void refresh(); return () => { mounted.current = false; abort.current?.abort(); void api("discard").catch(() => {}); }; }, []);
  async function run(work: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await work(); } catch (failure) {
      if (mounted.current) setNotice(failure instanceof DOMException && failure.name === "AbortError" ? "Gravação cancelada; o microfone foi liberado." : explainMicrophone(failure));
    } finally { if (mounted.current) { setBusy(false); setStep(0); setLeft(0); } abort.current = null; }
  }
  const clip = () => { const controller = new AbortController(); abort.current = controller; return recordClip(controller.signal, setLeft); };
  const newJob = () => { job.current = `owner-voice-${crypto.randomUUID()}`; return job.current; };
  const stopNow = () => { abort.current?.abort(); if (job.current) void cancelVoiceTranscription(job.current).catch(() => {}); };

  async function enroll() {
    if (!consent) throw new Error("Marque o consentimento antes de gravar.");
    const audio: number[][] = [];
    for (let index = 0; index < PHRASES.length; index++) {
      setStep(index + 1); setNotice(`Frase ${index + 1} de ${PHRASES.length}: leia em voz normal durante a contagem.`);
      audio.push(await clip());
    }
    if (!mounted.current) return;
    setNotice("Calculando o modelo da sua voz neste computador…");
    const next = await api<Review>("enroll_preview", { parameters: { consent }, audio, jobId: newJob() });
    if (mounted.current) { setReview(next); setApproval(null); setVerdict(null); setNotice(""); }
  }
  async function verify() {
    setNotice("Fale qualquer frase curta durante a contagem.");
    const audio = [await clip()];
    if (!mounted.current) return;
    setNotice("Comparando…");
    const next = await api<Verdict>("verify", { audio, jobId: newJob() });
    if (mounted.current) { setVerdict(next); setNotice(""); }
  }

  return <details><summary>Voz do dono (opcional, só quando você pede)</summary>
    {left > 0 && <div className="capture-indicator" role="alert"><span aria-hidden="true">●</span><strong>Microfone ativo{step ? ` · frase ${step} de ${PHRASES.length}` : ""}</strong><span>{left} s</span><button type="button" onClick={stopNow}>Parar agora</button></div>}
    {step > 0 && left > 0 && <p aria-live="polite"><strong>Leia:</strong> “{PHRASES[step - 1]}”</p>}
    {status && <p role="note">{status.statement}</p>}
    <p role="note">Isto é uma estimativa local, não prova quem fala. O limite de {status?.threshold ?? "0,50"} é fixo e ainda não foi calibrado com a sua voz. Não libera nenhuma ação e não filtra o que o Jarvis ouve.</p>
    {status?.problem && <p role="alert">{status.problem}</p>}
    {notice && <p role="status">{notice}</p>}
    {status && !review && <>
      {!status.enrolled && <form onSubmit={event => { event.preventDefault(); void run(enroll); }}>
        <fieldset disabled={busy}><legend>Cadastrar a minha voz ({PHRASES.length} frases curtas)</legend>
          <label className="toggle"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />{status.consent}</label>
          <button type="submit" disabled={!consent}>Gravar {PHRASES.length} frases e revisar</button>
        </fieldset>
      </form>}
      <div className="row-actions">
        {status.enrolled && <button type="button" disabled={busy} onClick={() => void run(verify)}>Verificar se é a minha voz</button>}
        {(status.enrolled || status.problem) && <button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { const next = await api<Review>("delete_preview"); if (mounted.current) { setReview(next); setApproval(null); setVerdict(null); } })}>Apagar o cadastro da minha voz</button>}
      </div>
      {status.enrolled && status.created_at && <p><small>Cadastrada em {new Date(status.created_at).toLocaleString()}. O Jarvis guarda só o modelo numérico, nunca a gravação.</small></p>}
      {verdict && <div role="status" aria-live="polite"><p><strong>{verdict.message}</strong></p><p><small>{verdict.note}</small></p></div>}
      <details><summary>Como a comparação funciona</summary><p>{status.how}</p></details>
    </>}
    {review && <aside className="proposal" aria-label="Revisão da voz do dono"><h3>{review.preview.title}</h3>
      <ul>{review.preview.details.map(item => <li key={item}>{item}</li>)}</ul>
      {review.preview.consent && <p><strong>Consentimento registrado:</strong> {review.preview.consent}</p>}
      <p>{review.preview.effect}</p>
      {!approval && <button disabled={busy} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { parameters: { request_id: review.request_id, payload_hash: review.payload_hash } }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy} onClick={() => void run(async () => {
        const receipt = await confirmNote(approval.approval_id);
        if (!mounted.current) return;
        setNotice(`${receipt.state === "confirmed" ? "Feito" : "Não concluído"}: ${receipt.message}`); setReview(null); setApproval(null); setConsent(false); await refresh();
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setNotice("Revisão descartada. Nada foi alterado."); } })}>Descartar revisão</button>
    </aside>}
  </details>;
}
