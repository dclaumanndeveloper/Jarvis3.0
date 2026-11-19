import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Item = { title: string; detail: string; suggestion: string };
type Top = { label: string; key: string; count: number; confirmed: number; dispatched: number; failed: number; uncertain: number };
type Report = {
  window: { days: number; confirmed_events: number; zone: string };
  top: Top[]; enough_data: boolean; how: string;
  insights: { routines: Item[]; sequences: Item[]; friction: Item[]; abandoned: Item[] };
};

const groups: [keyof Report["insights"], string][] = [
  ["routines", "Hábitos"], ["sequences", "Sequências"], ["friction", "Onde deu problema"], ["abandoned", "Revisões que você não confirma"],
];

export function UsageInsights() {
  const [days, setDays] = useState(30), [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function calculate() {
    setBusy(true); setNotice("");
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const next = await invoke<Report>("usage_insights", { days, zone });
      if (mounted.current) setReport(next);
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  const found = report ? groups.reduce((sum, [name]) => sum + report.insights[name].length, 0) : 0;
  return <details className="wide"><summary>Padrões do seu histórico</summary>
    <p>Conta o que você confirmou neste projeto e mostra hábitos, sequências e onde algo deu problema. É calculado <strong>só quando você pede</strong>, a partir de nomes de ação, estado e horário: nada do texto das suas notas, tarefas ou conversas, nenhum modelo, nada guardado. As sugestões <strong>não executam nem autorizam nada</strong>.</p>
    <div className="inline-form">
      <label>Período<select value={days} disabled={busy} onChange={event => setDays(Number(event.target.value))}>{[7, 14, 30, 60, 90].map(value => <option key={value} value={value}>{value} dias</option>)}</select></label>
      <button type="button" disabled={busy} onClick={() => void calculate()}>Calcular padrões</button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {report && <div aria-live="polite">
      <p>{report.window.confirmed_events} ação(ões) confirmada(s) nos últimos {report.window.days} dias (fuso {report.window.zone}).{!report.enough_data && " Ainda há pouco histórico para achar padrões: eles aparecem depois de ao menos três repetições."}</p>
      {report.top.length > 0 && <div className="table-scroll"><table><caption>O que você mais confirmou</caption><thead><tr><th scope="col">Ação</th><th scope="col">Vezes</th><th scope="col">Confirmadas</th><th scope="col">Entregues</th><th scope="col">Falhas</th><th scope="col">Incertas</th></tr></thead>
        <tbody>{report.top.map(item => <tr key={item.key}><th scope="row">{item.label}</th><td>{item.count}</td><td>{item.confirmed}</td><td>{item.dispatched}</td><td>{item.failed}</td><td>{item.uncertain}</td></tr>)}</tbody></table></div>}
      {report.enough_data && found === 0 && <p role="note">Nenhum padrão repetido o bastante (três vezes) foi encontrado neste período.</p>}
      {groups.map(([name, title]) => report.insights[name].length > 0 && <section key={name} aria-label={title}><h4>{title}</h4>
        <ul>{report.insights[name].map(item => <li key={item.title}><strong>{item.title}</strong><br />{item.detail}<br /><small>{item.suggestion}</small></li>)}</ul></section>)}
      <p role="note"><small>{report.how}</small></p>
    </div>}
  </details>;
}
