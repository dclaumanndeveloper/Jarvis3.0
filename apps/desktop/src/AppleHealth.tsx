import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Status = { state: string; busy: boolean; message: string; processed: number; parser_available: boolean; preview_id: string | null; preview: { counts: Record<string, number>; total: number; duplicates: number; already_present: number; conflicts: number } | null; result?: string };
type Row = { id: string; kind: string; type: string; start: string; attributes: Record<string, string>; normalized: Record<string, unknown> };
type History = { counts: Record<string, number>; conflicts: number; rows: Row[]; offset: number };
const topics = ["Treinos", "Sono", "Passos", "Frequência cardíaca", "Peso", "Água registrada", "Energia ativa"];
export function AppleHealth() {
  const [status, setStatus] = useState<Status | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [path, setPath] = useState("");
  const [filter, setFilter] = useState("");
  const [conflicts, setConflicts] = useState(false);
  const [detail, setDetail] = useState<string | null>(null);
  const [topic, setTopic] = useState("Treinos");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const active = useRef(false);
  const reading = useRef(false);
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await invoke<Status>("apple_health", { action: "status" }); if (active.current) { setStatus(next); setError(""); } }
    catch { if (active.current) setError("Não foi possível consultar o trabalho. Confira o core e atualize; não repita a importação sem conferir o histórico."); }
    finally { reading.current = false; }
  }
  useEffect(() => {
    active.current = true;
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => { active.current = false; clearInterval(timer); };
  }, []);
  async function request(action: string, parameters: Record<string, unknown> = {}) {
    if (busy) return;
    setBusy(true);
    try {
      if (action === "propose") {
        const next = await invoke<NoteProposal>("apple_health", { action, parameters });
        if (active.current) setProposal(next);
      } else if (action === "history") {
        const next = await invoke<History>("apple_health", { action, parameters });
        if (active.current) { setHistory(next); setDetail(null); }
      } else if (action === "detail") {
        const next = await invoke("apple_health", { action, parameters });
        if (active.current) setDetail(JSON.stringify(next, null, 2));
      } else {
        await invoke("apple_health", { action, parameters });
        if (active.current) { setHistory(null); setDetail(null); await refresh(); }
      }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setProposal(null); setNotice(receipt.message); setHistory(null); setDetail(null); await refresh(); } }
    catch { if (active.current) { setProposal(null); setNotice("Não confirmado. Confira o estado e o histórico antes de tentar novamente."); } }
    finally { if (active.current) setBusy(false); }
  }
  function queryPeriod() {
    if (!start || !end) return;
    // Date inputs represent local calendar days, not guessed UTC days.
    const begin = new Date(`${start}T00:00:00`);
    const finish = new Date(`${end}T00:00:00`);
    finish.setDate(finish.getDate() + 1);
    void request("query", { topic, start: begin.toISOString(), end: finish.toISOString() });
  }
  const blocked = busy || !!proposal || !!error;
  const working = status?.busy ?? false;
  const canAct = !!status && !blocked && !working;
  const readPage = (offset: number) => void request("history", { offset, filter, conflicts });
  return <section className="wide"><h2>Apple Saúde — XML/ZIP local</h2><p>Prévia e histórico por projeto, sem IA, rede ou diagnóstico médico. Fontes e variantes conflitantes são preservadas. Banco e backup contêm dados de saúde sem criptografia.</p>
    <button disabled={busy} onClick={() => void refresh()}>Atualizar estado</button>{error && <p role="alert">{error}</p>}
    {status && !error && <><p role="status">{status.message} · Elementos/itens processados: {status.processed}</p>
      {!status.parser_available && <div className="proposal"><p>Parser seguro opcional ausente. Instalar baixa defusedxml 0.7.1 do PyPI no Python do aplicativo; requer internet, mas não envia medições.</p><button disabled={!canAct} onClick={() => void request("propose", { action: "install_parser" })}>Revisar instalação do parser</button></div>}
      <label>Caminho absoluto do export.xml ou ZIP Apple Saúde<input value={path} maxLength={4000} disabled={blocked || working || !!status.preview} placeholder="C:\\exportacoes\\apple_health_export.zip" onChange={event => setPath(event.target.value)} /></label><button disabled={!canAct || !status.parser_available || !path.trim() || !!status.preview} onClick={() => void request("preview", { path })}>Preparar prévia local</button>
      {(working || status.preview) && <button disabled={busy || !!proposal} onClick={() => void request("cancel")}>{working ? "Cancelar após o próximo lote seguro" : "Descartar prévia"}</button>}
      {status.preview && <div className="proposal"><p>{Object.entries(status.preview.counts).map(([kind, count]) => `${kind}: ${count}`).join(" · ")}</p><p>Únicos: {status.preview.total} · Repetições internas: {status.preview.duplicates} · Já presentes: {status.preview.already_present} · Grupos conflitantes: {status.preview.conflicts}</p><p>Não há escolha automática de variantes. O estágio validado é o conteúdo que será importado, mesmo se o arquivo original mudar depois.</p><button disabled={!canAct} onClick={() => void request("propose", { action: "import_preview", preview_id: status.preview_id })}>Revisar gravação da prévia</button></div>}
      <details><summary>Limites e cancelamento</summary><p>Até 1 GB descompactado, 10.000 entradas ZIP e cinco milhões de elementos XML. Entidades e referências externas são proibidas. Cancelar a gravação antes do commit desfaz a transação. Após concluir, cancelar não desfaz dados. Fechamento abrupto pode deixar estágio temporário no sistema; o histórico é transacional. Sair deste painel não cancela o trabalho: volte aqui para acompanhar/cancelar.</p></details>
      <h3>Histórico importado</h3><label>Filtrar métrica/atividade<input value={filter} maxLength={120} disabled={blocked || working} onChange={event => { setFilter(event.target.value); setHistory(null); }} placeholder="HeartRate, BodyMass, SleepAnalysis…" /></label><label className="toggle"><input type="checkbox" checked={conflicts} disabled={blocked || working} onChange={event => { setConflicts(event.target.checked); setHistory(null); }} />Somente variantes de treinos conflitantes</label><button disabled={!canAct} onClick={() => readPage(0)}>Consultar histórico</button>
      {history && <><p>{Object.entries(history.counts).map(([kind, count]) => `${kind}: ${count}`).join(" · ") || "Histórico vazio"} · Conflitos: {history.conflicts}</p><ul className="audit">{history.rows.map(row => <li key={row.id}><strong>{row.kind} · {row.type}</strong><span>{row.start} · Fonte: {row.attributes.sourceName || "Não informada"}</span><span>Valor/unidade originais: {row.attributes.value ?? "Não informado"} {row.attributes.unit || ""}</span><button disabled={!canAct} onClick={() => void request("detail", { id: row.id })}>Ver atributos e metadados originais</button></li>)}</ul><div className="row-actions"><button disabled={!canAct || history.offset === 0} onClick={() => readPage(Math.max(0, history.offset - 50))}>Anterior</button><button disabled={!canAct || history.rows.length < 50} onClick={() => readPage(history.offset + 50)}>Próxima</button></div></>}
      {detail && <details open><summary>Atributos originais do registro</summary><pre className="note-content">{detail}</pre><button onClick={() => setDetail(null)}>Fechar detalhes</button></details>}
      <h3>Consulta por período e fonte</h3><p>Sem somar dispositivos ou estimar dados ausentes; períodos de até 366 dias.</p><div className="inline-form"><label>Métrica<select value={topic} disabled={blocked || working} onChange={event => setTopic(event.target.value)}>{topics.map(value => <option key={value}>{value}</option>)}</select></label><label>De<input type="date" value={start} disabled={blocked || working} onChange={event => setStart(event.target.value)} /></label><label>Até (inclusive)<input type="date" value={end} disabled={blocked || working} onChange={event => setEnd(event.target.value)} /></label><button disabled={!canAct || !start || !end || end < start} onClick={queryPeriod}>Consultar período local</button></div>
      {status.result && <pre className="note-content">{status.result}</pre>}
    </>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar proposta</button></div>}<p role="status">{notice}</p>
  </section>;
}
