import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Model = { name: string; size: number; modified: number; sha256: string | null };
type Job = { state: "idle" | "running" | "done" | "failed" | "cancelled"; kind: "" | "copy" | "download"; name: string; host: string; copied: number; total: number; message: string };
type Status = { models: Model[]; partials: string[]; job: Job; folder: string; limits: { min_size: number; max_size: number; margin: number; name: number; url: number }; notice: string };
type Review = {
  request_id: string; payload_hash: string; expires_in: number;
  preview: { kind: "import" | "remove" | "download"; name: string; size?: number; source?: string; header?: { version: number; tensors: number; metadata: number }; host?: string; path?: string; has_query?: boolean; sha256?: string | null; target: string; free?: number; effect: string };
};

const gib = (value: number) => `${(value / 2 ** 30).toFixed(1).replace(".", ",")} GiB`;

export function GGUFModelsPanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [path, setPath] = useState(""), [name, setName] = useState(""), [url, setUrl] = useState(""), [downloadName, setDownloadName] = useState(""), [sha, setSha] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false), reading = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("gguf", { action, parameters });

  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar os modelos."); }
    finally { reading.current = false; }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => {
    mounted.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 1500);
    return () => { mounted.current = false; clearInterval(timer); };
  }, []);

  const running = status?.job.state === "running";
  const expired = !!review && now > deadline;
  const locked = busy || !!review || running;
  const prepare = (action: "import" | "remove" | "download", parameters: object) => run(async () => {
    const next = await api<Review>("preview", { action, ...parameters });
    if (!mounted.current) return;
    setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now());
  });
  const drop = (message: string) => run(async () => {
    await api("discard");
    if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice(message); await refresh(); }
  });

  return <section className="wide" aria-labelledby="gguf-title">
    <h2 id="gguf-title">Modelos GGUF locais</h2>
    <p role="note">{status?.notice ?? "Importe um arquivo .gguf que você já baixou para a pasta de modelos do Jarvis. Nada é baixado nem executado."}</p>
    {notice && <p role="status">{notice}</p>}
    {status && <>
      <h3>Instalados</h3>
      {status.models.length === 0 ? <p>Nenhum modelo na pasta de modelos.</p> : <ul className="plain-list">{status.models.map(model => <li key={model.name}>
        <strong>{model.name}</strong> — {gib(model.size)} — SHA-256 {model.sha256 ? <code>{model.sha256.slice(0, 16)}…</code> : "não registrado"}
        {" "}<button type="button" className="secondary" disabled={locked} onClick={() => void prepare("remove", { name: model.name })}>Apagar…</button>
      </li>)}</ul>}
      {status.partials.length > 0 && <><h3>Restos de cópia interrompida</h3><ul className="plain-list">{status.partials.map(item => <li key={item}>{item}{" "}<button type="button" className="secondary" disabled={locked} onClick={() => void prepare("remove", { name: item })}>Apagar…</button></li>)}</ul></>}
      {running && <div role="status" aria-live="polite">
        <p>{status.job.kind === "download" ? `Baixando «${status.job.name}»${status.job.host ? ` de ${status.job.host}` : ""}` : `Copiando «${status.job.name}»`}: {gib(status.job.copied)}{status.job.total > 0 ? ` de ${gib(status.job.total)}` : " (tamanho não informado pelo servidor)"}.</p>
        {status.job.total > 0 ? <progress max={status.job.total} value={status.job.copied} aria-label="Andamento" /> : <progress aria-label="Andamento sem total conhecido" />}{" "}
        <button type="button" className="secondary" disabled={busy} onClick={() => void drop("Cancelamento pedido. Nada fica instalado pela metade.")}>Cancelar</button></div>}
      {!running && status.job.state !== "idle" && <p role="status">{status.job.message}</p>}
      {!review && <form onSubmit={event => { event.preventDefault(); void prepare("import", { path: path.trim(), ...(name.trim() ? { name: name.trim() } : {}) }); }}>
        <fieldset disabled={locked}><legend>Importar um arquivo</legend>
          <label>Caminho completo do arquivo .gguf<input value={path} required maxLength={1024} placeholder="C:\Modelos\qwen2.5-7b-q4.gguf  ou  /home/voce/modelos/qwen.gguf" onChange={event => setPath(event.target.value)} /></label>
          <label>Nome na pasta de modelos (opcional)<input value={name} maxLength={status.limits.name} placeholder="igual ao do arquivo" onChange={event => setName(event.target.value)} /></label>
          <button type="submit" disabled={!path.trim()}>Revisar importação</button>
        </fieldset>
      </form>}
      {!review && <form onSubmit={event => { event.preventDefault(); void prepare("download", { url: url.trim(), ...(downloadName.trim() ? { name: downloadName.trim() } : {}), ...(sha.trim() ? { sha256: sha.trim() } : {}) }); }}>
        <fieldset disabled={locked}><legend>Baixar de um endereço HTTPS</legend>
          <label>Endereço do arquivo .gguf<input value={url} required maxLength={status.limits.url} placeholder="https://huggingface.co/organização/repositório/resolve/main/modelo.gguf" onChange={event => setUrl(event.target.value)} /></label>
          <label>Nome na pasta de modelos (opcional, padrão: o do endereço)<input value={downloadName} maxLength={status.limits.name} onChange={event => setDownloadName(event.target.value)} /></label>
          <label>SHA-256 esperado (opcional, 64 caracteres hexadecimais)<input value={sha} maxLength={64} spellCheck={false} onChange={event => setSha(event.target.value)} /></label>
          <button type="submit" disabled={!url.trim()}>Revisar download</button>
          <small>Nada é baixado antes da confirmação. O servidor pode redirecionar para outros servidores HTTPS públicos; o endereço final aparece no andamento. Sem login nem credenciais.</small>
        </fieldset>
      </form>}
      <details><summary>Detalhes</summary><p>Pasta de modelos: <code>{status.folder}</code></p>
        <p>Aceita GGUF versões 2 e 3, de {gib(status.limits.min_size)} a {gib(status.limits.max_size)}, com {gib(status.limits.margin)} livres sobrando depois da cópia. A pasta fica no perfil do aplicativo e não entra no backup de projeto.</p></details>
    </>}
    {review && <aside className="proposal" aria-label="Revisão do modelo GGUF"><h3>{review.preview.kind === "import" ? "Importar modelo" : review.preview.kind === "download" ? "Baixar modelo" : "Apagar modelo"}</h3>
      <dl>
        <div><dt>Arquivo</dt><dd>{review.preview.name}{review.preview.size !== undefined ? ` — ${gib(review.preview.size)}` : " — tamanho conhecido só ao começar"}</dd></div>
        {review.preview.host && <div><dt>Servidor</dt><dd><code>{review.preview.host}</code> <code>{review.preview.path}</code>{review.preview.has_query ? " (com parâmetros de consulta, não exibidos)" : ""}</dd></div>}
        {review.preview.kind === "download" && <div><dt>SHA-256 esperado</dt><dd>{review.preview.sha256 ? <code>{review.preview.sha256}</code> : "não informado — será só registrado o do arquivo baixado"}</dd></div>}
        {review.preview.source && <div><dt>Origem</dt><dd><code>{review.preview.source}</code></dd></div>}
        {review.preview.header && <div><dt>Cabeçalho GGUF</dt><dd>versão {review.preview.header.version}, {review.preview.header.tensors} tensores, {review.preview.header.metadata} metadados</dd></div>}
        <div><dt>Destino</dt><dd><code>{review.preview.target}</code></dd></div>
        {review.preview.free !== undefined && <div><dt>Espaço livre</dt><dd>{gib(review.preview.free)}</dd></div>}
      </dl>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try {
          const receipt = await confirmNote(approval.approval_id);
          if (!mounted.current) return;
          setNotice(receipt.state === "dispatched" ? "Cópia iniciada em segundo plano. Acompanhe o andamento acima; o resultado só vale quando aparecer como instalado." : `${receipt.state === "confirmed" ? "Concluído" : "Não concluído"}: ${receipt.message}`);
          setReview(null); setApproval(null); await refresh();
        } catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a operação pode ter começado. Atualize a lista antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void drop("Revisão descartada. Nada foi alterado.")}>Descartar revisão</button>
    </aside>}
  </section>;
}
