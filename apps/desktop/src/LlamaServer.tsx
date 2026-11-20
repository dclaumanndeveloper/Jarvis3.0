import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Status = {
  state: "stopped" | "starting" | "ready" | "failed" | "stopping"; message: string; pid: number | null; port: number | null; model: string | null; alias: string | null; url: string | null;
  started_at: number | null; log: string[]; models: { name: string; size: number }[]; defaults: { port: number; context: number; threads: number };
  limits: Record<string, [number, number]>; orphan: { pid: number; port: number; model: string } | null; notice: string;
};
type Review = {
  request_id: string; payload_hash: string; expires_in: number;
  preview: { command: string[]; binary: string; binary_size: number; binary_sha256: string; model: string; model_size: number; model_sha256: string; alias: string; url: string; port: number; threads: number; context: number; gpu_layers: number | null; effect: string };
};

const stateLabel: Record<Status["state"], string> = { stopped: "Parado", starting: "Iniciando…", ready: "Pronto", failed: "Falhou", stopping: "Encerrando…" };
const gib = (value: number) => `${(value / 2 ** 30).toFixed(1).replace(".", ",")} GiB`;
const remembered = (): string => { try { return window.localStorage.getItem("llama-server-binary") ?? ""; } catch { return ""; } };
const remember = (value: string) => { try { window.localStorage.setItem("llama-server-binary", value); } catch { /* sem armazenamento: só uma conveniência */ } };

export function LlamaServerPanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [binary, setBinary] = useState(remembered), [model, setModel] = useState("");
  const [port, setPort] = useState(""), [threads, setThreads] = useState(""), [context, setContext] = useState(""), [gpu, setGpu] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false), reading = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("llama_server", { action, parameters });

  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o servidor."); }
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

  const active = status?.state === "starting" || status?.state === "ready" || status?.state === "stopping";
  const expired = !!review && now > deadline;
  const locked = busy || !!review || active;
  const number = (text: string) => (text.trim() === "" ? undefined : Number(text));
  const chosen = model || status?.models[0]?.name || "";

  return <section className="wide" aria-labelledby="llama-title">
    <h2 id="llama-title">Servidor llama.cpp local</h2>
    <p role="note">{status?.notice ?? "Inicie o llama-server que você já instalou, com um modelo da sua pasta de modelos."}</p>
    {notice && <p role="status">{notice}</p>}
    {status?.orphan && <p role="alert">Pode haver um llama-server de uma sessão anterior (PID {status.orphan.pid}, porta {status.orphan.port}, modelo {status.orphan.model}). O Jarvis não encerra processos que não iniciou nesta sessão; se ele ainda estiver rodando, encerre-o pelo sistema operacional.{" "}
      <button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("forget"); await refresh(); })}>Esquecer este aviso</button></p>}
    {status && <>
      <p role="status" aria-live="polite"><strong>{stateLabel[status.state]}</strong>{status.model ? ` — ${status.model}` : ""}{status.url ? ` em ${status.url}` : ""}{status.pid ? ` (PID ${status.pid})` : ""}{status.message && status.state !== "ready" ? ` — ${status.message}` : ""}</p>
      {status.state === "ready" && status.url && <p>Para usar este servidor, cadastre um perfil <strong>llama.cpp</strong> em Provedores de IA com a URL <code>{status.url}</code> e o modelo <code>{status.alias}</code>. O Jarvis não cria o perfil sozinho.</p>}
      {(status.state === "starting" || status.state === "ready") && <button type="button" disabled={busy} onClick={() => void run(async () => { const result = await api<{ message: string }>("stop"); if (mounted.current) { setNotice(result.message); await refresh(); } })}>Parar o servidor</button>}
      {status.log.length > 0 && <details><summary>Últimas linhas de saída do servidor</summary><pre className="diff" tabIndex={0}>{status.log.join("\n")}</pre></details>}
      {!review && <form onSubmit={event => { event.preventDefault(); void run(async () => {
        remember(binary.trim());
        const next = await api<Review>("preview", { action: "start", binary: binary.trim(), model: chosen, ...(number(port) !== undefined ? { port: number(port) } : {}), ...(number(threads) !== undefined ? { threads: number(threads) } : {}), ...(number(context) !== undefined ? { context: number(context) } : {}), ...(number(gpu) !== undefined ? { gpu_layers: number(gpu) } : {}) });
        if (!mounted.current) return;
        setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now());
      }); }}>
        <fieldset disabled={locked}><legend>Iniciar um servidor</legend>
          <label>Caminho completo do llama-server (ou llama-server.exe)<input value={binary} required maxLength={1024} placeholder="C:\llama.cpp\llama-server.exe  ou  /usr/local/bin/llama-server" onChange={event => setBinary(event.target.value)} /></label>
          <label>Modelo<select value={chosen} onChange={event => setModel(event.target.value)} required>{status.models.length === 0 && <option value="">Nenhum modelo com SHA-256 — importe um em Modelos GGUF</option>}{status.models.map(item => <option key={item.name} value={item.name}>{item.name} ({gib(item.size)})</option>)}</select></label>
          <details><summary>Opções (os valores padrão servem para começar)</summary>
            <label>Porta (127.0.0.1) — padrão {status.defaults.port}<input inputMode="numeric" value={port} onChange={event => setPort(event.target.value)} /></label>
            <label>Threads — padrão {status.defaults.threads}<input inputMode="numeric" value={threads} onChange={event => setThreads(event.target.value)} /></label>
            <label>Contexto (tokens) — padrão {status.defaults.context}<input inputMode="numeric" value={context} onChange={event => setContext(event.target.value)} /></label>
            <label>Camadas na GPU (opcional; vazio não passa a opção)<input inputMode="numeric" value={gpu} onChange={event => setGpu(event.target.value)} /></label>
          </details>
          <button type="submit" disabled={!binary.trim() || !chosen}>Revisar início</button>
        </fieldset>
      </form>}
    </>}
    {review && <aside className="proposal" aria-label="Revisão do início do servidor"><h3>Iniciar o servidor</h3>
      <h4>Comando exato</h4><pre className="diff" tabIndex={0}>{review.preview.command.join("\n")}</pre>
      <dl>
        <div><dt>Programa</dt><dd><code>{review.preview.binary}</code> — {gib(review.preview.binary_size)}<br />SHA-256 <code>{review.preview.binary_sha256}</code></dd></div>
        <div><dt>Modelo</dt><dd>{review.preview.model} — {gib(review.preview.model_size)}<br />SHA-256 <code>{review.preview.model_sha256}</code></dd></div>
        <div><dt>Endereço</dt><dd><code>{review.preview.url}</code> (só este computador), nome do modelo <code>{review.preview.alias}</code></dd></div>
        <div><dt>Recursos</dt><dd>{review.preview.threads} threads, contexto {review.preview.context}{review.preview.gpu_layers !== null ? `, ${review.preview.gpu_layers} camadas na GPU` : ", sem opção de GPU"}</dd></div>
      </dl>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try {
          const receipt = await confirmNote(approval.approval_id);
          if (!mounted.current) return;
          setNotice(receipt.state === "dispatched" ? "Processo iniciado. O servidor só conta como pronto quando responder; acompanhe o estado acima." : `Não iniciado: ${receipt.message}`);
          setReview(null); setApproval(null); await refresh();
        } catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: o servidor pode ter iniciado. Atualize o estado antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar e iniciar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi iniciado."); await refresh(); } })}>Descartar revisão</button>
    </aside>}
  </section>;
}
