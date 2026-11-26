import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type StepKind = "checkpoint_note" | "create_task" | "project_decision" | "subquestion_analysis" | "plugin_call";
type StepDraft = { kind: StepKind; title: string; parameters: Record<string, unknown> };
type StepItem = StepDraft & { id: string; state: "pending" | "running" | "completed" | "failed" | "uncertain" | "acknowledged_uncertain"; output: string; note: string; receipt_state: string; duration_ms: number | null };
type Session = { id: string; title: string; goal: string; mode: string; max_steps: number; time_budget_minutes: number; remaining_seconds: number; state: "active" | "completed" | "cancelled"; revision: number; steps: StepItem[] };
type LocalProfile = { id: string; name: string; model: string };
type CloudProfile = { id: string; name: string; provider: string; provider_label: string; model: string; url: string };
type Status = {
  sessions: Session[];
  draft_plan: { title: string; goal: string; mode: string; max_steps: number; time_budget_minutes: number; steps: StepDraft[]; untrusted_model_output?: boolean; via_cloud?: boolean } | null;
  limits: { max_steps: number; min_budget_minutes: number; max_budget_minutes: number; max_sessions: number };
  modes: Record<string, string>;
  step_kinds: Record<string, string>;
  profile_options: { local_ai_ready: boolean; ollama_profiles: LocalProfile[]; llama_profiles: LocalProfile[]; cloud_profiles: CloudProfile[] };
  telemetry: { sessions_total: number; active_sessions: number; completed_sessions: number; cancelled_sessions: number; completed_steps: number; uncertain_steps: number; average_step_ms: number };
};
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { kind: string; effect: string; title?: string; goal?: string; mode_label?: string; max_steps?: number; time_budget_minutes?: number; steps?: StepDraft[]; cloud?: boolean; url?: string; sent_text?: string; step_index?: number; step?: StepDraft; note?: string } };

const stateLabels: Record<StepItem["state"], string> = {
  pending: "Pendente",
  running: "Em andamento",
  completed: "Concluída",
  failed: "Falhou",
  uncertain: "Incerta",
  acknowledged_uncertain: "Incerta reconhecida",
};

export function ReviewedAgentsPanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState("project_workflow");
  const [maxSteps, setMaxSteps] = useState(4);
  const [budgetMinutes, setBudgetMinutes] = useState(20);
  const [profileId, setProfileId] = useState("");
  const [steps, setSteps] = useState<StepDraft[]>([{ kind: "checkpoint_note", title: "Registrar diagnóstico inicial", parameters: { content: "" } }]);
  const [newKind, setNewKind] = useState<StepKind>("checkpoint_note");
  const [newStepTitle, setNewStepTitle] = useState("");
  const [newParamText, setNewParamText] = useState("");
  const [newDueDate, setNewDueDate] = useState("");
  const [ackNotes, setAckNotes] = useState<Record<string, string>>({});
  const [review, setReview] = useState<Review | null>(null);
  const [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0);
  const [now, setNow] = useState(Date.now);
  const mounted = useRef(false);

  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("agents", { action, parameters });

  async function refresh() {
    try {
      const next = await api<Status>("read");
      if (mounted.current) setStatus(next);
    } catch {
      if (mounted.current) setNotice("Agentes revisados indisponíveis neste projeto.");
    }
  }

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => { mounted.current = false; clearInterval(timer); };
  }, []);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); }
    catch (failure) { if (mounted.current) setNotice(String(failure)); }
    finally { if (mounted.current) setBusy(false); }
  }

  function startReview(next: Review) {
    setReview(next);
    setApproval(null);
    setUncertain(false);
    setDeadline(Date.now() + next.expires_in * 1000);
    setNow(Date.now());
  }

  function addStepToBuilder() {
    if (!newStepTitle.trim() || !newParamText.trim() || steps.length >= maxSteps) return;
    let parameters: Record<string, unknown>;
    if (newKind === "checkpoint_note") parameters = { content: newParamText.trim() };
    else if (newKind === "create_task") parameters = { title: newParamText.trim(), due_date: newDueDate.trim() || null };
    else if (newKind === "project_decision") parameters = { text: newParamText.trim() };
    else parameters = { question: newParamText.trim(), profile_id: profileId };
    setSteps(current => [...current, { kind: newKind, title: newStepTitle.trim(), parameters }]);
    setNewStepTitle("");
    setNewParamText("");
    setNewDueDate("");
  }

  function adoptDraftPlan() {
    if (!status?.draft_plan) return;
    setTitle(status.draft_plan.title);
    setGoal(status.draft_plan.goal);
    setMode(status.draft_plan.mode);
    setMaxSteps(status.draft_plan.max_steps);
    setBudgetMinutes(status.draft_plan.time_budget_minutes);
    setSteps(status.draft_plan.steps);
    setNotice("Rascunho carregado no construtor. Revise todas as etapas e clique em Revisar criação do plano.");
  }

  const expired = !!review && now > deadline;

  return <div className="view-grid">
    <section className="wide">
      <h3>Agentes revisados de vários passos</h3>
      <p>O plano completo fica visível antes de começar, respeita teto de até 6 etapas e 5–60 minutos e exige <strong>confirmação individual</strong> antes de cada passo. Nenhuma etapa roda sozinha e interrupções viram <code>uncertain</code> sem repetição automática.</p>
      {notice && <p role="status">{notice}</p>}
      {status && <p>Resumo: {status.telemetry.active_sessions} ativa(s), {status.telemetry.completed_sessions} concluída(s), {status.telemetry.completed_steps} etapa(s) executada(s), {status.telemetry.uncertain_steps} incerta(s), média {status.telemetry.average_step_ms} ms/etapa.</p>}
    </section>

    {status && <section>
      <h4>Novo plano de agente</h4>
      <label>Título da sessão<input value={title} maxLength={160} disabled={busy || !!review} onChange={event => setTitle(event.target.value)} /></label>
      <label>Objetivo geral<textarea value={goal} maxLength={1000} disabled={busy || !!review} onChange={event => setGoal(event.target.value)} /></label>
      <div className="inline-form">
        <label>Modo<select value={mode} disabled={busy || !!review} onChange={event => setMode(event.target.value)}>{Object.entries(status.modes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>Teto de etapas<input type="number" min={1} max={status.limits.max_steps} value={maxSteps} disabled={busy || !!review} onChange={event => setMaxSteps(Number(event.target.value))} /></label>
        <label>Teto de tempo (min)<input type="number" min={status.limits.min_budget_minutes} max={status.limits.max_budget_minutes} value={budgetMinutes} disabled={busy || !!review} onChange={event => setBudgetMinutes(Number(event.target.value))} /></label>
      </div>
      <label>Modelo opcional (para rascunho ou sub-perguntas)<select value={profileId} disabled={busy || !!review} onChange={event => setProfileId(event.target.value)}>
        <option value="">{status.profile_options.local_ai_ready ? "Ollama local padrão" : "Ollama local (configure em Sistema)"}</option>
        {status.profile_options.ollama_profiles.map(p => <option key={p.id} value={p.id}>Ollama · {p.name} ({p.model})</option>)}
        {status.profile_options.llama_profiles.map(p => <option key={p.id} value={p.id}>llama.cpp · {p.name} ({p.model})</option>)}
        {status.profile_options.cloud_profiles.map(p => <option key={p.id} value={p.id}>Nuvem ({p.provider_label}) · {p.name} — envia objetivo</option>)}
      </select></label>
      <button type="button" className="secondary" disabled={busy || !!review || !goal.trim()} onClick={() => void run(async () => startReview(await api<Review>("preview", { action: "draft_plan", goal: goal.trim(), mode, max_steps: maxSteps, time_budget_minutes: budgetMinutes, profile_id: profileId })))}>Propor rascunho de etapas com IA</button>
      {status.draft_plan && <div className="proposal"><p>Rascunho em memória (saída de modelo não confiável): {status.draft_plan.steps.length} etapa(s).</p><button type="button" disabled={busy || !!review} onClick={adoptDraftPlan}>Carregar rascunho no construtor</button></div>}
      <hr />
      <h5>Etapas do plano ({steps.length}/{maxSteps})</h5>
      <ol>{steps.map((step, idx) => <li key={idx}><strong>{step.title}</strong> ({status.step_kinds[step.kind] ?? step.kind}) <button type="button" className="secondary small" disabled={busy || !!review || steps.length <= 1} onClick={() => setSteps(steps.filter((_, i) => i !== idx))}>Remover</button></li>)}</ol>
      <div className="inline-form">
        <label>Tipo<select value={newKind} disabled={busy || !!review} onChange={event => setNewKind(event.target.value as StepKind)}>
          <option value="checkpoint_note">Registrar nota local</option>
          <option value="create_task">Criar tarefa local</option>
          <option value="project_decision">Registrar decisão no caderno</option>
          <option value="subquestion_analysis">Analisar sub-pergunta com IA</option>
        </select></label>
        <label>Título da etapa<input value={newStepTitle} maxLength={160} disabled={busy || !!review} onChange={event => setNewStepTitle(event.target.value)} /></label>
        <label>Conteúdo / pergunta / título da tarefa<input value={newParamText} maxLength={2000} disabled={busy || !!review} onChange={event => setNewParamText(event.target.value)} /></label>
        {newKind === "create_task" && <label>Prazo opcional<input type="date" value={newDueDate} disabled={busy || !!review} onChange={event => setNewDueDate(event.target.value)} /></label>}
        <button type="button" className="secondary" disabled={busy || !!review || steps.length >= maxSteps || !newStepTitle.trim() || !newParamText.trim()} onClick={addStepToBuilder}>Adicionar etapa</button>
      </div>
      <button type="button" disabled={busy || !!review || !title.trim() || !goal.trim() || steps.some(s => s.kind === "checkpoint_note" && !String(s.parameters.content ?? "").trim())} onClick={() => void run(async () => startReview(await api<Review>("preview", { action: "create_session", title: title.trim(), goal: goal.trim(), mode, max_steps: maxSteps, time_budget_minutes: budgetMinutes, steps })))}>Revisar criação do plano</button>
    </section>}

    {status && <section>
      <h4>Sessões do projeto ({status.sessions.length})</h4>
      {status.sessions.length === 0 ? <p>Nenhuma sessão criada neste projeto.</p> : status.sessions.map(session => {
        const nextPendingIndex = session.steps.findIndex(st => st.state === "pending");
        const hasUncertain = session.steps.some(st => st.state === "uncertain" || st.state === "running");
        return <article key={session.id} className="proposal">
          <p><strong>{session.title}</strong> · {session.state} · {status.modes[session.mode] ?? session.mode}</p>
          <p><small>Teto: {session.max_steps} passos · {Math.ceil(session.remaining_seconds / 60)} min restantes (orçamento {session.time_budget_minutes} min)</small></p>
          <ol>{session.steps.map((step, idx) => <li key={step.id}>
            <strong>{step.title}</strong> [{stateLabels[step.state]}] {step.duration_ms !== null ? `(${step.duration_ms} ms)` : ""}
            {step.note && <small> · {step.note}</small>}
            {step.output && <details><summary>Saída da etapa (dado não confiável)</summary><pre className="note-content">{step.output}</pre></details>}
            {step.state === "uncertain" && <div className="inline-form">
              <input value={ackNotes[step.id] ?? ""} placeholder="Nota de conferência manual" maxLength={500} disabled={busy || !!review} onChange={event => setAckNotes({ ...ackNotes, [step.id]: event.target.value })} />
              <button type="button" className="secondary small" disabled={busy || !!review || !(ackNotes[step.id] ?? "").trim()} onClick={() => void run(async () => startReview(await api<Review>("preview", { action: "acknowledge_uncertain", session_id: session.id, step_index: idx, revision: session.revision, note: ackNotes[step.id].trim() })))}>Revisar reconhecimento</button>
            </div>}
          </li>)}</ol>
          {session.state === "active" && <div className="row-actions">
            {nextPendingIndex !== -1 && !hasUncertain && session.remaining_seconds > 0 && <button type="button" disabled={busy || !!review} onClick={() => void run(async () => startReview(await api<Review>("preview", { action: "run_step", session_id: session.id, step_index: nextPendingIndex, revision: session.revision })))}>Revisar próximo passo ({nextPendingIndex + 1}/{session.steps.length})</button>}
            <button type="button" className="danger small" disabled={busy || !!review} onClick={() => void run(async () => { const res = await api<{ message: string }>("cancel", { session_id: session.id }); if (mounted.current) { setNotice(res.message); await refresh(); } })}>Cancelar sessão</button>
          </div>}
        </article>;
      })}
    </section>}

    {review && <aside className="proposal" aria-label="Revisão de agente">
      <h4>Revisão obrigatória ({review.preview.kind})</h4>
      {review.preview.cloud && <p role="alert"><strong>ATENÇÃO: envia dados para fora do computador ({review.preview.url}).</strong></p>}
      <p>{review.preview.effect}</p>
      {review.preview.steps && <ol>{review.preview.steps.map((s, i) => <li key={i}>{s.title} ({s.kind})</li>)}</ol>}
      {review.preview.sent_text && <details open><summary>Texto exato a ser enviado</summary><pre className="note-content">{review.preview.sent_text}</pre></details>}
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} s.`}</p>
      {!approval && <button type="button" disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button type="button" disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try {
          const receipt = await confirmNote(approval.approval_id);
          if (!mounted.current) return;
          setNotice(`${receipt.state}: ${receipt.message}`);
          setReview(null);
          setApproval(null);
          await refresh();
        } catch {
          if (mounted.current) {
            setUncertain(true);
            setNotice("Resposta perdida: a etapa pode ter ocorrido. Atualize antes de prosseguir; nunca há repetição automática.");
          }
        }
      })}>Confirmar somente esta ação</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada."); } })}>Descartar revisão</button>
    </aside>}
  </div>;
}
