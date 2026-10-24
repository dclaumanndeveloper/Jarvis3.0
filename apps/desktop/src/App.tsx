import { FormEvent, useEffect, useRef, useState } from "react";
import { isPermissionGranted, requestPermission, sendNotification } from "@tauri-apps/plugin-notification";
import { AlertItem, AuditEntry, Capability, ContextProposal, ConversationMessage, MemoryEntry, MemoryExclusionProposal, NoteListItem, NoteProposal, Productivity, RoutineItem, TaskItem, confirmMemoryContext, confirmMemoryExclusion, confirmNote, confirmNoteDeletion, confirmRoutineCreation, confirmRoutineTask, confirmTaskCompletion, confirmTaskCreation, confirmTaskDeletion, confirmTaskUpdate, createBackup, discardMemoryContext, getAuditLog, getConversationHistory, getCoreHealth, getLocalAlerts, getMemorySettings, getProductivity, getSpeechStatus, getVoiceStatus, listMemory, listNotes, listRoutines, listTasks, previewBackup, proposeMemoryContext, proposeMemoryExclusion, proposeNote, proposeNoteDeletion, proposeRoutine, proposeRoutineTask, proposeTask, proposeTaskCompletion, proposeTaskDeletion, proposeTaskUpdate, readNote, restoreBackup, searchLocal, searchMemory, setMemoryRetention, speakText, submitTurn, transcribeVoice } from "./core";

const stateLabel: Record<Capability["state"], string> = {
  ready: "Pronta",
  degraded: "Degradada",
  disabled: "Desativada",
  failed: "Falhou"
};

async function wavFromBlob(blob: Blob): Promise<number[]> {
  const context = new AudioContext(); const buffer = await context.decodeAudioData(await blob.arrayBuffer()); const samples = buffer.getChannelData(0); const output = new ArrayBuffer(44 + samples.length * 2); const view = new DataView(output);
  const write = (offset: number, value: string) => [...value].forEach((character, index) => view.setUint8(offset + index, character.charCodeAt(0)));
  write(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); write(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, buffer.sampleRate, true); view.setUint32(28, buffer.sampleRate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, "data"); view.setUint32(40, samples.length * 2, true);
  samples.forEach((sample, index) => view.setInt16(44 + index * 2, Math.max(-1, Math.min(1, sample)) * 0x7fff, true)); await context.close(); return Array.from(new Uint8Array(output));
}

export function App() {
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [text, setText] = useState("");
  const [notice, setNotice] = useState("Conectando ao core local…");
  const [busy, setBusy] = useState(false);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [note, setNote] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [notes, setNotes] = useState<NoteListItem[]>([]);
  const [openedNote, setOpenedNote] = useState<string | null>(null);
  const [deleteProposal, setDeleteProposal] = useState<NoteProposal | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDueDate, setTaskDueDate] = useState("");
  const [taskFilter, setTaskFilter] = useState<"all" | "open" | "completed">("all");
  const [agendaDate, setAgendaDate] = useState("");
  const [taskProposal, setTaskProposal] = useState<NoteProposal | null>(null);
  const [taskProposalKind, setTaskProposalKind] = useState<"create" | "complete" | "update" | "delete" | null>(null);
  const [productivity, setProductivity] = useState<Productivity | null>(null);
  const [backupPath, setBackupPath] = useState("");
  const [backupPreview, setBackupPreview] = useState<{ created_at: string | null; files: string[] } | null>(null);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [searchText, setSearchText] = useState("");
  const [searchResult, setSearchResult] = useState<{ notes: NoteListItem[]; tasks: TaskItem[] } | null>(null);
  const [memoryQuery, setMemoryQuery] = useState("");
  const [memoryEntries, setMemoryEntries] = useState<MemoryEntry[] | null>(null);
  const [selectedMemory, setSelectedMemory] = useState<Set<string>>(new Set());
  const [contextProposal, setContextProposal] = useState<ContextProposal | null>(null);
  const [confirmedContextId, setConfirmedContextId] = useState<string | null>(null);
  const [managedMemory, setManagedMemory] = useState<MemoryEntry[]>([]);
  const [retention, setRetention] = useState(100);
  const [memoryRemoval, setMemoryRemoval] = useState<MemoryExclusionProposal | null>(null);
  const [routines, setRoutines] = useState<RoutineItem[]>([]); const [routineTitle,setRoutineTitle]=useState(""); const [routineFrequency,setRoutineFrequency]=useState("weekly"); const [routineProposal,setRoutineProposal]=useState<NoteProposal|null>(null); const [routineMode,setRoutineMode]=useState<"create"|"task"|null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]); const [dismissedAlerts, setDismissedAlerts] = useState<Set<string>>(new Set());
  const [notificationsEnabled, setNotificationsEnabled] = useState(() => localStorage.getItem("jarvis.notifications") === "true");
  const [notifiedAlerts, setNotifiedAlerts] = useState<Set<string>>(new Set());
  const [voiceEnabled, setVoiceEnabled] = useState(() => localStorage.getItem("jarvis.voice") === "true");
  const [recording, setRecording] = useState(false);
  const [voiceDetail, setVoiceDetail] = useState("Verificando worker local…");
  const [speechDetail, setSpeechDetail] = useState("Verificando fala local…");
  const [speaking, setSpeaking] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);

  async function refreshNotes() {
    setNotes(await listNotes());
  }
  async function refreshTasks() { setTasks(await listTasks()); }

  async function refresh() {
    try {
      const health = await getCoreHealth();
      setCapabilities(health.capabilities);
      setMessages(await getConversationHistory());
      await refreshNotes();
      await refreshTasks();
      setProductivity(await getProductivity());
      setAuditEntries(await getAuditLog());
      setRoutines(await listRoutines());
      setAlerts(await getLocalAlerts());
      setVoiceDetail((await getVoiceStatus()).detail);
      setSpeechDetail((await getSpeechStatus()).detail);
      setNotice("Core local conectado.");
    } catch {
      setNotice("Core local indisponível. Nenhuma ação será executada.");
    }
  }
  async function onBackup() { try { const backup=await createBackup(); setNotice(`Backup criado em: ${backup.path}`); } catch { setNotice("Não foi possível criar o backup."); } }
  async function onSearch(event: FormEvent) { event.preventDefault(); if (!searchText.trim()) return; try { setSearchResult(await searchLocal(searchText.trim(), taskFilter)); } catch { setNotice("Busca local indisponível."); } }
  async function onMemorySearch(event: FormEvent) { event.preventDefault(); if (!memoryQuery.trim()) return; try { setMemoryEntries(await searchMemory(memoryQuery.trim())); setSelectedMemory(new Set()); setContextProposal(null); } catch { setNotice("Memória local indisponível."); } }
  function toggleMemory(id: string) { setSelectedMemory((current) => { const next = new Set(current); next.has(id) ? next.delete(id) : next.add(id); return next; }); }
  async function onPrepareContext() { if (selectedMemory.size === 0 || confirmedContextId) return; try { setContextProposal(await proposeMemoryContext([...selectedMemory])); setNotice("Revise o contexto e confirme antes de enviá-lo à IA local."); } catch { setNotice("Não foi possível preparar o contexto. Verifique se a IA local está pronta."); } }
  async function onConfirmContext() { if (!contextProposal) return; try { const value = await confirmMemoryContext(contextProposal.approval_id); setConfirmedContextId(value.context_id); setContextProposal(null); setSelectedMemory(new Set()); setNotice(value.message); } catch { setContextProposal(null); setNotice("A confirmação do contexto falhou ou expirou."); } }
  async function onDiscardContext() { if (!confirmedContextId) return; try { await discardMemoryContext(confirmedContextId); setConfirmedContextId(null); setNotice("Contexto descartado."); } catch { setNotice("Não foi possível confirmar o descarte do contexto."); } }
  async function refreshManagedMemory() { try { const [entries, settings] = await Promise.all([listMemory(), getMemorySettings()]); setManagedMemory(entries); setRetention(settings.conversation_retention); } catch { setNotice("Não foi possível carregar a gestão de memória."); } }
  async function onSetRetention() { try { const value=await setMemoryRetention(retention); setRetention(value.conversation_retention); await refreshManagedMemory(); setNotice("Retenção de conversas atualizada."); } catch { setNotice("Retenção inválida."); } }
  async function onRemoveMemory(id: string) { try { setMemoryRemoval(await proposeMemoryExclusion(id)); } catch { setNotice("Não foi possível preparar a exclusão do índice."); } }
  async function onConfirmMemoryRemoval() { if (!memoryRemoval) return; try { await confirmMemoryExclusion(memoryRemoval.approval_id); setMemoryRemoval(null); await refreshManagedMemory(); setNotice("Item removido apenas do índice de memória."); } catch { setMemoryRemoval(null); setNotice("A exclusão falhou ou expirou."); } }
  async function onRoutine(event:FormEvent){event.preventDefault();if(!routineTitle.trim())return;try{setRoutineProposal(await proposeRoutine(routineTitle.trim(),routineFrequency));setRoutineMode("create");setNotice("Confirme para criar a rotina.");}catch{setNotice("Não foi possível preparar a rotina.");}}
  async function onRoutineTask(id:string){try{setRoutineProposal(await proposeRoutineTask(id));setRoutineMode("task");setNotice("Confirme para criar a tarefa da rotina.");}catch{setNotice("Não foi possível preparar a tarefa.");}}
  async function onConfirmRoutine(){if(!routineProposal||!routineMode)return;try{const r=routineMode==="create"?await confirmRoutineCreation(routineProposal.approval_id):await confirmRoutineTask(routineProposal.approval_id);setNotice(r.message);setRoutineProposal(null);setRoutineMode(null);setRoutineTitle("");setRoutines(await listRoutines());await refreshTasks();}catch{setNotice("A aprovação da rotina falhou ou expirou.");}}
  async function onPreviewBackup() { if (!backupPath.trim()) return; try { setBackupPreview(await previewBackup(backupPath.trim())); setNotice("Prévia validada. Confirme para restaurar."); } catch { setBackupPreview(null); setNotice("Backup inválido ou inacessível."); } }
  async function onRestoreBackup() { if (!backupPreview) return; try { const value=await restoreBackup(backupPath.trim()); setBackupPreview(null); setNotice(`Restauração concluída. Backup de segurança: ${value.safety_backup}`); await refresh(); } catch { setNotice("A restauração falhou; seus dados atuais não foram confirmados como alterados."); } }

  async function onProposeTask(event: FormEvent) {
    event.preventDefault(); if (!taskTitle.trim() || busy) return;
    setBusy(true);
    try { setTaskProposal(await proposeTask(taskTitle.trim(), taskDueDate)); setTaskProposalKind("create"); setNotice("Confirme para criar a tarefa local."); }
    catch { setNotice("Não foi possível preparar a tarefa."); }
    finally { setBusy(false); }
  }
  async function onCompleteTask(taskId: string) {
    if (busy) return; setBusy(true);
    try { setTaskProposal(await proposeTaskCompletion(taskId)); setTaskProposalKind("complete"); setNotice("Confirme para concluir a tarefa."); }
    catch { setNotice("Não foi possível preparar a conclusão."); }
    finally { setBusy(false); }
  }
  async function onEditTask(task: TaskItem) {
    const title = window.prompt("Título da tarefa", task.title); if (!title?.trim()) return;
    const dueDate = window.prompt("Prazo (AAAA-MM-DD), em branco para remover", task.due_date) ?? task.due_date;
    setBusy(true); try { setTaskProposal(await proposeTaskUpdate(task.id, title.trim(), dueDate)); setTaskProposalKind("update"); setNotice("Confirme para atualizar a tarefa."); } catch { setNotice("Não foi possível preparar a atualização."); } finally { setBusy(false); }
  }
  async function onDeleteTask(taskId: string) { setBusy(true); try { setTaskProposal(await proposeTaskDeletion(taskId)); setTaskProposalKind("delete"); setNotice("Confirme para excluir a tarefa."); } catch { setNotice("Não foi possível preparar a exclusão."); } finally { setBusy(false); } }
  async function onConfirmTask() {
    if (!taskProposal || !taskProposalKind || busy) return; setBusy(true);
    try {
      const receipt = taskProposalKind === "create" ? await confirmTaskCreation(taskProposal.approval_id) : taskProposalKind === "complete" ? await confirmTaskCompletion(taskProposal.approval_id) : taskProposalKind === "update" ? await confirmTaskUpdate(taskProposal.approval_id) : await confirmTaskDeletion(taskProposal.approval_id);
      setNotice(receipt.message); setTaskTitle(""); setTaskDueDate(""); setTaskProposal(null); setTaskProposalKind(null); await refreshTasks();
    } catch { setTaskProposal(null); setTaskProposalKind(null); setNotice("A aprovação da tarefa falhou ou expirou."); }
    finally { setBusy(false); }
  }

  async function onProposeNote(event: FormEvent) {
    event.preventDefault();
    if (!note.trim() || busy) return;
    setBusy(true);
    try {
      setProposal(await proposeNote(note.trim()));
      setNotice("Proposta criada. Confirme para salvar a nota localmente.");
    } catch {
      setNotice("Não foi possível preparar a nota local.");
    } finally { setBusy(false); }
  }

  async function onConfirmNote() {
    if (!proposal || busy) return;
    setBusy(true);
    try {
      const receipt = await confirmNote(proposal.approval_id);
      setNotice(receipt.message);
      setNote("");
      setProposal(null);
      await refreshNotes();
    } catch {
      setProposal(null);
      setNotice("A aprovação da nota falhou ou expirou.");
    } finally { setBusy(false); }
  }

  async function onOpenNote(noteId: string) {
    try { setOpenedNote((await readNote(noteId)).content); } catch { setNotice("Não foi possível abrir a nota."); }
  }

  async function onProposeDeletion(noteId: string) {
    if (busy) return;
    setBusy(true);
    try { setDeleteProposal(await proposeNoteDeletion(noteId)); setNotice("Confirme para excluir a nota local."); }
    catch { setNotice("Não foi possível preparar a exclusão."); }
    finally { setBusy(false); }
  }

  async function onConfirmDeletion() {
    if (!deleteProposal || busy) return;
    setBusy(true);
    try {
      const receipt = await confirmNoteDeletion(deleteProposal.approval_id);
      setNotice(receipt.message); setDeleteProposal(null); setOpenedNote(null); await refreshNotes();
    } catch { setDeleteProposal(null); setNotice("A exclusão falhou ou expirou."); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    void refresh();
  }, []);

  useEffect(() => {
    if (!notificationsEnabled) return;
    const active = alerts.filter((alert) => alert.kind === "overdue" || alert.kind === "today").filter((alert) => !notifiedAlerts.has(alert.id));
    active.forEach((alert) => sendNotification({ title: "Jarvis 3", body: `${alert.kind === "overdue" ? "Tarefa vencida" : "Prazo hoje"}: ${alert.title}` }));
    if (active.length) setNotifiedAlerts((current) => new Set([...current, ...active.map((alert) => alert.id)]));
  }, [alerts, notificationsEnabled, notifiedAlerts]);

  async function onNotifications(enabled: boolean) {
    if (enabled) {
      const granted = await isPermissionGranted() || await requestPermission() === "granted";
      if (!granted) { setNotice("Permissão de notificação não concedida."); return; }
    }
    localStorage.setItem("jarvis.notifications", String(enabled)); setNotificationsEnabled(enabled);
  }
  async function onVoiceEnabled(enabled: boolean) {
    if (enabled) {
      try { const stream = await navigator.mediaDevices.getUserMedia({ audio: true }); stream.getTracks().forEach((track) => track.stop()); }
      catch { setNotice("Microfone não foi autorizado ou não está disponível."); return; }
    }
    localStorage.setItem("jarvis.voice", String(enabled)); setVoiceEnabled(enabled);
  }
  async function startRecording() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks: Blob[] = []; const value = new MediaRecorder(stream);
      value.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
      value.onstop = async () => { stream.getTracks().forEach((track) => track.stop()); setRecording(false); try { setNotice("Transcrevendo localmente…"); const transcription = await transcribeVoice(await wavFromBlob(new Blob(chunks, { type: value.mimeType }))); setText(transcription); setNotice("Transcrição pronta. Revise e envie quando desejar."); } catch { setNotice("Não foi possível transcrever. Verifique o worker Whisper local."); } };
      value.start(); recorder.current = value; setRecording(true);
    } catch { setNotice("Não foi possível iniciar o microfone."); }
  }
  function stopRecording() { recorder.current?.stop(); recorder.current = null; }
  async function onSpeak(textToSpeak: string) { if (speaking) return; setSpeaking(true); try { await speakText(textToSpeak); } catch { setNotice("Não foi possível reproduzir a fala local. Verifique o Piper."); } finally { setSpeaking(false); } }
  async function onTestNotification() { if (notificationsEnabled) sendNotification({ title: "Jarvis 3", body: "Notificações locais estão ativas." }); }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const request = text.trim();
    if (!request || busy) return;
    setBusy(true);
    try {
      const turn = await submitTurn(request, confirmedContextId ?? undefined);
      setMessages((current) => [...current, {
        id: `${turn.id}-user`, turn_id: turn.id, role: "user", content: request, kind: "deterministic"
      }, turn.response]);
      setText("");
      setConfirmedContextId(null);
      setNotice(`Turno ${turn.id.slice(0, 8)} respondido localmente; nenhuma ação foi executada.`);
    } catch {
      setNotice("Não foi possível enviar o turno ao core local.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <header>
        <div>
          <p className="eyebrow">JARVIS 3.0</p>
          <h1>Console local</h1>
        </div>
        <button type="button" onClick={() => void refresh()}>Atualizar estado</button>
      </header>

      <p className="notice" role="status">{notice}</p>
      <section><h2>Busca local</h2><form onSubmit={onSearch}><input value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Buscar notas e tarefas" maxLength={200} /><button type="submit">Buscar</button></form>{searchResult && <div className="search-results"><p>Notas: {searchResult.notes.map((item) => item.preview).join(" · ") || "nenhuma"}</p><p>Tarefas: {searchResult.tasks.map((item) => item.title).join(" · ") || "nenhuma"}</p></div>}</section>
      <section><h2>Memória local</h2><p>Busque, selecione e revise o que será enviado à IA local. Nada é incluído automaticamente.</p><form onSubmit={onMemorySearch}><input value={memoryQuery} onChange={(event) => setMemoryQuery(event.target.value)} placeholder="Recuperar contexto local" maxLength={200} /><button type="submit">Recuperar</button></form>{memoryEntries && <ul className="audit">{memoryEntries.length === 0 ? <li>Nenhum contexto encontrado.</li> : memoryEntries.map((entry) => <li key={entry.id}><label className="memory-entry"><input type="checkbox" checked={selectedMemory.has(entry.id)} onChange={() => toggleMemory(entry.id)} disabled={confirmedContextId !== null} /><span><strong>{entry.source === "note" ? "Nota" : entry.source === "task" ? "Tarefa" : "Conversa"} · {entry.title}</strong><span>{entry.excerpt}</span></span></label></li>)}</ul>}{memoryEntries && <button type="button" onClick={() => void onPrepareContext()} disabled={selectedMemory.size === 0 || contextProposal !== null || confirmedContextId !== null}>Preparar contexto selecionado</button>}{contextProposal && <div className="proposal"><p>Confirme o envio destes {contextProposal.entries.length} item(ns) apenas para a próxima pergunta à IA local:</p><ul className="audit">{contextProposal.entries.map((entry) => <li key={entry.id}><strong>{entry.title}</strong><span>{entry.excerpt}</span></li>)}</ul><button type="button" onClick={() => void onConfirmContext()}>Confirmar contexto</button><button type="button" onClick={() => setContextProposal(null)}>Cancelar</button></div>}{confirmedContextId && <div className="proposal"><p>Contexto confirmado: será usado uma única vez na próxima pergunta enviada.</p><button type="button" onClick={() => void onDiscardContext()}>Remover contexto</button></div>}</section>
      <section><h2>Gerenciar memória</h2><p>Excluir aqui remove apenas a referência do índice; a nota, tarefa ou conversa original permanece preservada.</p><label>Conversas retidas no índice <select value={retention} onChange={(event) => setRetention(Number(event.target.value))}><option value={0}>Nenhuma</option><option value={25}>25</option><option value={50}>50</option><option value={100}>100</option></select></label><button type="button" onClick={() => void onSetRetention()}>Salvar retenção</button><button type="button" onClick={() => void refreshManagedMemory()}>Listar índice</button><ul className="audit">{managedMemory.map((entry) => <li key={entry.id}><strong>{entry.source} · {entry.title}</strong><span>{entry.excerpt}</span><button type="button" className="danger" onClick={() => void onRemoveMemory(entry.id)}>Excluir do índice</button></li>)}</ul>{memoryRemoval && <div className="proposal"><p>Excluir “{memoryRemoval.entry.title}” somente do índice de memória?</p><button type="button" className="danger" onClick={() => void onConfirmMemoryRemoval()}>Confirmar exclusão</button><button type="button" onClick={() => setMemoryRemoval(null)}>Cancelar</button></div>}</section>
      <section><h2>Rotinas locais</h2><form onSubmit={onRoutine}><input value={routineTitle} onChange={(e)=>setRoutineTitle(e.target.value)} placeholder="Ex.: Revisar agenda" maxLength={500}/><select value={routineFrequency} onChange={(e)=>setRoutineFrequency(e.target.value)}><option value="weekly">Semanal</option><option value="monthly">Mensal</option></select><button type="submit">Preparar rotina</button></form><ul className="saved-notes">{routines.map((routine)=><li key={routine.id}><span>{routine.title} · {routine.frequency==="weekly"?"semanal":"mensal"}</span><button type="button" onClick={()=>void onRoutineTask(routine.id)}>Gerar tarefa</button></li>)}</ul>{routineProposal&&<div className="proposal"><p>{routineProposal.summary}</p><button type="button" onClick={()=>void onConfirmRoutine()}>Confirmar</button></div>}</section>
      <section><h2>Backup local</h2><p>Exporta notas, tarefas e banco local para um ZIP.</p><button type="button" onClick={() => void onBackup()}>Criar backup ZIP</button><hr /><label htmlFor="restore-path">Restaurar de um ZIP</label><input id="restore-path" value={backupPath} onChange={(event) => setBackupPath(event.target.value)} placeholder="C:\\caminho\\backup.zip" /><button type="button" onClick={() => void onPreviewBackup()} disabled={!backupPath.trim()}>Ver prévia</button>{backupPreview && <div className="proposal"><p>Backup de {backupPreview.created_at ?? "data desconhecida"}, com {backupPreview.files.length} arquivos.</p><button type="button" className="danger" onClick={() => void onRestoreBackup()}>Confirmar restauração</button></div>}</section>

      {productivity && <section aria-labelledby="productivity-heading"><h2 id="productivity-heading">Produtividade local</h2><div className="metrics"><span>Abertas: {productivity.open}</span><span>Concluídas: {productivity.completed}</span><span>Vencidas: {productivity.overdue}</span><span>Hoje: {productivity.due_today}</span><span>Próximos 7 dias: {productivity.due_next_7_days}</span></div></section>}
      <section><h2>Alertas locais</h2><ul className="audit">{alerts.filter((alert)=>!dismissedAlerts.has(alert.id)).length===0?<li>Nenhum alerta ativo.</li>:alerts.filter((alert)=>!dismissedAlerts.has(alert.id)).map((alert)=><li key={alert.id}><strong>{alert.kind === "overdue" ? "Vencida" : alert.kind === "today" ? "Hoje" : "Próxima"}</strong><span>{alert.title} · prazo: {alert.due_date}</span><button type="button" onClick={()=>setDismissedAlerts((current)=>new Set([...current,alert.id]))}>Dispensar nesta sessão</button></li>)}</ul></section>
      <section><h2>Notificações locais</h2><label className="toggle"><input type="checkbox" checked={notificationsEnabled} onChange={(event) => void onNotifications(event.target.checked)} /> Ativar notificações do Windows</label><button type="button" onClick={() => void onTestNotification()} disabled={!notificationsEnabled}>Testar notificação</button></section>
      <section><h2>Voz local</h2><p>{voiceDetail}</p><p>Push-to-talk: o microfone só é aberto enquanto você segura o botão. A transcrição é preenchida no campo de conversa para sua revisão.</p><label className="toggle"><input type="checkbox" checked={voiceEnabled} onChange={(event) => void onVoiceEnabled(event.target.checked)} /> Ativar microfone local</label><button type="button" disabled={!voiceEnabled} onPointerDown={() => void startRecording()} onPointerUp={stopRecording} onPointerLeave={stopRecording}>{recording ? "Gravando… solte para parar" : "Segure para falar"}</button></section>
      <section><h2>Fala local</h2><p>{speechDetail}</p><p>Use “Ouvir” em uma resposta do Jarvis. Nenhuma resposta é reproduzida automaticamente.</p></section>
      <section aria-labelledby="audit-heading"><h2 id="audit-heading">Auditoria local</h2><ul className="audit">{auditEntries.length === 0 ? <li>Nenhuma ação registrada.</li> : auditEntries.map((entry, index) => <li key={`${entry.occurred_at}-${index}`}><strong>{entry.kind} · {entry.state}</strong><span>{entry.message}</span><small>{entry.occurred_at}</small></li>)}</ul></section>

      <section aria-labelledby="capabilities-heading">
        <h2 id="capabilities-heading">Capabilities</h2>
        <ul className="capabilities">
          {capabilities.length === 0 ? <li>Nenhuma capability reportada.</li> : capabilities.map((capability) => (
            <li key={capability.name}>
              <strong>{capability.name}</strong>
              <span className={`state state-${capability.state}`}>{stateLabel[capability.state]}</span>
              <small>{capability.detail}</small>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="conversation-heading">
        <h2 id="conversation-heading">Conversa local</h2>
        <div className="conversation" aria-labelledby="conversation-heading" aria-live="polite">
          {messages.length === 0 ? <p>Nenhuma conversa anterior nesta sessão.</p> : messages.map((message) => (
            <article key={message.id} className={`message message-${message.role}`}>
              <strong>{message.role === "user" ? "Você" : "Jarvis"}</strong>
              {message.role === "assistant" && <small>{message.kind === "local_ai" ? "IA local (Ollama)" : "Resposta local determinística"}</small>}
              <p>{message.content}</p>
              {message.role === "assistant" && <button type="button" onClick={() => void onSpeak(message.content)} disabled={speaking}>{speaking ? "Reproduzindo…" : "Ouvir"}</button>}
            </article>
          ))}
        </div>
      </section>

      <section aria-labelledby="turn-heading">
        <h2 id="turn-heading">Enviar turno</h2>
        <form onSubmit={onSubmit}>
          <label htmlFor="turn">O que você deseja fazer?</label>
          <textarea id="turn" value={text} onChange={(event) => setText(event.target.value)} maxLength={10_000} />
          <button type="submit" disabled={busy || !text.trim()}>{busy ? "Enviando…" : "Enviar"}</button>
        </form>
      </section>

      <section aria-labelledby="note-heading">
        <h2 id="note-heading">Nota local</h2>
        <form onSubmit={onProposeNote}>
          <label htmlFor="note">Conteúdo da nota</label>
          <textarea id="note" value={note} onChange={(event) => setNote(event.target.value)} maxLength={10_000} />
          <button type="submit" disabled={busy || !note.trim() || proposal !== null}>Preparar nota</button>
        </form>
        {proposal && <div className="proposal" role="status">
          <p>{proposal.summary}</p>
          <button type="button" onClick={() => void onConfirmNote()} disabled={busy}>Confirmar e salvar</button>
        </div>}
      </section>

      <section aria-labelledby="saved-notes-heading">
        <h2 id="saved-notes-heading">Notas salvas</h2>
        <ul className="saved-notes">
          {notes.length === 0 ? <li>Nenhuma nota salva.</li> : notes.map((saved) => <li key={saved.id}>
            <button type="button" onClick={() => void onOpenNote(saved.id)}>{saved.preview || "Nota sem texto"}</button>
            <button type="button" className="danger" onClick={() => void onProposeDeletion(saved.id)} disabled={busy || deleteProposal !== null}>Excluir</button>
          </li>)}
        </ul>
        {openedNote && <pre className="note-content">{openedNote}</pre>}
        {deleteProposal && <div className="proposal" role="status"><p>{deleteProposal.summary}</p><button type="button" className="danger" onClick={() => void onConfirmDeletion()} disabled={busy}>Confirmar exclusão</button></div>}
      </section>

      <section aria-labelledby="agenda-heading">
        <h2 id="agenda-heading">Agenda local</h2>
        <label htmlFor="agenda-date">Data</label>
        <input id="agenda-date" type="date" value={agendaDate} onChange={(event) => { setAgendaDate(event.target.value); setTaskDueDate(event.target.value); }} />
        {!agendaDate ? <p>Escolha uma data para visualizar os prazos e preencher o prazo de uma nova tarefa.</p> : <ul className="saved-notes">
          {tasks.filter((task) => task.due_date === agendaDate).length === 0 ? <li>Nenhuma tarefa com prazo nesta data.</li> : tasks.filter((task) => task.due_date === agendaDate).map((task) => <li key={task.id}><span className={task.status === "completed" ? "completed" : ""}>{task.title}</span><small>{task.status === "open" ? "Aberta" : "Concluída"}</small></li>)}
        </ul>}
      </section>

      <section aria-labelledby="tasks-heading">
        <h2 id="tasks-heading">Tarefas locais</h2>
        <form onSubmit={onProposeTask}>
          <label htmlFor="task">Nova tarefa</label>
          <input id="task" value={taskTitle} onChange={(event) => setTaskTitle(event.target.value)} maxLength={500} />
          <label htmlFor="task-due">Prazo opcional</label>
          <input id="task-due" type="date" value={taskDueDate} onChange={(event) => setTaskDueDate(event.target.value)} />
          <button type="submit" disabled={busy || !taskTitle.trim() || taskProposal !== null}>Preparar tarefa</button>
        </form>
        <div className="task-filter"><label htmlFor="task-filter">Exibir</label><select id="task-filter" value={taskFilter} onChange={(event) => setTaskFilter(event.target.value as "all" | "open" | "completed")}><option value="all">Todas</option><option value="open">Abertas</option><option value="completed">Concluídas</option></select></div>
        <ul className="saved-notes">
          {tasks.filter((task) => taskFilter === "all" || task.status === taskFilter).length === 0 ? <li>Nenhuma tarefa neste filtro.</li> : tasks.filter((task) => taskFilter === "all" || task.status === taskFilter).map((task) => <li key={task.id}>
            <span className={task.status === "completed" ? "completed" : ""}>{task.title}{task.due_date ? ` — prazo: ${task.due_date}` : ""}</span>
            {task.status === "open" && <button type="button" onClick={() => void onCompleteTask(task.id)} disabled={busy || taskProposal !== null}>Concluir</button>}
            <button type="button" onClick={() => void onEditTask(task)} disabled={busy || taskProposal !== null}>Editar</button><button type="button" className="danger" onClick={() => void onDeleteTask(task.id)} disabled={busy || taskProposal !== null}>Excluir</button>
          </li>)}
        </ul>
        {taskProposal && <div className="proposal" role="status"><p>{taskProposal.summary}</p><button type="button" onClick={() => void onConfirmTask()} disabled={busy}>Confirmar</button></div>}
      </section>
    </main>
  );
}
