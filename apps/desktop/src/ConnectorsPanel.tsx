import { FormEvent, useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, NoteProposal } from "./core";

type ConnectorRow = {
  id: string;
  kind: string;
  account_label: string;
  read_only: boolean;
  checkpoint_cursor: string;
  total_items: number;
  updated_at: string;
};

type ConnectorStatus = {
  connectors: ConnectorRow[];
  total_items: number;
  total_attachments: number;
};

type ConnectorSearchHit = {
  item_id: string;
  title: string;
  body_text: string;
  injection_suspicious: boolean;
  untrusted_content: boolean;
};

type ExternalTaskItem = {
  item_id: string;
  title: string;
  status: string;
  due: string;
  injection_suspicious: boolean;
};

type ReviewState = {
  proposal: NoteProposal;
  action: "register" | "remove";
};

const CONNECTOR_KINDS = [
  { id: "gmail", label: "Gmail (somente leitura)" },
  { id: "imap", label: "IMAP (IMAPS 993)" },
  { id: "outlook_mail", label: "Outlook Mail (Mail.Read)" },
  { id: "google_drive", label: "Google Drive (drive.readonly)" },
  { id: "google_contacts", label: "Google Contatos (contacts.readonly)" },
  { id: "google_tasks", label: "Google Tasks (tasks.readonly)" },
  { id: "obsidian", label: "Obsidian (cofre local)" },
  { id: "notion", label: "Notion (somente leitura)" },
  { id: "apple_notes", label: "Apple Notes (exportação local)" },
  { id: "granola", label: "Granola (atas de reunião)" },
  { id: "dropbox", label: "Dropbox (prefixo autorizado)" },
  { id: "github_notifications", label: "GitHub Notificações (somente leitura)" },
  { id: "feeds", label: "Clima, RSS e Hacker News" },
  { id: "spotify", label: "Spotify (histórico)" },
  { id: "apple_music", label: "Apple Music (histórico)" },
  { id: "oura", label: "Oura Ring (sono/prontidão)" },
  { id: "strava", label: "Strava (atividades)" },
];

export function ConnectorsPanel() {
  const [status, setStatus] = useState<ConnectorStatus | null>(null);
  const [kind, setKind] = useState("gmail");
  const [accountLabel, setAccountLabel] = useState("");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<ConnectorSearchHit[]>([]);
  const [externalTasks, setExternalTasks] = useState<ExternalTaskItem[]>([]);
  const [review, setReview] = useState<ReviewState | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const loadStatus = useCallback(async () => {
    try {
      const [next, side] = await Promise.all([
        invoke<ConnectorStatus>("connectors", { action: "status" }),
        invoke<{ external_tasks: ExternalTaskItem[] }>("connectors", { action: "google_tasks" }),
      ]);
      setStatus(next);
      setExternalTasks(side.external_tasks ?? []);
    } catch (failure) {
      setNotice(String(failure));
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  async function prepareAction(
    action: "register" | "remove",
    parameters: Record<string, unknown>,
  ) {
    setBusy(true);
    setNotice("");
    try {
      const prev = await invoke<{ request_id: string; payload_hash: string }>("connectors", {
        action: "preview",
        parameters: { action, ...parameters },
      });
      const proposal = await invoke<NoteProposal>("connectors", {
        action: "propose",
        parameters: { request_id: prev.request_id, payload_hash: prev.payload_hash },
      });
      setReview({ proposal, action });
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function onRegisterSubmit(event: FormEvent) {
    event.preventDefault();
    if (!accountLabel.trim()) return;
    await prepareAction("register", { kind, account_label: accountLabel.trim() });
  }

  async function onConfirm() {
    if (!review) return;
    setBusy(true);
    try {
      const receipt = await confirmNote(review.proposal.approval_id);
      setNotice(receipt.message);
      if (review.action === "register") setAccountLabel("");
      setReview(null);
      await loadStatus();
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function onDiscard() {
    setBusy(true);
    try {
      await invoke("connectors", { action: "discard" });
      setReview(null);
      setNotice("Revisão de conectores descartada.");
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function onSearch(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    try {
      const res = await invoke<{ results: ConnectorSearchHit[] }>("connectors", {
        action: "search",
        parameters: { query: query.trim(), limit: 15 },
      });
      setHits(res.results ?? []);
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-label="Conectores pessoais somente leitura">
      <p className="muted">
        Somente leitura. Credenciais ficam apenas no cofre do sistema; todo item sincronizado é
        marcado como dado não confiável e passa pelo detector de injection.
      </p>

      <form onSubmit={onRegisterSubmit} className="inline-form">
        <select value={kind} onChange={e => setKind(e.target.value)} disabled={busy}>
          {CONNECTOR_KINDS.map(item => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </select>
        <input
          type="text"
          placeholder="Rótulo da conta (ex.: voce@gmail.com)"
          maxLength={120}
          value={accountLabel}
          onChange={e => setAccountLabel(e.target.value)}
          disabled={busy}
        />
        <button type="submit" disabled={busy || !accountLabel.trim()}>
          Preparar conector
        </button>
      </form>

      {review && (
        <div className="proposal" role="region" aria-label="Confirmar alteração de conector">
          <p>{review.proposal.summary}</p>
          <div className="row">
            <button type="button" disabled={busy} onClick={() => void onConfirm()}>
              Confirmar
            </button>
            <button type="button" disabled={busy} onClick={() => void onDiscard()}>
              Descartar
            </button>
          </div>
        </div>
      )}

      {status && (
        <ul className="compact-list">
          {status.connectors.length === 0 ? (
            <li>Nenhum conector cadastrado.</li>
          ) : (
            status.connectors.map(row => (
              <li key={row.id}>
                <div>
                  <strong>
                    {row.kind} · {row.account_label}
                  </strong>
                  <small>
                    {row.total_items} item(ns) · cursor: {row.checkpoint_cursor || "inicial"}
                  </small>
                </div>
                <button
                  type="button"
                  className="danger small"
                  disabled={busy}
                  onClick={() => void prepareAction("remove", { connector_id: row.id })}
                >
                  Remover
                </button>
              </li>
            ))
          )}
        </ul>
      )}

      <form onSubmit={onSearch} className="inline-form">
        <input
          type="text"
          placeholder="Buscar itens sincronizados (FTS5)"
          maxLength={200}
          value={query}
          onChange={e => setQuery(e.target.value)}
          disabled={busy}
        />
        <button type="submit" disabled={busy || !query.trim()}>
          Buscar
        </button>
      </form>

      {hits.length > 0 && (
        <ul className="audit">
          {hits.map(hit => (
            <li key={hit.item_id}>
              <strong>
                {hit.title}
                {hit.injection_suspicious ? " ⚠ injection suspeita" : ""}
              </strong>
              <span>{hit.body_text.slice(0, 220)}</span>
            </li>
          ))}
        </ul>
      )}

      {externalTasks.length > 0 && (
        <details>
          <summary>Google Tasks externas ({externalTasks.length}) — somente visualização</summary>
          <ul className="compact-list">
            {externalTasks.map(task => (
              <li key={task.item_id}>
                <span>{task.title}</span>
                <small>
                  {task.status}
                  {task.due ? ` · ${task.due}` : ""}
                </small>
              </li>
            ))}
          </ul>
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
