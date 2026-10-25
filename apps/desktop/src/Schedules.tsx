import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listRoutines, RoutineItem, NoteProposal, confirmRoutineCreation, confirmRoutineTask } from "./core";

type Schedule = { id: string; next_date: string; enabled: boolean; state: "ready" | "overdue" | "paused" | "failed"; failure?: string };
export function Schedules() {
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [selected, setSelected] = useState("");
  const [date, setDate] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [recovering, setRecovering] = useState(false);
  async function refresh() {
    setRoutines(await listRoutines());
    setSchedules((await invoke<{ schedules: Schedule[] }>("list_schedules")).schedules);
  }
  useEffect(() => {
    let stopped = false;
    let pending = false;
    async function poll() {
      if (pending) return;
      pending = true;
      try {
        const [items, response] = await Promise.all([listRoutines(), invoke<{ schedules: Schedule[] }>("list_schedules")]);
        if (!stopped) { setRoutines(items); setSchedules(response.schedules); }
      } catch { if (!stopped) setNotice("Agendamentos indisponíveis."); }
      finally { pending = false; }
    }
    void poll();
    const timer = setInterval(() => void poll(), 5000);
    return () => { stopped = true; clearInterval(timer); };
  }, []);
  async function recover(schedule: Schedule) {
    setBusy(true);
    setProposal(null);
    try {
      setProposal(await invoke<NoteProposal>("propose_routine_task", { routineId: schedule.id, dueDate: schedule.next_date }));
      setRecovering(true);
    } catch { setNotice("Não foi possível preparar a recuperação."); }
    finally { setBusy(false); }
  }
  async function prepare() {
    setBusy(true);
    setRecovering(false);
    try { setProposal(await invoke<NoteProposal>("propose_schedule", { routineId: selected, startDate: date, enabled })); }
    catch { setNotice("Não foi possível preparar o agendamento."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    try { const receipt = await (recovering ? confirmRoutineTask : confirmRoutineCreation)(proposal.approval_id); setNotice(receipt.message); setProposal(null); await refresh(); }
    catch { setProposal(null); setNotice("Confirmação falhou ou expirou."); }
    finally { setBusy(false); }
  }
  return <section><h2>Agendamento de rotinas</h2><p>Autorize a geração de tarefas locais enquanto este projeto estiver aberto. Datas perdidas aguardam revisão: escolha uma nova data para retomá-las.</p>
    <label>Rotina<select value={selected} onChange={e => { setSelected(e.target.value); setProposal(null); }}><option value="">Selecione</option>{routines.map(r => <option key={r.id} value={r.id}>{r.title}</option>)}</select></label>
    <label>Data inicial ou de retomada<input type="date" value={date} onChange={e => { setDate(e.target.value); setProposal(null); }} /></label>
    <label className="toggle"><input type="checkbox" checked={enabled} onChange={e => { setEnabled(e.target.checked); setProposal(null); }} />Autorizar geração automática (desmarque para pausar)</label>
    <button disabled={busy || !selected || !date} onClick={() => void prepare()}>Revisar agendamento</button>
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button onClick={() => setProposal(null)}>Cancelar</button></div>}
    <p role="status">{notice}</p><ul className="audit">{schedules.map(s => <li key={s.id}><strong>{routines.find(r => r.id === s.id)?.title}</strong><span>{{ ready: "Pronta", overdue: "Atrasada — revisão necessária", paused: "Pausada", failed: "Falhou — revisão necessária" }[s.state]} · próxima data: {s.next_date || "Inválida"}</span>{s.failure && <p>{s.failure}</p>}{s.state === "overdue" && <button disabled={busy || proposal !== null} onClick={() => void recover(s)}>Revisar recuperação desta ocorrência</button>}</li>)}</ul>
  </section>;
}
