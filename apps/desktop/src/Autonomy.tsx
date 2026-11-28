import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { AutonomyStatus, RateLimitStatus, STATE_LABELS, headline, localTime, parseCap, settingsChange, warnings } from "./autonomyView";

// Autonomia por nível (docs/AUTONOMY.md). A política mora no core; aqui só se lê, para ou muda a configuração.
const CHANGED = "jarvis-autonomy-changed";
const announce = (status: AutonomyStatus) => window.dispatchEvent(new CustomEvent<AutonomyStatus>(CHANGED, { detail: status }));
const load = () => invoke<AutonomyStatus>("autonomy", { action: "status" });
const stopNow = () => invoke<AutonomyStatus>("autonomy", { action: "stop" });

function useAutonomy() {
  const [status, setStatus] = useState<AutonomyStatus | null>(null), [error, setError] = useState("");
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    const refresh = () => { load().then(next => { if (mounted.current) { setStatus(next); setError(""); } }).catch(failure => { if (mounted.current) setError(String(failure)); }); };
    const changed = (event: Event) => { if (mounted.current) setStatus((event as CustomEvent<AutonomyStatus>).detail); };
    refresh();
    window.addEventListener(CHANGED, changed);
    window.addEventListener("focus", refresh);
    return () => { mounted.current = false; window.removeEventListener(CHANGED, changed); window.removeEventListener("focus", refresh); };
  }, []);
  return { status, error, setStatus, setError, mounted };
}

/** Botão Parar sempre visível no topo: desliga a autonomia na hora, sem pergunta. */
export function AutonomyStop() {
  const { status, error, setError, mounted } = useAutonomy();
  const [busy, setBusy] = useState(false);
  async function stop() {
    setBusy(true);
    try { announce(await stopNow()); } catch (failure) { if (mounted.current) setError(`Não consegui parar: ${String(failure)}`); }
    finally { if (mounted.current) setBusy(false); }
  }
  if (error && !status) return <span className="autonomy-badge" role="status" title={error}>Autonomia indisponível</span>;
  if (!status) return null;
  if (!status.enabled) return <span className="autonomy-badge" role="status">Autonomia parada</span>;
  return <button type="button" className="danger small" disabled={busy} onClick={() => void stop()} title={error || "Desliga a autonomia na hora; tudo volta a pedir confirmação."}>■ Parar autonomia</button>;
}

/** Painel em Sistema: grupos do nível 2, tetos por hora, o que sempre confirma e o registro. */
export function Autonomy() {
  const { status, error, setStatus, setError, mounted } = useAutonomy();
  const [busy, setBusy] = useState(false), [caps, setCaps] = useState<Record<string, string>>({});
  const [rateLimits, setRateLimits] = useState<RateLimitStatus | null>(null);
  const [perMinute, setPerMinute] = useState("10"), [perHour, setPerHour] = useState("30");
  useEffect(() => { if (status) setCaps(Object.fromEntries(status.groups.map(group => [group.id, String(group.cap_per_hour)]))); }, [status]);
  useEffect(() => {
    invoke<RateLimitStatus>("autonomy", { action: "rate_limits" })
      .then(next => {
        if (!mounted.current) return;
        setRateLimits(next);
        setPerMinute(String(next.defaults.per_minute));
        setPerHour(String(next.defaults.per_hour));
      })
      .catch(() => {});
  }, [status, mounted]);

  async function saveRateLimits() {
    if (!rateLimits) return;
    const pm = parseCap(perMinute, rateLimits.ranges.per_minute);
    const ph = parseCap(perHour, rateLimits.ranges.per_hour);
    if (pm === null || ph === null || ph < pm) {
      setError(`Limites de taxa inválidos: use ${rateLimits.ranges.per_minute[0]}–${rateLimits.ranges.per_minute[1]}/min e ${rateLimits.ranges.per_hour[0]}–${rateLimits.ranges.per_hour[1]}/h (hora >= minuto).`);
      return;
    }
    setBusy(true); setError("");
    try {
      const next = await invoke<RateLimitStatus>("autonomy", {
        action: "rate_limits_settings",
        settings: { defaults: { per_minute: pm, per_hour: ph } },
      });
      if (mounted.current) {
        setRateLimits(next);
        setPerMinute(String(next.defaults.per_minute));
        setPerHour(String(next.defaults.per_hour));
      }
    } catch (failure) { if (mounted.current) setError(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  async function run(action: () => Promise<AutonomyStatus>) {
    setBusy(true); setError("");
    try { const next = await action(); if (mounted.current) setStatus(next); announce(next); }
    catch (failure) { if (mounted.current) setError(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }
  const save = (settings: object) => run(() => invoke<AutonomyStatus>("autonomy", { action: "settings", settings }));

  function toggle(id: string, label: string, enabled: boolean) {
    if (!status) return;
    if (enabled && !window.confirm(`Deixar o Jarvis fazer sozinho: ${label}? Cada execução fica no registro e respeita o teto por hora. Você pode parar a qualquer momento.`)) return;
    void save(settingsChange(status, { [id]: enabled }, {}));
  }
  function saveCaps() {
    if (!status) return;
    const parsed: Record<string, number> = {};
    for (const group of status.groups) {
      const value = parseCap(caps[group.id] ?? "", status.cap_range);
      if (value === null) { setError(`Teto de "${group.label}" deve ficar entre ${status.cap_range[0]} e ${status.cap_range[1]} por hora.`); return; }
      parsed[group.id] = value;
    }
    const change = settingsChange(status, {}, parsed);
    if (change.caps) void save(change);
  }
  function resume() {
    if (window.confirm("Religar a autonomia? O nível 1 volta a rodar sozinho, e os grupos do nível 2 que estavam ligados também.")) void save({ enabled: true });
  }

  return <section className="profiles autonomy" aria-labelledby="autonomy-title">
    <div className="section-heading"><div><h2 id="autonomy-title">Autonomia</h2><p>O que o Jarvis faz sozinho quando você pede na Conversa. Pedido montado a partir de texto de fora sempre pede confirmação.</p></div></div>
    {!status && !error && <p>Carregando…</p>}
    {error && <p role="alert">{error}</p>}
    {status && <>
      <p role="status"><strong>{headline(status)}</strong></p>
      {warnings(status).map(item => <p key={item} className="metric-warning" role="alert">{item}</p>)}
      <div className="inline-form">
        {status.enabled
          ? <button type="button" className="danger" disabled={busy} onClick={() => void run(stopNow)}>■ Parar autonomia</button>
          : <button type="button" disabled={busy} onClick={resume}>Religar autonomia</button>}
      </div>
      <h3>Grupos</h3>
      <ul className="compact-list">{status.groups.map(group => <li key={group.id}><div>
        <strong>{group.label}</strong>
        <small>Nível {group.level} · {group.used_last_hour} de {group.cap_per_hour} na última hora</small>
      </div>
        {group.level === 1
          ? <span>{status.enabled ? "Sozinho" : "Pede confirmação"}</span>
          : <label><input type="checkbox" checked={group.enabled} disabled={busy} onChange={event => toggle(group.id, group.label, event.target.checked)} /> Sozinho</label>}
      </li>)}</ul>
      <details><summary>Tetos por hora</summary>
        <div className="inline-form">{status.groups.map(group => <label key={group.id}>{group.label}
          <input type="number" inputMode="numeric" min={status.cap_range[0]} max={status.cap_range[1]} value={caps[group.id] ?? ""} disabled={busy} onChange={event => setCaps(current => ({ ...current, [group.id]: event.target.value }))} />
        </label>)}
          <button type="button" className="secondary" disabled={busy} onClick={saveCaps}>Salvar tetos</button></div>
      </details>
      <details><summary>Sempre pede confirmação</summary><ul>{status.always_confirm.map(item => <li key={item}>{item}</li>)}</ul></details>
      <details><summary>Registro do que foi feito sozinho ({status.ledger.length})</summary>
        {status.ledger.length === 0 ? <p>Nada feito sozinho nesta sessão.</p> : <div className="table-scroll"><table><caption>Últimas execuções sozinhas (guardadas só nesta sessão; o histórico de execuções guarda tudo)</caption>
          <thead><tr><th scope="col">Quando</th><th scope="col">Nível</th><th scope="col">Ação</th><th scope="col">Resultado</th></tr></thead>
          <tbody>{status.ledger.map((item, index) => <tr key={`${item.at}-${index}`}><td>{localTime(item.at)}</td><td>{item.level}</td><th scope="row">{item.capability} / {item.action}</th><td>{STATE_LABELS[item.state] ?? item.state}: {item.summary}</td></tr>)}</tbody>
        </table></div>}
      </details>
      {rateLimits && <details><summary>Limites por capacidade ({rateLimits.defaults.per_minute}/min · {rateLimits.defaults.per_hour}/h)</summary>
        {!rateLimits.persisted && <p className="metric-warning" role="alert">Não consegui salvar os limites de taxa no disco; ao reiniciar voltam os padrões.</p>}
        {rateLimits.note && <p className="metric-warning" role="alert">{rateLimits.note}</p>}
        <div className="inline-form">
          <label>Por minuto
            <input type="number" inputMode="numeric" min={rateLimits.ranges.per_minute[0]} max={rateLimits.ranges.per_minute[1]} value={perMinute} disabled={busy} onChange={event => setPerMinute(event.target.value)} />
          </label>
          <label>Por hora
            <input type="number" inputMode="numeric" min={rateLimits.ranges.per_hour[0]} max={rateLimits.ranges.per_hour[1]} value={perHour} disabled={busy} onChange={event => setPerHour(event.target.value)} />
          </label>
          <button type="button" className="secondary" disabled={busy} onClick={() => void saveRateLimits()}>Salvar taxa</button>
        </div>
        {rateLimits.usage.length > 0 && <ul className="compact-list">{rateLimits.usage.map(item => <li key={item.key}>
          <strong>{item.key}</strong>
          <small>{item.used_minute}/{item.limit_minute} no minuto · {item.used_hour}/{item.limit_hour} na hora{item.limited ? ` (bloqueado ${item.retry_after_s}s)` : ""}</small>
        </li>)}</ul>}
      </details>}
    </>}
  </section>;
}
