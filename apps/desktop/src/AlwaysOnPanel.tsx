import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Status = {
  enabled: boolean;
  state: string;
  last_heartbeat: number | null;
  windows_task_preview?: string[];
  stop_reason?: string;
};

type Review = { request_id: string; payload_hash: string; preview: { effect: string; action: string } };

export function AlwaysOnPanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [pending, setPending] = useState<{ id: string; task_name?: string; message?: string }[]>([]);
  const [review, setReview] = useState<Review | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [routineTime, setRoutineTime] = useState("08:00");
  const [routineZone, setRoutineZone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");

  const refresh = useCallback(async () => {
    setStatus(await invoke<Status>("always_on", { action: "status" }));
    const scheduler = await invoke<{ proposals?: { id: string; task_name?: string; message?: string }[] }>("always_on", { action: "scheduler" });
    setPending(scheduler.proposals ?? []);
  }, []);

  useEffect(() => { void refresh().catch(error => setNotice(String(error))); }, [refresh]);

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    try { await operation(); setNotice(""); }
    catch (error) { setNotice(String(error)); }
    finally { setBusy(false); await refresh().catch(() => {}); }
  }

  return <section>
    <h2>Core em segundo plano</h2>
    <p>O processo Python pode ficar ativo sem a janela, sem modelo e sem microfone. No Windows, ligar registra uma tarefa ao entrar na conta. A janela se anexa ao core já aberto e não inicia outro.</p>
    <p>Estado: {status ? `${status.enabled ? "ligado" : "desligado"} · ${status.state}` : "consultando…"}{status?.last_heartbeat ? ` · batimento ${new Date(status.last_heartbeat * 1000).toLocaleString("pt-BR")}` : ""}</p>
    {status?.stop_reason && <p>Última parada: {status.stop_reason}. Um Parar deliberado impede a recuperação automática.</p>}
    {pending.length > 0 && <div>
      <h3>Propostas pendentes do agendador</h3>
      <ul>{pending.map(item => <li key={item.id}>{item.task_name || "Tarefa"}: {item.message || "precisa de confirmação"}</li>)}</ul>
    </div>}
    <div className="row-actions">
      <button disabled={busy || !!review} onClick={() => void run(async () => setReview(await invoke<Review>("always_on", { action: "preview", parameters: { action: "enable" } })))}>Revisar ligar com o Windows</button>
      <button className="secondary" disabled={busy || !!review} onClick={() => void run(async () => setReview(await invoke<Review>("always_on", { action: "preview", parameters: { action: "disable" } })))}>Revisar desligar</button>
      <button className="danger" disabled={busy} onClick={() => void run(async () => { await invoke("always_on", { action: "stop", parameters: { reason: "panel_stop" } }); })}>Parar serviço e autonomia</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => {
        await invoke("always_on", { action: "schedule_briefing", parameters: { name: "Briefing matinal", kind: "cron", capability: "morning_briefing", action: "generate", cron: "0 7 * * *", zone: "America/Sao_Paulo", parameters: { zone: "America/Sao_Paulo", synthesize_audio: false } } });
        setNotice("Briefing matinal agendado. Com autonomia de nível 1 ligada, ele roda sem confirmação a cada vez.");
      })}>Agendar briefing às 7h</button>
      <label>Hora da rotina<input type="time" value={routineTime} onChange={e => setRoutineTime(e.target.value)} /></label>
      <label>Fuso da rotina<input value={routineZone} onChange={e => setRoutineZone(e.target.value)} /></label>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => {
        const name = window.prompt("Nome da rotina de comandos já salva");
        if (!name) return;
        const [hour, minute] = routineTime.split(":");
        const cron = `${Number(minute)} ${Number(hour)} * * *`;
        await invoke("always_on", { action: "schedule_briefing", parameters: { name: `Rotina ${name}`, kind: "cron", capability: "command_routines", action: "run", cron, zone: routineZone.trim() || "UTC", parameters: { name, approved_once: true } } });
        setNotice("Rotina de baixo risco agendada. Se a rotina mudar, o agendamento deixa de valer até nova aprovação.");
      })}>Agendar rotina de nível 1</button>
    </div>
    {review && <aside className="proposal"><p>{review.preview.effect}</p><button disabled={busy} onClick={() => void run(async () => { await invoke("always_on", { action: "confirm", parameters: { request_id: review.request_id, payload_hash: review.payload_hash } }); setReview(null); })}>Confirmar</button><button className="secondary" disabled={busy} onClick={() => setReview(null)}>Cancelar</button></aside>}
    <NvidiaConsent projectId={projectId} />
    <p role="status">{notice}</p>
  </section>;
}

function NvidiaConsent({ projectId }: { projectId: string }) {
  const [consent, setConsent] = useState<{ chat: boolean; vision: boolean; embeddings: boolean; tools?: boolean; trial_notice?: string } | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [notice, setNotice] = useState("");
  const load = useCallback(async () => {
    setConsent(await invoke("always_on", { action: "consent", parameters: { project_id: projectId } }));
  }, [projectId]);
  useEffect(() => { void load().catch(error => setNotice(String(error))); }, [load]);

  async function prepare(scope: "chat" | "vision" | "embeddings" | "tools", enabled: boolean) {
    setReview(await invoke<Review>("always_on", { action: "consent_preview", parameters: { project_id: projectId, scope, enabled } }));
  }

  return <details>
    <summary>Consentimento NVIDIA — desligado por padrão</summary>
    <p>{consent?.trial_notice}</p>
    <p>Conversa: {consent?.chat ? "ligado" : "desligado"} · Visão: {consent?.vision ? "ligado" : "desligado"} · Embeddings: {consent?.embeddings ? "ligado" : "desligado"} · Ferramentas: {consent?.tools ? "ligado" : "desligado"}</p>
    <div className="row-actions">
      <button className="secondary" onClick={() => void prepare("chat", !consent?.chat)}>{consent?.chat ? "Revogar conversa sem confirmação" : "Permitir conversa NVIDIA sem confirmar cada envio"}</button>
      <button className="secondary" onClick={() => void prepare("vision", !consent?.vision)}>{consent?.vision ? "Revogar visão NVIDIA" : "Permitir visão NVIDIA"}</button>
      <button className="secondary" onClick={() => void prepare("embeddings", !consent?.embeddings)}>{consent?.embeddings ? "Revogar embeddings NVIDIA" : "Permitir embeddings NVIDIA"}</button>
      <button className="secondary" onClick={() => void prepare("tools", !consent?.tools)}>{consent?.tools ? "Revogar ferramentas NVIDIA" : "Permitir ferramentas NVIDIA no modo agente"}</button>
    </div>
    {review && <aside className="proposal"><p>{review.preview.effect}</p><button onClick={() => void (async () => { await invoke("always_on", { action: "consent_confirm", parameters: { project_id: projectId, request_id: review.request_id, payload_hash: review.payload_hash } }); setReview(null); await load(); })()}>Confirmar consentimento</button></aside>}
    <p role="status">{notice}</p>
  </details>;
}
