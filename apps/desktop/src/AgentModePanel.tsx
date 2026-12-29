import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Status = {
  enabled: boolean;
  provider: string;
  model: string;
  local_model: string;
  fallback_local: boolean;
  connector_snippets: boolean;
  hourly_cap: number;
  hourly_used: number;
  computer_tools: boolean;
  pilot: boolean;
  nvidia_tools_consent: boolean;
  last_fallback?: string;
  tools?: string[];
};

type PilotWindow = { id: string; title: string; process?: string };
type PilotSession = {
  id: string;
  approved: boolean;
  goal: string;
  window_id?: string | null;
  window_title?: string;
  running?: boolean;
  stopped?: boolean;
  reason?: string;
  steps?: { action?: string; name?: string; result?: string }[];
  pending?: { action?: string; reason?: string; target?: { name?: string } } | null;
};
type PilotStatus = { session?: PilotSession | null; available?: boolean; windows?: PilotWindow[] };

export function AgentModePanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [localModel, setLocalModel] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [goal, setGoal] = useState("");
  const [windowId, setWindowId] = useState("");
  const [pilot, setPilot] = useState<PilotStatus | null>(null);

  const refresh = useCallback(async () => {
    const next = await invoke<Status>("agent_mode", { action: "status" });
    setStatus(next);
    setLocalModel(next.local_model || "");
    setPilot(await invoke("agent_mode", { action: "pilot_status" }));
  }, []);

  useEffect(() => { void refresh().catch(error => setNotice(String(error))); }, [refresh, projectId]);
  useEffect(() => {
    if (!pilot?.session?.running && !pilot?.session?.approved) return;
    const timer = window.setInterval(() => { void refresh().catch(() => {}); }, 1000);
    return () => window.clearInterval(timer);
  }, [pilot?.session?.running, pilot?.session?.approved, refresh]);

  async function save(parameters: Record<string, unknown>) {
    setBusy(true);
    try {
      setStatus(await invoke<Status>("agent_mode", { action: "settings", parameters }));
      setNotice("");
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }

  async function pilotAction(parameters: Record<string, unknown>) {
    setBusy(true);
    try {
      await invoke("agent_mode", { action: "pilot", parameters });
      await refresh();
      setNotice("");
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }

  const windows = pilot?.windows ?? [];
  const session = pilot?.session;

  return <section>
    <h2>Modo agente</h2>
    <p>Desligado por padrão. Ligado, e só depois de um pedido seu na Conversa ou no Telegram pareado, o modelo escolhe ferramentas de um catálogo fechado. O core executa, aplica a autonomia, grava recibo e auditoria. Sem este modo, o modelo continua sem escolher ferramentas. Os passos e o aviso de queda para o modelo local aparecem na Conversa.</p>
    <p>Estado: {status ? `${status.enabled ? "ligado" : "desligado"} · ${status.provider} · teto ${status.hourly_used}/${status.hourly_cap} nesta hora` : "consultando…"}</p>
    <p>Consentimento NVIDIA de ferramentas: {status?.nvidia_tools_consent ? "ligado" : "desligado"} (escopo separado, em Core em segundo plano).</p>
    {status?.last_fallback && <p role="status">{status.last_fallback}</p>}
    {notice && <p role="status">{notice}</p>}
    <div className="row-actions">
      <button disabled={busy} onClick={() => void save({ enabled: !status?.enabled })}>{status?.enabled ? "Desligar modo agente" : "Ligar modo agente"}</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ provider: "nvidia" })}>Usar NVIDIA</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ provider: "local" })}>Usar modelo local</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ fallback_local: !status?.fallback_local })}>{status?.fallback_local ? "Desligar queda para o local" : "Permitir queda da NVIDIA para o local"}</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ connector_snippets: !status?.connector_snippets })}>{status?.connector_snippets ? "Parar de enviar trechos mascarados" : "Permitir trechos mascarados de conectores na NVIDIA"}</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ computer_tools: !status?.computer_tools })}>{status?.computer_tools ? "Tirar ferramentas do computador" : "Incluir abrir app e mídia"}</button>
      <button className="secondary" disabled={busy} onClick={() => void save({ pilot: !status?.pilot })}>{status?.pilot ? "Desligar Pilot" : "Ligar Pilot (Windows)"}</button>
    </div>
    <label>Modelo local (loopback)<input value={localModel} onChange={e => setLocalModel(e.target.value)} /></label>
    <button className="secondary" disabled={busy} onClick={() => void save({ local_model: localModel.trim(), provider: "local" })}>Salvar modelo local</button>
    <p>Catálogo: {(status?.tools || []).join(", ") || "—"}</p>
    <h2>Pilot</h2>
    <p>Só Windows, desligado por padrão, uma sessão por vez. Escolha a janela alvo — o Pilot não opera a janela do Jarvis. A sessão inteira pede aprovação antes do primeiro movimento; depois o objetivo corre passo a passo. Esc duas vezes, mouse, Parar e ociosidade encerram. Senha e pagamento são recusados. Clique de risco pede confirmação neste painel. Disponível neste sistema: {pilot?.available ? "sim" : "não"}.</p>
    <label>Objetivo da sessão<input value={goal} onChange={e => setGoal(e.target.value)} /></label>
    <label>Janela alvo
      <select value={windowId} onChange={e => setWindowId(e.target.value)}>
        <option value="">Escolha a janela</option>
        {windows.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select>
    </label>
    <div className="row-actions">
      <button disabled={busy || !goal.trim()} onClick={() => void pilotAction({ action: "propose", goal: goal.trim() })}>Propor sessão Pilot</button>
      <button className="secondary" disabled={busy || !session?.id || !windowId} onClick={() => void pilotAction({ action: "approve", session_id: session?.id, window_id: windowId })}>Aprovar e executar o objetivo</button>
      {session?.pending && <button disabled={busy || !session.id} onClick={() => void pilotAction({ action: "confirm", session_id: session.id })}>Confirmar ação de risco do Pilot</button>}
      <button className="danger" disabled={busy} onClick={() => void pilotAction({ action: "stop", reason: "painel" })}>Parar Pilot</button>
    </div>
    {session && <p>Sessão {session.id}: {session.goal} · {session.approved ? "aprovada" : "aguardando aprovação"}{session.window_title ? ` · ${session.window_title}` : ""}{session.running ? " · executando" : ""}{session.reason ? ` · ${session.reason}` : ""}</p>}
    {session?.pending && <p role="status">{session.pending.reason} Alvo: {session.pending.target?.name || "—"}.</p>}
    {(session?.steps?.length ?? 0) > 0 && <ol>{session?.steps?.map((step, index) => <li key={`${step.action}-${index}`}>{step.action} {step.name}: {step.result}</li>)}</ol>}
  </section>;
}
