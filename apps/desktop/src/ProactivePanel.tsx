import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type MonitorSignal = { id: string; label: string; severity: "ok" | "attention" | "warning"; detail: string };
type LogMonitor = {
  generated_at: string;
  mode: string;
  background_loops: boolean;
  personal_text_read: boolean;
  severity: "ok" | "attention" | "warning";
  counts: {
    events_24h: number;
    events_7d: number;
    confirmed_24h: number;
    failed_24h: number;
    uncertain_24h: number;
    uncertain_total: number;
    tasks_open: number;
    tasks_overdue: number;
    tasks_due_today: number;
    inbox_pending: number;
    focus_state: string;
    agenda_due: number;
    plans_active: number;
    agent_active: number;
    plugins_approved: number;
    plugins_attention: number;
    degraded_capabilities: string[];
    system_alerts: number;
  };
  signals: MonitorSignal[];
};

type Candidate = {
  id: string;
  title: string;
  why: string;
  target_capability: string;
  target_action: string;
  priority: "alta" | "media" | "baixa";
  eligible: boolean;
  blocked_reason: string;
  requires_confirmation: boolean;
  auto_executed: boolean;
};

type ProactiveStatus = {
  project_id: string;
  mode: string;
  background_loops: boolean;
  pending_reviews: number;
  max_pending_reviews: number;
  log_monitor: LogMonitor;
  candidates: Candidate[];
  policy_notes: string[];
};

type ProactivePreview = {
  request_id: string;
  payload_hash: string;
  expires_in: number;
  summary: string;
  preview: {
    candidate_id: string;
    title: string;
    target: string;
    severity: string;
    digest_body: string;
  };
};

const severityLabels: Record<"ok" | "attention" | "warning", string> = {
  ok: "Estável",
  attention: "Atenção",
  warning: "Alerta",
};

export function ProactivePanel({ onChanged }: { onChanged?: () => void }) {
  const [status, setStatus] = useState<ProactiveStatus | null>(null);
  const [preview, setPreview] = useState<ProactivePreview | null>(null);
  const [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const mounted = useRef(false);

  const api = <T,>(action: string, parameters: object = {}) =>
    invoke<T>("proactive", { action, parameters });

  async function refresh() {
    setBusy(true);
    try {
      const next = await api<ProactiveStatus>("read");
      if (mounted.current) setStatus(next);
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
    };
  }, []);

  async function onReviewCandidate(candidateId: string) {
    setBusy(true);
    setNotice("");
    try {
      const nextPreview = await api<ProactivePreview>("preview", {
        action: "apply_candidate",
        candidate_id: candidateId,
      });
      const nextApproval = await api<NoteProposal>("propose", {
        request_id: nextPreview.request_id,
        payload_hash: nextPreview.payload_hash,
      });
      if (mounted.current) {
        setPreview(nextPreview);
        setApproval(nextApproval);
      }
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function onConfirm() {
    if (!approval) return;
    setBusy(true);
    setNotice("");
    try {
      const receipt = await confirmNote(approval.approval_id);
      if (mounted.current) {
        setPreview(null);
        setApproval(null);
        setNotice(receipt.message);
      }
      await refresh();
      onChanged?.();
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function onDiscard() {
    setBusy(true);
    try {
      const res = await api<{ message: string }>("discard", {});
      if (mounted.current) {
        setPreview(null);
        setApproval(null);
        setNotice(res.message);
      }
      await refresh();
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const monitor = status?.log_monitor;
  return (
    <details className="wide">
      <summary>Monitor operacional de logs e sugestões proativas (sob consulta)</summary>
      <p>
        Lê apenas contadores, estados e horários quando você consulta.{" "}
        <strong>Zero leitura de textos pessoais</strong> e{" "}
        <strong>nenhuma ação é executada sem sua confirmação por clique</strong>.
      </p>
      <div className="inline-form">
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          {busy ? "Consultando…" : "Atualizar monitor"}
        </button>
        {monitor && (
          <span role="status">
            Severidade: <strong>{severityLabels[monitor.severity]}</strong> · Eventos 24h:{" "}
            {monitor.counts.events_24h} · Incertos: {monitor.counts.uncertain_total} · Tarefas vencidas:{" "}
            {monitor.counts.tasks_overdue}
          </span>
        )}
      </div>
      {notice && <p role="status">{notice}</p>}
      {monitor && (
        <details>
          <summary>Sinais operacionais detalhados ({monitor.signals.length})</summary>
          <ul className="compact-list">
            {monitor.signals.map((signal) => (
              <li key={signal.id}>
                <div>
                  <strong>
                    {signal.label} ({severityLabels[signal.severity]})
                  </strong>
                  <small>{signal.detail}</small>
                </div>
              </li>
            ))}
          </ul>
          {status?.policy_notes && (
            <ul>
              {status.policy_notes.map((note) => (
                <li key={note}>
                  <small>{note}</small>
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
      {status && (
        <div>
          <h4>Candidatos proativos revisáveis</h4>
          <ul className="compact-list">
            {status.candidates.map((candidate) => (
              <li key={candidate.id}>
                <div>
                  <strong>
                    {candidate.title} ({candidate.priority})
                  </strong>
                  <small>
                    Destino: {candidate.target_capability}:{candidate.target_action} ·{" "}
                    {candidate.why}
                    {candidate.blocked_reason ? ` · Bloqueado: ${candidate.blocked_reason}` : ""}
                  </small>
                </div>
                <button
                  type="button"
                  disabled={busy || !candidate.eligible || approval !== null}
                  onClick={() => void onReviewCandidate(candidate.id)}
                >
                  Revisar sugestão
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {approval && preview && (
        <div className="proposal" role="region" aria-label="Confirmação proativa">
          <p>
            <strong>{approval.summary}</strong>
          </p>
          <pre className="note-content">{preview.preview.digest_body}</pre>
          <div className="row-actions">
            <button type="button" onClick={() => void onConfirm()} disabled={busy}>
              Confirmar sugestão
            </button>
            <button type="button" className="secondary" onClick={() => void onDiscard()} disabled={busy}>
              Descartar
            </button>
          </div>
        </div>
      )}
    </details>
  );
}
