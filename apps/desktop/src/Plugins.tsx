import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Manifest = { name: string; version: string; description: string; author: string; permissions: string[]; commands: { name: string; description: string; parameters: { name: string; type: string; required: boolean; description: string }[] }[] };
type Item = { id: string; state: "new" | "approved" | "changed" | "invalid" | "missing"; reason: string; sha256: string | null; size: number | null; manifest: Manifest | null };
type Result = { plugin: string; command: string; seconds: number | null; ok: boolean; truncated: boolean; at: string; output: string; error: string };
type Status = { results: Result[]; busy: boolean; folder: string; drafts_folder?: string; drafts?: { id: string; size: number }[]; plugins: Item[]; ignored_files: number; approvals_ok: boolean; limits: { max_source: number; max_approved: number }; permissions: Record<string, string>; vm_available?: boolean; vm_timeout?: number };
type Preview = { target?: string; kind: "approve" | "revoke" | "call" | "draft"; command?: string; description?: string; arguments?: Record<string, unknown>; timeout?: number; name: string; effect: string; sha256?: string; size?: number; manifest?: Manifest; permission_labels?: Record<string, string>; source?: string; replaces?: boolean; isolation?: "process" | "vm" };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: Preview };

const stateLabel: Record<Item["state"], string> = { new: "Não aprovado", approved: "Aprovado", changed: "Alterado depois da aprovação", invalid: "Inválido", missing: "Arquivo ausente" };

export function Plugins() {
  const [status, setStatus] = useState<Status | null>(null);
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [isolation, setIsolation] = useState<"process" | "vm">("process");
  const mounted = useRef(false);
  type DraftParam = { name: string; type: string; required: boolean; description: string };
  const [draft, setDraft] = useState({ file: "", name: "", description: "", author: "", command: "", commandDescription: "" });
  const [draftPermissions, setDraftPermissions] = useState<Record<string, boolean>>({});
  const [draftParams, setDraftParams] = useState<DraftParam[]>([]);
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

  function argumentsFor(item: Item, command: Manifest["commands"][number]) {
    const values: Record<string, unknown> = {};
    for (const parameter of command.parameters) {
      const raw = inputs[`${item.id}.${command.name}.${parameter.name}`] ?? "";
      if (parameter.type === "bool") values[parameter.name] = raw === "true";
      else if (raw === "" && !parameter.required) continue;
      else if (parameter.type === "int") values[parameter.name] = raw.trim() === "" ? Number.NaN : Number(raw);
      else if (parameter.type === "float") values[parameter.name] = raw.trim() === "" ? Number.NaN : Number(raw);
      else values[parameter.name] = raw;
    }
    return values;
  }
  function draftManifest() {
    return {
      name: draft.name.trim() || draft.file, version: "0.1", description: draft.description.trim(), author: draft.author.trim(),
      permissions: Object.keys(draftPermissions).filter(key => draftPermissions[key]),
      commands: [{ name: draft.command.trim(), description: draft.commandDescription.trim(), parameters: draftParams.map(item => ({ ...item, name: item.name.trim(), description: item.description.trim() })) }],
    };
  }
  function startReview(next: Review) { setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }
  const expired = !!review && now > deadline;

  return <div className="view-grid"><section className="wide plugins" aria-labelledby="plugins-title">
    <h2 id="plugins-title">Plugins — código de terceiros, aprovado arquivo a arquivo</h2>
    <p>Um plugin é um arquivo <code>.py</code> que <strong>você</strong> coloca na pasta de plugins. O Jarvis nunca baixa nem instala plugins e <strong>não executa nada ao listar ou aprovar</strong>: lê o arquivo e o manifesto <code>PLUGIN</code> sem importá-lo. Aprovar autoriza <em>aquele arquivo exato</em> (pelo hash); qualquer alteração anula a aprovação. Cada execução tem a própria revisão e confirmação, com os argumentos à mostra. Plugins rodam como o seu usuário: <strong>não há sandbox contra código malicioso</strong>.</p>
    {notice && <p role="status">{notice}</p>}
    {status && <>
      <p>Pasta: <code>{status.folder}</code> (arquivos de até {Math.round(status.limits.max_source / 1024)} KB, para poderem ser lidos por inteiro).{status.ignored_files > 0 ? ` ${status.ignored_files} arquivo(s) ignorado(s) por nome ou tipo.` : ""}</p>
      {!status.approvals_ok && <p role="alert">O arquivo de aprovações está inválido: <strong>todos os plugins ficam negados</strong>. Corrija ou apague <code>plugin_approvals.json</code> na pasta de dados.</p>}
      {status.plugins.length === 0 ? <p>Nenhum plugin encontrado na pasta.</p> : <ul className="profile-list">{status.plugins.map(item => <li key={item.id}><span><strong>{item.manifest?.name || item.id}</strong> <code>{item.id}.py</code> · {stateLabel[item.state]}{item.sha256 ? ` · ${item.sha256.slice(0, 12)}` : ""}<br /><small>{item.manifest ? `${item.manifest.description || "Sem descrição"} · ${item.manifest.commands.length} comando(s) · permissões: ${item.manifest.permissions.length ? item.manifest.permissions.map(p => status.permissions[p] ?? p).join("; ") : "nenhuma"}` : item.reason}</small></span>
        {item.state === "approved" && item.manifest && item.manifest.commands.map(command => <form key={command.name} onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "call", name: item.id, command: command.name, arguments: argumentsFor(item, command), isolation }); if (mounted.current) startReview(next); }); }}>
          <fieldset disabled={busy || !!review || status.busy}><legend><code>{command.name}</code> — {command.description || "sem descrição"}</legend>
            {command.parameters.map(parameter => <label key={parameter.name}>{parameter.name} ({parameter.type}{parameter.required ? "" : ", opcional"}){parameter.description ? ` — ${parameter.description}` : ""}
              {parameter.type === "bool" ? <input type="checkbox" checked={inputs[`${item.id}.${command.name}.${parameter.name}`] === "true"} onChange={event => setInputs({ ...inputs, [`${item.id}.${command.name}.${parameter.name}`]: String(event.target.checked) })} /> : <input value={inputs[`${item.id}.${command.name}.${parameter.name}`] ?? ""} maxLength={2000} inputMode={parameter.type === "str" ? "text" : "decimal"} onChange={event => setInputs({ ...inputs, [`${item.id}.${command.name}.${parameter.name}`]: event.target.value })} />}</label>)}
            <label>Onde rodar<select value={isolation} onChange={event => setIsolation(event.target.value as "process" | "vm")}><option value="process">Processo isolado neste computador ({15} s)</option><option value="vm" disabled={!status.vm_available}>Máquina virtual descartável do Windows Sandbox (até {status.vm_timeout ?? 180} s){status.vm_available ? "" : " — indisponível aqui"}</option></select></label>
            <button type="submit">Revisar execução</button></fieldset></form>)}
        {(item.state === "new" || item.state === "changed") && item.manifest && <button type="button" disabled={busy || !!review} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "approve", name: item.id }); if (mounted.current) startReview(next); })}>Revisar código e aprovar</button>}
        {(item.state === "approved" || item.state === "changed" || item.state === "missing") && <button type="button" className="secondary" disabled={busy || !!review} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "revoke", name: item.id }); if (mounted.current) startReview(next); })}>Revogar aprovação</button>}</li>)}</ul>}</>}
    {status && status.results.length > 0 && <><h3>Últimos resultados (dados do plugin, não confiáveis)</h3>{status.results.map(item => <details key={item.at + item.command}><summary>{item.plugin}.{item.command} · {item.ok ? "devolveu um resultado" : "falhou"}{item.seconds !== null ? ` · ${item.seconds} s` : ""}</summary>{item.error && <p role="alert">{item.error}</p>}<pre className="diff" tabIndex={0}>{item.output}</pre></details>)}</>}
    {status && !review && <details><summary>Criar rascunho de plugin</summary>
      <p>Gera um arquivo <strong>esqueleto</strong> a partir deste formulário, sem modelo e sem executar nada. Ele vai para a pasta de rascunhos (<code>{status.drafts_folder}</code>), que <strong>não é carregada nem aprovada</strong>: você escreve a lógica, relê o arquivo e o move para a pasta de plugins. Cada comando do rascunho lança <code>NotImplementedError</code> até você implementá-lo.</p>
      <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "draft", file: draft.file.trim(), manifest: draftManifest() }); if (mounted.current) startReview(next); }); }}>
        <fieldset disabled={busy}><legend>Rascunho</legend>
          <label>Nome do arquivo (sem .py)<input value={draft.file} maxLength={40} pattern="[a-z][a-z0-9_]{0,39}" required onChange={event => setDraft({ ...draft, file: event.target.value })} /></label>
          <label>Nome do plugin<input value={draft.name} maxLength={80} onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
          <label>Descrição<input value={draft.description} maxLength={300} onChange={event => setDraft({ ...draft, description: event.target.value })} /></label>
          <label>Autor<input value={draft.author} maxLength={80} onChange={event => setDraft({ ...draft, author: event.target.value })} /></label>
          <label>Comando (nome)<input value={draft.command} maxLength={40} pattern="[a-z][a-z0-9_]{0,39}" required onChange={event => setDraft({ ...draft, command: event.target.value })} /></label>
          <label>Comando (descrição)<input value={draft.commandDescription} maxLength={300} onChange={event => setDraft({ ...draft, commandDescription: event.target.value })} /></label>
          <fieldset><legend>Permissões que o plugin vai declarar</legend>{Object.entries(status.permissions).map(([key, text]) => <label key={key} className="toggle"><input type="checkbox" checked={!!draftPermissions[key]} onChange={event => setDraftPermissions({ ...draftPermissions, [key]: event.target.checked })} /> {text}</label>)}</fieldset>
          {draftParams.map((item, index) => <div className="inline-form" key={index}>
            <label>Parâmetro<input value={item.name} maxLength={40} pattern="[a-z][a-z0-9_]{0,39}" required onChange={event => setDraftParams(draftParams.map((value, at) => at === index ? { ...value, name: event.target.value } : value))} /></label>
            <label>Tipo<select value={item.type} onChange={event => setDraftParams(draftParams.map((value, at) => at === index ? { ...value, type: event.target.value } : value))}>{["str", "int", "float", "bool"].map(type => <option key={type} value={type}>{type}</option>)}</select></label>
            <label className="toggle"><input type="checkbox" checked={item.required} onChange={event => setDraftParams(draftParams.map((value, at) => at === index ? { ...value, required: event.target.checked } : value))} /> obrigatório</label>
            <label>Descrição<input value={item.description} maxLength={120} onChange={event => setDraftParams(draftParams.map((value, at) => at === index ? { ...value, description: event.target.value } : value))} /></label>
            <button type="button" className="secondary" onClick={() => setDraftParams(draftParams.filter((_, at) => at !== index))}>Remover parâmetro</button></div>)}
          <button type="button" className="secondary" disabled={draftParams.length >= 8} onClick={() => setDraftParams([...draftParams, { name: "", type: "str", required: true, description: "" }])}>Adicionar parâmetro</button>{" "}
          <button type="submit">Revisar rascunho</button>
        </fieldset></form>
      {status.drafts && status.drafts.length > 0 && <p>Rascunhos existentes: {status.drafts.map(item => `${item.id}.py (${item.size} bytes)`).join(", ")}.</p>}
    </details>}
    {review && <aside className="proposal" aria-label="Revisão de plugin"><h3>{review.preview.kind === "draft" ? `Criar rascunho ${review.preview.name}` : review.preview.kind === "approve" ? `Aprovar ${review.preview.name}` : review.preview.kind === "call" ? `Executar ${review.preview.name}.${review.preview.command}` : `Revogar ${review.preview.name}`}</h3>
      {review.preview.kind === "draft" && <><dl><dt>Arquivo</dt><dd><code>{review.preview.target}</code></dd><dt>Hash SHA-256</dt><dd><code>{review.preview.sha256}</code></dd><dt>Tamanho</dt><dd>{review.preview.size} bytes</dd><dt>Permissões declaradas</dt><dd>{Object.values(review.preview.permission_labels ?? {}).join("; ") || "nenhuma"}</dd></dl>
        <h4>Código-fonte completo</h4><pre className="diff" tabIndex={0}>{review.preview.source}</pre></>}
      {review.preview.kind === "approve" && review.preview.manifest && <><dl><dt>Hash SHA-256</dt><dd><code>{review.preview.sha256}</code></dd><dt>Tamanho</dt><dd>{review.preview.size} bytes</dd><dt>Permissões declaradas</dt><dd>{Object.values(review.preview.permission_labels ?? {}).join("; ") || "nenhuma"}</dd><dt>Comandos</dt><dd><ul>{review.preview.manifest.commands.map(command => <li key={command.name}><code>{command.name}</code>({command.parameters.map(p => `${p.name}: ${p.type}${p.required ? "" : "?"}`).join(", ")}) — {command.description}</li>)}</ul></dd></dl>
        {review.preview.replaces && <p role="alert">Já havia uma aprovação para outra versão deste arquivo; ela será substituída.</p>}
        <h4>Código-fonte completo</h4><pre className="diff" tabIndex={0}>{review.preview.source}</pre></>}
      {review.preview.kind === "call" && <><p role="alert"><strong>{review.preview.isolation === "vm" ? "Isto executa o código do plugin numa máquina virtual descartável do Windows Sandbox." : "Isto executa o código do plugin no seu computador."}</strong></p><dl><dt>Plugin</dt><dd>{review.preview.name} <code>{review.preview.sha256?.slice(0, 12)}</code></dd><dt>Comando</dt><dd><code>{review.preview.command}</code> — {review.preview.description}</dd><dt>Argumentos</dt><dd><pre className="diff" tabIndex={0}>{JSON.stringify(review.preview.arguments, null, 2)}</pre></dd><dt>Permissões declaradas</dt><dd>{Object.values(review.preview.permission_labels ?? {}).join("; ") || "nenhuma"}</dd><dt>Prazo</dt><dd>{review.preview.timeout} s</dd></dl></>}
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
