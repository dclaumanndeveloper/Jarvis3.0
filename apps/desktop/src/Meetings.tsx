import { useEffect, useRef, useState } from "react";
import { wavChunks } from "./meetingAudio";
import { MeetingMicrophone } from "./MeetingMicrophone";
import { MeetingSuggestions, MeetingSuggestion } from "./MeetingSuggestions";
import { MeetingFollowUp } from "./MeetingFollowUpPanel";
import type { MeetingRecord as Meeting } from "./meetingFollowUp";
import { invoke } from "@tauri-apps/api/core";
import { transcribeVoice, proposeTask, confirmNote, NoteProposal, listTasks, TaskItem } from "./core";

export function Meetings({ projectId, initialMeetingId = "", onOpenTask }: { projectId: string; initialMeetingId?: string; onOpenTask: (id: string) => void }) {
  const cancelled = useRef(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [transcribing, setTranscribing] = useState(false);
  const [items, setItems] = useState<Meeting[]>([]);
  const [title, setTitle] = useState("");
  const [transcript, setTranscript] = useState("");
  const [selected, setSelected] = useState(initialMeetingId);
  const [tasks, setTasks] = useState<TaskItem[] | null>(null);
  const [taskError, setTaskError] = useState("");
  const mounted = useRef(false);
  const taskRequest = useRef(0);
  const readingTasks = useRef(false);
  const [excerpt, setExcerpt] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const meeting = items.find(item => item.id === selected);
  async function refresh() { setItems((await invoke<{ meetings: Meeting[] }>("list_meetings")).meetings); }
  async function refreshFollowUp() {
    if (readingTasks.current || !mounted.current) return;
    readingTasks.current = true;
    const request = ++taskRequest.current;
    try {
      const current = await listTasks();
      if (mounted.current && request === taskRequest.current) { setTasks(current); setTaskError(""); }
    } catch {
      if (mounted.current && request === taskRequest.current) setTaskError("Não foi possível atualizar as tarefas. Confira a conexão com o core e tente novamente.");
    } finally { readingTasks.current = false; }
  }
  useEffect(() => {
    mounted.current = true;
    void refreshFollowUp();
    const timer = setInterval(() => { void refreshFollowUp(); }, 5000);
    return () => { mounted.current = false; taskRequest.current++; clearInterval(timer); };
  }, []);
  useEffect(() => { let active = true; invoke<{ meetings: Meeting[] }>("list_meetings").then(value => { if (active) setItems(value.meetings); }).catch(error => { if (active) setNotice(String(error)); }); return () => { active = false; }; }, []);
  async function importAudio(file?: File) {
    if (!file) return;
    setBusy(true);
    cancelled.current = false;
    setTranscribing(true);
    try {
      if (file.size > 250 * 1024 * 1024) throw new Error("WAV excede 250 MB.");
      const buffer = await file.arrayBuffer();
      const hash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", buffer))).map(value => value.toString(16).padStart(2, "0")).join("");
      const chunks = wavChunks(buffer);
      const key = `jarvis.meeting-segments.v1:${projectId}:${hash}`;
      const saved = JSON.parse(localStorage.getItem(key) || "[]") as unknown;
      if (!Array.isArray(saved) || saved.some(item => typeof item !== "string") || saved.length > chunks.length) throw new Error("Checkpoint inválido.");
      const segments: string[] = saved;
      setProgress({ done: segments.length, total: chunks.length });
      for (let index = segments.length; index < chunks.length; index++) {
        if (cancelled.current) break;
        const text = await transcribeVoice(Array.from(chunks[index]));
        segments.push(text);
        localStorage.setItem(key, JSON.stringify(segments));
        setTranscript(segments.join("\n\n"));
        setProgress({ done: segments.length, total: chunks.length });
        if (segments.join("\n\n").length > 120000) throw new Error("Transcrição excede 120.000 caracteres. Divida a reunião; os trechos concluídos foram preservados.");
      }
      setTranscript(segments.join("\n\n"));
      setNotice(cancelled.current ? "Transcrição pausada. Selecione novamente o mesmo WAV para retomar dos trechos concluídos." : "Transcrição pronta para revisão. Ainda não foi salva nem enviada à IA.");
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); setTranscribing(false); }
  }
  useEffect(() => () => { cancelled.current = true; }, []);
  async function prepare(action: "save" | "draft" | "suggest" | "task" | "decision") {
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
  async function prepareSuggestion(item: MeetingSuggestion) {
    setBusy(true);
    try {
      setProposal(await invoke<NoteProposal>("propose_meeting", { parameters: { action: "apply", meeting_id: selected, suggestion_id: item.id, text: item.text, assignee: item.assignee, due_date: item.due_date } }));
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); setNotice(receipt.message); setProposal(null); await Promise.all([refresh(), refreshFollowUp()]); }
    catch (error) { setProposal(null); setNotice(String(error)); }
    finally { setBusy(false); }
  }
  const blocked = busy || proposal !== null;
  return <div className="view-grid"><MeetingMicrophone projectId={projectId} disabled={blocked} onBusy={setBusy} onTranscript={setTranscript} /><section><h2>Nova reunião</h2><p>Importe WAV PCM 16 bits de até 250 MB. A transcrição usa trechos de 60 segundos. Os textos concluídos ficam salvos neste computador para retomada: selecione o mesmo arquivo.</p>
    <label>Título<input value={title} maxLength={200} disabled={blocked} onChange={event => setTitle(event.target.value)} /></label>
    <label>Importar e transcrever WAV<input type="file" accept=".wav,audio/wav" disabled={blocked} onChange={event => { void importAudio(event.target.files?.[0]); event.target.value = ""; }} /></label>
    {progress && <p>Trechos: {progress.done}/{progress.total}<progress max={progress.total} value={progress.done} /></p>}{transcribing && <button onClick={() => { cancelled.current = true; }}>Cancelar após o trecho atual</button>}
    <label>Transcrição revisada<textarea value={transcript} maxLength={120000} disabled={blocked} onChange={event => setTranscript(event.target.value)} /></label><small>{transcript.length}/120.000 caracteres</small>
    <button disabled={blocked || !title.trim() || !transcript.trim() || transcript.length > 120000} onClick={() => void prepare("save")}>Revisar salvamento</button>
  </section><section><h2>Reuniões do projeto</h2><label>Reunião salva<select autoFocus={!!initialMeetingId} disabled={blocked} value={selected} onChange={event => { setSelected(event.target.value); setExcerpt(""); }}><option value="">Selecione</option>{items.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {meeting && <><h3>{meeting.title}</h3><details><summary>Transcrição salva</summary><pre className="note-content">{meeting.transcript}</pre></details><button disabled={blocked} onClick={() => void prepare("draft")}>Revisar geração de ata com IA local</button><h3>Rascunho de ata</h3><pre className="note-content">{meeting.draft || "Nenhuma ata gerada."}</pre>
    <h3>Ações revisáveis</h3><p>A extração usa a transcrição salva e não executa ações. Cada item exige uma nova confirmação.</p>
    {meeting.suggestions ? <MeetingSuggestions key={meeting.id} items={meeting.suggestions} disabled={blocked} onPrepare={item => void prepareSuggestion(item)} /> : <button disabled={blocked} onClick={() => void prepare("suggest")}>Revisar extração de sugestões com IA local</button>}
    <details><summary>Registrar trecho manualmente (sem deduplicação das sugestões)</summary><label>Decisão ou encaminhamento revisado<textarea value={excerpt} maxLength={4000} disabled={blocked} onChange={event => setExcerpt(event.target.value)} /></label><p>Copie e revise um trecho antes de registrá-lo no projeto ou criar uma tarefa.</p><div className="row-actions"><button disabled={blocked || !excerpt.trim()} onClick={() => void prepare("decision")}>Revisar decisão no projeto</button><button disabled={blocked || !excerpt.trim() || excerpt.length > 500} onClick={() => void prepare("task")}>Revisar tarefa (até 500 caracteres)</button></div></details></>}
  </section>{meeting && <MeetingFollowUp meeting={meeting} tasks={tasks} error={taskError} disabled={blocked} onOpenTask={onOpenTask} onRefresh={() => void refreshFollowUp()} />}<section className="wide"><p role="status">{busy ? "Processando localmente…" : notice}</p>{proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira a transcrição ou o trecho acima antes de confirmar.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar</button></div>}</section></div>;
}
