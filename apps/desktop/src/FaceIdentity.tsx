import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { centralFace, faceDescriptor } from "./faceTemplate";

type Person = { id: string; label: string; created_at: string };
type Status = { people: Person[]; problem: string; statement: string; consent: string; limits: { people: number; samples: number; label: number }; threshold: number; how: string };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { title: string; details: string[]; consent?: string; target: string; effect: string } };
type Match = { match: string | null; similarity: number; threshold: number; message: string; note: string };

/** Opens the camera, takes ``count`` central-square samples one second apart and releases every track. */
async function sampleFace(count: number, signal: AbortSignal, onCountdown: (left: number) => void): Promise<number[][]> {
  const devices = navigator.mediaDevices;
  if (!devices?.getUserMedia) throw new Error("Câmera indisponível neste WebView.");
  let stream: MediaStream | undefined;
  const video = document.createElement("video"); video.muted = true; video.playsInline = true;
  try {
    stream = await devices.getUserMedia({ audio: false, video: { width: { ideal: 640 }, height: { ideal: 480 } } });
    signal.throwIfAborted();
    video.srcObject = stream; await video.play();
    const canvas = document.createElement("canvas");
    const out: number[][] = [];
    for (let index = 0; index < count; index++) {
      for (let left = 2; left > 0; left--) { onCountdown(left + (count - index - 1) * 2); await new Promise(done => setTimeout(done, 500)); signal.throwIfAborted(); }
      const width = Math.min(640, video.videoWidth), height = Math.round(video.videoHeight * width / Math.max(1, video.videoWidth));
      if (!width || !height) throw new Error("A câmera ainda não entregou imagem.");
      canvas.width = width; canvas.height = height;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      if (!context) throw new Error("Conversão visual indisponível.");
      context.drawImage(video, 0, 0, width, height);
      out.push(faceDescriptor(centralFace(context.getImageData(0, 0, width, height).data, width, height)));
      context.clearRect(0, 0, width, height); canvas.width = canvas.height = 1;
    }
    return out;
  } finally {
    onCountdown(0);
    video.pause(); video.srcObject = null;
    for (const track of stream?.getTracks() ?? []) { try { track.stop(); } catch { /* release the others too */ } }
  }
}

export function FaceIdentityPanel() {
  const [status, setStatus] = useState<Status | null>(null), [label, setLabel] = useState(""), [consent, setConsent] = useState(false);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [match, setMatch] = useState<Match | null>(null), [busy, setBusy] = useState(false), [notice, setNotice] = useState(""), [countdown, setCountdown] = useState(0);
  const mounted = useRef(false), abort = useRef<AbortController | null>(null);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("face_identity", { action, parameters });
  async function refresh() { try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); } catch { if (mounted.current) setNotice("Não foi possível consultar a identificação facial."); } }
  useEffect(() => { mounted.current = true; void refresh(); return () => { mounted.current = false; abort.current?.abort(); void api("discard").catch(() => {}); }; }, []);
  async function run(work: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await work(); } catch (failure) { if (mounted.current) setNotice(failure instanceof DOMException && failure.name === "AbortError" ? "Captura cancelada; a câmera foi liberada." : String(failure).slice(0, 300)); }
    finally { if (mounted.current) setBusy(false); }
  }
  async function prepare(action: "enroll" | "delete" | "purge", extra: object = {}) {
    await run(async () => {
      const next = await api<Review>("preview", { action, ...extra });
      if (mounted.current) { setReview(next); setApproval(null); setMatch(null); }
    });
  }
  const capture = (count: number) => { const controller = new AbortController(); abort.current = controller; return sampleFace(count, controller.signal, setCountdown); };
  const people = status?.people ?? [];

  return <section className="wide" aria-labelledby="face-title">
    {countdown > 0 && <div className="capture-indicator" role="alert"><span aria-hidden="true">●</span><strong>Câmera ativa para o rosto</strong><span>{countdown} s</span><button type="button" onClick={() => abort.current?.abort()}>Parar agora</button></div>}
    <h2 id="face-title">Identificação facial local (opcional)</h2>
    {status && <p role="note">{status.statement}</p>}
    {status?.problem && <p role="alert">{status.problem}</p>}
    {notice && <p role="status">{notice}</p>}
    {status && !review && <>
      <form onSubmit={event => { event.preventDefault(); void run(async () => {
        if (!consent) throw new Error("Marque o consentimento antes de capturar.");
        setNotice(`Centralize o rosto na câmera; vou tirar ${status.limits.samples} amostras.`);
        const descriptors = await capture(status.limits.samples);
        if (!mounted.current) return;
        const next = await api<Review>("preview", { action: "enroll", label, consent, descriptors });
        if (mounted.current) { setReview(next); setApproval(null); setMatch(null); }
      }); }}>
        <fieldset disabled={busy || people.length >= status.limits.people}><legend>Cadastrar um rosto ({people.length} de {status.limits.people})</legend>
          <label>Nome do cadastro<input value={label} maxLength={status.limits.label} required onChange={event => setLabel(event.target.value)} /></label>
          <label className="toggle"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />{status.consent}</label>
          <button type="submit" disabled={!consent || !label.trim()}>Capturar {status.limits.samples} amostras e revisar</button>
        </fieldset>
      </form>
      <div className="row-actions">
        <button type="button" disabled={busy || people.length === 0} onClick={() => void run(async () => { setNotice("Olhe para a câmera."); const [descriptor] = await capture(1); if (!mounted.current) return; const next = await api<Match>("identify", { descriptor }); if (mounted.current) { setMatch(next); setNotice(""); } })}>Comparar o rosto agora</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void prepare("purge")}>Apagar todos os modelos faciais</button>
      </div>
      {match && <div role="status" aria-live="polite"><p><strong>{match.message}</strong></p><p><small>{match.note}</small></p></div>}
      {people.length > 0 && <ul className="compact-list" aria-label="Rostos cadastrados">{people.map(person => <li key={person.id}><div><strong>{person.label}</strong><small>Cadastrado em {new Date(person.created_at).toLocaleString()}</small></div><button type="button" className="secondary small" disabled={busy} onClick={() => void prepare("delete", { person_id: person.id })}>Apagar</button></li>)}</ul>}
      <details><summary>Como a comparação funciona</summary><p>{status.how}</p></details>
    </>}
    {review && <aside className="proposal" aria-label="Revisão da identificação facial"><h3>{review.preview.title}</h3>
      <ul>{review.preview.details.map(item => <li key={item}>{item}</li>)}</ul>
      {review.preview.consent && <p><strong>Consentimento registrado:</strong> {review.preview.consent}</p>}
      <p>{review.preview.effect}</p>
      {!approval && <button disabled={busy} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy} onClick={() => void run(async () => {
        const receipt = await confirmNote(approval.approval_id);
        if (!mounted.current) return;
        setNotice(`${receipt.state === "confirmed" ? "Feito" : "Não concluído"}: ${receipt.message}`); setReview(null); setApproval(null); setLabel(""); setConsent(false); await refresh();
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setNotice("Revisão descartada. Nada foi alterado."); } })}>Descartar revisão</button>
    </aside>}
  </section>;
}
