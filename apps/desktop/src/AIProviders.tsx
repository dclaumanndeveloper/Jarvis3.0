import { useCallback, useEffect, useRef, useState, type ReactNode, type Dispatch, type SetStateAction } from "react";
import { invoke } from "@tauri-apps/api/core";

import { confirmNote, type NoteProposal, type NoteReceipt } from "./core";

type Profile = { id: string; name: string; provider: string; model: string; url: string };
type LastOutput = { id: string; profile_id: string; profile_name: string; profile_label: string; provider: string; model: string; text: string };
type Config = { profiles: Profile[]; default_id: string; project_id: string; last_output?: LastOutput | null; nvidia_consent?: { chat: boolean; vision: boolean; embeddings: boolean } | null };
type JobStatus = { busy: boolean; job: { id: string; action: string; state: string; receipt: NoteReceipt | null } | null; last_output?: LastOutput | null };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { action: string; profile?: Profile | null; endpoint?: string; text?: string; system?: string; effect?: string; key?: string; max_output_tokens?: number; mode?: string; source_label?: string } };
type RouteHint = { task_kind: string; suggested_profile_id: string; suggested_label: string; provider: string; cloud: boolean; requires_cloud_review: boolean; sensitive_local_only: boolean; reason: string; notice: string };
const names: Record<string, string> = { ollama: "Ollama", llama_cpp: "llama.cpp", vllm: "vLLM", sglang: "SGLang", lmstudio: "LM Studio", openai: "OpenAI", nvidia: "NVIDIA NIM" };
const urls: Record<string, string> = { ollama: "http://127.0.0.1:11434", llama_cpp: "http://127.0.0.1:8080", vllm: "http://127.0.0.1:8000", sglang: "http://127.0.0.1:30000", lmstudio: "http://127.0.0.1:1234", openai: "https://api.openai.com/v1/chat/completions", nvidia: "https://integrate.api.nvidia.com/v1/chat/completions" };
const cloud = (provider: string) => provider === "openai" || provider === "nvidia";

function useProviders(projectId: string, onFinished?: (receipt: NoteReceipt, action: string, sent?: string) => Promise<void>, onBusyChange?: (busy: boolean) => void) {
  const [config, setConfig] = useState<Config | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [settled, setSettled] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now());
  const active = useRef(false), working = useRef(false), pending = useRef<Review | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const jobRef = useRef<string | null>(null);
  const finish = useRef<(receipt: NoteReceipt) => Promise<void>>(async () => {});
  const api = useCallback(<T,>(action: string, parameters: Record<string, unknown> = {}) => invoke<T>("ai_providers", { action, parameters: { ...parameters, project_id: projectId } }), [projectId]);
  const load = useCallback(async () => { const value = await api<Config>("read"); if (active.current) setConfig(value); }, [api]);
  useEffect(() => {
    active.current = true;
    void load().catch(() => { if (active.current) setNotice("Não foi possível carregar provedores. O modo local atual continua disponível."); });
    void api<JobStatus>("status").then(value => { if (active.current && value.busy && value.job) { jobRef.current = value.job.id; setJobId(value.job.id); setSettled(true); } }).catch(() => {});
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => { active.current = false; clearInterval(timer); onBusyChange?.(false); if (jobRef.current) void api("cancel", { job_id: jobRef.current }).catch(() => {}); if (pending.current) void api("discard", { request_id: pending.current.request_id }).catch(() => {}); };
  }, [api, load, onBusyChange]);
  useEffect(() => { onBusyChange?.(busy || !!jobId); }, [busy, jobId, onBusyChange]);
  finish.current = async receipt => {
    if (!active.current) return;
    const previous = pending.current;
    setNotice(receipt.message); setSettled(true);
    if (receipt.state === "confirmed") {
      pending.current = null; setReview(null); setApproval(null);
      try { await onFinished?.(receipt, previous?.preview.action ?? "", previous?.preview.text); await load(); }
      catch { if (active.current) setNotice("Operação confirmada, mas o painel não pôde ser atualizado. Confira o histórico antes de repetir."); }
    }
  };
  useEffect(() => {
    if (!jobId) return;
    let stopped = false, polling = false;
    async function poll() {
      if (polling) return;
      polling = true;
      try {
        const value = await api<JobStatus>("status");
        if (stopped || !active.current || jobRef.current !== jobId) return;
        if (value.job?.id !== jobId) { setNotice("Operação não encontrada; confira histórico e provedor antes de repetir."); jobRef.current = null; setJobId(null); return; }
        if (!value.busy && value.job.receipt) {
          jobRef.current = null; setBusy(true); setJobId(null);
          try { await finish.current(value.job.receipt); } finally { if (active.current) setBusy(false); }
        }
      } catch { if (active.current && !stopped) setNotice("Acompanhamento indisponível; tente cancelar ou feche o aplicativo. O pedido pode ter chegado ao provedor. Não repita o envio."); }
      finally { polling = false; }
    }
    void poll(); const timer = setInterval(() => void poll(), 500);
    return () => { stopped = true; clearInterval(timer); };
  }, [api, jobId]);
  async function work(operation: () => Promise<void>) {
    if (working.current) return;
    working.current = true; setBusy(true);
    try { await operation(); }
    catch { if (active.current) setNotice("Operação indisponível. Confira projeto, perfil, modelo e cofre antes de preparar outra revisão."); }
    finally { working.current = false; if (active.current) setBusy(false); }
  }
  async function prepare(action: string, parameters: Record<string, unknown> = {}) {
    if (jobRef.current) return;
    await work(async () => {
      if (pending.current) await api("discard", { request_id: pending.current.request_id });
      pending.current = null; if (active.current) { setReview(null); setApproval(null); }
      const value = await api<Review>("preview", { ...parameters, action });
      if (!active.current) { void api("discard", { request_id: value.request_id }).catch(() => {}); return; }
      pending.current = value; setReview(value); setApproval(null); setSettled(false); setNotice(""); setDeadline(Date.now() + value.expires_in * 1000); setNow(Date.now());
    });
  }
  async function propose() {
    if (!review || settled || Date.now() >= deadline) return;
    await work(async () => { const result = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (active.current) setApproval(result); });
  }
  async function confirm() {
    if (!approval || settled || Date.now() >= deadline) return;
    await work(async () => {
      setSettled(true);
      let receipt: NoteReceipt;
      try { receipt = await confirmNote(approval.approval_id); }
      catch { if (active.current) setNotice("Resposta perdida. A operação pode ter ocorrido ou gerado cobrança. Confira histórico e provedor; não há nova tentativa automática."); return; }
      if (!active.current) return;
      setNotice(receipt.message);
      if (receipt.state === "dispatched" && receipt.job_id) { jobRef.current = receipt.job_id; setJobId(receipt.job_id); }
      else await finish.current(receipt);
    });
  }
  async function discard() {
    await work(async () => {
      if (pending.current) await api("discard", { request_id: pending.current.request_id });
      if (active.current) { pending.current = null; setReview(null); setApproval(null); setNotice("Revisão fechada; nenhuma operação é repetida. Operações iniciadas não são desfeitas."); }
    });
  }
  async function cancel() { if (jobRef.current) await work(async () => { await api("cancel", { job_id: jobRef.current }); if (active.current) setNotice("Cancelamento solicitado; isso não desfaz envio ou cobrança já iniciados. Aguarde o recibo final."); }); }
  return { api, config, review, approval, busy: busy || !!jobId, requestBusy: busy, jobId, settled, notice, expired: !!review && now >= deadline, prepare, propose, confirm, discard, cancel };
}

function ReviewCard({ flow }: { flow: ReturnType<typeof useProviders> }) {
  const jobControl = flow.jobId && <div role="group" aria-label="Operação de IA em andamento"><p>Operação em andamento; nenhuma confirmação de efeito ainda.</p><button className="secondary" disabled={flow.requestBusy} onClick={() => void flow.cancel()}>Cancelar operação de IA</button></div>;
  if (!flow.review) return <>{jobControl}<p role="status">{flow.notice}</p></>;
  const preview = flow.review.preview;
  const labels: Record<string, string> = { save: "Salvar perfil", remove: "Remover perfil", default: "Escolher padrão", test: "Testar conexão por geração", chat: "Enviar mensagem", compose: "Composição (Etapa 2 revisada)" };
  const isCloudSend = Boolean(preview.profile && cloud(preview.profile.provider) && ["chat", "test", "compose"].includes(preview.action));
  return <aside className="proposal" aria-label="Revisão do provedor de IA"><h3>Confira destino e dados desta operação</h3>
    {jobControl}
    {isCloudSend && <p role="alert"><strong>Isto envia o texto revisado abaixo para fora do seu computador.</strong></p>}
    <p><strong>{labels[preview.action] ?? "Operação de IA"}</strong> · {preview.profile?.name ?? "Modo local atual"}</p>
    {preview.profile && <p>{names[preview.profile.provider]} · {preview.profile.model}</p>}
    {preview.source_label && <p>Origem do trecho na composição: {preview.source_label}</p>}
    <p>Destino: {preview.endpoint}</p><p>{preview.effect}</p>
    {preview.key && <p>Chave: {preview.key}</p>}
    {preview.text && <><strong>Texto exato a enviar</strong><pre className="note-content">{preview.text}</pre></>}
    {preview.system && <details><summary>Instrução de texto enviada junto à mensagem</summary><p>{preview.system}</p><p>Limite de saída: {preview.max_output_tokens} tokens. A cobrança depende do provedor e modelo.</p></details>}
    <p>Esta prévia fica congelada. Alterar o rascunho não altera o envio. Validade de cinco minutos; sair da tela descarta a revisão.</p>
    {flow.expired && <p role="alert">Revisão expirada; feche e prepare outra.</p>}
    <div className="row-actions">{!flow.approval ? <button disabled={flow.busy || flow.settled || flow.expired} onClick={() => void flow.propose()}>Preparar confirmação de IA</button> : <button disabled={flow.busy || flow.settled || flow.expired} onClick={() => void flow.confirm()}>Confirmar somente esta operação de IA</button>}
      <button className="secondary" disabled={flow.busy} onClick={() => void flow.discard()}>Fechar revisão sem repetir</button></div><p role="status">{flow.busy ? "Processando; não repita…" : flow.notice}</p>
  </aside>;
}

export function AIProviders({ projectId, onBusyChange }: { projectId: string; onBusyChange: (busy: boolean) => void }) {
  const blank = { id: "", name: "", provider: "ollama", model: "", url: urls.ollama };
  const [form, setForm] = useState<Profile>(blank), [key, setKey] = useState("");
  const flow = useProviders(projectId, async (_receipt, action) => { if (action === "save") { setForm(blank); setKey(""); } }, onBusyChange);
  const locked = flow.busy || !!flow.review;
  return <section><h2>Provedores de IA</h2><p>Perfis deste projeto. A seleção padrão muda apenas a Conversa; os perfis também podem ser escolhidos em Pesquisa, Reuniões, Visão/Embeddings (somente perfis locais) e Assistente de Planos, sempre com revisão antes do envio.</p>
    <ul className="audit">{flow.config?.profiles.map(p => <li key={p.id}><strong>{p.name} · {names[p.provider]} · {p.model}{flow.config?.default_id === p.id ? " · padrão" : ""}</strong><small>{p.url}</small>
      <div className="row-actions"><button className="secondary" disabled={locked} onClick={() => { setForm(p); setKey(""); }}>Editar perfil {p.name}</button><button className="secondary" disabled={locked} onClick={() => void flow.prepare("test", { profile_id: p.id })}>Revisar teste {p.name}</button><button className="secondary" disabled={locked} onClick={() => void flow.prepare("default", { profile_id: p.id })}>Usar {p.name} como padrão</button><button className="danger" disabled={locked} onClick={() => void flow.prepare("remove", { profile_id: p.id })}>Remover perfil {p.name}</button></div></li>)}</ul>
    {flow.config?.profiles.length === 0 && <p>Nenhum perfil cadastrado. O modo local atual continua disponível.</p>}
    <button className="secondary" disabled={locked} onClick={() => void flow.prepare("default", { profile_id: "" })}>Usar modo local atual como padrão</button>
    <details><summary>{form.id ? "Editar configuração do perfil" : "Cadastrar perfil"}</summary><form onSubmit={event => { event.preventDefault(); void flow.prepare("save", { profile_id: form.id, name: form.name, provider: form.provider, model: form.model, url: form.url, key }).finally(() => setKey("")); }}>
      <label>Nome do perfil<input value={form.name} maxLength={60} required disabled={locked} onChange={e => setForm({ ...form, name: e.target.value })} /></label>
      <label>Provedor<select value={form.provider} disabled={locked || !!form.id} onChange={e => { setForm({ ...form, provider: e.target.value, url: urls[e.target.value] }); setKey(""); }}>{Object.entries(names).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Modelo exato<input value={form.model} maxLength={120} required disabled={locked} onChange={e => setForm({ ...form, model: e.target.value })} /></label>
      <label>Endereço do servidor<input value={form.url} maxLength={200} required disabled={locked || cloud(form.provider)} onChange={e => setForm({ ...form, url: e.target.value })} /></label>
      {cloud(form.provider) && <label>Chave de API — somente no cofre<input type="password" autoComplete="off" value={key} maxLength={512} disabled={locked} onChange={e => setKey(e.target.value)} placeholder="Em edição, deixe vazio para manter a chave" /></label>}
      <p>Salvar não consulta o provedor. Testar envia uma frase fixa após confirmação e pode gerar cobrança. O cofre só é aberto durante uma operação confirmada.</p>
      <div className="row-actions"><button disabled={locked || !flow.config}>Revisar cadastro do perfil</button><button type="button" className="secondary" disabled={locked} onClick={() => { setForm(blank); setKey(""); }}>Novo perfil</button></div>
    </form></details><ReviewCard flow={flow} />
  </section>;
}

export function ProviderChat({ projectId, draft, onDraftChange, disabled, children, onFinished, onBusyChange }: { projectId: string; draft: string; onDraftChange: Dispatch<SetStateAction<string>>; disabled: boolean; children: ReactNode; onFinished: () => Promise<void>; onBusyChange: (busy: boolean) => void }) {
  const flow = useProviders(projectId, async (_receipt, action, sent) => { if (action === "chat" && sent !== undefined) onDraftChange(current => current.trim() === sent ? "" : current); await onFinished(); }, onBusyChange);
  const [choice, setSelected] = useState<string | null>(null);
  const [routeTask, setRouteTask] = useState("chat");
  const [routeHint, setRouteHint] = useState<RouteHint | null>(null);
  const [routeError, setRouteError] = useState("");
  const [composeProfileId, setComposeProfileId] = useState("");
  const [composeMode, setComposeMode] = useState<"review" | "refine" | "compare">("review");
  const [composeText, setComposeText] = useState("");
  const [composeLabel, setComposeLabel] = useState("Etapa 1");
  const [composeStage1Id, setComposeStage1Id] = useState("");
  const [composeInstruction, setComposeInstruction] = useState("");
  const selected = choice ?? flow.config?.default_id ?? "";
  const target = flow.config?.profiles.find(p => p.id === selected);
  const composeTarget = flow.config?.profiles.find(p => p.id === composeProfileId);
  const lastOutput = flow.config?.last_output ?? null;
  const locked = disabled || flow.busy || !!flow.review;

  async function suggestRoute() {
    setRouteError("");
    try {
      const hint = await flow.api<RouteHint>("suggest_route", { task_kind: routeTask, text: draft });
      setRouteHint(hint);
    } catch {
      setRouteError("Não foi possível sugerir rota localmente.");
    }
  }

  async function insertIdentity() {
    try {
      const status = await invoke<{ preface: string }>("identity", { action: "read", parameters: {} });
      let hint = "";
      try {
        const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
        const state = await invoke<{ functional_state: { tone_hint: string } }>("self_report", { days: 30, zone });
        if (state.functional_state.tone_hint) hint = "\nDica de tom (indicador das ações recentes, não é uma ordem): " + state.functional_state.tone_hint;
      } catch { /* the identity text is still inserted */ }
      const text = status.preface + hint;
      onDraftChange(current => (text + "\n\n" + current.replace(status.preface, "").replace(/\nDica de tom \(indicador[^\n]*/, "").trimStart()).slice(0, 4000));
    } catch { /* the message is left as it was */ }
  }

  const standing = target?.provider === "nvidia" && !!flow.config?.nvidia_consent?.chat;
  return <div className="provider-chat">
    {target ? <form className="composer" onSubmit={e => { e.preventDefault(); if (disabled) return; if (standing) { void invoke("always_on", { action: "standing_chat", parameters: { project_id: projectId, profile_id: target.id, text: draft.trim() } }).then(() => { onDraftChange(""); void onFinished(); }).catch(() => {}); } else void flow.prepare("chat", { profile_id: target.id, text: draft.trim() }); }}>
      <p>{standing ? "Consentimento permanente NVIDIA ligado: a mensagem e o histórico recente saem deste computador sem nova confirmação. O modelo não executa ações. Segredos e dados pessoais detectados são mascarados." : cloud(target.provider) ? "Cloud: a mensagem sairá deste computador somente após revisão e confirmação. Pode gerar cobrança." : "Perfil local explícito: revisão antes de cada geração, sem fallback."} {standing ? "Histórico recente entra no envio." : "Neste modo não são enviados histórico, contexto de memória, anexos ou ferramentas; comandos são tratados apenas como texto."}</p>
      <textarea aria-label="Mensagem para o provedor selecionado" maxLength={standing ? 8000 : 4000} value={draft} disabled={locked} onChange={e => onDraftChange(e.target.value)} placeholder="Escreva a mensagem que deseja revisar" />
      <button type="button" className="secondary" disabled={locked} onClick={() => void insertIdentity()}>Inserir identidade no início da mensagem</button>
      <button disabled={locked || !draft.trim()}>{standing ? "Enviar à NVIDIA" : "Revisar envio ao modelo"}</button>
    </form> : children}
    <div className="inline-form">
    <label>Destino da conversa<select value={selected} disabled={locked} onChange={e => setSelected(e.target.value)}><option value="">Modo local atual · comandos e Ollama configurado</option>{flow.config?.profiles.map(p => <option key={p.id} value={p.id}>{p.name} · {names[p.provider]} · {p.model}</option>)}</select></label>
    <label>Tarefa para sugestão<select value={routeTask} disabled={locked} onChange={e => setRouteTask(e.target.value)}>
      <option value="chat">Conversa</option><option value="code">Código</option><option value="research">Pesquisa</option><option value="meeting">Reunião</option><option value="plan">Plano MCP</option><option value="vision">Visão (somente local)</option><option value="embeddings">Embeddings (somente local)</option>
    </select></label>
    <button type="button" className="secondary" disabled={locked} onClick={() => void suggestRoute()}>Sugerir perfil (não envia)</button>
  </div>
    {routeError && <p role="alert">{routeError}</p>}
    {routeHint && <div className="proposal" aria-label="Sugestão de roteamento"><p><strong>Sugestão: {routeHint.suggested_label}</strong>{routeHint.requires_cloud_review ? " · nuvem (requer revisão)" : routeHint.sensitive_local_only ? " · somente local" : ""}</p><p>{routeHint.reason}</p><small>{routeHint.notice}</small>{routeHint.provider !== "none" && <button type="button" className="secondary" disabled={locked} onClick={() => setSelected(routeHint.suggested_profile_id)}>Aplicar sugestão ao seletor</button>}</div>}
    {!!flow.config?.profiles.length && <details><summary>Compor com outro perfil (Etapa 2 revisada)</summary>
      <p>Use o resultado da Etapa 1 (ou cole um trecho) como dado não confiável para revisão, refinamento ou comparação por outro perfil escolhido por você. Nenhuma segunda etapa é disparada sozinha.</p>
      {lastOutput && <button type="button" className="secondary" disabled={locked} onClick={() => { setComposeText(lastOutput.text); setComposeLabel(lastOutput.profile_label); setComposeStage1Id(lastOutput.id); }}>Usar última resposta confirmada ({lastOutput.profile_label})</button>}
      <label>Perfil da Etapa 2<select value={composeTarget?.id ?? ""} disabled={locked} onChange={e => setComposeProfileId(e.target.value)}><option value="">Selecione um perfil…</option>{flow.config.profiles.map(p => <option key={p.id} value={p.id}>{p.name} · {names[p.provider]} · {p.model}{cloud(p.provider) ? " — nuvem" : ""}</option>)}</select></label>
      <label>Modo da Etapa 2<select value={composeMode} disabled={locked} onChange={e => setComposeMode(e.target.value as "review" | "refine" | "compare")}><option value="review">Revisão crítica</option><option value="refine">Refinamento e clareza</option><option value="compare">Comparação e pontos cegos</option></select></label>
      <label>Texto de entrada para Etapa 2 (dado não confiável)<textarea maxLength={4000} value={composeText} disabled={locked} onChange={e => setComposeText(e.target.value)} placeholder="Cole a saída da Etapa 1 ou clique em Usar última resposta confirmada" /></label>
      <label>Instrução para Etapa 2 (opcional)<input maxLength={1000} value={composeInstruction} disabled={locked} onChange={e => setComposeInstruction(e.target.value)} placeholder="Ex.: aponte riscos e omissões" /></label>
      <button type="button" disabled={locked || !composeTarget || !composeText.trim()} onClick={() => void flow.prepare("compose", { profile_id: composeTarget!.id, mode: composeMode, source_text: composeText, source_label: composeLabel, instruction: composeInstruction, stage1_id: composeStage1Id })}>Revisar Etapa 2 (composição)</button>
    </details>}
    <ReviewCard flow={flow} />
  </div>;
}
