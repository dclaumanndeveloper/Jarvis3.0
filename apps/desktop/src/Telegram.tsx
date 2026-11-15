import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Action = "connect" | "disconnect" | "send_test" | "send_briefing";
type Status = { connection: "unknown" | "connected" | "absent"; chat: string; pending: number };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { action: Action; chat?: string; token?: string; text?: string; effect: string } };
const actions: Record<Action, string> = { connect: "Conectar bot", disconnect: "Esquecer conexão", send_test: "Enviar mensagem de teste", send_briefing: "Enviar resumo local" };
const connections = { unknown: "Não consultada nesta sessão", connected: "Conexão guardada no cofre", absent: "Sem conexão guardada" };

export function Telegram({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [token, setToken] = useState(""), [chatId, setChatId] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false), locked = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("telegram", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado local do Telegram."); }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => { mounted.current = false; clearInterval(timer); void api("discard").catch(() => {}); };
  }, [projectId]);
  async function run(task: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (mounted.current) setNotice(String(error).slice(0, 400)); }
    finally { locked.current = false; if (mounted.current) setBusy(false); }
  }
  async function prepare(action: Action, parameters: object = {}) {
    await run(async () => {
      try {
        const next = await api<Review>("preview", { ...parameters, action });
        if (mounted.current) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
      } finally { if (mounted.current) setToken(""); }
    });
  }
  async function discard() {
    await run(async () => {
      await api("discard");
      if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setToken(""); await refresh(); }
    });
  }
  const pending = review !== null, blocked = busy || pending || !status;
  const expired = !!review && now >= deadline;
  return <section className="external-calendars" aria-label="Telegram">
    <h2>Telegram</h2>
    <p>Envio opcional do resumo local para um chat seu, por um bot que você cria. Nada é consultado ou enviado ao abrir; conectar e cada mensagem precisam de revisão e confirmação. Não há envio automático nem leitura de mensagens.</p>
    <h3>{status ? connections[status.connection] : "Consultando estado local…"}{status?.chat ? ` · chat ${status.chat}` : ""}</h3>
    <div className="row-actions"><button className="secondary" disabled={blocked} onClick={() => void run(async () => { const next = await api<Status>("check"); if (mounted.current) setStatus(next); })}>Consultar conexão no cofre</button><button disabled={blocked} onClick={() => void prepare("send_test")}>Revisar mensagem de teste</button><button disabled={blocked} onClick={() => void prepare("send_briefing")}>Revisar envio do resumo local</button><button className="danger" disabled={blocked} onClick={() => void prepare("disconnect")}>Revisar esquecimento da conexão</button></div>
    <details><summary>Conectar ou substituir o bot</summary><p>Crie um bot no BotFather do Telegram, envie uma mensagem a ele e informe o token e o ID numérico do seu chat. O token é validado no Telegram e guardado só no cofre do Windows/macOS/Secret Service, por projeto; nunca em arquivo, backup ou histórico. Sem cofre disponível, a conexão é recusada.</p>
      <fieldset disabled={blocked}><legend>Bot e chat</legend><label>Token do bot<input type="password" value={token} maxLength={80} autoComplete="new-password" onChange={event => setToken(event.target.value)} /></label><label>ID numérico do chat<input value={chatId} maxLength={21} inputMode="numeric" autoComplete="off" onChange={event => setChatId(event.target.value)} /></label>
        <button disabled={!token.trim() || !chatId.trim()} onClick={() => void prepare("connect", { token, chat_id: chatId })}>Revisar conexão do bot</button></fieldset>
    </details>
    {review && <div className="proposal" aria-label="Revisão do Telegram"><h3>{actions[review.preview.action]}</h3>
      {review.preview.chat && <p>Chat: {review.preview.chat}{review.preview.token ? ` · token ${review.preview.token}` : ""}</p>}
      {review.preview.text && <pre className="note-content">{review.preview.text}</pre>}
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button className={review.preview.action === "disconnect" ? "danger" : ""} disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Confirmado" : receipt.state === "failed" ? "Não concluído" : "Incerto"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a mensagem pode ter sido enviada. Confira o chat antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar somente esta operação no Telegram</button></>}
    </div>}
    {(pending || uncertain) && <div className="row-actions"><button className="secondary" disabled={busy} onClick={() => void discard()}>Descartar revisão do Telegram</button></div>}
    <p role="status" aria-live="polite">{busy ? "Processando; não repita a confirmação…" : notice}</p>
  </section>;
}
