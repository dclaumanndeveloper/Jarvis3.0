import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Status = {
  connected: boolean; connecting: boolean; auth_pending: boolean; message: string; connect_note: string;
  effect: string; statement: string; limits: { recipients: number; subject: number; body: number };
};
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { to: string[]; subject: string; body: string; effect: string } };

const recipients = (text: string) => text.split(/[\s,;]+/).filter(Boolean);

/** Rascunho no Gmail: conectar (só no clique), revisar o rascunho, criar com confirmação e desconectar. Nunca envia. */
export function GmailDraftPanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [clientId, setClientId] = useState(""), [secret, setSecret] = useState("");
  const [to, setTo] = useState(""), [subject, setSubject] = useState(""), [body, setBody] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("gmail_draft", { action, parameters });

  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o rascunho no Gmail."); }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    return () => { mounted.current = false; void api("discard").catch(() => {}); };
  }, []);
  // Enquanto o login está aberto no navegador, acompanha o resultado sem o usuário precisar atualizar.
  useEffect(() => {
    if (!status?.connecting) return;
    const timer = setInterval(() => void refresh(), 2000);
    return () => clearInterval(timer);
  }, [status?.connecting]);
  useEffect(() => { if (status && !status.connecting && status.message) setNotice(status.message); }, [status?.connecting, status?.message]);

  async function run(work: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await work(); }
    catch (failure) { if (mounted.current) setNotice(typeof failure === "string" ? failure : "Operação não concluída."); }
    finally { if (mounted.current) setBusy(false); }
  }
  const message = (value: unknown) => (value as { message?: string }).message ?? "";

  const connect = () => run(async () => {
    const reply = await api<{ message: string }>("connect", { client_id: clientId.trim(), client_secret: secret.trim() });
    setSecret(""); setNotice(reply.message); await refresh();
  });
  const restore = () => run(async () => { setNotice(message(await api("restore"))); await refresh(); });
  const cancel = () => run(async () => { setNotice(message(await api("cancel"))); await refresh(); });
  const disconnect = () => run(async () => {
    setNotice(message(await api("disconnect"))); setReview(null); setApproval(null); await refresh();
  });
  const prepare = () => run(async () => {
    const next = await api<Review>("preview", { draft: { to: recipients(to), subject, body } });
    if (mounted.current) { setReview(next); setApproval(null); }
  });
  const propose = (item: Review) => run(async () => {
    const next = await api<NoteProposal>("propose", { request_id: item.request_id, payload_hash: item.payload_hash });
    if (mounted.current) setApproval(next);
  });
  const create = (item: NoteProposal) => run(async () => {
    const receipt = await confirmNote(item.approval_id);
    if (!mounted.current) return;
    setNotice(`${receipt.state === "confirmed" ? "Feito" : "Não concluído"}: ${receipt.message}`);
    setReview(null); setApproval(null);
    if (receipt.state === "confirmed") { setTo(""); setSubject(""); setBody(""); }
    await refresh();
  });
  const drop = () => run(async () => {
    await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setNotice("Revisão descartada. Nenhum rascunho foi criado."); }
  });

  return <details><summary>Rascunho no Gmail — só cria o rascunho, você envia pelo Gmail</summary>
    {status && <p role="note">{status.statement}</p>}
    {notice && <p role="status">{notice}</p>}
    {status && !status.connected && <>
      <p role="note">{status.connect_note}</p>
      <form onSubmit={event => { event.preventDefault(); void connect(); }}>
        <fieldset disabled={busy || status.connecting}>
          <legend>Conectar a conta do Gmail</legend>
          <label>Client ID do app Desktop (Google Cloud)
            <input value={clientId} onChange={event => setClientId(event.target.value)} autoComplete="off" spellCheck={false} placeholder="123456-abc.apps.googleusercontent.com" /></label>
          <label>Segredo do cliente (se o Google mostrou um)
            <input type="password" value={secret} onChange={event => setSecret(event.target.value)} autoComplete="off" /></label>
          <p><small>Você cria o Client ID no seu Google Cloud; o Jarvis não traz nenhum. A permissão só é pedida quando você clica em Conectar.</small></p>
          <button type="submit" disabled={!clientId.trim()}>Conectar ao Gmail</button>
        </fieldset>
      </form>
      <div className="row-actions">
        <button type="button" className="secondary" disabled={busy || status.connecting} onClick={() => void restore()}>Usar a conexão salva neste computador</button>
        {status.connecting && <button type="button" className="secondary" disabled={busy} onClick={() => void cancel()}>Cancelar o login</button>}
      </div>
      {status.connecting && <p role="status" aria-live="polite">Aguardando você autorizar no navegador…</p>}
    </>}
    {status?.connected && <>
      <p role="status"><strong>Conta conectada.</strong> {status.effect}</p>
      {!review && <form onSubmit={event => { event.preventDefault(); void prepare(); }}>
        <fieldset disabled={busy}>
          <legend>Novo rascunho (até {status.limits.recipients} destinatários)</legend>
          <label>Para (separe por vírgula)
            <input value={to} onChange={event => setTo(event.target.value)} autoComplete="off" placeholder="nome@exemplo.com" /></label>
          <label>Assunto
            <input value={subject} maxLength={status.limits.subject} onChange={event => setSubject(event.target.value)} /></label>
          <label>Texto
            <textarea value={body} maxLength={status.limits.body} rows={6} onChange={event => setBody(event.target.value)} /></label>
          <button type="submit" disabled={!recipients(to).length || !subject.trim() || !body.trim()}>Revisar rascunho</button>
        </fieldset>
      </form>}
      {review && <aside className="proposal" aria-label="Revisão do rascunho"><h3>Revisar rascunho</h3>
        <p><strong>Para:</strong> {review.preview.to.join(", ")}</p>
        <p><strong>Assunto:</strong> {review.preview.subject}</p>
        <pre style={{ whiteSpace: "pre-wrap" }}>{review.preview.body}</pre>
        <p>{review.preview.effect}</p>
        {!approval && <button disabled={busy} onClick={() => void propose(review)}>Preparar confirmação</button>}
        {approval && <><p>{approval.summary}</p><button disabled={busy} onClick={() => void create(approval)}>Criar rascunho no Gmail</button></>}
        {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void drop()}>Descartar</button>
      </aside>}
      <div className="row-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => void disconnect()}>Desconectar a conta</button>
      </div>
    </>}
  </details>;
}
