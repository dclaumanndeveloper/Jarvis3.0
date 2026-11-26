import { useEffect, useRef, useState } from "react";
import { wavChunks } from "./meetingAudio";
import { MeetingMicrophone } from "./MeetingMicrophone";
import { MeetingSuggestions, MeetingSuggestion } from "./MeetingSuggestions";
import { MeetingFollowUp } from "./MeetingFollowUpPanel";
import { extractSpeakerTags, renderMeetingTranscript, type MeetingRecord as Meeting } from "./meetingFollowUp";
import { invoke } from "@tauri-apps/api/core";
import { transcribeVoice, transcribeVoiceLabeled, proposeTask, confirmNote, NoteProposal, listTasks, TaskItem } from "./core";

type LocalProfile = { id: string; name: string; model: string };
type CloudProfile = { id: string; name: string; provider: string; provider_label: string; model: string; url: string };
type MeetingsResponse = {
  meetings: Meeting[];
  local_ai_ready?: boolean;
  ollama_profiles?: LocalProfile[];
  llama_profiles?: LocalProfile[];
  cloud_profiles?: CloudProfile[];
};
type ProposalMeta = {
  action: "draft" | "suggest" | "relabel";
  cloud: boolean;
  profileLabel: string;
  url: string;
  transcript: string;
};

export function Meetings({ projectId, initialMeetingId = "", onOpenTask }: { projectId: string; initialMeetingId?: string; onOpenTask: (id: string) => void }) {
  const cancelled = useRef(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [transcribing, setTranscribing] = useState(false);
  const [items, setItems] = useState<Meeting[]>([]);
  const [localAiReady, setLocalAiReady] = useState(false);
  const [ollamaProfiles, setOllamaProfiles] = useState<LocalProfile[]>([]);
  const [llamaProfiles, setLlamaProfiles] = useState<LocalProfile[]>([]);
  const [cloudProfiles, setCloudProfiles] = useState<CloudProfile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [title, setTitle] = useState("");
  const [transcript, setTranscript] = useState("");
  const [labelSpeakers, setLabelSpeakers] = useState(false);
  const [maxSpeakers, setMaxSpeakers] = useState(4);
  const [speakerAliases, setSpeakerAliases] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState(initialMeetingId);
  const [tasks, setTasks] = useState<TaskItem[] | null>(null);
  const [taskError, setTaskError] = useState("");
  const mounted = useRef(false);
  const taskRequest = useRef(0);
  const readingTasks = useRef(false);
  const [excerpt, setExcerpt] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [proposalMeta, setProposalMeta] = useState<ProposalMeta | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const meeting = items.find(item => item.id === selected);
  const speakerTags = meeting ? Array.from(new Set([...extractSpeakerTags(meeting.transcript), ...Object.keys(meeting.speaker_labels ?? {})])) : [];
  useEffect(() => {
    setSpeakerAliases(meeting?.speaker_labels ? { ...meeting.speaker_labels } : {});
  }, [meeting?.id, meeting?.speaker_labels]);
  const chosenCloud = cloudProfiles.find(item => item.id === profileId);
  const chosenOllama = ollamaProfiles.find(item => item.id === profileId);
  const chosenLlama = llamaProfiles.find(item => item.id === profileId);
  const activeProfileId = chosenCloud || chosenOllama || chosenLlama ? profileId : "";
  const aiTargetLabel = chosenCloud ? `${chosenCloud.provider_label} (nuvem)` : chosenLlama || chosenOllama ? "perfil local" : "IA local";

  function applyMeetingsPayload(value: MeetingsResponse) {
    setItems(value.meetings);
    setLocalAiReady(Boolean(value.local_ai_ready));
    setOllamaProfiles(value.ollama_profiles ?? []);
    setLlamaProfiles(value.llama_profiles ?? []);
    setCloudProfiles(value.cloud_profiles ?? []);
  }

  async function refresh() {
    applyMeetingsPayload(await invoke<MeetingsResponse>("list_meetings"));
  }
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
  useEffect(() => {
    let active = true;
    invoke<MeetingsResponse>("list_meetings")
      .then(value => { if (active) applyMeetingsPayload(value); })
      .catch(error => { if (active) setNotice(String(error)); });
    return () => { active = false; };
  }, []);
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
      let centroids: number[][] = [];
      setProgress({ done: segments.length, total: chunks.length });
      for (let index = segments.length; index < chunks.length; index++) {
        if (cancelled.current) break;
        const bytes = Array.from(chunks[index]);
        let text: string;
        if (labelSpeakers) {
          const labeled = await transcribeVoiceLabeled(bytes, maxSpeakers, centroids);
          text = labeled.text;
          centroids = labeled.centroids ?? centroids;
        } else {
          text = await transcribeVoice(bytes);
        }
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
  async function prepare(action: "save" | "draft" | "suggest" | "relabel" | "task" | "decision") {
    setBusy(true);
    try {
      let result: NoteProposal;
      let nextMeta: ProposalMeta | null = null;
      if (action === "task") result = await proposeTask(excerpt.trim(), "");
      else if (action === "decision") result = await invoke<NoteProposal>("propose_project_notebook", { parameters: { action: "decision", text: excerpt.trim() } });
      else if (action === "save") result = await invoke<NoteProposal>("propose_meeting", { parameters: { action, title, transcript } });
      else if (action === "relabel") result = await invoke<NoteProposal>("propose_meeting", { parameters: { action, meeting_id: selected, speaker_labels: speakerAliases } });
      else {
        const parameters = activeProfileId ? { action, meeting_id: selected, profile_id: activeProfileId } : { action, meeting_id: selected };
        result = await invoke<NoteProposal>("propose_meeting", { parameters });
        if (chosenCloud) {
          nextMeta = {
            action,
            cloud: true,
            profileLabel: `${chosenCloud.name} — ${chosenCloud.provider_label} (${chosenCloud.model})`,
            url: chosenCloud.url,
            transcript: renderMeetingTranscript(meeting?.transcript ?? "", meeting?.speaker_labels),
          };
        }
      }
      setProposalMeta(nextMeta);
      setProposal(result);
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function prepareSuggestion(item: MeetingSuggestion) {
    setBusy(true);
    try {
      setProposalMeta(null);
      setProposal(await invoke<NoteProposal>("propose_meeting", { parameters: { action: "apply", meeting_id: selected, suggestion_id: item.id, text: item.text, assignee: item.assignee, due_date: item.due_date } }));
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    try {
      const receipt = await confirmNote(proposal.approval_id);
      setNotice(receipt.message);
      setProposal(null);
      setProposalMeta(null);
      await Promise.all([refresh(), refreshFollowUp()]);
    }
    catch (error) {
      setProposal(null);
      setProposalMeta(null);
      setNotice(String(error));
    }
    finally { setBusy(false); }
  }
  const blocked = busy || proposal !== null;
  return <div className="view-grid"><MeetingMicrophone projectId={projectId} disabled={blocked} labelSpeakers={labelSpeakers} maxSpeakers={maxSpeakers} onBusy={setBusy} onTranscript={setTranscript} /><section><h2>Nova reunião</h2><p>Importe WAV PCM 16 bits de até 250 MB. A transcrição usa trechos de 60 segundos. Os textos concluídos ficam salvos neste computador para retomada: selecione o mesmo arquivo.</p>
    <label className="toggle"><input type="checkbox" checked={labelSpeakers} disabled={blocked} onChange={event => setLabelSpeakers(event.target.checked)} />Rotular locutores localmente (Locutor 1, Locutor 2… — agrupamento acústico aproximado, sem identificação biométrica)</label>
    {labelSpeakers && <label>Máximo de locutores nesta transcrição<select value={maxSpeakers} disabled={blocked} onChange={event => setMaxSpeakers(Number(event.target.value))}>{[2, 3, 4, 5, 6].map(n => <option key={n} value={n}>{n} locutores</option>)}</select></label>}
    <label>Título<input value={title} maxLength={200} disabled={blocked} onChange={event => setTitle(event.target.value)} /></label>
    <label>Importar e transcrever WAV<input type="file" accept=".wav,audio/wav" disabled={blocked} onChange={event => { void importAudio(event.target.files?.[0]); event.target.value = ""; }} /></label>
    {progress && <p>Trechos: {progress.done}/{progress.total}<progress max={progress.total} value={progress.done} /></p>}{transcribing && <button onClick={() => { cancelled.current = true; }}>Cancelar após o trecho atual</button>}
    <label>Transcrição revisada<textarea value={transcript} maxLength={120000} disabled={blocked} onChange={event => setTranscript(event.target.value)} /></label><small>{transcript.length}/120.000 caracteres</small>
    <button disabled={blocked || !title.trim() || !transcript.trim() || transcript.length > 120000} onClick={() => void prepare("save")}>Revisar salvamento</button>
  </section><section><h2>Reuniões do projeto</h2><label>Reunião salva<select autoFocus={!!initialMeetingId} disabled={blocked} value={selected} onChange={event => { setSelected(event.target.value); setExcerpt(""); }}><option value="">Selecione</option>{items.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {meeting && <><h3>{meeting.title}</h3><details><summary>Transcrição salva</summary><pre className="note-content">{renderMeetingTranscript(meeting.transcript, meeting.speaker_labels)}</pre></details>
      {speakerTags.length > 0 && <details><summary>Rótulos locais de locutores (apelidos desta reunião)</summary><p>Apenas legendas locais nesta reunião (sem biometria ou nuvem). Atualizar exige revisão e confirmação.</p><div className="view-grid">{speakerTags.map(tag => <label key={tag}>{tag}<input value={speakerAliases[tag] ?? ""} maxLength={60} disabled={blocked} placeholder="Apelido opcional" onChange={event => setSpeakerAliases(current => ({ ...current, [tag]: event.target.value }))} /></label>)}</div><button disabled={blocked} onClick={() => void prepare("relabel")}>Revisar rótulos de locutores</button></details>}
      <label>Modelo para ata e sugestões<select disabled={blocked} value={activeProfileId} onChange={event => setProfileId(event.target.value)}>
        <option value="">{localAiReady ? "Ollama local (Sistema → IA local)" : "Ollama local (configure em Sistema → IA local)"}</option>
        {ollamaProfiles.map(item => <option key={item.id} value={item.id}>Ollama local · {item.name} ({item.model})</option>)}
        {llamaProfiles.map(item => <option key={item.id} value={item.id}>llama.cpp local · {item.name} ({item.model})</option>)}
        {cloudProfiles.map(item => <option key={item.id} value={item.id}>Nuvem ({item.provider_label}) · {item.name} ({item.model}) — envia transcrição</option>)}
      </select></label>
      {chosenCloud && <p role="note">Perfil em nuvem selecionado ({chosenCloud.provider_label} · {chosenCloud.model}): na revisão abaixo você verá a transcrição exata e o alerta antes de confirmar o envio.</p>}
      <button disabled={blocked} onClick={() => void prepare("draft")}>Revisar geração de ata com {aiTargetLabel}</button><h3>Rascunho de ata</h3><pre className="note-content">{meeting.draft || "Nenhuma ata gerada."}</pre>
    <h3>Ações revisáveis</h3><p>A extração usa a transcrição salva e não executa ações. Cada item exige uma nova confirmação.</p>
    {meeting.suggestions ? <MeetingSuggestions key={meeting.id} items={meeting.suggestions} disabled={blocked} onPrepare={item => void prepareSuggestion(item)} /> : <button disabled={blocked} onClick={() => void prepare("suggest")}>Revisar extração de sugestões com {aiTargetLabel}</button>}
    <details><summary>Registrar trecho manualmente (sem deduplicação das sugestões)</summary><label>Decisão ou encaminhamento revisado<textarea value={excerpt} maxLength={4000} disabled={blocked} onChange={event => setExcerpt(event.target.value)} /></label><p>Copie e revise um trecho antes de registrá-lo no projeto ou criar uma tarefa.</p><div className="row-actions"><button disabled={blocked || !excerpt.trim()} onClick={() => void prepare("decision")}>Revisar decisão no projeto</button><button disabled={blocked || !excerpt.trim() || excerpt.length > 500} onClick={() => void prepare("task")}>Revisar tarefa (até 500 caracteres)</button></div></details></>}
  </section>{meeting && <MeetingFollowUp meeting={meeting} tasks={tasks} error={taskError} disabled={blocked} onOpenTask={onOpenTask} onRefresh={() => void refreshFollowUp()} />}<section className="wide"><p role="status">{busy ? (proposalMeta?.cloud ? "Enviando ao provedor cloud…" : "Processando…") : notice}</p>{proposal && <div className="proposal" aria-label={proposalMeta?.cloud ? "Revisão de envio em nuvem" : "Revisão da ação"}>
    {proposalMeta?.cloud && <>
      <p role="alert"><strong>Isto envia a transcrição completa desta reunião para fora do seu computador.</strong></p>
      <p>Destino (nuvem): {proposalMeta.profileLabel} · <code>{proposalMeta.url}</code></p>
    </>}
    <p>{proposal.summary}</p>
    {proposalMeta?.cloud && <details open><summary>Transcrição exata a ser enviada ({proposalMeta.transcript.length} caracteres)</summary><pre className="note-content">{proposalMeta.transcript}</pre></details>}
    <p>Confira a transcrição ou o trecho acima antes de confirmar.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => { setProposal(null); setProposalMeta(null); }}>Cancelar</button></div>}</section></div>;
}
