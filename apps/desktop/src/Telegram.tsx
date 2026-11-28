import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type AutonomyDecision, type NoteProposal } from "./core";
import { autonomyChanged } from "./autonomyView";

// docs/AUTONOMY.md: with the Telegram group on, the core may release a send without the click.
type PanelProposal = NoteProposal & { autonomy?: AutonomyDecision | null };

type Action = "connect" | "disconnect" | "send_test" | "send_briefing" | "authorize" | "diagnose" | "read_messages" | "send_file" | "add_group" | "send_group" | "send_text" | "delete_sent";
type Kind = "manual" | "page_monitor" | "task";
type Auto = { state: string; armed: boolean; persistent: boolean; resumed: boolean; until: number; remaining: number; sent: number; kinds: Kind[]; briefing: { due: number; state: string } | null };
type Diagnosis = { bot_username: string; chat_reachable: boolean; chat_kind: string | null; bot_status: string | null; can_post: boolean | null; webhook: boolean | null; pending_updates: number | null; hints: string[] };
type Status = { connection: "unknown" | "connected" | "absent"; chat: string; pending: number; auto: Auto; diagnosis: Diagnosis | null; messages: { id: number; date: number; text: string }[]; messages_ignored: number; groups?: { label: string; chat: string }[]; groups_error?: string | null; sent?: { key: string; label: string; preview: string; minutes: number; can_delete: boolean }[] };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { action: Action; chat?: string; token?: string; text?: string; file?: { path: string; name: string; size: number; sha256: string }; hours?: number; persist_days?: number | null; kinds?: Kind[]; briefing_at?: string | null; time_zone?: string | null; group?: string; batch?: string; effect: string } };
const actions: Record<Action, string> = { connect: "Conectar bot", disconnect: "Esquecer conexão", send_test: "Enviar mensagem de teste", send_briefing: "Enviar resumo local", authorize: "Autorizar envio automático", diagnose: "Diagnosticar o canal", read_messages: "Ler mensagens recebidas", send_file: "Enviar arquivo", add_group: "Acrescentar grupo à lista", send_group: "Enviar mensagem a um grupo", send_text: "Enviar mensagem ao chat", delete_sent: "Apagar mensagem enviada" };
const kindLabels: Record<Kind, string> = { manual: "Lembretes da agenda e itens manuais", page_monitor: "Alertas de monitoramento de páginas", task: "Prazos de tarefas" };
const autoStates: Record<string, string> = { idle: "Sem autorização", armed: "Autorizado", stopped: "Parado", expired: "Período concluído", exhausted: "Limite de mensagens atingido", completed: "Concluído", uncertain: "Encerrado por resultado incerto" };
const connections = { unknown: "Não consultada nesta sessão", connected: "Conexão guardada no cofre", absent: "Sem conexão guardada" };

export function Telegram({ projectId, onUseText }: { projectId: string; onUseText?: (text: string) => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [token, setToken] = useState(""), [chatId, setChatId] = useState(""), [filePath, setFilePath] = useState("");
  const [hours, setHours] = useState(24), [persistDays, setPersistDays] = useState(0), [kinds, setKinds] = useState<Kind[]>([]);
  const [briefing, setBriefing] = useState(false), [briefingAt, setBriefingAt] = useState("08:00");
  const briefingStates: Record<string, string> = { pending: "agendado", sending: "enviando", sent: "enviado", missed: "perdido" };
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const [groupLabel, setGroupLabel] = useState(""), [groupChat, setGroupChat] = useState(""), [target, setTarget] = useState(""), [batchText, setBatchText] = useState(""), [queue, setQueue] = useState<Review[]>([]);
  const mounted = useRef(false), locked = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("telegram", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado local do Telegram."); }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 5000);
    const clock = setInterval(() => setNow(Date.now()), 1000);
    return () => { mounted.current = false; clearInterval(timer); clearInterval(clock); void api("discard").catch(() => {}); };
  }, [projectId]);
  async function run(task: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (mounted.current) setNotice(String(error).slice(0, 400)); }
    finally { locked.current = false; if (mounted.current) setBusy(false); }
  }
  async function confirmApproval(target: NoteProposal, auto: boolean) {
    try { const receipt = await confirmNote(target.approval_id); if (!mounted.current) return; setNotice(`${auto ? "Feito sozinho (autonomia) · " : ""}${receipt.state === "confirmed" ? "Confirmado" : receipt.state === "failed" ? "Não concluído" : "Incerto"}: ${receipt.message}`); setReview(receipt.state === "confirmed" && queue.length ? queue[0] : null); setQueue(receipt.state === "confirmed" ? queue.slice(1) : []); setApproval(null); await refresh(); }
    catch (error) {
      if (!mounted.current) return;
      if (autonomyChanged(error)) { setApproval(null); setNotice(String(error)); return; }
      setUncertain(true); setNotice("Resposta perdida: a operação pode ter sido executada. Confira o chat antes de repetir; essa confirmação não será reenviada.");
    }
  }
  async function prepare(action: Action, parameters: object = {}) {
    await run(async () => {
      try {
        const next = await api<Review>("preview", { ...parameters, action });
        if (mounted.current) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
      } finally { if (mounted.current) setToken(""); }
    });
  }
  async function prepareBatch() {
    // Phase 15.7: up to five messages, each one its own review and its own confirmation.
    const messages = batchText.split("\n").map(line => line.trim()).filter(Boolean).map(text => ({ group: target, text }));
    await run(async () => {
      const next = await api<{ batch: Review[] }>("preview", { action: "send_batch", messages });
      if (mounted.current && next.batch.length) { setReview(next.batch[0]); setQueue(next.batch.slice(1)); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.batch[0].expires_in * 1000); setNow(Date.now()); }
    });
  }
  async function discard() {
    await run(async () => {
      await api("discard");
      if (mounted.current) { setReview(null); setQueue([]); setApproval(null); setUncertain(false); setToken(""); await refresh(); }
    });
  }
  const pending = review !== null, blocked = busy || pending || !status;
  const expired = !!review && now >= deadline;
  return <section className="external-calendars" aria-label="Telegram">
    <h2>Telegram</h2>
    <p>Envio opcional do resumo local para um chat seu, por um bot que você cria. Nada é consultado ou enviado ao abrir; conectar e cada mensagem precisam de revisão e confirmação. Mensagens recebidas só são lidas quando você revisa e confirma a leitura, e nunca são executadas.</p>
    <h3>{status ? connections[status.connection] : "Consultando estado local…"}{status?.chat ? ` · chat ${status.chat}` : ""}</h3>
    <div className="row-actions"><button className="secondary" disabled={blocked} onClick={() => void run(async () => { const next = await api<Status>("check"); if (mounted.current) setStatus(next); })}>Consultar conexão no cofre</button><button disabled={blocked} onClick={() => void prepare("send_test")}>Revisar mensagem de teste</button><button disabled={blocked} onClick={() => void prepare("send_briefing")}>Revisar envio do resumo local</button><button className="secondary" disabled={blocked || status?.connection !== "connected"} onClick={() => void prepare("diagnose")}>Revisar diagnóstico do canal</button><button className="secondary" disabled={blocked || status?.connection !== "connected"} onClick={() => void prepare("read_messages")}>Revisar leitura de mensagens recebidas</button><button className="danger" disabled={blocked} onClick={() => void prepare("disconnect")}>Revisar esquecimento da conexão</button></div>
    {status?.diagnosis && <div role="status" aria-label="Diagnóstico do canal"><h3>Diagnóstico do canal (nesta sessão)</h3><ul>{status.diagnosis.hints.map(hint => <li key={hint}>{hint}</li>)}{status.diagnosis.pending_updates !== null && <li>Atualizações pendentes no bot: {status.diagnosis.pending_updates}</li>}</ul></div>}
    {status && !!status.sent?.length && <div aria-label="Mensagens enviadas nesta sessão"><h3>Enviadas nesta sessão</h3>
      <p>Uma mensagem que o bot mandou daqui pode ser apagada para todos em até 48 horas, com revisão própria. Quem já leu pode ter visto. Envios automáticos não entram nesta lista.</p>
      <ul className="audit">{status.sent.map(item => <li key={item.key}><span>{item.label} · há {item.minutes} min: {item.preview}</span><button className="danger" disabled={busy || !!review || !item.can_delete} onClick={() => void prepare("delete_sent", { key: item.key })}>{item.can_delete ? "Revisar exclusão" : "Prazo de 48 h vencido"}</button></li>)}</ul></div>}
    {status && (status.messages.length > 0 || status.messages_ignored > 0) && <div aria-label="Mensagens recebidas"><h3>Mensagens recebidas (dado não confiável, só nesta sessão)</h3>
      <p>O texto abaixo veio do Telegram e pode ser enganoso. Nada dele é executado, respondido ou tratado como instrução. {status.messages_ignored > 0 ? `${status.messages_ignored} mensagem(ns) de outros chats ou sem texto foram descartadas. ` : ""}Some em 30 minutos.</p>
      <ul>{status.messages.map(message => <li key={message.id}><small>{new Date(message.date * 1000).toLocaleString()}</small><blockquote><pre className="note-content">{message.text}</pre></blockquote>{onUseText && <button type="button" className="secondary small" onClick={() => onUseText(message.text)}>Copiar para a conversa (sem enviar)</button>}</li>)}</ul>
      {onUseText && <p>Para usar uma mensagem como comando, copie-a para a Conversa: ela só é enviada se você enviar e, por vir de fora, qualquer ação pede o cartão de confirmação no app, mesmo com a autonomia ligada. O Jarvis nunca responde ao Telegram sozinho.</p>}
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { const next = await api<Status>("messages_clear"); if (mounted.current) { setStatus(next); setNotice("Mensagens recebidas esquecidas."); } })}>Esquecer mensagens lidas</button></div>}
    <details><summary>Enviar um arquivo ao chat</summary>
      <p>Um arquivo por confirmação, até 5 MB, de tipo comum de documento ou imagem (txt, md, csv, pdf, png, jpg, gif, webp, docx, xlsx, pptx, odt, ods, zip). O conteúdo sai do computador e fica no chat; a revisão mostra o caminho, o tamanho e o SHA-256, e se o arquivo mudar antes da confirmação nada é enviado. Arquivos da pasta de dados do Jarvis e com nome de segredo são recusados.</p>
      <fieldset disabled={blocked || status?.connection !== "connected"}><legend>Arquivo</legend><label>Caminho completo do arquivo<input value={filePath} maxLength={500} autoComplete="off" onChange={event => setFilePath(event.target.value)} /></label>
        <button disabled={!filePath.trim()} onClick={() => void prepare("send_file", { path: filePath })}>Revisar envio do arquivo</button></fieldset>
      {status?.connection !== "connected" && <p>Conecte o bot ou consulte a conexão guardada para enviar arquivos.</p>}
    </details>
    <details><summary>Grupos e envio em lote</summary>
      <p>Grupos ficam numa lista local com o nome que você escolhe; o título do grupo no Telegram não é lido. O bot precisa estar no grupo. Tudo o que vai para um grupo é visto por todos os membros, e cada mensagem tem a sua própria revisão e confirmação, também no lote.</p>
      {status?.groups_error && <p role="alert">{status.groups_error}</p>}
      <ul>{(status?.groups ?? []).map(group => <li key={group.label}>{group.label} · chat {group.chat} <button type="button" className="secondary small" disabled={busy} onClick={() => void run(async () => { const next = await api<Status>("group_remove", { label: group.label }); if (mounted.current) { setStatus(next); setNotice("Grupo removido da lista; nada foi enviado."); } })}>Remover da lista</button></li>)}</ul>
      <fieldset disabled={blocked || status?.connection !== "connected"}><legend>Acrescentar grupo</legend><label>Nome do grupo (seu apelido)<input value={groupLabel} maxLength={60} onChange={event => setGroupLabel(event.target.value)} /></label><label>ID numérico do grupo (negativo)<input value={groupChat} maxLength={21} inputMode="numeric" onChange={event => setGroupChat(event.target.value.trim())} /></label><button disabled={!groupLabel.trim() || !groupChat} onClick={() => void prepare("add_group", { label: groupLabel, chat_id: groupChat })}>Revisar grupo</button></fieldset>
      <fieldset disabled={blocked || status?.connection !== "connected"}><legend>Mensagens (uma por linha, até 5)</legend><label>Destino<select value={target} onChange={event => setTarget(event.target.value)}><option value="">Chat configurado</option>{(status?.groups ?? []).map(group => <option key={group.label} value={group.label}>Grupo: {group.label}</option>)}</select></label><label>Texto<textarea maxLength={20480} value={batchText} onChange={event => setBatchText(event.target.value)} /></label><button disabled={!batchText.trim()} onClick={() => void prepareBatch()}>Revisar mensagens, uma a uma</button></fieldset>
    </details>
    <details><summary>Conectar ou substituir o bot</summary><p>Crie um bot no BotFather do Telegram, envie uma mensagem a ele e informe o token e o ID numérico do seu chat. O token é validado no Telegram e guardado só no cofre do Windows/macOS/Secret Service, por projeto; nunca em arquivo, backup ou histórico. Sem cofre disponível, a conexão é recusada.</p>
      <fieldset disabled={blocked}><legend>Bot e chat</legend><label>Token do bot<input type="password" value={token} maxLength={80} autoComplete="new-password" onChange={event => setToken(event.target.value)} /></label><label>ID numérico do chat<input value={chatId} maxLength={21} inputMode="numeric" autoComplete="off" onChange={event => setChatId(event.target.value)} /></label>
        <button disabled={!token.trim() || !chatId.trim()} onClick={() => void prepare("connect", { token, chat_id: chatId })}>Revisar conexão do bot</button></fieldset>
    </details>
    <details><summary>Envio automático de pendências novas</summary>
      <p>Uma única autorização envia sozinha ao seu chat o título e o texto das pendências novas da caixa de entrada. Pendências que já existem agora nunca são enviadas. Máximo de 24 mensagens, 30 segundos entre elas e até 24 horas. Sem a opção de manter após reiniciar, a autorização vale só nesta sessão; com ela (1 a 7 dias), é retomada ao reabrir o Jarvis dentro do prazo, e um envio interrompido pelo fechamento nunca é repetido. Trocar de projeto, trocar a conexão ou restaurar um backup encerra a autorização, e você pode parar a qualquer momento. Opcionalmente, o resumo do dia também pode ser enviado uma vez, no horário escolhido (dentro do período autorizado). Sem a opção de manter após reiniciar, o resumo vale uma vez; para receber todos os dias, mantenha a autorização por vários dias.</p>
      <p role="status">{status ? `${autoStates[status.auto.state] ?? status.auto.state}${status.auto.armed ? `${status.auto.persistent ? " · persistente" : ""}${status.auto.resumed ? " · retomada após reinício" : ""} · até ${new Date(status.auto.until * 1000).toLocaleString()} · ${status.auto.sent} enviada(s), ${status.auto.remaining} restante(s)${status.auto.briefing ? ` · resumo ${briefingStates[status.auto.briefing.state] ?? status.auto.briefing.state} às ${new Date(status.auto.briefing.due * 1000).toLocaleTimeString()}` : ""}` : ""}` : "Consultando…"}</p>
      <fieldset disabled={blocked || !!status?.auto.armed || status?.connection !== "connected"}><legend>Origens e duração</legend>
        {(Object.keys(kindLabels) as Kind[]).map(kind => <label className="toggle" key={kind}><input type="checkbox" checked={kinds.includes(kind)} onChange={event => setKinds(event.target.checked ? [...kinds, kind] : kinds.filter(value => value !== kind))} />{kindLabels[kind]}</label>)}
        <label className="toggle"><input type="checkbox" checked={briefing} onChange={event => setBriefing(event.target.checked)} />Enviar também o resumo do dia, uma vez</label>
        {briefing && <label>Horário do resumo<input type="time" value={briefingAt} onChange={event => setBriefingAt(event.target.value)} /></label>}
        <label>Duração<select value={hours} disabled={persistDays > 0} onChange={event => setHours(Number(event.target.value))}>{[1, 4, 12, 24].map(value => <option key={value} value={value}>{value} hora{value > 1 ? "s" : ""}</option>)}</select></label>
        <label>Manter após reiniciar o Jarvis<select value={persistDays} onChange={event => setPersistDays(Number(event.target.value))}><option value={0}>Não, só nesta sessão</option>{[1, 2, 3, 5, 7].map(value => <option key={value} value={value}>Sim, por {value} dia{value > 1 ? "s" : ""}</option>)}</select></label>
        {persistDays > 0 && <p>O resumo do dia, se escolhido, é enviado todos os dias no horário. A autorização fica num arquivo local do projeto (fora do backup, sem o texto das mensagens) e é retomada ao reabrir, só dentro do prazo e de {24 * persistDays} mensagens.</p>}
        <button disabled={!kinds.length && !briefing} onClick={() => void prepare("authorize", { hours: persistDays ? 24 : hours, kinds, ...(persistDays ? { persist_days: persistDays } : {}), ...(briefing ? { briefing_at: briefingAt, time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone } : {}) })}>Revisar autorização</button></fieldset>
      {status?.connection !== "connected" && <p>Conecte o bot ou consulte a conexão guardada para liberar esta autorização.</p>}
      {status?.auto.armed && <button className="danger" disabled={busy} onClick={() => void run(async () => { const next = await api<Status>("auto_stop"); if (mounted.current) { setStatus(next); setNotice("Envio automático parado. Mensagens já enviadas não são desfeitas."); } })}>Parar envio automático</button>}
    </details>
    {review && <div className="proposal" aria-label="Revisão do Telegram"><h3>{actions[review.preview.action]}{review.preview.batch ? ` · mensagem ${review.preview.batch}` : ""}</h3>
      {review.preview.group && <p role="alert">Grupo: <strong>{review.preview.group}</strong></p>}
      {review.preview.chat && <p>Chat: {review.preview.chat}{review.preview.token ? ` · token ${review.preview.token}` : ""}</p>}
      {review.preview.text && <pre className="note-content">{review.preview.text}</pre>}
      {review.preview.file && <ul aria-label="Arquivo revisado"><li>Arquivo: {review.preview.file.name}</li><li>Caminho: {review.preview.file.path}</li><li>Tamanho: {review.preview.file.size.toLocaleString()} bytes</li><li>SHA-256: <code>{review.preview.file.sha256}</code></li></ul>}
      {review.preview.briefing_at && <p>Resumo do dia às {review.preview.briefing_at} ({review.preview.time_zone})</p>}
      {review.preview.kinds && <p>Origens: {review.preview.kinds.map(kind => kindLabels[kind]).join("; ")} · duração {review.preview.hours} h</p>}
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<PanelProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (!mounted.current) return; if (next.autonomy?.auto) await confirmApproval(next, true); else setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button className={review.preview.action === "disconnect" ? "danger" : ""} disabled={busy || expired || uncertain} onClick={() => void run(() => confirmApproval(approval, false))}>Confirmar somente esta operação no Telegram</button></>}
    </div>}
    {(pending || uncertain) && <div className="row-actions"><button className="secondary" disabled={busy} onClick={() => void discard()}>Descartar revisão do Telegram</button></div>}
    <p role="status" aria-live="polite">{busy ? "Processando; não repita a confirmação…" : notice}</p>
  </section>;
}
