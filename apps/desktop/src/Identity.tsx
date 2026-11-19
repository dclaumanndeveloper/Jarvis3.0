import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Identity = { version: 1; name: string; tone: string; traits: Record<string, number>; values: string[]; limits: string[]; about: string };
type Status = { identity: Identity; default: Identity; saved: boolean; problem: string; preface: string; statement: string; tones: Record<string, string>; traits: Record<string, string>; limits: { name: number; item: number; items: number; about: number; preface: number } };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { changes: { field: string; before: unknown; after: unknown }[]; preface: string; target: string; effect: string } };

const fieldLabel: Record<string, string> = { name: "Nome", tone: "Tom", traits: "Traços", values: "Valores", limits: "Limites", about: "Sobre" };
const show = (value: unknown) => typeof value === "string" ? value || "(vazio)" : Array.isArray(value) ? (value.length ? value.join(" | ") : "(nenhum)") : Object.entries(value as Record<string, number>).map(([key, number]) => `${key} ${number}`).join(", ");

export function IdentityPanel() {
  const [status, setStatus] = useState<Status | null>(null), [draft, setDraft] = useState<Identity | null>(null);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("identity", { action, parameters });

  async function refresh() {
    try { const next = await api<Status>("read"); if (!mounted.current) return; setStatus(next); setDraft(next.identity); }
    catch { if (mounted.current) setNotice("Não foi possível consultar a identidade."); }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void refresh(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => { mounted.current = false; clearInterval(timer); }; }, []);
  const expired = !!review && now > deadline;
  const locked = busy || !!review;
  const list = (key: "values" | "limits", title: string) => draft && status && <fieldset disabled={locked}><legend>{title} (até {status.limits.items}, {status.limits.item} caracteres cada)</legend>
    {draft[key].map((item, index) => <div className="inline-form" key={index}><label>{title.slice(0, -1)} {index + 1}<input value={item} maxLength={status.limits.item} onChange={event => setDraft({ ...draft, [key]: draft[key].map((value, at) => at === index ? event.target.value : value) })} /></label><button type="button" className="secondary" onClick={() => setDraft({ ...draft, [key]: draft[key].filter((_, at) => at !== index) })}>Remover</button></div>)}
    <button type="button" className="secondary" disabled={draft[key].length >= status.limits.items} onClick={() => setDraft({ ...draft, [key]: [...draft[key], ""] })}>Adicionar</button></fieldset>;

  return <section className="wide" aria-labelledby="identity-title">
    <h2 id="identity-title">Identidade do Jarvis</h2>
    {status && <p role="note">{status.statement}</p>}
    {notice && <p role="status">{notice}</p>}
    {status?.problem && <p role="alert">{status.problem}</p>}
    {status && draft && !review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "save", identity: { ...draft, values: draft.values.filter(item => item.trim()), limits: draft.limits.filter(item => item.trim()) } }); if (!mounted.current) return; setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }); }}>
      <fieldset disabled={locked}><legend>Perfil</legend>
        <label>Nome<input value={draft.name} maxLength={status.limits.name} required onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
        <label>Tom<select value={draft.tone} onChange={event => setDraft({ ...draft, tone: event.target.value })}>{Object.entries(status.tones).map(([key, text]) => <option key={key} value={key}>{key} — {text}</option>)}</select></label>
        <fieldset><legend>Traços de estilo (0 a 100)</legend>{Object.keys(draft.traits).map(key => <label key={key}>{key} — {status.traits[key]}: {draft.traits[key]}<input type="range" min={0} max={100} value={draft.traits[key]} onChange={event => setDraft({ ...draft, traits: { ...draft.traits, [key]: Number(event.target.value) } })} /></label>)}</fieldset>
        <label>Sobre (opcional)<textarea rows={3} maxLength={status.limits.about} value={draft.about} onChange={event => setDraft({ ...draft, about: event.target.value })} /></label>
      </fieldset>
      {list("values", "Valores")}{list("limits", "Limites")}
      <div className="row-actions"><button type="submit" disabled={locked}>Revisar alterações</button><button type="button" className="secondary" disabled={locked} onClick={() => setDraft(status.default)}>Voltar ao padrão (sem salvar)</button></div>
      <details><summary>Texto de estilo que você pode colar numa mensagem</summary><pre className="diff" tabIndex={0}>{status.preface}</pre></details>
    </form>}
    {review && <aside className="proposal" aria-label="Revisão da identidade"><h3>Salvar a identidade</h3>
      <dl>{review.preview.changes.map(item => <div key={item.field}><dt>{fieldLabel[item.field] ?? item.field}</dt><dd>{show(item.before)} → <strong>{show(item.after)}</strong></dd></div>)}</dl>
      <h4>Texto de estilo resultante</h4><pre className="diff" tabIndex={0}>{review.preview.preface}</pre>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Salvo" : "Não concluído"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a gravação pode ter ocorrido. Atualize a tela antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi alterado."); await refresh(); } })}>Descartar revisão</button>
    </aside>}
  </section>;
}
