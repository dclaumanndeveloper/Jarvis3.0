import { FormEvent, useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, NoteProposal } from "./core";

type UserProfileData = {
  version: number;
  display_name: string;
  role: string;
  communication_style: string;
  preferences: string[];
  working_notes: string;
};

type UserProfileStatus = {
  available: boolean;
  saved: boolean;
  profile: UserProfileData;
  preface: string;
  combined_preface?: string;
  styles: { id: string; label: string }[];
  statement: string;
};

export function UserProfilePanel() {
  const [status, setStatus] = useState<UserProfileStatus | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState("");
  const [style, setStyle] = useState("direto");
  const [preferencesText, setPreferencesText] = useState("");
  const [workingNotes, setWorkingNotes] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      const next = await invoke<UserProfileStatus>("user_profile", { action: "status" });
      setStatus(next);
      setDisplayName(next.profile.display_name);
      setRole(next.profile.role);
      setStyle(next.profile.communication_style);
      setPreferencesText(next.profile.preferences.join("\n"));
      setWorkingNotes(next.profile.working_notes);
    } catch (failure) {
      setNotice(String(failure));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function prepareSave(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice("");
    try {
      const preferences = preferencesText
        .split(/\r?\n/)
        .map(line => line.trim())
        .filter(Boolean);
      const reviewResp = await invoke<{ request_id: string; payload_hash: string }>(
        "user_profile",
        {
          action: "preview",
          parameters: {
            action: "save",
            profile: {
              version: 1,
              display_name: displayName,
              role,
              communication_style: style,
              preferences,
              working_notes: workingNotes,
            },
          },
        },
      );
      const created = await invoke<NoteProposal>("user_profile", {
        action: "propose",
        parameters: {
          request_id: reviewResp.request_id,
          payload_hash: reviewResp.payload_hash,
        },
      });
      setProposal(created);
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function confirmSave() {
    if (!proposal) return;
    setBusy(true);
    setNotice("");
    try {
      const receipt = await confirmNote(proposal.approval_id);
      setNotice(receipt.message);
      setProposal(null);
      await load();
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function discardSave() {
    setBusy(true);
    try {
      await invoke("user_profile", { action: "discard" });
      setProposal(null);
      setNotice("Revisão do perfil descartada.");
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-label="Perfil do usuário">
      {status && <p className="muted">{status.statement}</p>}
      <form onSubmit={prepareSave} className="stack">
        <label>
          <span>Nome de exibição</span>
          <input
            type="text"
            maxLength={80}
            value={displayName}
            onChange={e => setDisplayName(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          <span>Função ou contexto</span>
          <input
            type="text"
            maxLength={120}
            value={role}
            onChange={e => setRole(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          <span>Estilo de resposta</span>
          <select value={style} onChange={e => setStyle(e.target.value)} disabled={busy}>
            {(status?.styles ?? [{ id: "direto", label: "respostas curtas e objetivas" }]).map(item => (
              <option key={item.id} value={item.id}>
                {item.id} — {item.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Preferências (uma por linha, até 8)</span>
          <textarea
            rows={3}
            value={preferencesText}
            onChange={e => setPreferencesText(e.target.value)}
            disabled={busy}
          />
        </label>
        <label>
          <span>Notas de trabalho</span>
          <textarea
            rows={3}
            maxLength={500}
            value={workingNotes}
            onChange={e => setWorkingNotes(e.target.value)}
            disabled={busy}
          />
        </label>
        <div className="row">
          <button type="submit" disabled={busy}>
            Preparar atualização
          </button>
        </div>
      </form>

      {proposal && (
        <div className="proposal" role="region" aria-label="Confirmar alteração de perfil">
          <p>{proposal.summary}</p>
          <div className="row">
            <button type="button" disabled={busy} onClick={() => void confirmSave()}>
              Confirmar
            </button>
            <button type="button" disabled={busy} onClick={() => void discardSave()}>
              Descartar
            </button>
          </div>
        </div>
      )}

      {status?.combined_preface && (
        <details>
          <summary>Prévia combinada com Identidade</summary>
          <pre>{status.combined_preface}</pre>
        </details>
      )}

      {notice && (
        <p role="status" className="muted">
          {notice}
        </p>
      )}
    </section>
  );
}
