import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Workout = { started_at: string; activity: string; source: string; duration_minutes: number; distance_km: number | null; heart_rate_max_bpm: number | null; calories_kcal: number | null; stress_score: number | null; recovery_percent: number | null };
type History = { total: number; offset: number; sessions: Workout[] };
type Preview = { path: string; source: string; fingerprint: string; added: number; duplicates: number; total: number };
export function Workouts() {
  const [path, setPath] = useState("");
  const [source, setSource] = useState("");
  const [history, setHistory] = useState<History | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef(false);
  async function refresh(offset = 0) {
    try { const next = await invoke<History>("workouts", { action: "read", parameters: { offset } }); if (active.current) setHistory(next); }
    catch { if (active.current) setNotice("Não foi possível ler o histórico de treinos."); }
  }
  useEffect(() => { active.current = true; void refresh(); return () => { active.current = false; }; }, []);
  async function prepare(action: "preview" | "propose") {
    if (busy || proposal) return;
    setBusy(true);
    try {
      if (action === "preview") { const next = await invoke<Preview>("workouts", { action, parameters: { path, source } }); if (active.current) setPreview(next); }
      else if (preview) { const next = await invoke<NoteProposal>("workouts", { action, parameters: preview }); if (active.current) setProposal(next); }
    } catch (error) { if (active.current) { setPreview(null); setNotice(String(error)); } }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setNotice(receipt.message); setProposal(null); setPreview(null); await refresh(); } }
    catch { if (active.current) { setProposal(null); setNotice("Não confirmado. Confira o histórico antes de repetir a importação."); } }
    finally { if (active.current) setBusy(false); }
  }
  const blocked = busy || !!proposal;
  return <div className="view-grid"><section><h2>Importar treinos JSON/CSV</h2><p>Dados de saúde locais e privados. Não há diagnóstico, recomendação médica, IA ou envio externo. O ZIP de backup do projeto incluirá este histórico sem criptografia.</p><label>Caminho absoluto do arquivo local<input value={path} maxLength={4000} disabled={blocked} placeholder="C:\\exportacoes\\treinos.csv" onChange={event => { setPath(event.target.value); setPreview(null); }} /></label><label>Fonte padrão (opcional)<input value={source} maxLength={80} disabled={blocked} onChange={event => { setSource(event.target.value); setPreview(null); }} /></label><p>Até 2 MiB e 1.000 sessões; início com fuso, atividade e duração obrigatórios. JSON e CSV com aliases em português do Jarvis 2.0. Use o painel Apple Saúde acima para XML/ZIP.</p><button disabled={blocked || !path.trim()} onClick={() => void prepare("preview")}>Ver prévia sem importar</button>
    {preview && <div className="proposal"><p>Novos: {preview.added} · Repetidos: {preview.duplicates} · Total após importar: {preview.total}</p><p>O conteúdo será conferido novamente antes de gravar. Conflitos não substituem registros existentes.</p><button disabled={blocked} onClick={() => void prepare("propose")}>Revisar importação</button></div>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar importação local</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar</button></div>}<p role="status">{notice}</p>
  </section><section><h2>Histórico do projeto</h2><button disabled={blocked} onClick={() => void refresh()}>Atualizar</button>{history && <><p>{history.total} sessões · página {Math.floor(history.offset / 50) + 1}</p><ul className="audit">{history.sessions.map((item, index) => <li key={`${item.started_at}-${index}`}><strong>{item.activity} · {item.duration_minutes.toLocaleString()} min</strong><span>{new Date(item.started_at).toLocaleString()} · Fonte: {item.source}</span><span>Distância: {item.distance_km ?? "Não informada"} km · Energia: {item.calories_kcal ?? "Não informada"} kcal</span><span>FC máxima: {item.heart_rate_max_bpm ?? "Não informada"} bpm · Estresse informado: {item.stress_score ?? "Não informado"} · Recuperação informada: {item.recovery_percent ?? "Não informada"}%</span></li>)}</ul><div className="row-actions"><button disabled={blocked || history.offset === 0} onClick={() => void refresh(Math.max(0, history.offset - 50))}>Anterior</button><button disabled={blocked || history.offset + 50 >= history.total} onClick={() => void refresh(history.offset + 50)}>Próxima</button></div></>}
  </section></div>;
}
