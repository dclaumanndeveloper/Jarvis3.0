import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Status = { current: string; pinned_keys: string[]; problem: string; windows: boolean; how: string };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { version: string; current: string; signer: string; sha256: string; size: number; file: string; notes: string; effect: string } };

/** A signed installer the person chose, verified and reviewed; only the confirmation starts it. */
export function AppUpdatePanel() {
  const [status, setStatus] = useState<Status | null>(null), [folder, setFolder] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("app_update", { action, parameters });
  useEffect(() => { mounted.current = true; api<Status>("read").then(next => { if (mounted.current) setStatus(next); }).catch(() => {}); return () => { mounted.current = false; void api("discard").catch(() => {}); }; }, []);
  async function run(work: () => Promise<void>) { setBusy(true); setNotice(""); try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure).slice(0, 400)); } finally { if (mounted.current) setBusy(false); } }
  return <section aria-labelledby="update-title">
    <h3 id="update-title">Atualização do aplicativo</h3>
    {status && <p>Versão instalada: <strong>{status.current}</strong>. {status.how}</p>}
    {status && status.pinned_keys.length === 0 && <p role="note">Nenhuma chave de assinatura está fixada neste programa ainda; toda atualização será recusada até que uma seja publicada com o aplicativo.</p>}
    {status?.problem && <p role="alert">{status.problem}</p>}
    {notice && <p role="status">{notice}</p>}
    {!review && <form className="inline-form" onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "install", folder }); if (mounted.current) { setReview(next); setApproval(null); } }); }}>
      <label>Pasta da atualização (com update.json, update.json.sig e o instalador)<input value={folder} maxLength={500} onChange={event => setFolder(event.target.value)} placeholder="C:\\Users\\voce\\Downloads\\jarvis-0.2.0" /></label>
      <button type="submit" disabled={busy || !folder.trim()}>Conferir assinatura e revisar</button>
    </form>}
    {review && <aside className="proposal" aria-label="Revisão da atualização"><h4>Instalar a versão {review.preview.version} (atual {review.preview.current})</h4>
      <dl><div><dt>Assinada pela chave</dt><dd>{review.preview.signer}</dd></div><div><dt>Instalador</dt><dd>{review.preview.file} · {review.preview.size} bytes</dd></div><div><dt>SHA-256</dt><dd><small>{review.preview.sha256}</small></dd></div></dl>
      {review.preview.notes && <pre className="note-content">{review.preview.notes}</pre>}
      <p>{review.preview.effect}</p>
      {!approval && <button disabled={busy} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy} onClick={() => void run(async () => { const receipt = await confirmNote(approval.approval_id); if (mounted.current) { setNotice(receipt.message); setReview(null); setApproval(null); } })}>Confirmar e iniciar o instalador</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setNotice("Revisão descartada; nada foi iniciado."); } })}>Descartar</button>
    </aside>}
  </section>;
}
