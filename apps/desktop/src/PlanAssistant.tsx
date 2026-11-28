import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Choice = { server: string; tool: string };
type Draft = { title: string; steps: { server: string; tool: string; arguments: Record<string, unknown> }[]; questions: string[] };
type LocalProfile = { id: string; name: string; model: string };
type CloudProfile = { id: string; name: string; provider: string; provider_label: string; model: string; url: string };
type ToolSuggestion = { server: string; tool: string; score: number; matched_terms: string[]; reason: string };
type Preview = {
  request_id: string;
  payload_hash: string;
  goal: string;
  catalog: string;
  model: string;
  url: string;
  engine?: string;
  cloud?: boolean;
  provider?: string;
  provider_label?: string;
  profile_name?: string | null;
  key?: string | null;
  effect?: string | null;
};
type Status = {
  state: string;
  busy: boolean;
  message: string;
  draft: Draft | null;
  source_goal?: string;
  model?: string;
  cloud?: boolean;
  local_ai_ready?: boolean;
  ollama_profiles?: LocalProfile[];
  llama_profiles?: LocalProfile[];
  cloud_profiles?: CloudProfile[];
};

export function PlanAssistant({ catalog, disabled, onUseDraft }: { catalog: Record<string, { tools: { name: string }[] }>; disabled: boolean; onUseDraft: (draft: Draft) => void }) {
  const [goal, setGoal] = useState("");
  const [choices, setChoices] = useState<Choice[]>([]);
  const [profileId, setProfileId] = useState("");
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  const [toolHints, setToolHints] = useState<{ suggestions: ToolSuggestion[]; notice: string } | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef(false);
  const reading = useRef(false);
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try { const next = await invoke<Status>("plan_assistant", { action: "read" }); if (active.current) setStatus(next); }
    catch { if (active.current) setNotice("Não foi possível consultar a geração. Confira o core antes de repetir."); }
    finally { reading.current = false; }
  }
  useEffect(() => { active.current = true; void refresh(); const timer = setInterval(() => void refresh(), 3000); return () => { active.current = false; clearInterval(timer); }; }, []);
  const ollamaProfiles = status?.ollama_profiles ?? [];
  const llamaProfiles = status?.llama_profiles ?? [];
  const cloudProfiles = status?.cloud_profiles ?? [];
  const chosenCloud = cloudProfiles.find(item => item.id === profileId);
  const chosenOllama = ollamaProfiles.find(item => item.id === profileId);
  const chosenLlama = llamaProfiles.find(item => item.id === profileId);
  const activeProfileId = chosenCloud || chosenOllama || chosenLlama ? profileId : "";

  async function suggestTools() {
    if (busy || proposal || !goal.trim()) return;
    setBusy(true);
    try {
      const next = await invoke<{ suggestions: ToolSuggestion[]; notice: string }>("plan_assistant", { action: "suggest_tools", parameters: { goal } });
      if (active.current) { setToolHints(next); setNotice(""); }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }

  function applyToolSuggestions() {
    if (!toolHints?.suggestions.length) return;
    setChoices(current => {
      const next = [...current];
      for (const item of toolHints.suggestions) {
        if (next.length >= 8) break;
        if (!next.some(c => c.server === item.server && c.tool === item.tool)) {
          next.push({ server: item.server, tool: item.tool });
        }
      }
      return next;
    });
    setPreview(null);
  }

  async function prepare(mode: "preview" | "propose") {
    if (busy || proposal) return;
    setBusy(true);
    try {
      if (mode === "preview") {
        const next = await invoke<Preview>("plan_assistant", { action: mode, parameters: { goal, tools: choices, ...(activeProfileId ? { profile_id: activeProfileId } : {}) } });
        if (active.current) { setPreview(next); setNotice(""); }
      } else if (preview) {
        const next = await invoke<NoteProposal>("plan_assistant", { action: mode, parameters: { request_id: preview.request_id, payload_hash: preview.payload_hash } });
        if (active.current) setProposal(next);
      }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setProposal(null); setPreview(null); setNotice(receipt.message); await refresh(); } }
    catch { if (active.current) { setProposal(null); setNotice("Geração não confirmada. Atualize antes de repetir."); } }
    finally { if (active.current) setBusy(false); }
  }
  async function discard() {
    setBusy(true);
    try { await invoke("plan_assistant", { action: "discard" }); if (active.current) { setProposal(null); setPreview(null); await refresh(); } }
    catch { if (active.current) setNotice("Não foi possível descartar; confira o estado no painel."); }
    finally { if (active.current) setBusy(false); }
  }
  const blocked = disabled || busy || !!proposal || !!status?.busy;
  const all = Object.entries(catalog).flatMap(([server, entry]) => entry.tools.map(tool => ({ server, tool: tool.name })));
  const filtered = all.filter(item => `${item.server}/${item.tool}`.toLocaleLowerCase().includes(filter.toLocaleLowerCase()));
  function toggle(choice: Choice) {
    setChoices(current => current.some(item => item.server === choice.server && item.tool === choice.tool) ? current.filter(item => item.server !== choice.server || item.tool !== choice.tool) : [...current, choice]);
    setPreview(null);
  }
  return <details><summary>Sugerir rascunho com IA — nunca executar automaticamente</summary><p>Selecione explicitamente objetivo, perfil de IA e ferramentas. Não inclui arquivos, notas, saúde, histórico ou memória automaticamente. Metadados podem conter instruções maliciosas; o resultado também é dado não confiável.</p>
    <label>Objetivo (até 2.000 caracteres)<textarea maxLength={2000} value={goal} disabled={blocked} onChange={event => { setGoal(event.target.value); setPreview(null); setToolHints(null); }} /></label>
    <button type="button" className="secondary" disabled={blocked || !goal.trim()} onClick={() => void suggestTools()}>Sugerir ferramentas pelo objetivo (não seleciona nem executa)</button>
    {toolHints && <div className="proposal" aria-label="Sugestões de ferramentas">{toolHints.suggestions.length === 0 ? <p>Nenhuma ferramenta correspondente no catálogo descoberto.</p> : <><ul>{toolHints.suggestions.map(item => <li key={`${item.server}/${item.tool}`}><strong>{item.server}/{item.tool}</strong> — {item.reason}</li>)}</ul><button type="button" className="secondary" disabled={blocked} onClick={applyToolSuggestions}>Marcar sugestões</button></>}<small>{toolHints.notice}</small></div>}
    <label>Perfil de IA para rascunho<select value={activeProfileId} disabled={blocked} onChange={event => { setProfileId(event.target.value); setPreview(null); }}>
      <option value="">{status?.local_ai_ready ? "Ollama local (Sistema → IA local)" : "Ollama local (configure em Sistema → IA local)"}</option>
      {ollamaProfiles.map(item => <option key={item.id} value={item.id}>Ollama local · {item.name} ({item.model})</option>)}
      {llamaProfiles.map(item => <option key={item.id} value={item.id}>llama.cpp local · {item.name} ({item.model})</option>)}
      {cloudProfiles.map(item => <option key={item.id} value={item.id}>Nuvem ({item.provider_label}) · {item.name} ({item.model}) — envia objetivo e schemas</option>)}
    </select></label>
    {chosenCloud && <p role="note">Perfil em nuvem selecionado ({chosenCloud.provider_label} · {chosenCloud.model}): na prévia abaixo você verá o objetivo exato, os schemas e o alerta antes de confirmar.</p>}
    <label>Filtrar ferramentas do catálogo<input value={filter} disabled={blocked} onChange={event => { setFilter(event.target.value); setPage(0); }} /></label>
    <p>{choices.length}/8 selecionadas · {filtered.length} ferramentas no filtro</p><button disabled={blocked || !choices.length} onClick={() => { setChoices([]); setPreview(null); }}>Limpar seleção</button><ul className="audit">{filtered.slice(page * 50, (page + 1) * 50).map(choice => { const checked = choices.some(item => item.server === choice.server && item.tool === choice.tool); return <li key={JSON.stringify(choice)}><label className="toggle"><input type="checkbox" checked={checked} disabled={blocked || !checked && choices.length >= 8} onChange={() => toggle(choice)} />{choice.server}/{choice.tool}</label></li>; })}</ul><div className="row-actions"><button disabled={blocked || page === 0} onClick={() => setPage(current => current - 1)}>Anterior</button><button disabled={blocked || (page + 1) * 50 >= filtered.length} onClick={() => setPage(current => current + 1)}>Próxima</button></div>
    <button disabled={blocked || !goal.trim() || !choices.length} onClick={() => void prepare("preview")}>Ver exatamente o que será enviado</button>
    {preview && <div className="proposal" aria-label={preview.cloud ? "Prévia de envio ao provedor cloud" : "Prévia de envio local"}>
      {preview.cloud && <p role="alert"><strong>Isto envia o objetivo e os schemas selecionados para fora do seu computador.</strong></p>}
      <h3>Prévia de envio ao {preview.cloud ? `${preview.provider_label} (nuvem)` : preview.engine === "llama_cpp" ? "llama.cpp local" : "Ollama local"} · {preview.model}</h3>
      <p>Destino: <code>{preview.url}</code></p>
      {preview.key && <p>Chave de API: {preview.key}</p>}
      {preview.effect && <p>{preview.effect}</p>}
      <pre className="note-content">{preview.goal}</pre><details open={!!preview.cloud}><summary>Catálogo selecionado completo (sem truncamento)</summary><pre className="note-content">{preview.catalog}</pre></details><button disabled={blocked} onClick={() => void prepare("propose")}>Revisar geração deste rascunho</button></div>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy || disabled} onClick={() => void confirm()}>Confirmar envio e geração</button></div>}
    {(preview || proposal || status?.busy || status?.draft) && <button disabled={busy} onClick={() => void discard()}>Descartar prévia/resultado (não interrompe imediatamente a chamada enviada)</button>}
    {status && <p role="status">{status.message}</p>}
    {status?.draft && <div className="proposal"><h3>Saída da IA {status.cloud ? "(nuvem)" : ""} — revise antes de usar</h3><p>Modelo usado: {status.model}</p><p>Objetivo autorizado usado nesta saída (não muda se editar o campo acima):</p><pre className="note-content">{status.source_goal}</pre><pre className="note-content">{JSON.stringify(status.draft, null, 2)}</pre>{status.draft.questions.length > 0 && <p>Há perguntas pendentes. Complete o objetivo e gere novamente antes de copiar o rascunho.</p>}<p>Usar substitui o rascunho manual atual, sem salvar ou executar. Validação de schema não garante que os valores ou a intenção estejam corretos.</p><button disabled={blocked || !status.draft.steps.length || status.draft.questions.length > 0} onClick={() => onUseDraft(status.draft!)}>Usar no editor (substituir rascunho local)</button></div>}
    <p role="status">{notice}</p>
  </details>;
}
