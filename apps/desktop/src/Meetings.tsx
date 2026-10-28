import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { transcribeVoice, proposeTask, confirmNote, NoteProposal } from "./core";

type Meeting = { id: string; title: string; transcript: string; draft: string; created_at: string };
export function Meetings() {
  const [items, setItems] = useState<Meeting[]>([]);
  const [title, setTitle] = useState("");
  const [transcript, setTranscript] = useState("");
  const [selected, setSelected] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const meeting = items.find(item => item.id === selected);
  async function refresh() { setItems((await invoke<{ meetings: Meeting[] }>("list_meetings")).meetings); }
  useEffect(() => { let active = true; invoke<{ meetings: Meeting[] }>("list_meetings").then(value => { if (active) setItems(value.meetings); }).catch(error => { if (active) setNotice(String(error)); }); return () => { active = false; }; }, []);
  async function importAudio(file?: File) {
    if (!file) return;
    setBusy(true);
    try {
      if (file.size > 25 * 1024 * 1024) throw new Error("WAV excede 25 MB.");
      const text = await transcribeVoice(Array.from(new Uint8Array(await file.arrayBuffer())));
      setTranscript(text); setNotice("Transcrição pronta para revisão. Ainda não foi salva nem enviada à IA.");
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function prepare(action: "save" | "draft" | "task" | "decision") {
    setBusy(true);
    try {
      let result: NoteProposal;
      if (action === "task") result = await proposeTask(excerpt.trim(), "");
      else if (action === "decision") result = await invoke<NoteProposal>("propose_project_notebook", { parameters: { action: "decision", text: excerpt.trim() } });
      else result = await invoke<NoteProposal>("propose_meeting", { parameters: action === "save" ? { action, title, transcript } : { action, meeting_id: selected } });
      setProposal(result);
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); setNotice(receipt.message); setProposal(null); await refresh(); }
    catch (error) { setProposal(null); setNotice(String(error)); }
    finally { setBusy(false); }
  }
  const blocked = busy || proposal !== null;
  return <div className="view-grid"><section><h2>Nova reunião</h2><p>Importe um WAV local de até 25 MB. O áudio não é arquivado. Revise a transcrição antes de salvar (até 6.000 caracteres).</p>
    <label>Título<input value={title} maxLength={200} disabled={blocked} onChange={event => setTitle(event.target.value)} /></label>
    <label>Importar e transcrever WAV<input type="file" accept=".wav,audio/wav" disabled={blocked} onChange={event => void importAudio(event.target.files?.[0])} /></label>
    <label>Transcrição revisada<textarea value={transcript} maxLength={6000} disabled={blocked} onChange={event => setTranscript(event.target.value)} /></label><small>{transcript.length}/6.000 caracteres</small>
    <button disabled={blocked || !title.trim() || !transcript.trim() || transcript.length > 6000} onClick={() => void prepare("save")}>Revisar salvamento</button>
  </section><section><h2>Reuniões do projeto</h2><label>Reunião salva<select disabled={blocked} value={selected} onChange={event => { setSelected(event.target.value); setExcerpt(""); }}><option value="">Selecione</option>{items.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {meeting && <><h3>{meeting.title}</h3><details><summary>Transcrição salva</summary><pre className="note-content">{meeting.transcript}</pre></details><button disabled={blocked} onClick={() => void prepare("draft")}>Revisar geração de ata com IA local</button><h3>Rascunho de ata</h3><pre className="note-content">{meeting.draft || "Nenhuma ata gerada."}</pre>
    <label>Decisão ou encaminhamento revisado<textarea value={excerpt} maxLength={4000} disabled={blocked} onChange={event => setExcerpt(event.target.value)} /></label><p>Copie e revise um trecho antes de registrá-lo no projeto ou criar uma tarefa.</p><div className="row-actions"><button disabled={blocked || !excerpt.trim()} onClick={() => void prepare("decision")}>Revisar decisão no projeto</button><button disabled={blocked || !excerpt.trim() || excerpt.length > 500} onClick={() => void prepare("task")}>Revisar tarefa (até 500 caracteres)</button></div></>}
  </section><section className="wide"><p role="status">{busy ? "Processando localmente…" : notice}</p>{proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira a transcrição ou o trecho acima antes de confirmar.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar</button></div>}</section></div>;
}
