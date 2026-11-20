import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Provider = "google" | "outlook";
type Answer = "needsAction" | "accepted" | "declined" | "tentative";
type Action = "connect" | "restore" | "disconnect" | "list" | "calendars" | "create" | "update" | "delete" | "respond" | "clear_history";
type RemoteEvent = { id: string; title: string; body: string; location: string; start: string; end: string; editable: boolean; reason: string; rsvp?: { status: Answer; can_respond: boolean } | null; series?: { master_id: string } | null; series_editable?: boolean };
type EventContent = Pick<RemoteEvent, "title" | "body" | "location" | "start" | "end">;
type Form = { title: string; body: string; location: string; start: string; end: string; zone: string; fold: number; end_fold: number };
type CalendarRef = { id: string; name: string };
type Catalog = { catalog_id: string; partial: boolean; calendars: { id: string; name: string; default: boolean; can_edit: boolean }[] };
type Snapshot = { snapshot_id: string; events: RemoteEvent[]; partial: boolean; query: { start: string; end: string }; calendar: CalendarRef | null };
type Account = { connected: boolean; label: string; writable: boolean; client_id: string; snapshot: Snapshot | null; catalog: Catalog | null };
type Status = { busy: boolean; message: string; configuration_error: string | null; auth_provider: Provider | null; accounts: Record<Provider, Account>; operations: { id: string; provider: Provider; action: Action; state: string; at: string; remote_id: string }[] };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { provider: Provider; action: Action; account?: string; config?: { client_id: string; writable: boolean }; scopes?: string; spec?: EventContent; original?: RemoteEvent; scope?: "occurrence"; calendar?: CalendarRef | null; response?: Exclude<Answer, "needsAction">; notify?: boolean; zone?: string; query?: { start: string; end: string } } };
const names = { google: "Google Calendar", outlook: "Outlook / Microsoft 365" };
const actions: Record<Action, string> = { connect: "Conectar conta", restore: "Carregar conexão salva", disconnect: "Esquecer conexão local", list: "Consultar eventos", calendars: "Listar calendários", create: "Criar evento", update: "Alterar evento", delete: "Excluir evento", respond: "Responder ao convite", clear_history: "Excluir histórico local" };
const answers: Record<Answer, string> = { needsAction: "sem resposta", accepted: "aceito", declined: "recusado", tentative: "talvez" };
const states: Record<string, string> = { claimed: "Iniciada — não confirmada", confirmed: "Confirmada", uncertain: "Incerta — confira o provedor" };
function initialForm(): Form {
  const today = new Date();
  const date = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return { title: "", body: "", location: "", start: date + "T09:00", end: date + "T10:00", zone: Intl.DateTimeFormat().resolvedOptions().timeZone || "America/Sao_Paulo", fold: 0, end_fold: 0 };
}

export function ExternalCalendars({ projectId }: { projectId: string }) {
  const [provider, setProvider] = useState<Provider>("google");
  const [status, setStatus] = useState<Status | null>(null);
  const [clientId, setClientId] = useState(""), [secret, setSecret] = useState(""), [writable, setWritable] = useState(false);
  const [form, setForm] = useState<Form>(initialForm), [editing, setEditing] = useState<RemoteEvent | null>(null), [notifyOrganizer, setNotifyOrganizer] = useState(false), [calendarChoice, setCalendarChoice] = useState(""), [googleCalendar, setGoogleCalendar] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false), locked = useRef(false), polling = useRef(false), epoch = useRef(0);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("external_calendars", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh() {
    if (polling.current) return;
    polling.current = true;
    const version = epoch.current;
    try { const next = await api<Status>("read"); if (mounted.current && version === epoch.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado local. Confira o core antes de repetir."); }
    finally { polling.current = false; }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 2000);
    return () => { mounted.current = false; epoch.current++; clearInterval(timer); void api("discard").catch(() => {}); };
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
        const next = await api<Review>("preview", { ...parameters, provider, action });
        if (mounted.current) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
      } finally { if (mounted.current) setSecret(""); }
    });
  }
  async function discard() {
    await run(async () => {
      epoch.current++; await api("discard");
      if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setEditing(null); setSecret(""); await refresh(); }
    });
  }
  const account = status?.accounts[provider], snapshot = account?.snapshot;
  const pending = review !== null, blocked = busy || pending || !!status?.busy || !status || !!status.configuration_error;
  const expired = !!review && now >= deadline;
  return <section className="external-calendars" aria-label="Calendários externos">
    <h2>Google Calendar e Outlook</h2>
    <p>Contas separadas por projeto. Nenhuma leitura ao abrir; cada envio precisa de revisão e confirmação. Somente calendário principal, sem sincronizar/importar a agenda local.</p>
    <div className="row-actions" role="group" aria-label="Provedor de calendário">{(["google", "outlook"] as const).map(value => <button key={value} className={provider === value ? "" : "secondary"} aria-pressed={provider === value} disabled={busy || pending || !!status?.busy} onClick={() => { setProvider(value); setEditing(null); setClientId(""); setSecret(""); }}>{names[value]}</button>)}</div>
    {status?.configuration_error && <p role="alert">{status.configuration_error}</p>}
    <h3>{names[provider]} · {account?.label ?? "Consultando estado local…"}</h3>
    <p>{account?.connected ? `Conta carregada: ${account.writable ? "leitura e escrita revisadas" : "somente leitura"}.` : "Conta desativada nesta sessão. Conecte uma vez ou carregue explicitamente o cofre salvo."}</p>
    <div className="row-actions"><button className="secondary" disabled={blocked || !!account?.connected} onClick={() => void prepare("restore")}>Revisar carregamento da conexão salva</button><button className="danger" disabled={blocked} onClick={() => void prepare("disconnect")}>Revisar esquecimento da conexão local</button></div>
    <details><summary>Conectar ou substituir conta — configuração OAuth</summary><p>É necessário registrar um aplicativo próprio: Google como Desktop; Microsoft como aplicativo público para contas pessoais/organizacionais, redirect localhost. Não informe senha da conta. Tokens ficam só no cofre do Windows/macOS/Secret Service, nunca em arquivo/ZIP. Sem cofre disponível, a conexão é recusada; sem fallback em texto claro.</p>
      <fieldset disabled={blocked || !!account?.connected}><legend>Aplicativo OAuth de {names[provider]}</legend><label>Client ID<input value={clientId} maxLength={300} autoComplete="off" onChange={event => setClientId(event.target.value)} /></label>{provider === "google" && <label>Client secret do aplicativo Desktop, se exigido<input type="password" value={secret} maxLength={500} autoComplete="new-password" onChange={event => setSecret(event.target.value)} /></label>}<label className="toggle"><input type="checkbox" checked={writable} onChange={event => setWritable(event.target.checked)} />Permitir criar, alterar e excluir eventos simples após revisão</label><button disabled={!clientId.trim()} onClick={() => void prepare("connect", { client_id: clientId.trim(), client_secret: provider === "google" ? secret : "", writable })}>Revisar conexão OAuth</button></fieldset>
      <p>Uma nova conexão substitui a salva desse provedor neste projeto. Para trocar uma conta carregada, esqueça a conexão antes. Esquecer aqui não revoga a permissão no Google/Microsoft; faça isso também no painel de permissões da conta quando necessário.</p>
    </details>
    {status?.auth_provider && <div className="proposal"><p role="status">Aguardando login de {names[status.auth_provider]} no navegador do sistema (até cinco minutos). Confira a conta e as permissões antes de autorizar.</p><button disabled={busy} onClick={() => void run(async () => { const result = await api<{ message: string }>("open", { provider: status.auth_provider }); if (mounted.current) setNotice(result.message); })}>Abrir login no navegador do sistema</button></div>}
    <fieldset className="agenda-form" disabled={blocked || !account?.connected}><legend>{editing ? "Alterar evento selecionado" : "Consultar ou preparar evento simples"}</legend>
      <label>Título do evento<input maxLength={200} value={form.title} onChange={event => setForm({ ...form, title: event.target.value })} /></label>
      <label>Início local<input type="datetime-local" step="1" value={form.start} onChange={event => setForm({ ...form, start: event.target.value })} /></label><label>Fim local<input type="datetime-local" step="1" value={form.end} onChange={event => setForm({ ...form, end: event.target.value })} /></label>
      <label>Fuso IANA<input maxLength={100} value={form.zone} onChange={event => setForm({ ...form, zone: event.target.value })} /></label>
      <details><summary>Descrição, local e horários ambíguos</summary><label>Descrição<textarea maxLength={2000} value={form.body} onChange={event => setForm({ ...form, body: event.target.value })} /></label><label>Local<input maxLength={300} value={form.location} onChange={event => setForm({ ...form, location: event.target.value })} /></label><label>Início em horário de verão repetido<select value={form.fold} onChange={event => setForm({ ...form, fold: Number(event.target.value) })}><option value={0}>Primeira ocorrência</option><option value={1}>Segunda ocorrência</option></select></label><label>Fim em horário de verão repetido<select value={form.end_fold} onChange={event => setForm({ ...form, end_fold: Number(event.target.value) })}><option value={0}>Primeira ocorrência</option><option value={1}>Segunda ocorrência</option></select></label></details>
      {provider === "outlook" && <div><label>Calendário a consultar (somente consulta)<select value={calendarChoice} onChange={event => setCalendarChoice(event.target.value)}><option value="">Calendário principal</option>{(account?.catalog?.calendars ?? []).filter(item => !item.default).map(item => <option key={item.id} value={item.id}>{item.name}{item.can_edit ? "" : " (só leitura)"}</option>)}</select></label>
        <button type="button" className="secondary" disabled={blocked || !account?.connected} onClick={() => void prepare("calendars")}>Revisar lista de calendários da conta</button>{account?.catalog?.partial && <small>Lista parcial: há mais calendários além dos 50 mostrados.</small>}</div>}
      {provider === "google" && <label>ID de outro calendário (opcional, somente consulta)<input value={googleCalendar} maxLength={200} autoComplete="off" placeholder="ex.: equipe@group.calendar.google.com" onChange={event => setGoogleCalendar(event.target.value.trim())} /></label>}
      <div className="row-actions"><button className="secondary" disabled={!form.start || !form.end || !form.zone} onClick={() => void prepare("list", { ...form, calendar: provider === "outlook" ? calendarChoice : googleCalendar })}>Revisar consulta deste período</button><button disabled={!account?.writable || !form.title.trim() || !form.start || !form.end || !form.zone} onClick={() => void prepare(editing ? "update" : "create", { ...form, ...(editing ? { event_id: editing.id, snapshot_id: snapshot?.snapshot_id } : {}) })}>Revisar {editing ? "alteração do evento" : "criação do evento"}</button>{editing && <button className="secondary" onClick={() => setEditing(null)}>Voltar para novo evento</button>}</div>
    </fieldset>
    <p>Consulta limitada a 31 dias/50 eventos e válida em RAM por cinco minutos. Escritas: evento simples de até sete dias, sem participantes, série ou chamada online. Novos eventos não configuram lembretes; preferências do provedor podem produzir avisos próprios. Horários inexistentes são recusados; confira offsets na revisão.</p>
    {snapshot && <div><h3>Eventos consultados · {names[provider]}</h3><p>{snapshot.query.start} até {snapshot.query.end}</p>{snapshot.calendar && <p role="status">Calendário: {snapshot.calendar.name} — somente consulta; editar, excluir e responder ficam só no calendário principal.</p>}{snapshot.partial && <p role="alert">Resultado parcial: há mais eventos. Reduza o período; o Jarvis não busca próximas páginas automaticamente.</p>}{snapshot.events.length === 0 && <p>Nenhum evento retornado neste recorte.</p>}<ul className="audit">{snapshot.events.map(item => <li key={item.id}><strong>{item.title}</strong><span>{item.start} → {item.end}</span><details><summary>Conteúdo do evento (dados externos)</summary><p className="note-content">{item.body}</p><p>{item.location}</p><small className="research-url">ID: {item.id}</small></details>{!item.editable && !item.series_editable && !item.rsvp?.can_respond && <small>Somente consulta. {item.reason}</small>}{item.series_editable && <small>Ocorrência de uma série recorrente: só esta ocorrência pode ser alterada. A série e as outras ocorrências não são tocadas; excluir não está disponível.</small>}{item.rsvp?.can_respond && <div><small>Convite recebido · sua resposta: {answers[item.rsvp.status]}. Só a sua resposta é alterada; convidados e organizador não são lidos nem editados.</small><label className="toggle"><input type="checkbox" checked={notifyOrganizer} onChange={event => setNotifyOrganizer(event.target.checked)} />Avisar o organizador da minha resposta (envia uma notificação)</label><div className="row-actions">{(["accepted", "tentative", "declined"] as const).filter(choice => choice !== item.rsvp?.status).map(choice => <button key={choice} className="secondary" disabled={blocked || !account?.writable} onClick={() => void prepare("respond", { event_id: item.id, snapshot_id: snapshot.snapshot_id, response: choice, notify: notifyOrganizer })}>Revisar resposta: {answers[choice]}</button>)}</div></div>}<div className="row-actions"><button className="secondary" disabled={blocked || !(item.editable || item.series_editable) || !account?.writable} onClick={() => { setEditing(item); setForm({ title: item.title, body: item.body, location: item.location, start: item.start.replace("Z", "").slice(0, 19), end: item.end.replace("Z", "").slice(0, 19), zone: "UTC", fold: 0, end_fold: 0 }); }}>{item.series_editable ? "Selecionar esta ocorrência para editar (UTC)" : "Selecionar para editar (UTC)"}</button><button className="danger" disabled={blocked || !item.editable || !account?.writable} onClick={() => void prepare("delete", { event_id: item.id, snapshot_id: snapshot.snapshot_id })}>Revisar exclusão do evento</button></div></li>)}</ul></div>}
    {review && <div className="proposal" aria-label="Revisão de calendário externo"><h3>{actions[review.preview.action]} · {names[review.preview.provider]}</h3><p>Destino: {review.preview.calendar ? `calendário “${review.preview.calendar.name}” (somente consulta)` : "calendário principal"} de {review.preview.account ?? "conta a carregar/autorizar explicitamente"}.</p>{review.preview.action === "calendars" && <p>Lista os nomes e IDs dos calendários da conta (até 50), só leitura. O resultado fica em memória por cinco minutos e não é gravado.</p>}{review.preview.config && <><p>Client ID: {review.preview.config.client_id} · {review.preview.config.writable ? "Leitura e escrita" : "Somente leitura"}</p><p className="research-url">Permissões OAuth: {review.preview.scopes}</p><p>Login usa PKCE e callback local; após consentir, troca o código, verifica identidade e salva no cofre. Não altera eventos.</p></>}{review.preview.query && <p>Consultar até 50 eventos: {review.preview.query.start} → {review.preview.query.end}. Nenhuma escrita em evento.</p>}{review.preview.action === "update" && review.preview.scope === "occurrence" && <p role="alert">Altera SOMENTE esta ocorrência da série. A série e as outras ocorrências não são alteradas.</p>}{review.preview.action === "respond" && review.preview.response && <p role="alert">Responder como <strong>{answers[review.preview.response]}</strong>. {review.preview.notify ? "O organizador será avisado por notificação do provedor." : "Nenhuma notificação será pedida ao organizador; o provedor ainda pode mostrar sua resposta a ele."}</p>}{review.preview.original && <details open><summary>Evento anterior revisado</summary><EventText event={review.preview.original} /></details>}{review.preview.spec && <><h4>Dados que serão enviados</h4><EventText event={review.preview.spec} /><p>Fuso de entrada: {review.preview.zone}; horários acima em UTC.</p></>}<p>Renovação OAuth pode ocorrer no envio confirmado. Escritas incluem releitura de versão e verificação final; erro/timeout pode ser incerto e nunca será reenviado automaticamente.</p>{review.preview.action === "delete" && <p role="alert">Excluir remove este evento do provedor; não há desfazer automático.</p>}{review.preview.action === "disconnect" && <p>Remove tokens locais deste provedor/projeto. Não exclui eventos nem revoga consentimento no site.</p>}{review.preview.action === "restore" && <p>Desbloqueia somente o cofre local, sem consulta externa. Não habilita sincronização automática.</p>}{review.preview.action === "clear_history" && <p role="alert">Apaga registros locais deste provedor, inclusive resultados incertos. Confira o calendário primeiro; nenhuma operação externa será desfeita.</p>}
      <p>{expired ? "Revisão expirada. Descarte e prepare novamente." : `Validade: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar aprovação desta operação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || uncertain || expired} onClick={() => void run(async () => {
        epoch.current++;
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(receipt.message); setReview(null); setApproval(null); setEditing(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a operação pode ter ocorrido. Confira histórico e provedor antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar somente esta operação no calendário</button></>}
    </div>}
    <div className="row-actions"><button className="secondary" disabled={busy} onClick={() => void refresh()}>Atualizar estado local dos calendários</button>{(pending || status?.busy || snapshot || uncertain) && <button className="secondary" disabled={busy} onClick={() => void discard()}>{status?.busy ? "Cancelar operação de calendário" : "Descartar revisão e consulta em RAM"}</button>}</div>
    <p role="status">{notice}</p><p aria-live="polite">{status?.message}</p>
    <details><summary>Histórico local de operações — {names[provider]}</summary><p>Registro/IDs entram no ZIP; tokens e conteúdos consultados não. Iniciada não significa confirmada. Um resultado incerto exige conferir o provedor antes de autorizar outra operação.</p><ul className="audit">{status?.operations.filter(item => item.provider === provider).map(item => <li key={item.id}><strong>{actions[item.action]} · {states[item.state] ?? item.state}</strong><span>{item.at}</span><small className="research-url">Operação/transactionId: {item.id} · ID remoto: {item.remote_id || "não disponível"}</small></li>)}</ul><button className="danger" disabled={blocked} onClick={() => void prepare("clear_history")}>Revisar exclusão do histórico deste provedor</button></details>
  </section>;
}

function EventText({ event }: { event: EventContent }) {
  return <div><p><strong>{event.title}</strong></p><p>{event.start} → {event.end}</p><p className="note-content">{event.body}</p><p>Local: {event.location || "não informado"}</p></div>;
}
