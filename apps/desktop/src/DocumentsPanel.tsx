import { FormEvent, useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, NoteProposal } from "./core";

type IndexedFolder = {
  id: string;
  path: string;
  recursive: boolean;
  added_at: string;
  last_indexed_at: string;
  files: number;
  chunks: number;
};

type DocumentStatus = {
  folders: IndexedFolder[];
  total_files: number;
  total_chunks: number;
  pending: number;
};

type DocumentReview = {
  proposal: NoteProposal;
  action: "add_folder" | "reindex" | "remove_folder";
  label: string;
};

export function DocumentsPanel() {
  const [status, setStatus] = useState<DocumentStatus | null>(null);
  const [folderPath, setFolderPath] = useState("");
  const [recursive, setRecursive] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState<DocumentReview | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const next = await invoke<DocumentStatus>("documents", { action: "status" });
      setStatus(next);
    } catch (failure) {
      setNotice(String(failure));
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  async function prepareAction(
    action: "add_folder" | "reindex" | "remove_folder",
    parameters: Record<string, unknown>,
    label: string,
  ) {
    setBusy(true);
    setNotice("");
    try {
      const reviewResp = await invoke<{ request_id: string; payload_hash: string }>("documents", {
        action: "preview",
        parameters: { action, ...parameters },
      });
      const proposal = await invoke<NoteProposal>("documents", {
        action: "propose",
        parameters: {
          request_id: reviewResp.request_id,
          payload_hash: reviewResp.payload_hash,
        },
      });
      setReview({ proposal, action, label });
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function onAddSubmit(event: FormEvent) {
    event.preventDefault();
    if (!folderPath.trim()) return;
    await prepareAction(
      "add_folder",
      { path: folderPath.trim(), recursive },
      `Indexar ${folderPath.trim()}`,
    );
  }

  async function onConfirm() {
    if (!review) return;
    setBusy(true);
    try {
      const receipt = await confirmNote(review.proposal.approval_id);
      setNotice(receipt.message);
      setReview(null);
      if (review.action === "add_folder") setFolderPath("");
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
      await invoke("documents", { action: "discard" });
      setReview(null);
      setNotice("Revisão descartada; o índice não foi alterado.");
    } catch (failure) {
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <p>
        Indexa localmente pastas escolhidas (texto, código, Markdown, PDF e Office) em trechos de
        ~512 tokens. Arquivos secretos, binários e links simbólicos são pulados automaticamente.
      </p>
      <form className="inline-form" onSubmit={onAddSubmit}>
        <label>
          Caminho absoluto da pasta
          <input
            value={folderPath}
            onChange={(event) => setFolderPath(event.target.value)}
            placeholder="C:\\Users\\...\\Documentos"
            disabled={busy || review !== null}
          />
        </label>
        <label className="toggle">
          <input
            type="checkbox"
            checked={recursive}
            onChange={(event) => setRecursive(event.target.checked)}
            disabled={busy || review !== null}
          />{" "}
          Incluir subpastas
        </label>
        <button type="submit" disabled={busy || review !== null || !folderPath.trim()}>
          Preparar pasta
        </button>
      </form>
      {review && (
        <div className="proposal" role="region" aria-label="Revisão de documentos">
          <p>
            <strong>{review.label}:</strong> {review.proposal.summary}
          </p>
          <div className="row-actions">
            <button type="button" disabled={busy} onClick={() => void onConfirm()}>
              Confirmar
            </button>
            <button type="button" className="secondary" disabled={busy} onClick={() => void onDiscard()}>
              Descartar
            </button>
          </div>
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
      {status && (
        <div>
          <p>
            <small>
              {status.folders.length} pasta(s) · {status.total_files} arquivo(s) ·{" "}
              {status.total_chunks} trecho(s)
            </small>
          </p>
          {status.folders.length > 0 && (
            <>
              <button
                type="button"
                className="secondary small"
                disabled={busy || review !== null}
                onClick={() => void prepareAction("reindex", {}, "Reindexar todas as pastas")}
              >
                Reindexar por hash
              </button>
              <ul className="compact-list">
                {status.folders.map((folder) => (
                  <li key={folder.id}>
                    <div>
                      <strong>{folder.path}</strong>
                      <small>
                        {folder.files} arquivo(s) · {folder.chunks} trecho(s)
                      </small>
                    </div>
                    <button
                      type="button"
                      className="danger small"
                      disabled={busy || review !== null}
                      onClick={() =>
                        void prepareAction(
                          "remove_folder",
                          { folder_id: folder.id },
                          `Remover ${folder.path}`,
                        )
                      }
                    >
                      Remover
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}
