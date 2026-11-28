import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type State = { name: string; level: number; why: string; formula?: string };
type Cognition = {
  disclaimer: string;
  integration: { name: string; value: number; formula: string; how: string; not: string; parts: { capabilities: number; pairs_used_together: number; possible_pairs: number; density: number; balance: number; transitions: number } };
  operational_state: { name: string; value: string; how: string }[];
  reflections: { items: { rule: string; text: string }[]; note: string };
};
type Action = { label: string; key: string; attempts: number; confirmed: number; interval: [number, number]; verdict: string; how: string };
type Latency = { since: string; samples: number; note: string; actions: { label: string; key: string; count: number; mean_ms: number; p50_ms: number; p95_ms: number; max_ms: number; uncertain: number; failed: number }[] };
type Report = {
  latency?: Latency;
  cognition?: Cognition;
  window: { days: number; confirmed_events: number; zone: string };
  statement: string; reflection: string[]; how: string;
  functional_state: { states: State[]; dominant: string; tone_hint: string; note: string };
  self_knowledge: { actions: Action[]; limits: string[] };
};

export function SelfReport() {
  const [days, setDays] = useState(30), [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function ask() {
    setBusy(true); setNotice("");
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const next = await invoke<Report>("self_report", { days, zone });
      if (mounted.current) setReport(next);
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  return <details className="wide"><summary>Estado e autoconhecimento do Jarvis</summary>
    <p>O que o Jarvis consegue dizer sobre o próprio funcionamento, calculado <strong>só quando você pede</strong> a partir dos registros de ações deste projeto (nomes, estados e horários; nunca texto). <strong>Não é um sentimento nem consciência</strong>: é um indicador, com a conta mostrada. Nada é guardado e nada disto executa ou autoriza ações.</p>
    <div className="inline-form">
      <label>Período<select value={days} disabled={busy} onChange={event => setDays(Number(event.target.value))}>{[7, 14, 30, 60, 90].map(value => <option key={value} value={value}>{value} dias</option>)}</select></label>
      <button type="button" disabled={busy} onClick={() => void ask()}>Consultar</button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {report && <div aria-live="polite">
      <p><strong>{report.statement}</strong></p>
      <h4>Estado funcional: {report.functional_state.dominant}</h4>
      <p><small>{report.functional_state.note}</small></p>
      {report.functional_state.states.length === 0 ? <p>Nada em destaque nos últimos {report.window.days} dias.</p> : <ul>{report.functional_state.states.map(item => <li key={item.name}><label>{item.name} — {Math.round(item.level * 100)}%<meter min={0} max={1} value={item.level} aria-label={`${item.name} ${Math.round(item.level * 100)}%`} /></label><br /><small>{item.why}</small>{item.formula && <><br /><small>Como é calculado: {item.formula}</small></>}</li>)}</ul>}
      {report.functional_state.tone_hint && <p role="note"><strong>Dica de tom sugerida:</strong> {report.functional_state.tone_hint} <small>(é só um texto; entra numa mensagem apenas se você inserir a identidade na conversa com IA e revisar o envio)</small></p>}
      <h4>Autoconhecimento: o quanto cada ação tem dado certo</h4>
      {report.self_knowledge.actions.length === 0 ? <p>Ainda não há ações confirmadas neste período.</p> : <div className="table-scroll"><table><thead><tr><th scope="col">Ação</th><th scope="col">Tentativas</th><th scope="col">Confirmadas</th><th scope="col">Veredito</th><th scope="col">Como foi calculado</th></tr></thead>
        <tbody>{report.self_knowledge.actions.map(item => <tr key={item.key}><th scope="row">{item.label}</th><td>{item.attempts}</td><td>{item.confirmed}</td><td>{item.verdict}</td><td>{item.how}</td></tr>)}</tbody></table></div>}
      <h4>O que eu não faço ou não sei</h4>
      <ul>{report.self_knowledge.limits.map(item => <li key={item}>{item}</li>)}</ul>
      {report.latency && <><h4>Tempo de execução das ações</h4>
        {report.latency.actions.length === 0 ? <p>Nenhuma ação foi executada desde que o Jarvis abriu.</p> : <div className="table-scroll"><table><thead><tr><th scope="col">Ação</th><th scope="col">Execuções</th><th scope="col">Média</th><th scope="col">Mediana</th><th scope="col">p95</th><th scope="col">Máximo</th><th scope="col">Incertas</th><th scope="col">Falhas</th></tr></thead>
          <tbody>{report.latency.actions.map(item => <tr key={item.key}><th scope="row">{item.label}</th><td>{item.count}</td><td>{item.mean_ms} ms</td><td>{item.p50_ms} ms</td><td>{item.p95_ms} ms</td><td>{item.max_ms} ms</td><td>{item.uncertain}</td><td>{item.failed}</td></tr>)}</tbody></table></div>}
        <p role="note"><small>{report.latency.note}</small></p></>}
      {report.cognition && <section aria-label="Indicadores de cognição (heurística de uso)">
        <h4>Indicadores de cognição (heurística de uso)</h4>
        <p role="note"><strong>{report.cognition.disclaimer}</strong></p>
        <p><label>{report.cognition.integration.name}: <strong>{report.cognition.integration.value}</strong> de 100<meter min={0} max={100} value={report.cognition.integration.value} aria-label={`${report.cognition.integration.name} ${report.cognition.integration.value} de 100`} /></label></p>
        <p><small>Conta: {report.cognition.integration.how}</small></p>
        <p><small>Fórmula: {report.cognition.integration.formula} {report.cognition.integration.not}</small></p>
        <div className="table-scroll"><table><caption>Estado operacional</caption><thead><tr><th scope="col">Indicador</th><th scope="col">Valor</th><th scope="col">De onde vem</th></tr></thead>
          <tbody>{report.cognition.operational_state.map(item => <tr key={item.name}><th scope="row">{item.name}</th><td>{item.value}</td><td>{item.how}</td></tr>)}</tbody></table></div>
        <h5>Reflexões por regra</h5>
        {report.cognition.reflections.items.length === 0 ? <p>Nenhuma regra se aplica neste período.</p> : <ul>{report.cognition.reflections.items.map(item => <li key={item.rule}>{item.text} <small>(regra: {item.rule})</small></li>)}</ul>}
        <p><small>{report.cognition.reflections.note}</small></p>
      </section>}
      <h4>Reflexão</h4>
      {report.reflection.map(item => <p key={item}>{item}</p>)}
      <p role="note"><small>{report.how}</small></p>
    </div>}
  </details>;
}
