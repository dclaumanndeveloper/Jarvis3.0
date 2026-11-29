import { FormEvent, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type PdfResult = {
  file_name: string;
  bytes: number;
  sha256: string;
  page_count: number;
  max_pages: number;
  truncated: boolean;
  ignored_actions: string[];
  warnings?: string[];
  injection_scan?: {
    suspicious: boolean;
    risk: string;
    score: number;
    signals: Array<{ kind: string; label: string }>;
  };
  untrusted_content: boolean;
  text: string;
};

export function PdfReaderPanel() {
  const [path, setPath] = useState("");
  const [maxPages, setMaxPages] = useState(50);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [result, setResult] = useState<PdfResult | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!path.trim()) return;
    setBusy(true);
    setNotice("");
    try {
      const next = await invoke<PdfResult>("pdf_reader", {
        path: path.trim(),
        maxPages,
      });
      setResult(next);
    } catch (failure) {
      setResult(null);
      setNotice(String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <p>
        Extrai somente texto de um arquivo <code>.pdf</code> local (até 20 MiB e 200 páginas).{" "}
        <strong>PDF criptografado é recusado</strong>, scripts embutidos são ignorados e o texto é{" "}
        <strong>dado não confiável</strong>.
      </p>
      <form className="inline-form" onSubmit={onSubmit}>
        <label>
          Caminho absoluto do PDF
          <input
            value={path}
            onChange={(event) => setPath(event.target.value)}
            placeholder="C:\\caminho\\documento.pdf"
            disabled={busy}
          />
        </label>
        <label>
          Máx. páginas
          <input
            type="number"
            min={1}
            max={200}
            value={maxPages}
            onChange={(event) => setMaxPages(Number(event.target.value))}
            disabled={busy}
          />
        </label>
        <button type="submit" disabled={busy || !path.trim()}>
          {busy ? "Lendo…" : "Ler texto do PDF"}
        </button>
      </form>
      {notice && <p role="status">{notice}</p>}
      {result && (
        <div className="proposal" role="region" aria-label="Texto extraído do PDF">
          <p>
            <strong>{result.file_name}</strong> · {result.page_count} página(s) · SHA-256{" "}
            <code>{result.sha256.slice(0, 12)}</code>
            {result.truncated ? " · (truncado no limite)" : ""}
          </p>
          {result.ignored_actions.length > 0 && (
            <p role="alert">
              Atenção: ações ativas ignoradas passivamente:{" "}
              {result.ignored_actions.join(", ")}.
            </p>
          )}
          {result.injection_scan?.suspicious && (
            <p role="alert">
              Alerta de segurança ({result.injection_scan.risk}): possíveis sinais de
              injeção de instrução detectados (
              {result.injection_scan.signals.map((item) => item.kind).join(", ")}). O texto é apenas
              dado não confiável.
            </p>
          )}
          <pre className="note-content">{result.text || "(Nenhum texto legível extraído.)"}</pre>
        </div>
      )}
    </div>
  );
}
