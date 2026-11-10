import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Snapshot = { title: string; text: string; truncated: boolean; checked_at: string; sha256: string; extractor_version: number };
type Monitor = { id: string; title: string; url: string; enabled: boolean; revision: number; created_at: string; baseline: Omit<Snapshot, "text"> | null };
type Reference = Omit<Monitor, "baseline"> & { baseline: Snapshot | null };
type Candidate = { monitor_id: string; monitor_title: string; url: string; baseline: Snapshot | null; current: Snapshot; comparison: { kind: "first" | "same" | "changed" | "extractor_changed"; diff: string; diff_truncated: boolean }; candidate_id: string; candidate_hash: string; expires_in: number };
type Action = "create" | "check" | "adopt" | "pause" | "resume" | "delete" | "schedule" | "unschedule" | "clear_alerts";
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { action: Action; title?: string; url?: string; monitor?: Reference; snapshot?: Snapshot; interval?: number; count?: number } };
type Schedule = { state: string; armed: boolean; due: number; remaining: number; interval: number; last_checked: number };
const scheduleStates: Record<string, string> = { scheduled: "Agendada", running: "Verificando", completed: "Concluída", stopped: "Parada", missed: "Horário perdido — revisar", uncertain: "Resultado incerto — revisar" };
type Status = { state: string; busy: boolean; message: string; monitors: Monitor[]; candidate: Candidate | null; configuration_error: string | null; schedules: { items: Record<string, Schedule>; alert_count: number; error: string | null } };
const labels: Record<Action, string> = { create: "Cadastrar monitor", check: "Verificar mudanças agora", adopt: "Salvar como referência", pause: "Pausar monitor", resume: "Retomar monitor", delete: "Excluir monitor e referência", schedule: "Autorizar programação limitada", unschedule: "Parar programação", clear_alerts: "Excluir alertas de páginas" };

export function PageMonitors({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [title, setTitle] = useState(""), [url, setUrl] = useState("");
  const [interval, setIntervalMinutes] = useState(60), [count, setCount] = useState(4);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [reference, setReference] = useState<Reference | null>(null);
  const [notice, setNotice] = useState(""), [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false);
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const active = useRef(false), working = useRef(false), reading = useRef(false), epoch = useRef(0);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("page_monitors", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    const version = epoch.current;
    try {
      const next = await api<Status>("read");
      if (active.current && version === epoch.current) setStatus(next);
    } catch { if (active.current) setNotice("Não foi possível consultar o monitoramento. Confira o core antes de repetir uma ação."); }
    finally { reading.current = false; }
  }
  useEffect(() => {
    active.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 2000);
    return () => { active.current = false; epoch.current++; clearInterval(timer); void api("discard").catch(() => {}); };
  }, [projectId]);
  async function run(task: () => Promise<void>) {
    if (working.current) return;
    working.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (active.current) setNotice(String(error).slice(0, 400)); }
    finally { working.current = false; if (active.current) setBusy(false); }
  }
  async function prepare(action: Action, parameters: object = {}) {
    await run(async () => {
      const next = await api<Review>("preview", { action, ...parameters });
      if (!active.current) return;
      setReview(next); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); setApproval(null); setUncertain(false);
    });
  }
  async function discard() {
    await run(async () => {
      epoch.current++; await api("discard");
      if (!active.current) return;
      setReview(null); setApproval(null); setReference(null); setUncertain(false);
      setStatus(previous => previous ? { ...previous, candidate: null } : previous);
      await refresh();
    });
  }
  const pending = !!review || !!approval;
  const blocked = busy || pending || !!status?.busy || !status || !!status.configuration_error;
  const expired = !!review && now >= deadline;
  const candidate = status?.candidate;
  return <div className="page-monitors research-layout">
    <section><h2>Monitoramento de páginas</h2><p>Cadastre até dez URLs HTTPS públicas. Cadastro e abertura do painel não autorizam rede. Verifique manualmente ou autorize uma programação limitada para este projeto aberto. Sem login, scripts, IA, serviço com aplicativo fechado ou ações de páginas.</p>
      <p>Cadastros e referências adotadas são salvos neste projeto e no backup ZIP, sem criptografia. Leituras/diferenças ainda não adotadas ficam em RAM e são descartadas ao sair ou substituídas por outra leitura programada. Não use URLs com segredos nem guarde conteúdo sensível sem considerar essa persistência.</p>
      {status?.configuration_error && <p role="alert">{status.configuration_error}</p>}
      {status?.schedules?.error && <p role="alert">{status.schedules.error}</p>}
      <details><summary>Programação e alertas na caixa local</summary><p>Requer referência salva e pesquisa externa habilitada. Primeira leitura após um intervalo; até 24 leituras autorizadas nesta sessão. Erro, cancelamento, reinício, alteração da referência/configuração ou atraso maior que 60 segundos param a sequência. Não recupera horários perdidos. A referência nunca é atualizada automaticamente.</p><fieldset disabled={blocked}><legend>Limites para a próxima autorização</legend><label>Intervalo em minutos (15–1440)<input type="number" min={15} max={1440} value={interval} onChange={event => setIntervalMinutes(Number(event.target.value))} /></label><label>Quantidade de verificações (1–24)<input type="number" min={1} max={24} value={count} onChange={event => setCount(Number(event.target.value))} /></label></fieldset><p>Alertas em Produtividade → Caixa de entrada. Deduplicados por referência e conteúdo; sem notificação Windows ou conteúdo remoto no alerta. Até 100 alertas por projeto, incluídos no backup. Ao atingir o limite, a programação para.</p></details>
      <fieldset disabled={blocked}><legend>Novo cadastro — sem leitura externa</legend><label>Nome do monitor<input maxLength={100} value={title} onChange={event => setTitle(event.target.value)} /></label><label>URL pública para monitorar<input maxLength={2048} value={url} placeholder="https://example.org/pagina" onChange={event => setUrl(event.target.value)} /></label><button disabled={!title.trim() || !url.trim() || (status?.monitors.length ?? 0) >= 10} onClick={() => void prepare("create", { title, url })}>Revisar cadastro</button></fieldset>
      <ul className="monitor-list">{status?.monitors.length === 0 && <li>Nenhum monitor cadastrado.</li>}{status?.monitors.map(item => <li key={item.id}><div><h3>{item.title} <small>· {item.enabled ? "Ativo para verificações manuais" : "Pausado"}</small></h3><p className="research-url">{item.url}</p><small>{item.baseline ? `Referência de ${item.baseline.checked_at}${item.baseline.truncated ? " · texto limitado" : ""}` : "Sem referência salva: confirme uma leitura e revise antes de adotá-la."}</small></div><div className="row-actions"><button disabled={blocked || !item.enabled} onClick={() => void prepare("check", { monitor_id: item.id })}>Verificar mudanças agora</button><button className="secondary" disabled={blocked || !item.baseline} onClick={() => void run(async () => { const next = await api<Reference>("reference", { monitor_id: item.id }); if (active.current) setReference(next); })}>Ver referência salva</button><button className="secondary" disabled={blocked} onClick={() => void prepare(item.enabled ? "pause" : "resume", { monitor_id: item.id })}>{item.enabled ? "Pausar" : "Retomar"}</button><button className="danger" disabled={blocked} onClick={() => void prepare("delete", { monitor_id: item.id })}>Excluir monitor</button></div></li>)}</ul>
      <ul className="monitor-list">{status?.monitors.map(item => { const schedule = status.schedules?.items[item.id]; return <li key={item.id}><h3>Programação · {item.title}</h3>{schedule ? <p>Estado: {schedule.state === "scheduled" && !schedule.armed ? "Parada nesta sessão — revisar" : scheduleStates[schedule.state] ?? schedule.state} · Restantes: {schedule.remaining} · Intervalo: {schedule.interval} min · {schedule.state === "scheduled" && schedule.armed ? "Próximo horário previsto" : "Horário registrado"}: {new Date(schedule.due * 1000).toLocaleString("pt-BR")}{schedule.last_checked ? ` · Última leitura concluída: ${new Date(schedule.last_checked * 1000).toLocaleString("pt-BR")}` : ""}</p> : <p>Sem programação autorizada.</p>}<div className="row-actions"><button className="secondary" disabled={blocked || !item.enabled || !item.baseline || !Number.isInteger(interval) || interval < 15 || interval > 1440 || !Number.isInteger(count) || count < 1 || count > 24} onClick={() => void prepare("schedule", { monitor_id: item.id, interval, count })}>Revisar programação</button>{schedule && <button className="secondary" disabled={blocked} onClick={() => void prepare("unschedule", { monitor_id: item.id })}>Parar programação</button>}</div></li>; })}</ul>
      <div className="row-actions"><button className="secondary" disabled={busy} onClick={() => void refresh()}>Atualizar estado dos monitores</button>{(pending || status?.busy || candidate || uncertain) && <button className="secondary" disabled={busy} onClick={() => void discard()}>{status?.busy ? "Cancelar verificação" : "Descartar revisão e leitura temporária"}</button>}</div>
      <p>Alertas de páginas salvos: {status?.schedules?.alert_count ?? 0}/100. Resolver/adiar fica em Produtividade; excluir aqui remove esses alertas da caixa, sem desfazer.</p><button className="danger" disabled={blocked || !status?.schedules?.alert_count} onClick={() => void prepare("clear_alerts")}>Revisar exclusão dos alertas de páginas</button>
      {notice && <p role="status">{notice}</p>}<p aria-live="polite">Estado atual: {status?.message ?? "Consultando estado local…"}</p>
    </section>
    {reference && <section aria-label="Referência salva"><h2>Referência salva · {reference.title}</h2><p className="research-url">{reference.url}</p><SnapshotText snapshot={reference.baseline} /><button className="secondary" onClick={() => setReference(null)}>Fechar referência</button></section>}
    {candidate && <section aria-label="Resultado da comparação"><h2>{candidate.monitor_title} · leitura comparada</h2><p className="research-url">{candidate.url}</p><p role={candidate.comparison.kind === "changed" ? "alert" : "status"}>{candidate.comparison.kind === "first" ? "Primeira leitura: nenhuma referência foi salva automaticamente." : candidate.comparison.kind === "same" ? "Texto/metadados extraídos iguais à referência; isso não comprova que a página inteira não mudou." : candidate.comparison.kind === "extractor_changed" ? "Versão do extrator mudou; revise a cobertura antes de comparar/adotar." : "Mudança no texto ou metadados extraídos. A referência anterior permanece salva."}</p><p>Comparação limitada ao texto extraído (até 12.000 caracteres), título e indicadores de corte. Sem conteúdo dinâmico, imagens ou CSS. HTTP, bloqueio ou erro não são interpretados como mudança.</p>
      <div className="monitor-comparison"><div><h3>Referência anterior</h3><SnapshotText snapshot={candidate.baseline} /></div><div><h3>Leitura atual</h3><SnapshotText snapshot={candidate.current} /></div></div>
      {candidate.comparison.diff && <details open><summary>Diferenças textuais (+ adicionado, − removido)</summary><pre className="note-content monitor-text">{candidate.comparison.diff}</pre></details>}{candidate.comparison.diff_truncated && <p role="alert">A prévia de diferenças foi limitada a 16.000 caracteres. Confira os textos completos extraídos acima.</p>}
      <p>Leitura temporária válida por aproximadamente {candidate.expires_in} segundos. Adotar grava o texto e substitui a referência anterior no projeto/ZIP.</p><button disabled={blocked || candidate.expires_in <= 0} onClick={() => void prepare("adopt", { candidate_id: candidate.candidate_id, candidate_hash: candidate.candidate_hash })}>Revisar adoção como referência</button>
    </section>}
    {review && <section aria-label="Revisão de monitoramento"><h2>{labels[review.preview.action]}</h2><p>{review.preview.monitor?.title ?? review.preview.title}</p><p className="research-url">{review.preview.monitor?.url ?? review.preview.url}</p>
      {review.preview.action === "schedule" && <p role="alert">Autorizar até {review.preview.count} GETs HTTPS, um a cada {review.preview.interval} minutos. Primeiro somente após esse intervalo. O destino pode registrar IP/URL. Persistir alertas na caixa local e backup; sem alterar referência. Válido só nesta sessão/projeto aberto. Erro, atraso, cancelamento ou reinício exigem nova autorização. Não há repetição automática.</p>}
      {review.preview.action === "schedule" ? <p>Confirme somente se concordar com essa sequência finita de leituras. Cancelar uma leitura já enviada não desfaz seu acesso no destino.</p> : review.preview.action === "check" ? <p>Um GET HTTPS, até 512 KiB e 20 segundos, sujeito a bloqueios de IP privado, MIME e redirecionamento. O destino pode registrar IP e URL. Habilite a pesquisa externa na área Pesquisa e síntese. Nenhuma referência será gravada por esta leitura.</p> : review.preview.action === "adopt" ? <><p role="alert">Salvar este texto externo em arquivo local/backup ZIP, substituindo a referência anterior. Não há desfazer automático; considere um backup antes.</p><SnapshotText snapshot={review.preview.snapshot ?? null} open /></> : <p>Nenhuma leitura externa. {review.preview.action === "clear_alerts" ? "Excluir todos os alertas de páginas deste projeto/caixa, sem desfazer. Referências e programações preservadas." : review.preview.action === "delete" ? "Excluir remove este cadastro e sua referência salva, sem desfazer automático." : review.preview.action === "resume" ? "Retomar não executa uma verificação." : "A referência existente permanece preservada."}</p>}
      <p>{expired ? "Revisão expirada; descarte e prepare novamente." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (active.current) setApproval(next); })}>Preparar aprovação de monitoramento</button>}
      {approval && <div className="proposal"><p>{approval.summary}</p><button disabled={busy || uncertain || expired} onClick={() => void run(async () => {
        epoch.current++;
        try { const receipt = await confirmNote(approval.approval_id); if (!active.current) return; setNotice(receipt.message); setReview(null); setApproval(null); setReference(null); if (review.preview.action === "create" && receipt.state === "confirmed") { setTitle(""); setUrl(""); } await refresh(); }
        catch { if (active.current) { setUncertain(true); setNotice("Resultado indisponível. Leitura/gravação pode ter ocorrido; confira estado, referência e auditoria antes de repetir. Não haverá nova tentativa automática."); } }
      })}>Confirmar somente esta operação</button></div>}
      <button className="secondary" disabled={busy} onClick={() => void discard()}>Descartar revisão de monitoramento</button>
    </section>}
  </div>;
}

function SnapshotText({ snapshot, open = false }: { snapshot: Snapshot | null; open?: boolean }) {
  if (!snapshot) return <p>Sem referência anterior.</p>;
  return <><p>{snapshot.title}</p><small>Leitura: {snapshot.checked_at} · extrator {snapshot.extractor_version}{snapshot.truncated ? " · texto limitado" : ""}</small><small className="monitor-hash">Hash: {snapshot.sha256}</small><details open={open}><summary>Texto extraído ({snapshot.text.length} caracteres)</summary><pre className="note-content monitor-text">{snapshot.text}</pre></details></>;
}
