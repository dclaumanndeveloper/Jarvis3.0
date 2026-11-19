import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Session = { id: string; repository: string; branch: string; worktree: string; base: string; created_at: string; available: boolean };
type Proposal = { id: string; session_id: string; branch: string; instruction: string; files: string[]; expires_in: number };
type Run = { session_id: string; branch: string; target: string; exit_code: number | null; timed_out: boolean; seconds: number; truncated: boolean; output: string; finished_at: string };
type Reconcile = { session_id: string; branch: string; head: string; uncommitted: number; commits_ahead: number; remote: null | { origin: string | null; branch: null | { published: boolean; head: string | null; same_as_local: boolean }; pull_requests: null | { number: number | null; url: string | null; state: string | null; draft: boolean; checks?: null | { overall: "success" | "failure" | "pending" | "none"; counts: Record<string, number>; items: { name: string; state: string; url: string | null }[]; truncated: boolean } }[]; errors: string[] } };
type Commit = { session_id: string; branch: string; commit: string; subject: string; files: number; at: string };
type Status = { git_ready: boolean; message: string; folder: string; sessions: Session[]; invalid_records: number; proposals: Proposal[]; local_ai_ready: boolean; llama_profiles?: { id: string; name: string; model: string }[]; runs: Run[]; python: string; commits: Commit[] };
type Preview = { kind: "create" | "edit_generate" | "apply_edit" | "run_tests" | "commit" | "push" | "pr" | "remove"; repository?: string; base?: string; branch: string; worktree: string; current_branch?: string; uncommitted?: number; effect: string; instruction?: string; model?: string; engine?: string; files?: { path: string; size?: number; sha256?: string; diff?: string; status?: string }[]; python?: string; target?: string; timeout?: number; diff?: string; author?: string; message?: string; head?: string; ignored?: string[]; ignored_total?: number; title?: string; body?: string; remote?: string; url?: string; commits?: { sha: string; subject: string }[]; stat?: string };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: Preview };

export function Developer() {
  const [status, setStatus] = useState<Status | null>(null);
  const [repository, setRepository] = useState(""), [editSession, setEditSession] = useState(""), [paths, setPaths] = useState(""), [instruction, setInstruction] = useState(""), [engine, setEngine] = useState(""), [testSession, setTestSession] = useState(""), [commitSession, setCommitSession] = useState(""), [reconciled, setReconciled] = useState<Reconcile | null>(null), [prSession, setPrSession] = useState(""), [prBase, setPrBase] = useState("main"), [prTitle, setPrTitle] = useState(""), [prBody, setPrBody] = useState(""), [commitMessage, setCommitMessage] = useState(""), [python, setPython] = useState(""), [target, setTarget] = useState("");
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

  function startReview(next: Review) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
  const expired = !!review && now > deadline;
  return <div className="view-grid"><section className="wide developer" aria-labelledby="developer-title">
    <h2 id="developer-title">Modo Desenvolvedor — cópia Git isolada</h2>
    <p>Prepara uma cópia (<code>git worktree</code>) em uma branch nova <code>jarvis/dev-…</code> a partir do último commit do repositório que você escolher. O original não é alterado além do registro do worktree, e as alterações não commitadas dele não são copiadas. Nada é enviado à rede, e nada é criado sem revisão e confirmação de uso única. O Git roda sem shell, sem hooks e sem credenciais; filtros e configurações do próprio repositório ainda podem executar código durante o checkout.</p>
    {notice && <p role="status">{notice}</p>}
    {status && !status.git_ready && <p role="alert">{status.message}</p>}
    {status && <><p>Pasta das cópias: <code>{status.folder}</code>. Não entram no backup do Jarvis; faça backup dos seus repositórios à parte.</p>
      <h3>Sessões preparadas</h3>
      {status.sessions.length === 0 ? <p>Nenhuma cópia preparada ainda.</p> : <ul className="profile-list">{status.sessions.map(item => <li key={item.id}><span><strong>{item.branch}</strong> · base {item.base.slice(0, 12)} · {item.created_at.slice(0, 19).replace("T", " ")} UTC<br /><small>{item.repository} → {item.worktree}{item.available ? "" : " · pasta ausente"}</small></span><button type="button" className="secondary" disabled={busy || !!review || !item.available || !status.local_ai_ready} onClick={() => setEditSession(item.id)}>Editar com IA local</button><button type="button" className="secondary" disabled={busy || !!review || !item.available} onClick={() => setTestSession(item.id)}>Rodar testes</button><button type="button" className="secondary" disabled={busy || !!review || !item.available} onClick={() => setCommitSession(item.id)}>Fazer commit</button><button type="button" className="secondary" disabled={busy || !!review || !item.available} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "prepare_push", session_id: item.id }); if (mounted.current) startReview(next); })}>Publicar no GitHub</button><button type="button" className="secondary" disabled={busy || !!review || !item.available} onClick={() => setPrSession(item.id)}>Abrir PR rascunho</button><button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { const next = await api<Reconcile>("preview", { action: "reconcile", session_id: item.id }); if (mounted.current) setReconciled(next); })}>Conferir estado</button><button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { const next = await api<Reconcile>("preview", { action: "reconcile", session_id: item.id, remote: true }); if (mounted.current) setReconciled(next); })}>Conferir no GitHub</button><button type="button" className="secondary" disabled={busy || !!review} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "prepare_remove", session_id: item.id }); if (mounted.current) startReview(next); })}>Remover cópia</button></li>)}</ul>}
      {!status.local_ai_ready && !(status.llama_profiles ?? []).length && status.sessions.length > 0 && <p role="note">Habilite a IA local em Sistema (ou cadastre um perfil llama.cpp em Provedores de IA) para propor edições.</p>}
      {status.invalid_records > 0 && <p role="note">{status.invalid_records} registro(s) de sessão inválido(s) foram ignorados, sem apagar ou reparar nada.</p>}</>}
    <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare", repository: repository.trim() }); if (mounted.current) startReview(next); }); }}>
      <label>Raiz do repositório Git (caminho absoluto)<input value={repository} maxLength={1000} disabled={busy || !!review} onChange={event => setRepository(event.target.value)} placeholder="C:\Projetos\meu-repo" /></label>
      <button type="submit" disabled={busy || !!review || !repository.trim() || (status !== null && !status.git_ready)}>Revisar preparo da cópia</button>
    </form>
    {editSession && !review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare_edit", session_id: editSession, paths: paths.split("\n").map(item => item.trim()).filter(Boolean), instruction: instruction.trim(), ...(engine ? { profile_id: engine } : {}) }); if (mounted.current) startReview(next); }); }}>
      <h3>Editar com IA local</h3>
      <p>Até 5 arquivos .py, .md, .toml ou .txt da cópia (até 20 KB cada, 50 KB no total), um caminho relativo por linha. O texto é enviado só ao modelo local escolhido (Ollama ou um perfil llama.cpp em loopback; perfis em nuvem não são aceitos), depois da sua confirmação; nada é escrito antes de você revisar o diff.</p>
      <label>Arquivos<textarea value={paths} rows={4} maxLength={1200} disabled={busy} onChange={event => setPaths(event.target.value)} placeholder={"src/app.py\nREADME.md"} /></label>
      <label>Modelo<select value={engine} disabled={busy} onChange={event => setEngine(event.target.value)}><option value="">IA local (Ollama de Sistema → IA local)</option>{(status?.llama_profiles ?? []).map(item => <option key={item.id} value={item.id}>{item.name} — llama.cpp local, {item.model}</option>)}</select></label>
      <label>Instrução<textarea value={instruction} rows={3} maxLength={1000} disabled={busy} onChange={event => setInstruction(event.target.value)} /></label>
      <button type="submit" disabled={busy || !paths.trim() || !instruction.trim()}>Revisar envio ao modelo</button>{" "}
      <button type="button" className="secondary" disabled={busy} onClick={() => setEditSession("")}>Cancelar</button>
    </form>}
    {reconciled && <aside className="proposal" aria-label="Estado da sessão"><h3>Estado de {reconciled.branch}</h3>
      <p>Leitura apenas: nada é alterado nem reenviado. Commit atual <code>{reconciled.head.slice(0, 12)}</code>, {reconciled.commits_ahead} commit(s) à frente da base, {reconciled.uncommitted} alteração(ões) não commitada(s).</p>
      {reconciled.remote && <><p>Repositório: {reconciled.remote.origin ?? "indisponível"}.</p>
        {reconciled.remote.branch && <p>{reconciled.remote.branch.published ? (reconciled.remote.branch.same_as_local ? "A branch está no GitHub exatamente neste commit." : `A branch está no GitHub em outro commit (${reconciled.remote.branch.head?.slice(0, 12)}).`) : "A branch não está no GitHub."}</p>}
        {reconciled.remote.pull_requests && (reconciled.remote.pull_requests.length === 0 ? <p>Nenhum PR desta branch.</p> : reconciled.remote.pull_requests.map(pr => <div key={`${pr.number}-${pr.url}`}><p>{`PR ${pr.number ?? "?"} (${pr.state ?? "?"}${pr.draft ? ", rascunho" : ""})${pr.url ? ` ${pr.url}` : ""}`}</p>
          {pr.checks && <details open={pr.checks.overall === "failure"}><summary>Checks: {({ success: "todos passaram", failure: "há falhas", pending: "em andamento", none: "nenhum check" } as Record<string, string>)[pr.checks.overall]} ({pr.checks.counts.success ?? 0} ok, {pr.checks.counts.failure ?? 0} falha, {pr.checks.counts.pending ?? 0} pendente)</summary><ul>{pr.checks.items.map(check => <li key={check.name}>{check.state === "success" ? "✔" : check.state === "failure" ? "✘" : check.state === "neutral" ? "–" : "…"} {check.name}{check.url ? ` — ${check.url}` : ""}</li>)}</ul>{pr.checks.truncated && <p role="note">Lista truncada em 50 checks.</p>}</details>}</div>))}
        {reconciled.remote.errors.map(message => <p key={message} role="alert">{message}</p>)}</>}
      <button type="button" className="secondary" onClick={() => setReconciled(null)}>Fechar</button>
    </aside>}
    {prSession && !review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare_pr", session_id: prSession, base: prBase.trim(), title: prTitle, body: prBody }); if (mounted.current) startReview(next); }); }}>
      <h3>PR rascunho no GitHub</h3>
      <p>Cria um pull request <strong>rascunho</strong> da branch já publicada. O Jarvis nunca o marca como pronto nem faz merge. Publique a branch antes.</p>
      <label>Branch de destino<input value={prBase} maxLength={100} disabled={busy} onChange={event => setPrBase(event.target.value)} /></label>
      <label>Título (até 120 caracteres)<input value={prTitle} maxLength={120} disabled={busy} onChange={event => setPrTitle(event.target.value)} /></label>
      <label>Descrição (opcional, até 4.000 caracteres)<textarea value={prBody} rows={5} maxLength={4000} disabled={busy} onChange={event => setPrBody(event.target.value)} /></label>
      <button type="submit" disabled={busy || !prBase.trim() || !prTitle.trim()}>Revisar PR</button>{" "}
      <button type="button" className="secondary" disabled={busy} onClick={() => setPrSession("")}>Cancelar</button>
    </form>}
    {commitSession && !review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare_commit", session_id: commitSession, message: commitMessage }); if (mounted.current) startReview(next); }); }}>
      <h3>Commit local na cópia</h3>
      <p>Commita <strong>todas</strong> as alterações de texto da cópia (inclusive as já em stage e os arquivos novos), até 50 arquivos, e você revisa o diff completo antes. Não envia nada: sem push, sem rede, sem hooks. Segredos (<code>.env</code>, chaves, <code>credentials*</code>), binários, links e arquivos acima de 1 MB são recusados.</p>
      <label>Mensagem do commit<textarea value={commitMessage} rows={4} maxLength={2000} disabled={busy} onChange={event => setCommitMessage(event.target.value)} placeholder={"Resumo em até 100 caracteres\n\nDetalhes opcionais"} /></label>
      <button type="submit" disabled={busy || !commitMessage.trim()}>Revisar commit</button>{" "}
      <button type="button" className="secondary" disabled={busy} onClick={() => setCommitSession("")}>Cancelar</button>
    </form>}
    {status && status.commits.length > 0 && <><h3>Commits feitos nesta sessão do app</h3><ul className="profile-list">{status.commits.map(item => <li key={item.commit}><span><strong>{item.commit.slice(0, 12)}</strong> · {item.subject} · {item.files} arquivo(s)<br /><small>{item.branch} · {item.at.slice(0, 19).replace("T", " ")} UTC</small></span></li>)}</ul></>}
    {testSession && !review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "prepare_tests", session_id: testSession, python: python.trim(), target: target.trim() }); if (mounted.current) startReview(next); }); }}>
      <h3>Rodar testes (pytest)</h3>
      <p role="note"><strong>Executa código do repositório.</strong> Pode acessar a rede e seus arquivos. Só use em cópias em que você confia, inclusive no que a IA editou.</p>
      <label>Interpretador Python (caminho absoluto; vazio usa {status?.python})<input value={python} maxLength={1000} disabled={busy} onChange={event => setPython(event.target.value)} /></label>
      <label>Alvo opcional (arquivo ou pasta relativa, ex.: tests)<input value={target} maxLength={200} disabled={busy} onChange={event => setTarget(event.target.value)} /></label>
      <button type="submit" disabled={busy}>Revisar execução</button>{" "}
      <button type="button" className="secondary" disabled={busy} onClick={() => setTestSession("")}>Cancelar</button>
    </form>}
    {status && status.runs.length > 0 && <><h3>Últimas execuções de teste</h3>{status.runs.map(item => <details key={item.finished_at + item.branch}><summary>{item.branch} · {item.timed_out ? "tempo esgotado" : `código ${item.exit_code}`} · {item.seconds} s{item.target ? ` · ${item.target}` : ""}</summary>{item.truncated && <p role="note">Saída truncada.</p>}<pre className="diff" tabIndex={0}>{item.output}</pre></details>)}</>}
    {status && status.proposals.length > 0 && !review && <><h3>Propostas geradas</h3><ul className="profile-list">{status.proposals.map(item => <li key={item.id}><span><strong>{item.branch}</strong> · {item.files.join(", ")}<br /><small>{item.instruction} · expira em ~{Math.ceil(item.expires_in / 60)} min</small></span><button type="button" disabled={busy} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "apply_edit", edit_id: item.id }); if (mounted.current) startReview(next); })}>Revisar diff</button></li>)}</ul></>}
    {review && <aside className="proposal" aria-label="Revisão do modo Desenvolvedor"><h3>Confirmar uma única operação</h3>
      {review.preview.kind === "create" && <dl><dt>Repositório</dt><dd>{review.preview.repository}</dd><dt>Commit-base</dt><dd>{review.preview.base}</dd><dt>Branch atual do original</dt><dd>{review.preview.current_branch}</dd><dt>Nova branch</dt><dd>{review.preview.branch}</dd><dt>Pasta da cópia</dt><dd>{review.preview.worktree}</dd><dt>Alterações não copiadas</dt><dd>{review.preview.uncommitted}</dd></dl>}
      {review.preview.kind === "edit_generate" && <dl><dt>Cópia</dt><dd>{review.preview.branch}</dd><dt>Modelo local</dt><dd>{review.preview.model}{review.preview.engine === "llama_cpp" ? " (llama.cpp)" : ""}</dd><dt>Instrução</dt><dd>{review.preview.instruction}</dd><dt>Arquivos enviados</dt><dd>{review.preview.files?.map(file => `${file.path} (${file.size} bytes, ${file.sha256})`).join("; ")}</dd></dl>}
      {review.preview.kind === "apply_edit" && <><dl><dt>Cópia</dt><dd>{review.preview.branch}</dd><dt>Instrução</dt><dd>{review.preview.instruction}</dd></dl>{review.preview.files?.map(file => <details key={file.path} open><summary>{file.path}</summary><pre className="diff" tabIndex={0}>{file.diff}</pre></details>)}</>}
      {review.preview.kind === "commit" && <><dl><dt>Cópia</dt><dd>{review.preview.branch}</dd><dt>Base</dt><dd>{review.preview.base?.slice(0, 12)}</dd><dt>Autor fixo</dt><dd>{review.preview.author}</dd><dt>Mensagem</dt><dd><pre className="diff" tabIndex={0}>{review.preview.message}</pre></dd><dt>Arquivos</dt><dd>{review.preview.files?.map(file => `${file.path} (${file.status})`).join("; ")}</dd></dl><pre className="diff" tabIndex={0}>{review.preview.diff}</pre></>}
      {review.preview.kind === "remove" && <><p role="alert"><strong>Isto apaga arquivos do seu computador.</strong></p><dl><dt>Pasta que será apagada</dt><dd>{review.preview.worktree}</dd><dt>Branch</dt><dd>{review.preview.branch}</dd><dt>Commits só desta cópia</dt><dd>{review.preview.commits && review.preview.commits.length > 0 ? <ol>{review.preview.commits.map(item => <li key={item.sha}><code>{item.sha}</code> {item.subject}</li>)}</ol> : "nenhum"}</dd><dt>Arquivos ignorados que serão apagados</dt><dd>{review.preview.ignored && review.preview.ignored.length > 0 ? <>{review.preview.ignored.join(", ")}{(review.preview.ignored_total ?? 0) > review.preview.ignored.length ? ` e mais ${(review.preview.ignored_total ?? 0) - review.preview.ignored.length}` : ""}</> : "nenhum"}</dd></dl></>}
      {review.preview.kind === "pr" && <><p role="alert"><strong>Isto cria um pull request visível a quem acessa o repositório.</strong></p><dl><dt>Repositório</dt><dd>{review.preview.remote}</dd><dt>De → para</dt><dd>{review.preview.branch} → {review.preview.base}</dd><dt>Commit final</dt><dd>{review.preview.head?.slice(0, 12)}</dd><dt>Título</dt><dd>{review.preview.title}</dd><dt>Descrição</dt><dd><pre className="diff" tabIndex={0}>{review.preview.body || "(vazia)"}</pre></dd><dt>Commits</dt><dd><ol>{review.preview.commits?.map(item => <li key={item.sha}><code>{item.sha}</code> {item.subject}</li>)}</ol></dd></dl></>}
      {review.preview.kind === "push" && <><p role="alert"><strong>Isto envia código para fora do seu computador.</strong></p><dl><dt>Destino</dt><dd>{review.preview.url}</dd><dt>Branch nova</dt><dd>{review.preview.branch}</dd><dt>Commit final</dt><dd>{review.preview.head?.slice(0, 12)}</dd><dt>Commits enviados</dt><dd><ol>{review.preview.commits?.map(item => <li key={item.sha}><code>{item.sha}</code> {item.subject}</li>)}</ol></dd></dl><pre className="diff" tabIndex={0}>{review.preview.stat}</pre></>}
      {review.preview.kind === "run_tests" && <dl><dt>Cópia</dt><dd>{review.preview.branch}</dd><dt>Interpretador</dt><dd>{review.preview.python}</dd><dt>Alvo</dt><dd>{review.preview.target}</dd><dt>Limite</dt><dd>{review.preview.timeout} s</dd></dl>}
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Confirmado" : receipt.state === "failed" ? "Não concluído" : "Incerto"}: ${receipt.message}`); setReview(null); setApproval(null); setEditSession(""); setTestSession(""); setCommitSession(""); setPrSession(""); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a operação pode ter ocorrido. Confira a cópia (git status/git diff) antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi alterado."); await refresh(); } })}>Descartar revisão</button>
    </aside>}
  </section></div>;
}
