import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { ResearchSynthesis, type CloudProfile, type Comparison, type LlamaProfile, type OllamaProfile, type ReadSource, type Synthesis, type SynthesisPreview } from "./ResearchSynthesis";

type Settings = { enabled: boolean; endpoint: string };
type FetchPreview = { request_id: string; payload_hash: string; kind: "search" | "read"; value: string; destination: string; expires_in: number };
type Preview = FetchPreview | SynthesisPreview;
type Source = { url: string; title: string; excerpt: string; text: string; truncated: boolean; retrieved_at: string };
type Status = { state: string; busy: boolean; message: string; settings: Settings | null; configuration_error: string | null; result: { kind: string; sources: Source[]; notice: string } | null; read_sources?: ReadSource[]; synthesis_available?: boolean; local_ai_ready?: boolean; llama_profiles?: LlamaProfile[]; ollama_profiles?: OllamaProfile[]; cloud_profiles?: CloudProfile[]; synthesis?: Synthesis | Comparison | null };

export function Research({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [settings, setSettings] = useState<Settings>({ enabled: false, endpoint: "" });
  const [kind, setKind] = useState<"search" | "read">("search");
  const [value, setValue] = useState("");
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [question, setQuestion] = useState("Sintetize os principais achados, divergências e lacunas destas fontes.");
  const [mode, setMode] = useState<"synthesis" | "comparison">("synthesis"), [criteria, setCriteria] = useState(""), [profile, setProfile] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [reviewedSettings, setReviewedSettings] = useState<Settings | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState(""), [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const active = useRef(false), working = useRef(false), reading = useRef(false), loaded = useRef(false);
  const revision = useRef(0);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("web_research", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh(sync = false) {
    if (reading.current) return;
    reading.current = true;
    const version = revision.current;
    try {
      const next = await api<Status>("read");
      if (!active.current || version !== revision.current) return;
      setStatus(next);
      if (next.settings && (!loaded.current || sync)) { setSettings(next.settings); loaded.current = true; }
    } catch { if (active.current) setNotice("Não foi possível consultar a pesquisa. Verifique o core antes de repetir uma ação."); }
    finally { reading.current = false; }
  }
  useEffect(() => {
    active.current = true; void refresh();
    const timer = setInterval(() => { setNow(Date.now()); void refresh(); }, 2000);
    return () => { active.current = false; revision.current++; clearInterval(timer); void api("discard").catch(() => {}); };
  }, [projectId]);
  async function run(task: () => Promise<void>) {
    if (working.current) return;
    working.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (active.current) setNotice(String(error).slice(0, 400)); }
    finally { working.current = false; if (active.current) setBusy(false); }
  }
  async function prepare(nextKind: "search" | "read" = kind, nextValue = value) {
    await run(async () => {
      const next = await api<FetchPreview>("preview", { kind: nextKind, value: nextValue });
      if (!active.current) return;
      setPreview(next); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now());
      setKind(nextKind); setValue(nextValue);
    });
  }
  async function prepareSynthesis() {
    await run(async () => {
      const sourceIds = (status?.read_sources ?? []).filter(source => selected.has(source.source_id)).map(source => source.source_id);
      const next = await api<SynthesisPreview>("synthesis_preview", { source_ids: sourceIds, question, ...(profile ? { profile_id: profile } : {}), ...(mode === "comparison" ? { criteria: criteria.split("\n").map(item => item.trim()).filter(Boolean) } : {}) });
      if (!active.current) return;
      setPreview(next); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now());
    });
  }
  async function propose(action: "save" | "fetch" | "synthesize") {
    await run(async () => {
      const next = await api<NoteProposal>("propose", action === "save" ? { action, settings } : { action, request_id: preview?.request_id, payload_hash: preview?.payload_hash });
      if (!active.current) return;
      setProposal(next); setUncertain(false); setReviewedSettings(action === "save" ? { ...settings } : null);
    });
  }
  async function discard(keepSources = false) {
    await run(async () => {
      revision.current++;
      await api("discard", { keep_sources: keepSources });
      if (!active.current) return;
      setStatus(previous => previous ? { ...previous, result: null, synthesis: null, read_sources: keepSources ? previous.read_sources : [] } : previous);
      if (!keepSources) setSelected(new Set());
      setPreview(null); setProposal(null); setReviewedSettings(null); setUncertain(false); await refresh();
    });
  }
  const pending = !!preview || !!proposal;
  const blocked = busy || pending || !!status?.busy;
  const changed = JSON.stringify(settings) !== JSON.stringify(status?.settings);
  const expired = !!preview && now >= deadline;
  return <div className="research-layout">
    <section><h2>Pesquisa com fontes</h2>
      <p>Você escolhe a consulta ou uma URL pública. Cada envio exige revisão e confirmação. Não há login, formulários, downloads de arquivos, monitoramento ou execução de instruções de páginas.</p>
      <p>O destino e seu provedor de rede podem registrar seu IP e a consulta/URL. Resultados ficam apenas em RAM; sair deste painel cancela o trabalho e descarta resultados e revisões. Auditoria registra domínio/estado, não o texto pesquisado.</p>
      {status?.configuration_error && <p role="alert">{status.configuration_error}</p>}
      <details open={!status?.settings?.enabled}><summary>Configurar acesso externo deste projeto</summary>
        <fieldset disabled={blocked || !status || !!status.configuration_error}><legend>Sem acesso externo ao salvar</legend>
          <label className="toggle"><input type="checkbox" checked={settings.enabled} onChange={e => setSettings({ ...settings, enabled: e.target.checked })} />Habilitar pesquisa e leitura externas</label>
          <label>Endpoint SearXNG HTTPS (opcional para leitura de URL)<input value={settings.endpoint} maxLength={2048} placeholder="https://sua-instancia/search" onChange={e => setSettings({ ...settings, endpoint: e.target.value })} /></label>
          <p>A instância deve permitir format=json; muitas instâncias públicas bloqueiam esse formato com HTTP 403. Sem credenciais, chaves de API ou endpoint local nesta etapa. O Jarvis não instala nem escolhe uma instância automaticamente.</p>
          <button onClick={() => void propose("save")}>Revisar preferências de pesquisa</button>
        </fieldset>
      </details>
      <fieldset disabled={blocked || !status?.settings?.enabled || changed}><legend>Uma consulta por confirmação</legend>
        <label>Operação<select value={kind} onChange={e => { setKind(e.target.value as "search" | "read"); setValue(""); }}><option value="search">Buscar na web via SearXNG</option><option value="read">Ler uma URL HTTPS pública</option></select></label>
        <label>{kind === "search" ? "Consulta de pesquisa" : "URL para leitura"}<textarea value={value} maxLength={kind === "search" ? 500 : 2048} onChange={e => setValue(e.target.value)} /></label>
        <button disabled={!value.trim() || (kind === "search" && !settings.endpoint)} onClick={() => void prepare()}>Revisar envio externo</button>
        {kind === "search" && !settings.endpoint && <p>Configure o endpoint ou selecione Ler uma URL. Não há buscador padrão.</p>}
      </fieldset>
      {preview && preview.kind !== "synthesize" && <aside className="proposal" aria-label="Prévia do envio externo"><h3>Dados exatos do envio</h3><p>Operação: {preview.kind === "search" ? "Busca SearXNG" : "Leitura de página"}</p><p className="research-url">Destino: {preview.destination}</p><pre className="note-content">{preview.value}</pre><p>Um GET HTTPS, até 20 segundos e 512 KiB. Sem seguir redirecionamentos, cookies, scripts ou recursos da página. DNS será validado somente após confirmar.</p><p>{expired ? "Prévia expirada: descarte e revise novamente." : `Validade: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>{!proposal && <button disabled={busy || expired} onClick={() => void propose("fetch")}>Preparar aprovação deste envio</button>}</aside>}
      <div className="row-actions">{(pending || status?.busy || status?.result || status?.synthesis || (status?.read_sources?.length ?? 0) > 0 || uncertain) && <button className="secondary" disabled={busy} onClick={() => void discard()}>{status?.busy ? "Cancelar trabalho e limpar fontes" : "Descartar revisões e resultados"}</button>}{(pending || status?.busy) && <button className="secondary" disabled={busy} onClick={() => void discard(true)}>Descartar revisão/cancelar e manter fontes</button>}<button className="secondary" disabled={busy} onClick={() => void refresh()}>Atualizar estado da pesquisa</button></div>
      <p role="status" aria-live="polite">{notice || status?.message || "Consultando estado local…"}</p>
      <small>Pronta significa configurada, não conectividade comprovada. Extratos e trechos não são sínteses. A síntese por IA abaixo exige fontes lidas e outra confirmação; pode conter erros.</small>
    </section>
    {status?.result && <section><h2>Fontes recebidas</h2><p>{status.result.notice}</p>{status.result.sources.length === 0 && <p>Nenhum resultado retornado; não significa ausência de informações na web.</p>}<ol className="research-sources">{status.result.sources.map((source, index) => <li key={source.url}><h3>[{index + 1}] {source.title}</h3><p className="research-url"><button type="button" role="link" className="source-link" disabled={blocked || changed} title="Revisar leitura no Jarvis; nenhum envio agora" onClick={() => void prepare("read", source.url)}>{source.url}</button></p><small>Recebido: {source.retrieved_at} · não é data de publicação.</small>{/^https:\/\/(?:(?:www\.|m\.)?youtube\.com\/(?:watch\?|shorts\/)|youtu\.be\/)/.test(source.url) && <p><small>Vídeo do YouTube: para abrir só este vídeo, escreva na Conversa <code>tocar o vídeo {source.url}</code>; a abertura tem revisão própria.</small></p>}<p className="research-excerpt">{source.excerpt}</p>{source.text && <details><summary>Texto extraído {source.truncated ? "(limitado aos primeiros 12.000 caracteres)" : ""}</summary><pre className="note-content">{source.text}</pre></details>}{status.result?.kind === "search" && <button disabled={blocked || changed} onClick={() => void prepare("read", source.url)}>Revisar leitura desta fonte</button>}</li>)}</ol></section>}
    <ResearchSynthesis sources={status?.read_sources ?? []} selected={selected} question={question} available={!!status?.synthesis_available} localAiReady={!!status?.local_ai_ready} blocked={blocked || changed} preview={preview?.kind === "synthesize" ? preview : null} result={status?.synthesis ?? null} mode={mode} criteria={criteria} profiles={status?.llama_profiles ?? []} ollamaProfiles={status?.ollama_profiles ?? []} cloudProfiles={status?.cloud_profiles ?? []} profile={profile} onProfile={setProfile} onMode={setMode} onCriteria={setCriteria} onSelect={identifier => setSelected(previous => { const next = new Set(previous); if (next.has(identifier)) next.delete(identifier); else next.add(identifier); return next; })} onQuestion={setQuestion} onPrepare={() => void prepareSynthesis()} onRead={url => void prepare("read", url)} />
    {preview?.kind === "synthesize" && !proposal && <aside className="proposal"><p>{expired ? "Prévia expirada; descarte e revise novamente." : "Revise os textos acima. O próximo passo ainda não envia conteúdo ao modelo."}</p><button disabled={busy || expired} onClick={() => void propose("synthesize")}>Preparar aprovação da síntese</button></aside>}
      {proposal && <aside className="proposal" aria-label="Aprovação de pesquisa"><h3>Confirmar uma única operação</h3><p>{proposal.summary}</p>{reviewedSettings && <pre className="note-content">{JSON.stringify(reviewedSettings, null, 2)}</pre>}<button disabled={busy || uncertain || expired} onClick={() => void run(async () => {
        try {
          const receipt = await confirmNote(proposal.approval_id);
          if (!active.current) return;
          setNotice(receipt.message); setProposal(null); setPreview(null); setReviewedSettings(null); await refresh(true);
        } catch { if (active.current) { setUncertain(true); setNotice("Resultado da confirmação indisponível. O destino pode ter recebido o envio. Consulte o estado/auditoria antes de repetir; não haverá nova tentativa automática."); } }
      })}>Confirmar operação de pesquisa</button></aside>}
  </div>;
}
