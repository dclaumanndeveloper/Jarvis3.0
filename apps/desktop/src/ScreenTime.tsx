import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Status = {
  supported: boolean; running: boolean; message: string; problem: string; started_at: number | null;
  today: { app: string; seconds: number }[]; today_total: number; days: { day: string; total: number }[];
  limits: { interval: number; idle_after: number; max_hours: number; keep_days: number; max_apps: number };
  recorded: { yes: string; no: string };
};
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { kind: "start" | "erase"; target: string; effect: string; days?: number } };

export const duration = (seconds: number): string => {
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
};
const dayLabel = (day: string) => `${day.slice(8, 10)}/${day.slice(5, 7)}`;

export function ScreenTimePanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false), reading = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("screen_time", { action, parameters });

  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o tempo de tela."); }
    finally { reading.current = false; }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 3000);
    return () => { mounted.current = false; clearInterval(timer); };
  }, []);

  const expired = !!review && now > deadline;
  const prepare = (action: "start" | "erase") => run(async () => {
    const next = await api<Review>("preview", { action });
    if (!mounted.current) return;
    setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now());
  });
  const peak = Math.max(1, ...(status?.today.map(item => item.seconds) ?? [1]));
  const weekPeak = Math.max(1, ...(status?.days.map(item => item.total) ?? [1]));

  return <section className="wide" aria-labelledby="screen-time-title">
    <h2 id="screen-time-title">Tempo de tela</h2>
    {status && <p role="note">Registra quanto tempo cada programa fica em foco, por dia, <strong>só neste computador</strong>. Anota {status.recorded.yes}. <strong>Nunca</strong> anota {status.recorded.no}. Não conta o tempo sem teclado ou mouse por mais de {status.limits.idle_after} segundos. Nada é enviado e não liga sozinho: depois de fechar o aplicativo é preciso ligar de novo.</p>}
    {notice && <p role="status">{notice}</p>}
    {status?.problem && <p role="alert">{status.problem}</p>}
    {status && !status.supported && <p role="status">O tempo de tela só funciona no Windows.</p>}
    {status?.supported && <>
      <p role="status" aria-live="polite"><strong>{status.running ? "Registro ligado" : "Registro desligado"}</strong>{status.running ? ` (para sozinho em até ${status.limits.max_hours} h)` : status.message ? ` — ${status.message}` : ""}</p>
      <div className="row-actions">
        {!status.running && <button disabled={busy || !!review || !!status.problem} onClick={() => void prepare("start")}>Ligar o registro…</button>}
        {status.running && <button disabled={busy} onClick={() => void run(async () => { const result = await api<{ message: string }>("stop"); if (mounted.current) { setNotice(result.message); await refresh(); } })}>Parar o registro</button>}
        <button className="secondary" disabled={busy || !!review || status.running || (status.days.length === 0 && !status.problem)} onClick={() => void prepare("erase")}>Apagar todos os registros…</button>
        <button className="secondary" disabled={busy} onClick={() => void refresh()}>Atualizar</button>
      </div>
      <h3>Hoje: {duration(status.today_total)}</h3>
      {status.today.length === 0 ? <p>Nada registrado hoje.</p> : <table><caption>Programas em foco hoje</caption><thead><tr><th scope="col">Programa</th><th scope="col">Tempo</th><th scope="col">Proporção</th></tr></thead>
        <tbody>{status.today.map(item => <tr key={item.app}><th scope="row">{item.app}</th><td>{duration(item.seconds)}</td><td><meter min={0} max={peak} value={item.seconds} aria-label={`${item.app}: ${duration(item.seconds)}`} /></td></tr>)}</tbody></table>}
      {status.days.length > 0 && <><h3>Últimos dias</h3><table><caption>Tempo total por dia</caption><thead><tr><th scope="col">Dia</th><th scope="col">Total</th><th scope="col">Proporção</th></tr></thead>
        <tbody>{[...status.days].reverse().map(item => <tr key={item.day}><th scope="row">{dayLabel(item.day)}</th><td>{duration(item.total)}</td><td><meter min={0} max={weekPeak} value={item.total} aria-label={`${dayLabel(item.day)}: ${duration(item.total)}`} /></td></tr>)}</tbody></table></>}
      <details><summary>Detalhes</summary><p>Amostra a cada {status.limits.interval} s, guarda até {status.limits.keep_days} dias e {status.limits.max_apps} programas por dia (o resto vira "(outros)"). O arquivo fica na pasta de dados do perfil e <strong>não entra no backup de projeto</strong>.</p></details>
    </>}
    {review && <aside className="proposal" aria-label="Revisão do tempo de tela"><h3>{review.preview.kind === "start" ? "Ligar o registro" : "Apagar todos os registros"}</h3>
      <p>{review.preview.effect}</p><p>Arquivo: <code>{review.preview.target}</code>{review.preview.days !== undefined ? ` — ${review.preview.days} dia(s) de registros` : ""}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try {
          const receipt = await confirmNote(approval.approval_id);
          if (!mounted.current) return;
          setNotice(`${receipt.state === "confirmed" ? "Concluído" : "Não concluído"}: ${receipt.message}`);
          setReview(null); setApproval(null); await refresh();
        } catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a operação pode ter ocorrido. Atualize o estado antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi alterado."); await refresh(); } })}>Descartar revisão</button>
    </aside>}
  </section>;
}
