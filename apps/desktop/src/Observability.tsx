import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Summary = { count: number; mean_ms: number; p50_ms: number; p95_ms: number; max_ms: number };
type Stage = Summary & { stage: string; label: string };
type Path = Summary & { path: string; label: string };
type Breaker = {
  name: string; label: string; enforced: boolean; state: "closed" | "open" | "half_open";
  consecutive_failures: number; threshold: number; cooldown_s: number; retry_in_s: number;
  successes: number; failures: number; opens: number; skipped: number;
};
type Event = { at: string; level: "info" | "warning" | "error"; source: string; code: string };
type Report = {
  stages: { turns: number; stages: Stage[]; paths: Path[]; slowest_stage: string | null; how: string };
  breakers: { breakers: Breaker[]; open: number; how: string };
  events: {
    total: number; kept: number; dropped: number; last_hour: number; severity: "ok" | "watch" | "attention";
    levels: { info: number; warning: number; error: number }; top_codes: { code: string; count: number }[]; recent: Event[]; how: string;
  };
  note: string;
};

const states = { closed: "Fechado", open: "Aberto", half_open: "Meio-aberto (uma tentativa)" };
const levels = { info: "Informação", warning: "Aviso", error: "Erro" };
const severities = { ok: "Sem erros nem avisos", watch: "Há avisos", attention: "Há erros" };

export function Observability() {
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function consult() {
    setBusy(true); setNotice("");
    try {
      const next = await invoke<Report>("observability");
      if (mounted.current) setReport(next);
    } catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  return <details className="wide"><summary>Observabilidade do Jarvis</summary>
    <p>Quanto tempo cada etapa de um turno leva, o estado dos <strong>disjuntores</strong> e o registro próprio do Jarvis. É calculado <strong>só quando você consulta</strong>, a partir de durações e contagens guardadas na memória desta sessão; nada do que você digitou aparece, nada é gravado em disco e nada é repetido.</p>
    <button type="button" disabled={busy} onClick={() => void consult()}>Consultar observabilidade</button>
    {notice && <p role="status">{notice}</p>}
    {report && <div aria-live="polite">
      <h4>Latência por etapa do turno</h4>
      {report.stages.turns === 0 ? <p>Nenhum turno medido ainda.</p> : <>
        <p>{report.stages.turns} turno(s) medido(s).{report.stages.slowest_stage && ` Etapa mais lenta (p95): ${report.stages.stages.find(item => item.stage === report.stages.slowest_stage)?.label}.`}</p>
        <div className="table-scroll"><table><caption>Duração por etapa, em milissegundos</caption>
          <thead><tr><th scope="col">Etapa</th><th scope="col">Vezes</th><th scope="col">p50</th><th scope="col">p95</th><th scope="col">Máximo</th></tr></thead>
          <tbody>{report.stages.stages.map(item => <tr key={item.stage}><th scope="row">{item.label}</th><td>{item.count}</td><td>{item.p50_ms}</td><td>{item.p95_ms}</td><td>{item.max_ms}</td></tr>)}</tbody></table></div>
        <div className="table-scroll"><table><caption>Turno inteiro por caminho, em milissegundos</caption>
          <thead><tr><th scope="col">Caminho</th><th scope="col">Turnos</th><th scope="col">p50</th><th scope="col">p95</th></tr></thead>
          <tbody>{report.stages.paths.map(item => <tr key={item.path}><th scope="row">{item.label}</th><td>{item.count}</td><td>{item.p50_ms}</td><td>{item.p95_ms}</td></tr>)}</tbody></table></div>
      </>}
      <p role="note"><small>{report.stages.how}</small></p>
      <h4>Disjuntores</h4>
      {report.breakers.breakers.length === 0 ? <p>Nenhum disjuntor acompanhado ainda.</p> : <div className="table-scroll"><table><caption>Estado dos disjuntores</caption>
        <thead><tr><th scope="col">Disjuntor</th><th scope="col">Modo</th><th scope="col">Estado</th><th scope="col">Falhas seguidas</th><th scope="col">Chamadas puladas</th></tr></thead>
        <tbody>{report.breakers.breakers.map(item => <tr key={item.name} className={item.state === "open" ? "metric-warning" : ""}><th scope="row">{item.label}</th><td>{item.enforced ? "Aplicado" : "Só observação"}</td><td>{states[item.state]}{item.state === "open" && item.enforced ? ` · nova tentativa em ${item.retry_in_s} s` : ""}</td><td>{item.consecutive_failures} de {item.threshold}</td><td>{item.skipped}</td></tr>)}</tbody></table></div>}
      <p role="note"><small>{report.breakers.how}</small></p>
      <h4>Registro próprio</h4>
      <p>{severities[report.events.severity]}: {report.events.levels.error} erro(s), {report.events.levels.warning} aviso(s) e {report.events.levels.info} informação(ões); {report.events.last_hour} evento(s) na última hora.{report.events.dropped > 0 && ` ${report.events.dropped} evento(s) mais antigo(s) já saíram do registro.`}</p>
      {report.events.top_codes.length > 0 && <ul className="compact-list">{report.events.top_codes.map(item => <li key={item.code}><code>{item.code}</code> <small>{item.count}×</small></li>)}</ul>}
      {report.events.recent.length > 0 && <details><summary>Eventos recentes</summary><ol>{report.events.recent.map((item, index) => <li key={`${index}-${item.at}`}>{new Date(item.at).toLocaleTimeString()} · {levels[item.level]} · <code>{item.source}.{item.code}</code></li>)}</ol></details>}
      <p role="note"><small>{report.events.how}</small></p>
      <p><small>{report.note}</small></p>
    </div>}
  </details>;
}
