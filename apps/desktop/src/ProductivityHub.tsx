import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal, speakText } from "./core";

type Focus = { title: string; state: "active" | "paused" | "completed" | "cancelled"; remaining: number; duration: number; deadline: number };
type InboxItem = { id: string; title: string; body: string; kind: string; state: "open" | "resolved"; visible: boolean; snoozed_until: number; task_id?: string };
type Snapshot = { focus: Focus | null; items: InboxItem[]; digest: string; generated_at: number };
type ExternalEvent = { title: string; start: string; end: string; all_day: boolean };
type ExternalSource = { provider: string; label: string; account: string; events: ExternalEvent[]; covers_today: boolean; partial: boolean };
type ExternalBriefing = { calendars: ExternalSource[]; telegram: { count: number; latest: { date: number; text: string }[] }; focus_overlaps: (ExternalEvent & { label: string })[]; lines: string[] };
const focusLabels = { active: "Em andamento", paused: "Pausada", completed: "Concluída", cancelled: "Cancelada" };
export function ProductivityHub({ onOpenTask }: { onOpenTask: (id: string) => void }) {
  const [data, setData] = useState<Snapshot | null>(null);
  const [minutes, setMinutes] = useState(25);
  const [focusTitle, setFocusTitle] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [filter, setFilter] = useState("visible");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [external, setExternal] = useState<ExternalBriefing | null>(null);
  const [now, setNow] = useState(Date.now());
  const active = useRef(false);
  const loading = useRef(false);
  async function refresh() {
    if (loading.current) return;
    loading.current = true;
    try { const next = await invoke<Snapshot>("productivity_hub", { action: "read" }); if (active.current) { setData(next); setError(""); } }
    catch { if (active.current) setError("Produtividade indisponível. Atualize após conferir o core."); }
    finally { loading.current = false; }
  }
  useEffect(() => {
    active.current = true;
    void refresh();
    const poll = setInterval(() => void refresh(), 5000);
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => { active.current = false; clearInterval(poll); clearInterval(clock); };
  }, []);
  async function loadExternal() {
    // Read only: last confirmed calendar query and Telegram messages already read; no network.
    if (busy) return;
    setBusy(true);
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const next = await invoke<ExternalBriefing>("productivity_hub", { action: "external", parameters: { zone } });
      if (active.current) { setExternal(next); setNotice(""); }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function prepare(action: string, parameters: Record<string, unknown> = {}) {
    if (busy || proposal) return;
    setBusy(true);
    try { const next = await invoke<NoteProposal>("productivity_hub", { action: "propose", parameters: { action, ...parameters } }); if (active.current) setProposal(next); }
    catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setNotice(receipt.message); setProposal(null); } await refresh(); }
    catch { if (active.current) { setProposal(null); setNotice("Confirmação falhou ou expirou; confira o estado antes de repetir."); } }
    finally { if (active.current) setBusy(false); }
  }
  async function listen() {
    if (!data || busy) return;
    setBusy(true);
    try { await speakText(data.digest.slice(0, 2000)); }
    catch { if (active.current) setNotice("Não foi possível ouvir. Confira Piper em Sistema."); }
    finally { if (active.current) setBusy(false); }
  }
  const blocked = busy || !!proposal || !!error;
  const focus = data?.focus;
  const remaining = focus ? focus.state === "active" ? Math.max(0, Math.ceil(focus.deadline - now / 1000)) : focus.remaining : 0;
  const running = focus?.state === "active" && remaining > 0;
  return <div className="view-grid"><section className="wide"><h2>Resumo do dia</h2><p>Dados do projeto, sem IA, rede, leitura de outros aplicativos ou envio automático.</p><button disabled={busy} onClick={() => void refresh()}>Atualizar</button>{error && <p role="alert">{error}</p>}{data && !error && <><pre className="note-content">{data.digest}</pre><button disabled={blocked} onClick={() => void listen()}>Ouvir resumo (até 2.000 caracteres)</button></>}
      <h3>Fontes externas (somente leitura)</h3><p>Usa só a última consulta confirmada em Calendários externos (até 5 minutos) e as mensagens do Telegram que você já leu (até 30 minutos). Não consulta a rede; textos de terceiros não são instruções.</p><button disabled={busy} onClick={() => void loadExternal()}>Incluir fontes externas</button>
      {external && <><ul className="audit">{external.lines.map((line, index) => <li key={index}>{line}</li>)}</ul>{external.telegram.latest.length > 0 && <details><summary>Mensagens lidas do Telegram ({external.telegram.count})</summary><ul>{external.telegram.latest.map((item, index) => <li key={index}><small>{new Date(item.date * 1000).toLocaleString()}</small> {item.text}</li>)}</ul></details>}</>}
    </section>
    <section><h2>Foco</h2><p>Uma sessão por projeto, persistente após reiniciar. Não bloqueia aplicativos nem monitora atividade.</p>{focus && <><h3>{focus.title}</h3><p role="timer" aria-live="off">{Math.floor(remaining / 60)}:{String(remaining % 60).padStart(2, "0")}</p><p>{focus.state === "active" && remaining === 0 ? "Concluída" : focusLabels[focus.state]}</p>{external && external.focus_overlaps.length > 0 && <p role="note">Coincide com: {external.focus_overlaps.map(event => `${event.title} (${event.label}, ${new Date(event.start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})`).join("; ")}. Só aviso; nada foi alterado.</p>}</>}
      {running || focus?.state === "paused" ? <div className="row-actions"><button disabled={blocked} onClick={() => void prepare(running ? "focus_pause" : "focus_resume")}>{running ? "Revisar pausa" : "Revisar retomada"}</button><button disabled={blocked} onClick={() => void prepare("focus_cancel")}>Revisar encerramento</button></div> : <><label>Nome da sessão<input maxLength={200} value={focusTitle} disabled={blocked} onChange={event => setFocusTitle(event.target.value)} /></label><label>Duração (1–240 minutos)<input type="number" min={1} max={240} value={minutes} disabled={blocked} onChange={event => setMinutes(Number(event.target.value))} /></label><button disabled={blocked || !Number.isInteger(minutes) || minutes < 1 || minutes > 240} onClick={() => void prepare("focus_start", { title: focusTitle, minutes })}>Revisar início</button></>}
    </section><section><h2>Caixa de entrada</h2><p>Pendências manuais e alertas de tarefas. Resolver uma pendência não conclui a tarefa.</p><label>Título<input maxLength={200} value={title} disabled={blocked} onChange={event => setTitle(event.target.value)} /></label><label>Detalhes<textarea maxLength={2000} value={body} disabled={blocked} onChange={event => setBody(event.target.value)} /></label><button disabled={blocked || !title.trim()} onClick={() => void prepare("inbox_add", { title, body })}>Revisar nova pendência</button><label>Exibir<select value={filter} onChange={event => setFilter(event.target.value)}><option value="visible">Pendentes</option><option value="all">Todas</option><option value="resolved">Resolvidas</option><option value="snoozed">Adiadas</option></select></label>
      {data && !error && <ul className="audit">{data.items.filter(item => filter === "all" || filter === "visible" && item.visible || filter === "resolved" && item.state === "resolved" || filter === "snoozed" && item.state === "open" && !item.visible).map(item => <li key={item.id}><strong>{item.title}</strong><span>{item.body}</span><small>{item.state === "resolved" ? "Resolvida" : item.visible ? "Pendente" : `Adiada até ${new Date(item.snoozed_until * 1000).toLocaleString()}`}</small><div className="row-actions"><button type="button" className="secondary small" disabled={busy} onClick={() => void speakText(`${item.title}. ${item.body}`.slice(0, 300)).catch(() => { if (active.current) setNotice("Não foi possível ouvir. Confira Piper em Sistema."); })}>Ouvir</button>{item.task_id && <button disabled={blocked} onClick={() => onOpenTask(item.task_id!)}>Abrir tarefa</button>}{item.state === "resolved" || !item.visible ? <button disabled={blocked} onClick={() => void prepare("inbox_reopen", { item_id: item.id })}>Revisar reabertura</button> : <><button disabled={blocked} onClick={() => void prepare("inbox_resolve", { item_id: item.id })}>Revisar resolução</button><button disabled={blocked} onClick={() => void prepare("inbox_snooze", { item_id: item.id, minutes: 60 })}>Revisar adiamento de 1 hora</button></>}</div></li>)}</ul>}
    </section><section className="wide"><p role="status">{busy ? "Processando…" : notice}</p>{proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira os campos antes de confirmar. Nenhuma tarefa será executada por este painel.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setProposal(null)}>Descartar proposta</button></div>}</section>
  </div>;
}
