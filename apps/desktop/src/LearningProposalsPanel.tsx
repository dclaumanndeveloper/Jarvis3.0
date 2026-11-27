import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type PreferenceCandidate = { id: string; title: string; why: string; patch: Record<string, unknown> };
type GapCandidate = { id: string; file: string; name: string; reason: string; target_folder: string };
type PluginParam = { name: string; type: "str" | "int" | "float" | "bool"; required?: boolean; description?: string };
type PluginCommand = { name: string; description?: string; parameters?: PluginParam[] };
type ApprovedPlugin = { id: string; name: string; description: string; sha256: string; permissions: string[]; commands: PluginCommand[] };
type DraftedCall = { plugin: string; command: string; arguments: Record<string, unknown>; rationale: string; sha256: string; untrusted_model_output: boolean; auto_executed: boolean; via_cloud: boolean };
type ProfileOption = { id: string; name: string; model: string; provider_label?: string };
type LearningStatus = {
  mode: string;
  pending_reviews: number;
  max_pending_reviews: number;
  preference_candidates: PreferenceCandidate[];
  gap_candidates: GapCandidate[];
  approved_plugins: ApprovedPlugin[];
  drafted_plugin_call: DraftedCall | null;
  profile_options: {
    local_ai_ready: boolean;
    ollama_profiles: ProfileOption[];
    llama_profiles: ProfileOption[];
    cloud_profiles: ProfileOption[];
  };
  policy_notes: string[];
};
type Review = {
  request_id: string;
  payload_hash: string;
  expires_in: number;
  summary: string;
  preview: {
    kind: string;
    effect: string;
    source?: string;
    preface?: string;
    sent_text?: string;
    cloud?: boolean;
    url?: string;
    sha256?: string;
    permission_labels?: Record<string, string>;
    arguments?: Record<string, unknown>;
  };
};
type DeterministicSuggestion = {
  plugin: string;
  plugin_name: string;
  command: string;
  description: string;
  score: number;
  matched_terms: string[];
  sha256: string;
};

export function LearningProposalsPanel() {
  const [status, setStatus] = useState<LearningStatus | null>(null);
  const [goal, setGoal] = useState("");
  const [profileId, setProfileId] = useState("");
  const [suggestions, setSuggestions] = useState<DeterministicSuggestion[] | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const mounted = useRef(false);

  const api = <T,>(action: string, parameters: object = {}) =>
    invoke<T>("learning", { action, parameters });

  async function refresh() {
    try {
      const next = await api<LearningStatus>("read");
      if (mounted.current) setStatus(next);
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    }
  }

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
    };
  }, []);

  async function startReview(parameters: object) {
    setBusy(true);
    setNotice("");
    try {
      const nextReview = await api<Review>("preview", parameters);
      const nextApproval = await api<NoteProposal>("propose", {
        request_id: nextReview.request_id,
        payload_hash: nextReview.payload_hash,
      });
      if (mounted.current) {
        setReview(nextReview);
        setApproval(nextApproval);
      }
    } catch (failure) {
      if (mounted.current) setNotice(String(failure));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function onSuggestDeterministic() {
    if (!goal.trim()) return;
    setBusy(true);
    setNotice("");
    try {
      const res = await api<{ suggestions: DeterministicSuggestion[] }>("suggest_plugins", {
        goal: goal.trim(),
      });
      if (mounted.current) setSuggestions(res.suggestions);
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
        setReview(null);
        setApproval(null);
        setNotice(receipt.message);
      }
      await refresh();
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
        setReview(null);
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

  return (
    <div className="view-grid">
      <section className="wide">
        <p>
          Nenhuma preferência, rascunho de plugin ou chamada de plugin ocorre sozinha. Apenas{" "}
          <strong>plugins aprovados por hash</strong> entram na sugestão e na execução separada.
        </p>
        {notice && <p role="status">{notice}</p>}
      </section>

      {status && (
        <section>
          <h4>Preferências de estilo propostas ({status.preference_candidates.length})</h4>
          <ul className="compact-list">
            {status.preference_candidates.length === 0 ? (
              <li>Nenhuma sugestão pendente para a identidade atual.</li>
            ) : (
              status.preference_candidates.map((cand) => (
                <li key={cand.id}>
                  <div>
                    <strong>{cand.title}</strong>
                    <small>{cand.why}</small>
                  </div>
                  <button
                    type="button"
                    disabled={busy || approval !== null}
                    onClick={() =>
                      void startReview({ action: "propose_preference", ...cand.patch })
                    }
                  >
                    Revisar preferência
                  </button>
                </li>
              ))
            )}
          </ul>
          <hr />
          <h4>Rascunhos de lacunas em plugin_drafts/ ({status.gap_candidates.length})</h4>
          <ul className="compact-list">
            {status.gap_candidates.length === 0 ? (
              <li>Todos os modelos de lacuna já existem em rascunho ou plugin.</li>
            ) : (
              status.gap_candidates.map((gap) => (
                <li key={gap.id}>
                  <div>
                    <strong>
                      {gap.name} ({gap.file}.py)
                    </strong>
                    <small>{gap.reason}</small>
                  </div>
                  <button
                    type="button"
                    disabled={busy || approval !== null}
                    onClick={() =>
                      void startReview({ action: "propose_plugin_draft", gap_id: gap.id })
                    }
                  >
                    Gerar esqueleto
                  </button>
                </li>
              ))
            )}
          </ul>
        </section>
      )}

      {status && (
        <section>
          <h4>Seleção revisada de plugins aprovados ({status.approved_plugins.length})</h4>
          <label>
            Objetivo para escolher plugin aprovado
            <input
              value={goal}
              maxLength={600}
              disabled={busy || approval !== null}
              placeholder="Ex.: consultar previsão do clima"
              onChange={(event) => setGoal(event.target.value)}
            />
          </label>
          <label>
            Modelo opcional para rascunho por IA
            <select
              value={profileId}
              disabled={busy || approval !== null}
              onChange={(event) => setProfileId(event.target.value)}
            >
              <option value="">
                {status.profile_options.local_ai_ready
                  ? "Ollama local padrão"
                  : "Ollama local (configure em Sistema)"}
              </option>
              {status.profile_options.ollama_profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  Ollama · {p.name} ({p.model})
                </option>
              ))}
              {status.profile_options.llama_profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  llama.cpp · {p.name} ({p.model})
                </option>
              ))}
              {status.profile_options.cloud_profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  Nuvem ({p.provider_label}) · {p.name} — envia catálogo aprovado
                </option>
              ))}
            </select>
          </label>
          <div className="row-actions">
            <button
              type="button"
              className="secondary"
              disabled={busy || !goal.trim()}
              onClick={() => void onSuggestDeterministic()}
            >
              Sugerir localmente
            </button>
            <button
              type="button"
              disabled={busy || approval !== null || !goal.trim() || status.approved_plugins.length === 0}
              onClick={() =>
                void startReview({
                  action: "draft_plugin_call",
                  goal: goal.trim(),
                  profile_id: profileId,
                })
              }
            >
              Propor chamada com IA
            </button>
          </div>
          {suggestions && (
            <ul className="compact-list">
              {suggestions.length === 0 ? (
                <li>Nenhum plugin aprovado disponível.</li>
              ) : (
                suggestions.map((s) => (
                  <li key={`${s.plugin}-${s.command}`}>
                    <div>
                      <strong>
                        {s.plugin}:{s.command}
                      </strong>
                      <small>
                        Hash {s.sha256.slice(0, 12)} · {s.description || "Sem descrição"}
                      </small>
                    </div>
                  </li>
                ))
              )}
            </ul>
          )}
          {status.drafted_plugin_call && (
            <div className="proposal" role="region" aria-label="Rascunho de chamada por IA">
              <p>
                <strong>
                  Rascunho não confiável: {status.drafted_plugin_call.plugin}:
                  {status.drafted_plugin_call.command}
                </strong>{" "}
                — {status.drafted_plugin_call.rationale}
              </p>
              <pre className="note-content">
                {JSON.stringify(status.drafted_plugin_call.arguments, null, 2)}
              </pre>
              <button
                type="button"
                disabled={busy || approval !== null}
                onClick={() =>
                  void startReview({
                    action: "execute_plugin_call",
                    name: status.drafted_plugin_call!.plugin,
                    command: status.drafted_plugin_call!.command,
                    arguments: status.drafted_plugin_call!.arguments,
                  })
                }
              >
                Preparar execução do plugin
              </button>
            </div>
          )}
        </section>
      )}

      {approval && review && (
        <section className="wide proposal" role="region" aria-label="Confirmação de aprendizado">
          <p>
            <strong>{approval.summary}</strong>
          </p>
          <p>{review.preview.effect}</p>
          {review.preview.sent_text && (
            <details>
              <summary>Texto exato enviado ao modelo</summary>
              <pre className="note-content">{review.preview.sent_text}</pre>
            </details>
          )}
          {review.preview.source && (
            <details>
              <summary>Código-fonte do rascunho em plugin_drafts/</summary>
              <pre className="note-content">{review.preview.source}</pre>
            </details>
          )}
          <div className="row-actions">
            <button type="button" onClick={() => void onConfirm()} disabled={busy}>
              Confirmar proposta
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => void onDiscard()}
              disabled={busy}
            >
              Descartar
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
