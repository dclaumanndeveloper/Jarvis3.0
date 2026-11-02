import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { TaskItem, NoteProposal, confirmTaskCreation } from "./core";
import { taskMeetingOrigin, type MeetingRecord } from "./meetingFollowUp";

export function TaskProgress({ tasks, onChanged, initialTaskId = "", onOpenMeeting }: { tasks: TaskItem[]; onChanged: () => Promise<void>; initialTaskId?: string; onOpenMeeting: (id: string) => void }) {
  const [selected, setSelected] = useState(initialTaskId);
  const [title, setTitle] = useState("");
  const [assignee, setAssignee] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [meetings, setMeetings] = useState<MeetingRecord[]>([]);
  const [originError, setOriginError] = useState("");
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (initialTaskId) { panel.current?.focus(); panel.current?.scrollIntoView({ block: "start" }); }
  }, [initialTaskId]);
  useEffect(() => {
    let active = true;
    invoke<{ meetings: MeetingRecord[] }>("list_meetings").then(value => { if (active) setMeetings(value.meetings); }).catch(() => { if (active) setOriginError("Não foi possível consultar a reunião de origem."); });
    return () => { active = false; };
  }, []);
  const task = tasks.find(item => item.id === selected);
  const origin = taskMeetingOrigin(meetings, selected);
  async function prepare(operation: string, extra = {}) {
    if (!task || busy || proposal) return;
    setBusy(true);
    try { setProposal(await invoke<NoteProposal>("propose_task_progress", { parameters: { task_id: task.id, operation, ...extra } })); }
    catch { setNotice("Não foi possível preparar a alteração."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmTaskCreation(proposal.approval_id); setNotice(receipt.message); setProposal(null); if (receipt.state === "confirmed") setTitle(""); await onChanged(); }
    catch { setProposal(null); setNotice("A confirmação falhou ou expirou."); }
    finally { setBusy(false); }
  }
  const blocked = busy || proposal !== null;
  return <section ref={panel} tabIndex={-1} aria-label="Etapas e progresso da tarefa"><h2>Etapas e progresso</h2>
    <label>Tarefa<select value={selected} disabled={blocked} onChange={event => { setSelected(event.target.value); setTitle(""); }}><option value="">Selecione uma tarefa</option>{tasks.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {selected && !task && <p role="status">Tarefa não disponível no projeto atual. Atualize os dados ou confira se ela foi excluída.</p>}
    {task && <>{origin && <p>Reunião de origem: <button disabled={blocked} onClick={() => onOpenMeeting(origin.id)}>{origin.title}</button></p>}{originError && <p role="status">{originError}</p>}<p>Estado: {task.status === "completed" ? "Concluída" : { active: "Ativa", paused: "Pausada", cancelled: "Cancelada" }[task.phase]}</p><p>Responsável: {task.assignee || "Não definido"}</p>{task.status === "open" && <div className="inline-form"><input aria-label="Responsável pela tarefa" maxLength={120} value={assignee} onChange={event => setAssignee(event.target.value)} disabled={blocked} /><button disabled={blocked} onClick={() => void prepare("assign", { assignee })}>Revisar responsável</button></div>}<p>Etapas: {task.steps.filter(step => step.done).length}/{task.steps.length}</p><progress aria-label="Progresso das etapas" max={Math.max(task.steps.length, 1)} value={task.steps.filter(step => step.done).length} />
      <ul className="audit">{task.steps.map(step => <li key={step.id}><label className="toggle"><input type="checkbox" checked={step.done} disabled={blocked || task.phase !== "active" || task.status === "completed"} onChange={() => void prepare("toggle", { step_id: step.id, done: !step.done })} />{step.title}</label></li>)}</ul>
      {task.status === "open" && <><div className="inline-form"><input aria-label="Nova etapa" value={title} maxLength={500} onChange={event => setTitle(event.target.value)} disabled={blocked || task.phase !== "active"} /><button disabled={blocked || !title.trim() || task.phase !== "active"} onClick={() => void prepare("add", { title: title.trim() })}>Adicionar etapa</button></div><div className="row-actions">{task.phase === "active" ? <button disabled={blocked} onClick={() => void prepare("pause")}>Pausar</button> : <button disabled={blocked} onClick={() => void prepare("resume")}>Retomar</button>}{task.phase !== "cancelled" && <button className="danger" disabled={blocked} onClick={() => void prepare("cancel")}>Cancelar tarefa</button>}</div></>}
    </>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar alteração</button><button disabled={busy} onClick={() => setProposal(null)}>Descartar proposta</button></div>}<p role="status">{notice}</p>
  </section>;
}
