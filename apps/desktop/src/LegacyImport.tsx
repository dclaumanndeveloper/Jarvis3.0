import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Item = { what: string; reason: string; files?: number; count?: number };
type Status = { runs: { at: string; kind: string; notes: number; agenda: number; workouts: number }[]; problem: string; reads: string[]; not_imported: Item[]; how: string };
type Counts = { facts: number; projects: number; meetings: number; agenda: number; workouts: number; notes: number };
type Review = { request_id: string; payload_hash: string; preview: { path: string; kind: string; created_at: string | null; counts: Counts; already: Omit<Counts, "workouts" | "notes">; skipped: Item[]; not_imported: Item[]; effect: string } };

/** Reviewed import of Jarvis 2.0 data into the open project; the source is only read. */
export function LegacyImport() {
  const [status, setStatus] = useState<Status | null>(null), [path, setPath] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("legacy_import", { action, parameters });
  const load = () => api<Status>("read").then(next => { if (mounted.current) setStatus(next); }).catch(() => {});
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; void api("discard").catch(() => {}); }; }, []);
  async function run(work: () => Promise<void>) { setBusy(true); setNotice(""); try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure).slice(0, 400)); } finally { if (mounted.current) setBusy(false); } }
  const counts = review?.preview.counts, already = review?.preview.already;
  const known = already ? already.facts + already.projects + already.meetings + already.agenda : 0;
  return <section aria-labelledby="legacy-title">
    <h3 id="legacy-title">Importar do Jarvis 2.0</h3>
    {status && <p>{status.how} São lidos: {status.reads.join(", ")}. Tudo entra no <strong>projeto aberto</strong>, e o que já foi importado não entra duas vezes.</p>}
    {status?.problem && <p role="alert">{status.problem}</p>}
    {notice && <p role="status">{notice}</p>}
    {!review && <form className="inline-form" onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "import", path: path.trim() }); if (mounted.current) { setReview(next); setApproval(null); } }); }}>
      <label>Pasta de dados, backup ZIP ou perfil exportado do 2.0 (caminho absoluto)<input value={path} maxLength={500} onChange={event => setPath(event.target.value)} placeholder="C:\Users\voce\AppData\Roaming\Jarvis2.0" /></label>
      <button type="submit" disabled={busy || !path.trim()}>Ler e revisar</button>
    </form>}
    {review && counts && <aside className="proposal" aria-label="Revisão da importação do Jarvis 2.0"><h4>Importar {review.preview.kind === "pasta" ? "da pasta" : review.preview.kind === "backup" ? "do backup" : "do perfil exportado"}{review.preview.created_at ? ` de ${review.preview.created_at.slice(0, 10)}` : ""}</h4>
      <ul>
        <li>{counts.facts} fato(s) da memória e {counts.projects} projeto(s) e {counts.meetings} reunião(ões) viram {counts.notes} nota(s).</li>
        <li>{counts.agenda} compromisso(s) entram na agenda deste projeto, só como lembretes locais.</li>
        <li>{counts.workouts} treino(s) lidos; os repetidos não entram e nenhum é substituído.</li>
        {known > 0 && <li>{known} item(ns) já importado(s) antes ficam de fora.</li>}
        {review.preview.skipped.map(item => <li key={item.reason}>{item.what} fora: {item.count} ({item.reason}).</li>)}
      </ul>
      {review.preview.not_imported.length > 0 && <><p>Não são importados:</p><ul>{review.preview.not_imported.map(item => <li key={item.what}><strong>{item.what}</strong>: {item.reason}</li>)}</ul></>}
      <p>{review.preview.effect}</p>
      {!approval && <button disabled={busy} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy} onClick={() => void run(async () => { const receipt = await confirmNote(approval.approval_id); if (mounted.current) { setNotice(receipt.message); setReview(null); setApproval(null); void load(); } })}>Confirmar e importar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setNotice("Revisão descartada; nada foi gravado."); } })}>Descartar</button>
    </aside>}
    {status && status.runs.length > 0 && <p><small>Última importação: {status.runs[status.runs.length - 1].at} · {status.runs[status.runs.length - 1].notes} nota(s), {status.runs[status.runs.length - 1].agenda} compromisso(s), {status.runs[status.runs.length - 1].workouts} treino(s).</small></p>}
  </section>;
}
