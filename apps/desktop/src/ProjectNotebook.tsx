import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { TaskItem, NoteProposal, confirmNote } from "./core";

type Notebook = { objective: string; description: string; stopping_point: string; next_step: string; decisions: { text: string; recorded_at: string }[] };
const labels = { objective: "Objetivo", description: "Descrição", stopping_point: "Onde parei", next_step: "Próximo passo" };
export function ProjectNotebook({ tasks }: { tasks: TaskItem[] }) {
  const [data, setData] = useState<Notebook | null>(null);
  const [decision, setDecision] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    invoke<Notebook>("project_notebook").then(value => { if (active) setData(value); }).catch(() => { if (active) setNotice("Não foi possível abrir o caderno do projeto."); });
    return () => { active = false; };
  }, []);
  async function prepare(action: "update" | "decision") {
    if (!data || busy) return;
    setBusy(true);
    try { setProposal(await invoke<NoteProposal>("propose_project_notebook", { parameters: action === "update" ? { action, objective: data.objective, description: data.description, stopping_point: data.stopping_point, next_step: data.next_step } : { action, text: decision } })); }
    catch { setNotice("Não foi possível preparar a alteração."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); setNotice(receipt.message); setProposal(null); if (receipt.state === "confirmed") { setData(await invoke<Notebook>("project_notebook")); setDecision(""); } }
    catch { setProposal(null); setNotice("A confirmação falhou ou expirou."); }
    finally { setBusy(false); }
  }
  const blocked = busy || proposal !== null;
  return <section><h2>Caderno do projeto</h2><p>Objetivos, decisões e ponto de retomada ficam neste projeto. Estes campos não são enviados automaticamente à IA.</p>
    <p>{tasks.filter(task => task.status === "completed").length}/{tasks.length} tarefas concluídas · {tasks.filter(task => task.status === "open" && task.phase === "active").length} pendentes ativas</p>
    {data && <><div className="view-grid">{(Object.keys(labels) as (keyof typeof labels)[]).map(key => <label key={key}>{labels[key]}<textarea maxLength={4000} value={data[key]} disabled={blocked} onChange={event => setData({ ...data, [key]: event.target.value })} /></label>)}</div>
    <button disabled={blocked} onClick={() => void prepare("update")}>Revisar informações</button>
    <h3>Decisões registradas</h3><ul className="audit">{data.decisions.map((item, index) => <li key={index}><span>{item.text}</span><small>{new Date(item.recorded_at).toLocaleString()}</small></li>)}</ul>
    <label>Nova decisão<textarea maxLength={4000} value={decision} disabled={blocked} onChange={event => setDecision(event.target.value)} /></label><button disabled={blocked || !decision.trim()} onClick={() => void prepare("decision")}>Revisar decisão</button>
    {proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira os campos acima antes de confirmar.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar</button></div>}</>}
    <p role="status">{notice}</p>
  </section>;
}
