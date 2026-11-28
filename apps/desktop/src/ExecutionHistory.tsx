import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Entry = {
  id: string; occurred_at: string; local_time: string; origin: string; origin_label: string;
  action: string; key: string; state: string; state_label: string; executed: boolean; message: string;
};
type Report = {
  window: { days: number; zone: string; total: number };
  counts: { confirmed: number; failed: number; uncertain: number; dispatched: number };
  entries: Entry[]; truncated: boolean; how: string;
};
type Undo = { entries: { label: string; minutes_left: number; origin: string }[]; ttl_minutes: number; depth: number };

const outcomes: [string, string][] = [["all", "Todos"], ["confirmed", "Confirmadas"], ["failed", "Não concluídas"], ["uncertain", "Incertas"], ["dispatched", "Iniciadas"]];
const origins: [string, string][] = [["all", "Todas"], ["conversation", "Conversa"], ["autonomy", "Sozinho (autonomia)"], ["panel", "Painéis"], ["automatic", "Automático"]];

export function ExecutionHistory() {
  const [days, setDays] = useState(7), [outcome, setOutcome] = useState("all"), [origin, setOrigin] = useState("all");
  const [skipped, setSkipped] = useState(false);
  const [report, setReport] = useState<Report | null>(null), [undo, setUndo] = useState<Undo | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function consult() {
    setBusy(true); setNotice("");
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const [next, list] = await Promise.all([
        invoke<Report>("execution_history", { days, zone, outcome, origin, skipped }),
        invoke<Undo>("undo_entries"),
      ]);
      if (mounted.current) { setReport(next); setUndo(list); }
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  return <details className="wide"><summary>Histórico de execução e desfazer</summary>
    <p>Uma lista única do que o Jarvis executou neste projeto, pela <strong>Conversa</strong>, pelos <strong>painéis</strong> e sozinho (lembretes, rotinas e serviços já autorizados). É lido <strong>só quando você pede</strong>, do registro local de recibos; o texto que você digitou não aparece. Nada aqui repete ou desfaz uma ação.</p>
    <div className="inline-form">
      <label>Dias do histórico<select value={days} disabled={busy} onChange={event => setDays(Number(event.target.value))}>{[1, 7, 30, 90].map(value => <option key={value} value={value}>{value === 1 ? "1 dia" : `${value} dias`}</option>)}</select></label>
      <label>Resultado<select value={outcome} disabled={busy} onChange={event => setOutcome(event.target.value)}>{outcomes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Origem<select value={origin} disabled={busy} onChange={event => setOrigin(event.target.value)}>{origins.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label><input type="checkbox" checked={skipped} disabled={busy} onChange={event => setSkipped(event.target.checked)} /> Incluir propostas descartadas ou não executadas</label>
      <button type="button" disabled={busy} onClick={() => void consult()}>Consultar histórico</button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {report && <div aria-live="polite">
      <p>{report.window.total} registro(s) nos últimos {report.window.days === 1 ? "1 dia" : `${report.window.days} dias`} (fuso {report.window.zone}): {report.counts.confirmed} confirmada(s), {report.counts.failed} não concluída(s), {report.counts.uncertain} incerta(s).{report.truncated && " Mostrando os 100 mais recentes."}</p>
      {report.counts.uncertain > 0 && <p role="note"><strong>Há ações incertas.</strong> O Jarvis não sabe se tiveram efeito e nunca as repete sozinho: confira antes de pedir de novo.</p>}
      {report.entries.length === 0 ? <p>Nada registrado com esses filtros.</p> : <div className="table-scroll"><table><caption>Execuções, da mais recente para a mais antiga</caption>
        <thead><tr><th scope="col">Quando</th><th scope="col">Origem</th><th scope="col">Ação</th><th scope="col">Resultado</th><th scope="col">Recibo</th></tr></thead>
        <tbody>{report.entries.map(item => <tr key={item.id} className={item.state === "uncertain" ? "metric-warning" : ""}><td>{item.local_time}</td><td>{item.origin_label}</td><th scope="row">{item.action}</th><td>{item.executed ? item.state_label : "não executada"}</td><td>{item.message}</td></tr>)}</tbody></table></div>}
      <p role="note"><small>{report.how}</small></p>
    </div>}
    {undo && <section aria-label="O que ainda dá para desfazer"><h4>O que ainda dá para desfazer</h4>
      {undo.entries.length === 0 ? <p>Nada a desfazer agora.</p> : <ol>{undo.entries.map((item, index) => <li key={`${index}-${item.label}`}>{item.label} <small>({item.origin === "panel" ? "pelo painel, " : ""}{item.minutes_left} min restantes)</small></li>)}</ol>}
      <p><small>Guarda as últimas {undo.depth} ações reversíveis desta sessão, por {undo.ttl_minutes} minutos cada (notas e tarefas também pelos painéis). Para desfazer, envie “desfazer” na Conversa: o Jarvis prepara uma proposta revisada da mais recente, que só acontece quando você confirma no cartão.</small></p>
    </section>}
  </details>;
}
