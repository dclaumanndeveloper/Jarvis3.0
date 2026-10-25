import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listRoutines, RoutineItem, NoteProposal, confirmRoutineCreation } from "./core";

type Schedule = { id: string; next_date: string; enabled: boolean };
export function Schedules() {
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [selected, setSelected] = useState("");
  const [date, setDate] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() {
    setRoutines(await listRoutines());
    setSchedules((await invoke<{ schedules: Schedule[] }>("list_schedules")).schedules);
  }
  useEffect(() => { void refresh().catch(() => setNotice("Agendamentos indisponíveis.")); }, []);
  async function prepare() {
    setBusy(true);
    try { setProposal(await invoke<NoteProposal>("propose_schedule", { routineId: selected, startDate: date, enabled })); }
    catch { setNotice("Não foi possível preparar o agendamento."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    try { const receipt = await confirmRoutineCreation(proposal.approval_id); setNotice(receipt.message); setProposal(null); await refresh(); }
    catch { setProposal(null); setNotice("Confirmação falhou ou expirou."); }
    finally { setBusy(false); }
  }
  return <section><h2>Agendamento de rotinas</h2><p>Autorize a geração de tarefas locais enquanto este projeto estiver aberto. Datas perdidas aguardam revisão: escolha uma nova data para retomá-las.</p>
    <label>Rotina<select value={selected} onChange={e => { setSelected(e.target.value); setProposal(null); }}><option value="">Selecione</option>{routines.map(r => <option key={r.id} value={r.id}>{r.title}</option>)}</select></label>
    <label>Data inicial ou de retomada<input type="date" value={date} onChange={e => { setDate(e.target.value); setProposal(null); }} /></label>
    <label className="toggle"><input type="checkbox" checked={enabled} onChange={e => { setEnabled(e.target.checked); setProposal(null); }} />Autorizar geração automática (desmarque para pausar)</label>
    <button disabled={busy || !selected || !date} onClick={() => void prepare()}>Revisar agendamento</button>
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button onClick={() => setProposal(null)}>Cancelar</button></div>}
    <p role="status">{notice}</p><ul>{schedules.map(s => <li key={s.id}>{routines.find(r => r.id === s.id)?.title}: {s.enabled ? "Autorizada" : "Pausada"} · próxima data: {s.next_date}</li>)}</ul>
  </section>;
}
