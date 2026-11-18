import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Session = { id: string; repository: string; branch: string; worktree: string; base: string; created_at: string; available: boolean };
type Status = { git_ready: boolean; message: string; folder: string; sessions: Session[]; invalid_records: number };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { repository: string; base: string; branch: string; worktree: string; current_branch: string; uncommitted: number; effect: string } };

export function Developer() {
  const [status, setStatus] = useState<Status | null>(null);
  const [repository, setRepository] = useState("");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("developer", { action, parameters });

  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado local do modo Desenvolvedor."); }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void refresh(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => { mounted.current = false; clearInterval(timer); }; }, []);

  const expired = !!review && now > deadline;
  return <div className="view-grid"><section className="wide developer" aria-labelledby="developer-title">
    <h2 id="developer-title">Modo Desenvolvedor — cópia Git isolada</h2>
    <p>Prepara uma cópia (<code>git worktree</code>) em uma branch nova <code>jarvis/dev-…</code> a partir do último commit do repositório que você escolher. O original não é alterado além do registro do worktree, e as alterações não commitadas dele não são copiadas. Nada é enviado à rede, e nada é criado sem revisão e confirmação de uso única. O Git roda sem shell, sem hooks e sem credenciais; filtros e configurações do próprio repositório ainda podem executar código durante o checkout.</p>
    {notice && <p role="status">{notice}</p>}
    {status && !status.git_ready && <p role="alert">{status.message}</p>}
    {status && <><p>Pasta das cópias: <code>{status.folder}</code>. Não entram no backup do Jarvis; faça backup dos seus repositórios à parte.</p>
      <h3>Sessões preparadas</h3>
      {status.sessions.length === 0 ? <p>Nenhuma cópia preparada ainda.</p> : <ul className="profile-list">{status.sessions.map(item => <li key={item.id}><span><strong>{item.branch}</strong> · base {item.base.slice(0, 12)} · {item.created_at.slice(0, 19).replace("T", " ")} UTC<br /><small>{item.repository} → {item.worktree}{item.available ? "" : " · pasta ausente"}</small></span></li>)}</ul>}
      {status.invalid_records > 0 && <p role="note">{status.invalid_records} registro(s) de sessão inválido(s) foram ignorados, sem apagar ou reparar nada.</p>}</>}
    <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare", repository: repository.trim() }); if (!mounted.current) return; setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }); }}>
      <label>Raiz do repositório Git (caminho absoluto)<input value={repository} maxLength={1000} disabled={busy || !!review} onChange={event => setRepository(event.target.value)} placeholder="C:\Projetos\meu-repo" /></label>
      <button type="submit" disabled={busy || !!review || !repository.trim() || (status !== null && !status.git_ready)}>Revisar preparo da cópia</button>
    </form>
    {review && <aside className="proposal" aria-label="Revisão do preparo da cópia"><h3>Confirmar uma única operação</h3>
      <dl><dt>Repositório</dt><dd>{review.preview.repository}</dd><dt>Commit-base</dt><dd>{review.preview.base}</dd><dt>Branch atual do original</dt><dd>{review.preview.current_branch}</dd><dt>Nova branch</dt><dd>{review.preview.branch}</dd><dt>Pasta da cópia</dt><dd>{review.preview.worktree}</dd><dt>Alterações não copiadas</dt><dd>{review.preview.uncommitted}</dd></dl>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Confirmado" : receipt.state === "failed" ? "Não concluído" : "Incerto"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a cópia pode ter sido criada. Confira com `git worktree list` no repositório antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar criação da cópia</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi criado."); } })}>Descartar revisão</button>
    </aside>}
  </section></div>;
}
