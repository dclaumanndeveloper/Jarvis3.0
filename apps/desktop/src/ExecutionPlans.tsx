import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { PlanAssistant } from "./PlanAssistant";

type DraftStep = { server: string; tool: string; arguments: Record<string, unknown> };
type Step = DraftStep & { id: string; state: "pending" | "running" | "responded" | "uncertain" | "reviewed"; note: string; call_id?: string };
type Plan = { id: string; title: string; state: "active" | "paused" | "cancelled" | "completed"; revision: number; steps: Step[]; created_at: string };
type Snapshot = { plans: Plan[]; mcp: { enabled: boolean; validator_available: boolean; busy: boolean; message: string; catalog: Record<string, { tools: { name: string; inputSchema: Record<string, unknown> }[] }>; last_call: { id: string; state: string; result: unknown } | null } };
const planLabels = { active: "Ativo", paused: "Pausado", cancelled: "Cancelado", completed: "Todas as etapas revisadas" };
const stepLabels = { pending: "Pendente de aprovação", running: "Em andamento", responded: "Resposta recebida; revisão necessária", uncertain: "Efeito incerto; conferir antes de prosseguir", reviewed: "Revisada pelo usuário" };

export function ExecutionPlans() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [title, setTitle] = useState("");
  const [draft, setDraft] = useState<DraftStep[]>([]);
  const [server, setServer] = useState("");
  const [tool, setTool] = useState("");
  const [args, setArgs] = useState("{}");
  const [selected, setSelected] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [creatorOpen, setCreatorOpen] = useState(false);
  const active = useRef(false);
  const reading = useRef(false);
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await invoke<Snapshot>("execution_plans", { action: "read" }); if (active.current) { setData(next); setError(""); setSelected(current => current || next.plans.at(-1)?.id || ""); } }
    catch { if (active.current) setError("Não foi possível ler os planos. Confira o core/arquivo; não repita uma chamada cujo resultado ficou incerto."); }
    finally { reading.current = false; }
  }
  useEffect(() => { active.current = true; void refresh(); const timer = setInterval(() => void refresh(), 5000); return () => { active.current = false; clearInterval(timer); }; }, []);
  const plan = data?.plans.find(item => item.id === selected);
  const next = plan?.steps.find(item => item.state !== "reviewed");
  const blocked = busy || !!proposal || !!error;
  async function prepare(action: string, extra: Record<string, unknown> = {}) {
    if (busy || proposal) return;
    setBusy(true);
    try {
      const parameters = action === "create" ? { action, title, steps: draft } : { action, plan_id: plan?.id, revision: plan?.revision, ...extra };
      const value = await invoke<NoteProposal>("execution_plans", { action: "propose", parameters });
      if (active.current) setProposal(value);
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setProposal(null); setNotice(receipt.message); await refresh(); } }
    catch { if (active.current) { setProposal(null); setNotice("Não confirmado. Confira o estado do plano e os efeitos externos antes de repetir."); } }
    finally { if (active.current) setBusy(false); }
  }
  async function discard() {
    setBusy(true);
    try { await invoke("execution_plans", { action: "discard" }); if (active.current) setProposal(null); }
    catch { if (active.current) setNotice("Não foi possível invalidar as revisões. Não confirme uma chamada que pretendia descartar."); }
    finally { if (active.current) setBusy(false); }
  }
  async function addStep() {
    if (busy || proposal) return;
    setBusy(true);
    try {
      const value = JSON.parse(args);
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error();
      await invoke("local_mcp", { action: "validate", parameters: { server, tool, arguments: value } });
      if (active.current) { setDraft(current => [...current, { server, tool, arguments: value }]); setArgs("{}"); setNotice(""); }
    } catch { if (active.current) setNotice("Não foi possível validar esta etapa. Confira argumentos, schema e validador em Sistema → MCP local."); }
    finally { if (active.current) setBusy(false); }
  }
  const tools = data?.mcp.catalog[server]?.tools ?? [];
  const definition = tools.find(item => item.name === tool);
  const last = data?.mcp.last_call;
  const planResult = last && plan?.steps.some(item => item.call_id === last.id) ? last : null;
  return <section className="wide"><h2>Planos de execução revisáveis</h2><p>Planos MCP lineares, sem execução em lote, avanço automático ou repetição. Cada etapa exige confirmação e revisão humana do resultado. A resposta do servidor não comprova efeitos externos.</p>
    <button disabled={busy || !!proposal} onClick={() => void refresh()}>Atualizar planos</button>{error && <p role="alert">{error}</p>}
    {data && !data.mcp.enabled && <p>Primeiro habilite e descubra servidores em Sistema → MCP local.</p>}{data && !data.mcp.validator_available && <p>Instale o validador de argumentos em Sistema → MCP local antes de executar etapas.</p>}
    {data && <PlanAssistant catalog={data.mcp.catalog} disabled={blocked || !data.mcp.validator_available || data.mcp.busy} onUseDraft={value => { setTitle(value.title); setDraft(value.steps); setCreatorOpen(true); setNotice("Rascunho da IA copiado ao editor. Revise argumentos e salve separadamente; nada foi executado."); }} />}
    <details open={creatorOpen} onToggle={event => setCreatorOpen(event.currentTarget.open)}><summary>Criar plano manual ou revisar sugestão da IA (sem iniciar ferramentas)</summary><p>Argumentos e notas serão salvos em plans.json e no backup do projeto, sem criptografia. Não coloque credenciais ou dados que não deseja persistir. O botão de adicionar valida a etapa sem iniciar servidor; argumentos e vínculos serão conferidos novamente ao revisar cada chamada.</p><label>Título<input maxLength={200} value={title} disabled={blocked} onChange={event => setTitle(event.target.value)} /></label><div className="inline-form"><label>Servidor<select value={server} disabled={blocked} onChange={event => { setServer(event.target.value); setTool(""); }}><option value="">Selecione</option>{Object.keys(data?.mcp.catalog ?? {}).map(name => <option key={name}>{name}</option>)}</select></label><label>Ferramenta<select value={tool} disabled={blocked} onChange={event => setTool(event.target.value)}><option value="">Selecione</option>{tools.map(item => <option key={item.name}>{item.name}</option>)}</select></label></div>
      {definition && <details><summary>Schema recebido</summary><pre className="note-content">{JSON.stringify(definition.inputSchema, null, 2)}</pre></details>}<label>Argumentos da nova etapa<textarea rows={6} maxLength={32000} value={args} disabled={blocked} onChange={event => setArgs(event.target.value)} /></label><button disabled={blocked || !definition || draft.length >= 20 || !data?.mcp.validator_available || data.mcp.busy} onClick={() => void addStep()}>Validar e adicionar ao rascunho</button>
      <ol>{draft.map((step, index) => <li key={index}><strong>{step.server}/{step.tool}</strong><pre className="note-content">{JSON.stringify(step.arguments, null, 2)}</pre><button disabled={blocked} onClick={() => setDraft(current => current.filter((_, position) => position !== index))}>Remover do rascunho</button></li>)}</ol><p>{draft.length}/20 etapas. A ordem mostrada será preservada e não poderá ser editada depois de salvar.</p><button disabled={blocked || !title.trim() || !draft.length || !data?.mcp.enabled || data.mcp.busy} onClick={() => void prepare("create")}>Revisar salvamento do plano</button>
    </details>
    <label>Plano salvo<select value={selected} disabled={blocked} onChange={event => setSelected(event.target.value)}><option value="">Selecione</option>{data?.plans.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {plan && <><h3>{plan.title} · {planLabels[plan.state]}</h3><p>{plan.steps.filter(item => item.state === "reviewed").length}/{plan.steps.length} etapas revisadas. Revisão não é verificação automática do efeito.</p><div className="row-actions">{plan.state === "active" && <button disabled={blocked} onClick={() => void prepare("pause")}>Revisar pausa do plano</button>}{plan.state === "paused" && <button disabled={blocked} onClick={() => void prepare("resume")}>Revisar retomada do plano</button>}{["active", "paused"].includes(plan.state) && <button disabled={blocked} onClick={() => void prepare("cancel")}>Revisar cancelamento do plano</button>}</div>
      <ol className="audit">{plan.steps.map(step => <PlanStep key={step.id} step={step} disabled={blocked} onReview={note => prepare("review", { step_id: step.id, note })} />)}</ol>
      {next?.state === "pending" && <button disabled={blocked || plan.state !== "active" || !data?.mcp.validator_available || data.mcp.busy} onClick={() => void prepare("step")}>Validar e revisar a próxima etapa: {next.server}/{next.tool}</button>}
      {planResult && <div className="proposal"><p>Última resposta da sessão para este plano · {planResult.state === "responded" ? "Recebida, sem verificação externa" : planResult.state === "running" ? "Em andamento" : "Incerta"}</p>{planResult.result !== null && <details><summary>Resposta MCP (dados não confiáveis)</summary><pre className="note-content">{JSON.stringify(planResult.result, null, 2)}</pre></details>}</div>}
      {next?.state === "running" && !data?.mcp.busy && <p role="alert">A etapa pode ter sido interrompida antes de registrar o resultado. Confira efeitos e o arquivo de planos; ao reiniciar, etapas em andamento serão tratadas como incertas, sem repetição.</p>}
    </>}
    {data?.mcp.busy && <p role="status">Trabalho MCP em andamento: {data.mcp.message}. Pausar não desfaz a chamada corrente; cancelar solicita interrupção quando aplicável.</p>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira os argumentos e a etapa/plano acima. Cancelamento não desfaz efeitos já ocorridos.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => void discard()}>Descartar proposta</button></div>}<p role="status">{notice}</p>
  </section>;
}

function PlanStep({ step, disabled, onReview }: { step: Step; disabled: boolean; onReview: (note: string) => Promise<void> }) {
  const [note, setNote] = useState("");
  return <li><strong>{step.server}/{step.tool}</strong><span>{stepLabels[step.state]}</span><details><summary>Argumentos salvos desta etapa</summary><pre className="note-content">{JSON.stringify(step.arguments, null, 2)}</pre></details>{step.note && <p>Nota registrada: {step.note}</p>}
    {["responded", "uncertain"].includes(step.state) && <><p>Confira os efeitos diretamente antes de prosseguir. Registrar revisão não verifica nem desfaz o efeito automaticamente.</p><label>Nota da sua revisão (obrigatória)<textarea maxLength={1000} value={note} disabled={disabled} onChange={event => setNote(event.target.value)} /></label><button disabled={disabled || !note.trim()} onClick={() => void onReview(note)}>Revisar registro da conferência humana</button></>}
  </li>;
}
