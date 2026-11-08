import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, NoteProposal } from "./core";

type Spec = { message: string; local: string; zone: string; fold: number; weekdays: number[] };
type Item = { id: string; spec: Spec; revision: number; due_iso: string; status: string; history: { at: number; status: string }[] };
type Review = { draft_id: string; draft_hash: string; summary: string; action: string; due_iso: string; item: { spec: Spec } };
type Snapshot = { items: Item[]; paused: boolean };
const days = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];
const actions: Record<string, string> = { create: "Criar compromisso", cancel: "Cancelar compromisso", reschedule: "Reagendar", postpone: "Adiar próxima entrega", next: "Retomar recorrência", remove: "Excluir registro" };
const statuses: Record<string, string> = { scheduled: "Agendado", missed: "Perdido — reagende", completed: "Entregue", cancelled: "Cancelado", uncertain: "Incerto — confira a caixa local", claimed: "Entrega interrompida", delivered: "Entregue" };
const api = <T,>(action: string, parameters: object = {}) => invoke<T>("local_agenda", { action, parameters });

export function Agenda({ transcript }: { transcript: string }) {
  const [snapshot, setSnapshot] = useState<Snapshot>({ items: [], paused: false });
  const [spec, setSpec] = useState<Spec>(() => ({ message: "", local: "", zone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", fold: 0, weekdays: [] }));
  const [editing, setEditing] = useState<Item | null>(null);
  const [command, setCommand] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const locked = useRef(false);
  const mounted = useRef(false);
  const polling = useRef(false);
  const disabled = busy || review !== null;

  useEffect(() => {
    mounted.current = true;
    let stopped = false;
    async function poll() {
      if (polling.current || locked.current) return;
      polling.current = true;
      try { const result = await api<Snapshot>("read"); if (!stopped) setSnapshot(result); }
      catch (error) { if (!stopped) setNotice(String(error).slice(0, 400)); }
      finally { polling.current = false; }
    }
    void poll();
    const timer = setInterval(() => void poll(), 5000);
    return () => { stopped = true; mounted.current = false; clearInterval(timer); };
  }, []);

  async function run(task: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (mounted.current) setNotice(String(error).slice(0, 400)); }
    finally { locked.current = false; if (mounted.current) setBusy(false); }
  }
  async function prepare(action: string, parameters: object) {
    await run(async () => {
      const result = await api<Review>("preview", { action, parameters });
      if (mounted.current) { setReview(result); setProposal(null); }
    });
  }
  async function discard() {
    await run(async () => {
      await api("discard");
      if (mounted.current) { setReview(null); setProposal(null); }
    });
  }

  return <section className="local-agenda" aria-label="Agenda local">
    <h2>Compromissos e lembretes</h2>
    <p>Entrega na caixa de entrada local somente enquanto este projeto estiver aberto. Datas perdidas e entregas incertas exigem revisão; não há envio externo nem fala automática.</p>
    {snapshot.paused && <p role="alert">Agenda pausada por falha de armazenamento. Preserve o arquivo e confira a caixa antes de reagendar.</p>}
    <fieldset className="agenda-form" disabled={disabled}>
      <legend>{editing ? "Reagendar compromisso selecionado" : "Novo compromisso"}</legend>
      <label>Mensagem<input maxLength={200} value={spec.message} onChange={e => setSpec({ ...spec, message: e.target.value })} /></label>
      <label>Data e hora local<input type="datetime-local" step="1" value={spec.local} onChange={e => setSpec({ ...spec, local: e.target.value })} /></label>
      <label>Fuso IANA<input value={spec.zone} maxLength={100} placeholder="America/Sao_Paulo" onChange={e => setSpec({ ...spec, zone: e.target.value })} /></label>
      <label>Se o horário ocorrer duas vezes (fim do horário de verão)<select value={spec.fold} onChange={e => setSpec({ ...spec, fold: Number(e.target.value) })}><option value={0}>Primeira ocorrência</option><option value={1}>Segunda ocorrência</option></select></label>
      <fieldset className="agenda-weekdays"><legend>Repetir semanalmente — nenhum dia significa uma única vez</legend>{days.map((day, index) => <label className="toggle" key={day}><input type="checkbox" checked={spec.weekdays.includes(index)} onChange={e => setSpec({ ...spec, weekdays: e.target.checked ? [...spec.weekdays, index] : spec.weekdays.filter(value => value !== index) })} />{day}</label>)}</fieldset>
      <div className="row-actions"><button disabled={!spec.message.trim() || !spec.local || !spec.zone} onClick={() => void prepare(editing ? "reschedule" : "create", { spec, ...(editing ? { id: editing.id, revision: editing.revision } : {}) })}>Revisar {editing ? "reagendamento" : "compromisso"}</button>{editing && <button onClick={() => setEditing(null)}>Voltar para novo compromisso</button>}</div>
    </fieldset>
    <details><summary>Comando por texto ou voz já transcrita</summary>
      <fieldset disabled={disabled}><legend>Interpretar sem executar</legend>
        <p>Ex.: criar compromisso beber água em 2 minutos · criar compromisso revisar agenda toda segunda às 09:00 · cancelar compromisso nome exato</p>
        <label>Comando<textarea maxLength={2200} value={command} onChange={e => setCommand(e.target.value)} /></label>
        <div className="row-actions"><button disabled={!transcript.trim()} onClick={() => setCommand(transcript)}>Copiar texto revisado da conversa</button><button disabled={!command.trim()} onClick={() => void run(async () => {
          const result = await api<Review | (Snapshot & { listing: true })>("parse", { text: command, zone: spec.zone });
          if (!mounted.current) return;
          if ("listing" in result) { setSnapshot(result); setNotice("Agenda listada abaixo; nenhuma alteração executada."); }
          else { setReview(result); setProposal(null); }
        })}>Interpretar e revisar</button></div>
      </fieldset>
    </details>
    {review && <div className="proposal">
      <h3>Revisão: {actions[review.action] || review.action}</h3><p>{review.summary}</p>
      <dl><dt>Mensagem</dt><dd>{review.item.spec.message}</dd><dt>Próxima data, com offset</dt><dd>{review.due_iso}</dd><dt>Fuso / ocorrência</dt><dd>{review.item.spec.zone} / {review.item.spec.fold === 0 ? "primeira" : "segunda"}</dd><dt>Repetição</dt><dd>{review.item.spec.weekdays.length ? review.item.spec.weekdays.map(day => days[day]).join(", ") : "Uma vez"}</dd></dl>
      <p>Prévia válida por cinco minutos. Cancelar/excluir não remove lembretes já entregues à caixa local.</p>
      {!proposal ? <button disabled={busy} onClick={() => void run(async () => {
        const result = await api<NoteProposal>("propose", { draft_id: review.draft_id, draft_hash: review.draft_hash });
        if (mounted.current) setProposal(result);
      })}>Preparar confirmação desta revisão</button> : <button disabled={busy} onClick={() => void run(async () => {
        const receipt = await confirmNote(proposal.approval_id);
        if (!mounted.current) return;
        setNotice(receipt.message); setReview(null); setProposal(null); setEditing(null);
        const result = await api<Snapshot>("read"); if (mounted.current) setSnapshot(result);
      })}>Confirmar alteração na agenda</button>}
      <button disabled={busy} onClick={() => void discard()}>Descartar revisão</button>
    </div>}
    <p role="status" aria-live="polite">{busy ? "Processando…" : notice}</p>
    {snapshot.items.length === 0 && <p>Nenhum compromisso neste projeto.</p>}
    <ul className="audit">{snapshot.items.map(item => <li key={item.id}>
      <strong>{item.spec.message}</strong><span>{statuses[item.status] || item.status} · {item.due_iso} · {item.spec.zone}</span><small>ID: {item.id} · revisão {item.revision}</small>
      <div className="row-actions">
        <button disabled={disabled} onClick={() => { setEditing(item); setSpec({ ...item.spec }); }}>Reagendar</button>
        <button disabled={disabled} onClick={() => void prepare("postpone", { id: item.id, revision: item.revision, seconds: 3600 })}>Revisar adiamento de 1 hora</button>
        {item.spec.weekdays.length > 0 && item.status !== "scheduled" && <button disabled={disabled} onClick={() => void prepare("next", { id: item.id, revision: item.revision })}>Revisar próxima ocorrência</button>}
        {item.status !== "cancelled" && <button disabled={disabled} onClick={() => void prepare("cancel", { id: item.id, revision: item.revision })}>Revisar cancelamento</button>}
        {item.status !== "scheduled" && <button disabled={disabled} onClick={() => void prepare("remove", { id: item.id, revision: item.revision })}>Revisar exclusão</button>}
      </div>
      <details><summary>Histórico de entregas ({item.history.length})</summary><ul>{item.history.map(entry => <li key={entry.at}>{new Date(entry.at * 1000).toISOString()} · {statuses[entry.status] || entry.status}</li>)}</ul></details>
    </li>)}</ul>
  </section>;
}
