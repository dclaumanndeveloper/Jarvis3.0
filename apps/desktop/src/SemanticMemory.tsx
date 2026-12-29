import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, listMemory, type MemoryEntry, type NoteProposal } from "./core";

type Settings = { enabled: boolean; url: string; model: string };
type LocalProfile = { id: string; name: string; model: string };
type Status = {
  nvidia_profiles?: LocalProfile[];
  nvidia_embeddings_allowed?: boolean;
  busy: boolean;
  configured: boolean;
  message: string;
  done: number;
  total: number;
  count: number;
  frozen: boolean;
  settings: Settings;
  ollama_profiles?: LocalProfile[];
  llama_profiles?: LocalProfile[];
  cloud_blocked?: boolean;
  blocked_cloud_count?: number;
  results: (MemoryEntry & { score: number })[];
};
type Preview = {
  request_id: string;
  payload_hash: string;
  action: "build" | "query";
  settings: Settings;
  engine?: string;
  profile_name?: string | null;
  target_url?: string;
  target_model?: string;
  identity: { name: string; digest: string };
  entries?: MemoryEntry[];
  query?: string;
};
const defaults: Settings = { enabled: false, url: "http://127.0.0.1:11434", model: "nomic-embed-text" };
export function SemanticMemory({ contextLocked, onResults }: { contextLocked: boolean; onResults: (entries: MemoryEntry[]) => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [settings, setSettings] = useState(defaults);
  const [profileId, setProfileId] = useState("");
  const [entries, setEntries] = useState<MemoryEntry[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const alive = useRef(false), reading = useRef(false), edited = useRef(false);
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await invoke<Status>("semantic_memory", { action: "read" }); if (alive.current) { setStatus(next); if (!edited.current) setSettings(next.settings); } }
    catch { if (alive.current) setNotice("Não foi possível consultar o índice semântico. Confira o core."); }
    finally { reading.current = false; }
  }
  useEffect(() => { alive.current = true; void refresh(); const timer = setInterval(() => void refresh(), 3000); return () => { alive.current = false; clearInterval(timer); }; }, []);
  async function run(operation: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    try { await operation(); }
    catch (error) { if (alive.current) setNotice(String(error)); }
    finally { if (alive.current) setBusy(false); }
  }
  const ollamaProfiles = status?.ollama_profiles ?? [];
  const llamaProfiles = status?.llama_profiles ?? [];
  const nvidiaProfiles = status?.nvidia_embeddings_allowed ? (status.nvidia_profiles ?? []) : [];
  const activeProfileId = [...ollamaProfiles, ...llamaProfiles, ...nvidiaProfiles].some(item => item.id === profileId) ? profileId : "";
  async function propose(action: string) {
    await run(async () => { const next = await invoke<NoteProposal>("semantic_memory", { action: "propose", parameters: { action, ...(action === "save" ? { settings } : {}), ...(action === "build" || action === "query" ? { request_id: preview?.request_id, payload_hash: preview?.payload_hash } : {}) } }); if (alive.current) setProposal(next); });
  }
  async function preflight(action: "build" | "query") {
    await run(async () => { const next = await invoke<Preview>("semantic_memory", { action: "preview", parameters: { action, entry_ids: [...selected], query, ...(activeProfileId ? { profile_id: activeProfileId } : {}) } }); if (alive.current) { setPreview(next); setNotice(""); } });
  }
  const blocked = busy || !!proposal || !!status?.busy || !status;
  function edit(value: Partial<Settings>) { edited.current = true; setSettings(current => ({ ...current, ...value })); setPreview(null); }
  return <section><h2>Busca semântica local</h2><p>Opcional: compara significado usando embeddings no Ollama ou servidor llama.cpp local. Perfis em nuvem são recusados para proteger dados pessoais; não inclui saúde, arquivos ou contexto na conversa automaticamente.</p>
    <fieldset disabled={blocked}><legend>Preferências (salvar antes de usar)</legend>
      <label className="toggle"><input type="checkbox" checked={settings.enabled} onChange={event => edit({ enabled: event.target.checked })} />Habilitar busca semântica</label>
      <label>Endereço local do Ollama<input value={settings.url} maxLength={300} onChange={event => edit({ url: event.target.value })} /></label>
      <label>Modelo de embeddings<input value={settings.model} maxLength={120} onChange={event => edit({ model: event.target.value })} /></label>
      <button onClick={() => void propose("save")}>Revisar preferências</button>
    </fieldset>
    {status && <p>Configuração salva: {status.settings.enabled ? "habilitada" : "desabilitada"} · {status.settings.model} · {status.settings.url}. Vetores: {status.count}. {status.frozen && "Atenção: índice textual congelado; pode conter trechos de uma versão anterior."}</p>}
    <label>Perfil local de IA para embeddings (nuvem recusada)<select disabled={blocked} value={activeProfileId} onChange={event => { setProfileId(event.target.value); setPreview(null); }}>
      <option value="">Configuração semântica padrão ({settings.model})</option>
      {ollamaProfiles.map(item => <option key={item.id} value={item.id}>Ollama local · {item.name} ({item.model})</option>)}
      {llamaProfiles.map(item => <option key={item.id} value={item.id}>llama.cpp local · {item.name} ({item.model})</option>)}
      {nvidiaProfiles.map(item => <option key={item.id} value={item.id}>NVIDIA · {item.name} ({item.model})</option>)}
    </select></label>
    {(status?.blocked_cloud_count ?? 0) > 0 && !status?.nvidia_embeddings_allowed && <p role="note">Perfis em nuvem ({status?.blocked_cloud_count}) ficam bloqueados em embeddings até o consentimento NVIDIA. Sem fallback silencioso.</p>}
    {status?.nvidia_embeddings_allowed && <p role="note">Embeddings NVIDIA ligados por consentimento. Trocar de provedor exige reindexar; dimensões diferentes não se misturam.</p>}
    <div className="row-actions"><button disabled={blocked} onClick={() => void run(async () => { const result = await invoke<{ models: string[] }>("semantic_memory", { action: "models" }); if (alive.current) setNotice(`Modelos no endereço salvo: ${result.models.join(", ") || "nenhum"}`); })}>Consultar modelos locais</button>
      <button disabled={blocked || !status?.configured} onClick={() => void propose("pull")}>Revisar download do modelo salvo</button>
      <button disabled={blocked || !status?.count} onClick={() => void propose("clear")}>Revisar exclusão dos vetores</button></div>
    <p>Download exige internet e espaço no Ollama. Vetores são dados derivados potencialmente sensíveis, incluídos no backup; excluir não apaga backups nem garante apagamento seguro.</p>
    <details><summary>Selecionar trechos para indexar (até 100)</summary>
      <button disabled={blocked} onClick={() => void run(async () => { const next = await listMemory(); if (alive.current) { setEntries(next); setSelected(new Set()); setPreview(null); } })}>Carregar trechos do índice textual</button>
      <p>{selected.size} selecionados. Confira o título e o trecho integral na prévia.</p>
      <ul className="audit">{entries.map(entry => <li key={entry.id}><label className="toggle"><input type="checkbox" checked={selected.has(entry.id)} disabled={blocked} onChange={() => { setSelected(current => { const next = new Set(current); if (next.has(entry.id)) next.delete(entry.id); else next.add(entry.id); return next; }); setPreview(null); }} />{entry.source} · {entry.title}</label><details><summary>Trecho</summary><pre className="note-content">{entry.excerpt}</pre></details></li>)}</ul>
      <button disabled={blocked || !status?.settings.enabled || !selected.size} onClick={() => void preflight("build")}>Ver envio para gerar vetores</button>
    </details>
    <label>Consultar por significado<input maxLength={500} value={query} disabled={blocked} onChange={event => { setQuery(event.target.value); setPreview(null); }} /></label>
    <button disabled={blocked || !status?.settings.enabled || !query.trim() || !status.count} onClick={() => void preflight("query")}>Ver envio da consulta</button>
    {preview && <div className="proposal"><h3>Envio exato ao modelo local</h3><p>{preview.target_url ?? preview.settings.url} · {preview.engine === "llama_cpp" ? `llama.cpp (${preview.profile_name}) · ` : preview.engine === "ollama_profile" ? `Ollama (${preview.profile_name}) · ` : ""}{preview.identity.name}</p><small>Digest: {preview.identity.digest}</small>{preview.entries?.map(entry => <article key={entry.id}><strong>{entry.source}</strong><pre className="note-content">{entry.title}{"\n"}{entry.excerpt}</pre></article>)}{preview.query && <pre className="note-content">{preview.query}</pre>}<button disabled={blocked} onClick={() => void propose(preview.action)}>Revisar {preview.action === "build" ? "geração dos vetores" : "busca"}</button></div>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy || !!status?.busy} onClick={() => void run(async () => { try { const receipt = await confirmNote(proposal.approval_id); if (alive.current) { setNotice(receipt.message); setPreview(null); edited.current = false; } } finally { if (alive.current) { setProposal(null); await refresh(); } } })}>Confirmar esta ação</button></div>}
    <button disabled={busy} onClick={() => void run(async () => { await invoke("semantic_memory", { action: "discard" }); if (alive.current) { setProposal(null); setPreview(null); await refresh(); } })}>Descartar revisões/resultados ou solicitar cancelamento</button>
    <p role="status">{status?.message} {status?.total ? `${status.done}/${status.total}` : ""}</p><p>Cancelar não interrompe imediatamente requisições nem downloads já recebidos pelo servidor local.</p>
    {!!status?.results.length && <div><h3>Resultados · similaridade não é certeza</h3><ul className="audit">{status.results.map(entry => <li key={entry.id}><strong>{entry.title}</strong><p>Similaridade: {entry.score.toFixed(3)} · {entry.source}</p><pre className="note-content">{entry.excerpt}</pre></li>)}</ul><button disabled={blocked || contextLocked} onClick={() => onResults(status.results)}>Levar resultados à seleção de contexto</button><p>Ainda será necessário selecionar até oito trechos e confirmar o contexto. Nenhuma mensagem é enviada aqui.</p></div>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
