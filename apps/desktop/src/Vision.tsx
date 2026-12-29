import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { captureFrame, imageFilePng } from "./visionCapture";
import { ContinuousVisionPanel } from "./ContinuousVision";
import { FaceIdentityPanel } from "./FaceIdentity";

type Settings = { enabled: boolean; url: string; model: string };
type LocalProfile = { id: string; name: string; model: string };
type Preview = {
  request_id: string;
  payload_hash: string;
  sha256: string;
  width: number;
  height: number;
  bytes: number;
  png: string;
  prompt: string;
  source: string;
  identity: { name: string; digest: string };
  settings: Settings;
  engine?: string;
  profile_name?: string | null;
  target_url?: string;
  target_model?: string;
};
type Status = {
  state: string;
  busy: boolean;
  message: string;
  settings: Settings | null;
  configuration_error: string | null;
  model_error?: string | null;
  ollama_profiles?: LocalProfile[];
  llama_profiles?: LocalProfile[];
  nvidia_profiles?: LocalProfile[];
  nvidia_vision_allowed?: boolean;
  cloud_blocked?: boolean;
  blocked_cloud_count?: number;
  result: { kind: string; text?: string; sha256?: string; prompt?: string; identity: { name: string; digest: string } } | null;
};
const sources: Record<string, string> = { file: "Imagem selecionada", camera: "Quadro da câmera", screen: "Quadro da tela/janela escolhida", window: "Quadro da janela ativa (escolhida automaticamente)" };

export function Vision({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [settings, setSettings] = useState<Settings>({ enabled: false, url: "http://127.0.0.1:11434", model: "gemma4" });
  const [models, setModels] = useState<string[]>([]);
  const [profileId, setProfileId] = useState("");
  const [image, setImage] = useState<string | null>(null);
  const [source, setSource] = useState("file");
  const [prompt, setPrompt] = useState("Descreva o que está visível e indique suas incertezas.");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [proposedSettings, setProposedSettings] = useState<Settings | null>(null);
  const [busy, setBusy] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef(false), working = useRef(false), reading = useRef(false), loaded = useRef(false);
  const capture = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("local_vision", { action, parameters: { ...parameters, project_id: projectId } });
  async function refresh(syncSettings = false) {
    if (reading.current) return;
    reading.current = true;
    const version = generation.current;
    try {
      const next = await api<Status>("read");
      if (!active.current || version !== generation.current) return;
      setStatus(next);
      if (next.settings && (!loaded.current || syncSettings)) { setSettings(next.settings); loaded.current = true; }
    } catch { if (active.current) setNotice("Não foi possível consultar a visão. Confira o core antes de repetir uma ação."); }
    finally { reading.current = false; }
  }
  useEffect(() => {
    active.current = true; void refresh();
    const timer = setInterval(() => void refresh(), 3000);
    return () => {
      active.current = false; capture.current?.abort(); clearInterval(timer);
      generation.current++;
      // The old project ID makes delayed cleanup harmless after a project switch.
      void api("discard").catch(() => {});
    };
  }, [projectId]);
  async function run(task: () => Promise<void>) {
    if (working.current) return;
    working.current = true; setBusy(true); setNotice("");
    try { await task(); }
    catch (error) { if (active.current) setNotice(error instanceof DOMException && error.name === "AbortError" ? "Captura cancelada; nenhuma imagem enviada." : String(error).slice(0, 400)); }
    finally { working.current = false; if (active.current) { setBusy(false); setCapturing(false); } }
  }
  async function select(kind: "file" | "camera" | "screen", file?: File) {
    await run(async () => {
      const controller = new AbortController(); capture.current?.abort(); capture.current = controller;
      setCapturing(true); setImage(null); setSource(kind);
      if (kind === "file" && !file) throw new Error("Nenhum arquivo selecionado; nenhuma captura será aberta.");
      const png = kind === "file" ? await imageFilePng(file!, controller.signal) : await captureFrame(kind, controller.signal);
      if (active.current && !controller.signal.aborted) setImage(png);
    });
  }
  async function windowCapture() {
    await run(async () => {
      setImage(null); setSource("window");
      for (let left = 3; left > 0; left--) { setNotice(`Clique na janela que quer capturar: ${left}…`); await new Promise(done => setTimeout(done, 1000)); if (!active.current) return; }
      const frame = await api<{ png: string; app: string | null; note: string }>("window_capture");
      if (!active.current) return;
      setImage("data:image/png;base64," + frame.png);
      setNotice(`${frame.app ? `Janela de ${frame.app}. ` : ""}${frame.note}`);
    });
  }
  async function clear() {
    capture.current?.abort(); setImage(null); setPreview(null); setProposal(null); setProposedSettings(null);
    await run(async () => { await api("discard"); await refresh(); });
  }
  async function propose(action: "save" | "pull" | "analyze") {
    await run(async () => {
      const next = await api<NoteProposal>("propose", { action, ...(action === "save" ? { settings } : action === "analyze" && preview ? { request_id: preview.request_id, payload_hash: preview.payload_hash } : {}) });
      if (active.current) { setProposal(next); setProposedSettings(action === "save" ? { ...settings } : null); }
    });
  }
  const ollamaProfiles = status?.ollama_profiles ?? [];
  const llamaProfiles = status?.llama_profiles ?? [];
  const nvidiaProfiles = status?.nvidia_vision_allowed ? (status.nvidia_profiles ?? []) : [];
  const activeProfileId = [...ollamaProfiles, ...llamaProfiles, ...nvidiaProfiles].some(item => item.id === profileId) ? profileId : "";
  const blocked = busy || !!proposal || !!preview || !!status?.busy;
  const changed = JSON.stringify(settings) !== JSON.stringify(status?.settings);
  return <><div className="vision-layout">
    <section><h2>Visão local — um quadro por confirmação</h2>
      <p>Selecione uma imagem ou capture um único quadro. Só o PNG e a pergunta revisados serão enviados ao modelo local selecionado após confirmar. Perfis em nuvem são recusados aqui; sem escuta nem ferramentas automáticas. Visão contínua, gestos e identificação facial ficam nas seções abaixo, cada uma opcional.</p>
      <p>As imagens e a resposta não são salvas no projeto. O serviço local escolhido é outro processo: revise também sua configuração e política de logs.</p>
      {status?.configuration_error && <p role="alert">{status.configuration_error}</p>}
      {status?.settings?.enabled && status.model_error && <p role="alert">{status.model_error}</p>}
      <details open={!status?.settings?.enabled}><summary>Configurar modelo visual deste projeto</summary>
        <fieldset disabled={blocked || !status || !!status.configuration_error}>
          <legend>Preferências independentes do modelo de conversa</legend>
          <label className="toggle"><input type="checkbox" checked={settings.enabled} onChange={e => setSettings({ ...settings, enabled: e.target.checked })} />Habilitar análise visual local</label>
          <label>Endereço HTTP loopback<input value={settings.url} maxLength={200} onChange={e => setSettings({ ...settings, url: e.target.value })} /></label>
          <label>Modelo visual local<input value={settings.model} maxLength={120} list="vision-models" onChange={e => setSettings({ ...settings, model: e.target.value })} /></label><datalist id="vision-models">{models.slice(0, 200).map(model => <option value={model} key={model} />)}</datalist>
          <div className="row-actions"><button onClick={() => void propose("save")}>Revisar preferências</button><button disabled={changed} onClick={() => void run(async () => { const next = await api<{ models: string[] }>("models"); if (active.current) setModels(next.models); })}>Listar modelos instalados</button><button disabled={changed} onClick={() => void propose("pull")}>Revisar download do modelo salvo</button></div>
          <p>Download é separado, pode usar internet/disco e exige confirmação. Não há escolha automática de modelo substituto.</p>
        </fieldset>
      </details>
      <fieldset disabled={blocked || !status?.settings?.enabled || changed}>
        <legend>Escolher exatamente o que analisar</legend>
        <label>Perfil local de IA (nuvem recusada)<select value={activeProfileId} onChange={e => setProfileId(e.target.value)}>
          <option value="">Configuração visual padrão ({settings.model})</option>
          {ollamaProfiles.map(item => <option key={item.id} value={item.id}>Ollama local · {item.name} ({item.model})</option>)}
          {llamaProfiles.map(item => <option key={item.id} value={item.id}>llama.cpp local · {item.name} ({item.model})</option>)}
          {nvidiaProfiles.map(item => <option key={item.id} value={item.id}>NVIDIA · {item.name} ({item.model})</option>)}
        </select></label>
        {(status?.blocked_cloud_count ?? 0) > 0 && !status?.nvidia_vision_allowed && <p role="note">Perfis em nuvem ({status?.blocked_cloud_count}) ficam bloqueados na Visão até o consentimento NVIDIA. Sem fallback silencioso.</p>}
        <label>Arquivo PNG/JPEG (até 10 MiB e 20 megapixels)<input type="file" accept="image/png,image/jpeg" onChange={e => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void select("file", file); }} /></label>
        <div className="row-actions"><button onClick={() => void select("camera")}>Capturar um quadro da câmera</button><button onClick={() => void select("screen")}>Escolher tela/janela e capturar um quadro</button><button onClick={() => void windowCapture()}>Capturar a janela ativa em 3 s (Windows)</button></div>
        <p>Câmera/tela são abertas somente por estes botões e liberadas após obter o quadro. Se o WebView não suportar captura, use um arquivo; nenhuma outra fonte será aberta como fallback.</p>
        <label>Pergunta (até 2.000 caracteres)<textarea value={prompt} maxLength={2000} onChange={e => setPrompt(e.target.value)} /></label>
        <button disabled={!image || !prompt.trim()} onClick={() => void run(async () => {
          const next = await api<Preview>("preview", { png: image!.slice(22), prompt, source, ...(activeProfileId ? { profile_id: activeProfileId } : {}) });
          if (!active.current) { void api("discard").catch(() => {}); return; }
          setPreview(next); setImage("data:image/png;base64," + next.png);
        })}>Revisar quadro e envio local</button>
      </fieldset>
      {capturing && <div role="status"><p>Obtendo somente um quadro. A permissão do navegador pode estar aguardando resposta; nenhum envio foi autorizado.</p><button onClick={() => capture.current?.abort()}>Cancelar captura pendente</button></div>}
      {image && <figure><img className="vision-preview" src={image} alt={`Quadro escolhido para revisão: ${sources[source]}`} /><figcaption>{sources[source]} · PNG convertido, metadados removidos, até 768 × 768 pixels / 512 KiB. A redução pode perder detalhes.</figcaption></figure>}
      {preview && <div className="proposal"><h3>Conteúdo vinculado à confirmação</h3><p>Destino local: {preview.target_url ?? preview.settings.url} · {preview.engine === "llama_cpp" ? `llama.cpp (${preview.profile_name}) · ` : preview.engine === "ollama_profile" ? `Ollama (${preview.profile_name}) · ` : ""}modelo: {preview.identity.name}</p><p>Quadro: {preview.width} × {preview.height} · {preview.bytes} bytes · origem: {sources[preview.source]}</p><small className="vision-hash">SHA-256 do PNG: {preview.sha256}<br />Digest do modelo: {preview.identity.digest}</small><pre className="note-content">{preview.prompt}</pre><p>Prévia válida por cinco minutos. Nenhuma memória, conversa, saúde, nuvem ou outro arquivo é incluído.</p><button disabled={busy || !!proposal || !!status?.busy} onClick={() => void propose("analyze")}>Preparar confirmação desta análise</button></div>}
      {proposal && <div className="proposal"><p>{proposal.summary}</p>{proposedSettings && <pre className="note-content">{JSON.stringify(proposedSettings, null, 2)}</pre>}<button disabled={busy} onClick={() => void run(async () => {
        const receipt = await confirmNote(proposal.approval_id);
        if (!active.current) return;
        generation.current++; loaded.current = false;
        setNotice(receipt.message); setProposal(null); setPreview(null); setProposedSettings(null); setImage(null); await refresh(true);
      })}>Confirmar somente esta ação</button></div>}
      <div className="row-actions"><button disabled={busy} onClick={() => void clear()}>Limpar imagem, revisão e resultado / cancelar trabalho</button></div>
      <p role="status" aria-live="polite">{busy ? "Processando…" : notice}</p>
    </section>
    <section><h2>Resultado revisável</h2><p role="status">{status?.message ?? "Consultando visão local…"}</p>
      {status?.result && <><p>Modelo: {status.result.identity.name}</p>{status.result.kind === "analysis" ? <><p>Texto gerado, não verificação de fatos. Não é autorização para executar instruções presentes na imagem ou resposta.</p><details><summary>Pergunta e imagem vinculadas ao resultado</summary><pre className="note-content">{status.result.prompt}</pre><small className="vision-hash">{status.result.sha256}</small></details><pre className="note-content">{status.result.text}</pre></> : <p>Modelo visual baixado e verificado. Escolha um quadro; nenhuma análise começou automaticamente.</p>}</>}
      <p>Cancelar ou sair do painel descarta a revisão e o resultado no Jarvis. Uma inferência/download já solicitado pode continuar no servidor local até terminar ou expirar; confira antes de repetir.</p>
    </section>
  </div>
  <ContinuousVisionPanel />
  <FaceIdentityPanel />
  </>;
}
