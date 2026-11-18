import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Manifest = { name: string; version: string; description: string; author: string; permissions: string[]; commands: { name: string; description: string; parameters: { name: string; type: string; required: boolean; description: string }[] }[] };
type Item = { id: string; state: "new" | "approved" | "changed" | "invalid" | "missing"; reason: string; sha256: string | null; size: number | null; manifest: Manifest | null };
type Status = { folder: string; plugins: Item[]; ignored_files: number; approvals_ok: boolean; limits: { max_source: number; max_approved: number }; permissions: Record<string, string> };
type Preview = { kind: "approve" | "revoke"; name: string; effect: string; sha256?: string; size?: number; manifest?: Manifest; permission_labels?: Record<string, string>; source?: string; replaces?: boolean };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: Preview };

const stateLabel: Record<Item["state"], string> = { new: "Não aprovado", approved: "Aprovado", changed: "Alterado depois da aprovação", invalid: "Inválido", missing: "Arquivo ausente" };

export function Plugins() {
  const [status, setStatus] = useState<Status | null>(null);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("plugins", { action, parameters });

  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar os plugins."); }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void refresh(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => { mounted.current = false; clearInterval(timer); }; }, []);

  function startReview(next: Review) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
  const expired = !!review && now > deadline;

  return <div className="view-grid"><section className="wide plugins" aria-labelledby="plugins-title">
    <h2 id="plugins-title">Plugins — código de terceiros, aprovado arquivo a arquivo</h2>
    <p>Um plugin é um arquivo <code>.py</code> que <strong>você</strong> coloca na pasta de plugins. O Jarvis nunca baixa nem instala plugins e <strong>não executa nada ao listar ou aprovar</strong>: lê o arquivo e o manifesto <code>PLUGIN</code> sem importá-lo. Aprovar autoriza <em>aquele arquivo exato</em> (pelo hash); qualquer alteração anula a aprovação. Esta etapa só aprova; a execução vem depois, com confirmação a cada chamada. Plugins rodam como o seu usuário: <strong>não há sandbox contra código malicioso</strong>.</p>
    {notice && <p role="status">{notice}</p>}
    {status && <>
      <p>Pasta: <code>{status.folder}</code> (arquivos de até {Math.round(status.limits.max_source / 1024)} KB, para poderem ser lidos por inteiro).{status.ignored_files > 0 ? ` ${status.ignored_files} arquivo(s) ignorado(s) por nome ou tipo.` : ""}</p>
      {!status.approvals_ok && <p role="alert">O arquivo de aprovações está inválido: <strong>todos os plugins ficam negados</strong>. Corrija ou apague <code>plugin_approvals.json</code> na pasta de dados.</p>}
      {status.plugins.length === 0 ? <p>Nenhum plugin encontrado na pasta.</p> : <ul className="profile-list">{status.plugins.map(item => <li key={item.id}><span><strong>{item.manifest?.name || item.id}</strong> <code>{item.id}.py</code> · {stateLabel[item.state]}{item.sha256 ? ` · ${item.sha256.slice(0, 12)}` : ""}<br /><small>{item.manifest ? `${item.manifest.description || "Sem descrição"} · ${item.manifest.commands.length} comando(s) · permissões: ${item.manifest.permissions.length ? item.manifest.permissions.map(p => status.permissions[p] ?? p).join("; ") : "nenhuma"}` : item.reason}</small></span>
        {(item.state === "new" || item.state === "changed") && item.manifest && <button type="button" disabled={busy || !!review} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "approve", name: item.id }); if (mounted.current) startReview(next); })}>Revisar código e aprovar</button>}
        {(item.state === "approved" || item.state === "changed" || item.state === "missing") && <button type="button" className="secondary" disabled={busy || !!review} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "revoke", name: item.id }); if (mounted.current) startReview(next); })}>Revogar aprovação</button>}</li>)}</ul>}</>}
    {review && <aside className="proposal" aria-label="Revisão de plugin"><h3>{review.preview.kind === "approve" ? `Aprovar ${review.preview.name}` : `Revogar ${review.preview.name}`}</h3>
      {review.preview.kind === "approve" && review.preview.manifest && <><dl><dt>Hash SHA-256</dt><dd><code>{review.preview.sha256}</code></dd><dt>Tamanho</dt><dd>{review.preview.size} bytes</dd><dt>Permissões declaradas</dt><dd>{Object.values(review.preview.permission_labels ?? {}).join("; ") || "nenhuma"}</dd><dt>Comandos</dt><dd><ul>{review.preview.manifest.commands.map(command => <li key={command.name}><code>{command.name}</code>({command.parameters.map(p => `${p.name}: ${p.type}${p.required ? "" : "?"}`).join(", ")}) — {command.description}</li>)}</ul></dd></dl>
        {review.preview.replaces && <p role="alert">Já havia uma aprovação para outra versão deste arquivo; ela será substituída.</p>}
        <h4>Código-fonte completo</h4><pre className="diff" tabIndex={0}>{review.preview.source}</pre></>}
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Confirmado" : receipt.state === "failed" ? "Não concluído" : "Incerto"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a aprovação pode ter sido gravada. Atualize a lista antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi alterado."); await refresh(); } })}>Descartar revisão</button>
    </aside>}
  </section></div>;
}
