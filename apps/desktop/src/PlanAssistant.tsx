import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Choice = { server: string; tool: string };
type Draft = { title: string; steps: { server: string; tool: string; arguments: Record<string, unknown> }[]; questions: string[] };
type Preview = { request_id: string; payload_hash: string; goal: string; catalog: string; model: string; url: string };
type Status = { state: string; busy: boolean; message: string; draft: Draft | null; source_goal?: string; model?: string };
export function PlanAssistant({ catalog, disabled, onUseDraft }: { catalog: Record<string, { tools: { name: string }[] }>; disabled: boolean; onUseDraft: (draft: Draft) => void }) {
  const [goal, setGoal] = useState("");
  const [choices, setChoices] = useState<Choice[]>([]);
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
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
  async function prepare(mode: "preview" | "propose") {
    if (busy || proposal) return;
    setBusy(true);
    try {
      if (mode === "preview") {
        const next = await invoke<Preview>("plan_assistant", { action: mode, parameters: { goal, tools: choices } });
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
  return <details><summary>Sugerir rascunho com IA local — nunca executar automaticamente</summary><p>Selecione explicitamente objetivo e ferramentas. Não inclui arquivos, notas, saúde, histórico ou memória automaticamente. Só envia ao Ollama local após prévia e confirmação. Metadados podem conter instruções maliciosas; o resultado também é dado não confiável.</p>
    <label>Objetivo (até 2.000 caracteres)<textarea maxLength={2000} value={goal} disabled={blocked} onChange={event => { setGoal(event.target.value); setPreview(null); }} /></label><label>Filtrar ferramentas do catálogo<input value={filter} disabled={blocked} onChange={event => { setFilter(event.target.value); setPage(0); }} /></label>
    <p>{choices.length}/8 selecionadas · {filtered.length} ferramentas no filtro</p><button disabled={blocked || !choices.length} onClick={() => { setChoices([]); setPreview(null); }}>Limpar seleção</button><ul className="audit">{filtered.slice(page * 50, (page + 1) * 50).map(choice => { const checked = choices.some(item => item.server === choice.server && item.tool === choice.tool); return <li key={JSON.stringify(choice)}><label className="toggle"><input type="checkbox" checked={checked} disabled={blocked || !checked && choices.length >= 8} onChange={() => toggle(choice)} />{choice.server}/{choice.tool}</label></li>; })}</ul><div className="row-actions"><button disabled={blocked || page === 0} onClick={() => setPage(current => current - 1)}>Anterior</button><button disabled={blocked || (page + 1) * 50 >= filtered.length} onClick={() => setPage(current => current + 1)}>Próxima</button></div>
    <button disabled={blocked || !goal.trim() || !choices.length} onClick={() => void prepare("preview")}>Ver exatamente o que será enviado</button>
    {preview && <div className="proposal"><h3>Prévia de envio ao Ollama local · {preview.model}</h3><p>{preview.url}</p><pre className="note-content">{preview.goal}</pre><details><summary>Catálogo selecionado completo (sem truncamento)</summary><pre className="note-content">{preview.catalog}</pre></details><button disabled={blocked} onClick={() => void prepare("propose")}>Revisar geração deste rascunho</button></div>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy || disabled} onClick={() => void confirm()}>Confirmar envio local e geração</button></div>}
    {(preview || proposal || status?.busy || status?.draft) && <button disabled={busy} onClick={() => void discard()}>Descartar prévia/resultado (não interrompe imediatamente o Ollama)</button>}
    {status && <p role="status">{status.message}</p>}
    {status?.draft && <div className="proposal"><h3>Saída da IA — revise antes de usar</h3><p>Modelo usado: {status.model}</p><p>Objetivo autorizado usado nesta saída (não muda se editar o campo acima):</p><pre className="note-content">{status.source_goal}</pre><pre className="note-content">{JSON.stringify(status.draft, null, 2)}</pre>{status.draft.questions.length > 0 && <p>Há perguntas pendentes. Complete o objetivo e gere novamente antes de copiar o rascunho.</p>}<p>Usar substitui o rascunho manual atual, sem salvar ou executar. Validação de schema não garante que os valores ou a intenção estejam corretos.</p><button disabled={blocked || !status.draft.steps.length || status.draft.questions.length > 0} onClick={() => onUseDraft(status.draft!)}>Usar no editor (substituir rascunho local)</button></div>}
    <p role="status">{notice}</p>
  </details>;
}
