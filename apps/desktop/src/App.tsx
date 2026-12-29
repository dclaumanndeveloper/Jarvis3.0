import { FormEvent, useEffect, useRef, useState } from "react";
import { Schedules } from "./Schedules";
import { Agenda } from "./Agenda";
import { ExternalCalendars } from "./ExternalCalendars";
import { Vision } from "./Vision";
import { Research } from "./Research";
import { BrowserFormsPanel } from "./BrowserForms";
import { PageMonitors } from "./PageMonitors";
import { ConversationCommandReview } from "./ConversationCommandReview";
import { WindowControls } from "./WindowControls";
import { VoiceModal } from "./VoiceModal";
import { CommandPalette } from "./CommandPalette";
import { AssistantOrb, type StageBubble, type StageCard } from "./AssistantOrb";
import { clip, highlightOf, sourceLabel } from "./stageHighlight";
import type { AgentTurn, ConversationCommand, NoteReceipt } from "./core";
import { TaskProgress } from "./TaskProgress";
import { ProjectNotebook } from "./ProjectNotebook";
import { LocalAISettings } from "./LocalAISettings";
import { AIProviders, ProviderChat } from "./AIProviders";
import { VoiceSettings } from "./VoiceSettings";
import { MicCalibrationPanel } from "./MicCalibrationPanel";
import { WakeListener, type WakeState } from "./WakeListener";
import { GlobalPushToTalk } from "./GlobalPushToTalk";
import { ProfileUnlock, Profiles } from "./Profiles";
import { LegacyImport } from "./LegacyImport";
import { Developer } from "./Developer";
import { Plugins } from "./Plugins";
import { Earth } from "./Earth";
import { Meetings } from "./Meetings";
import { ProductivityHub } from "./ProductivityHub";
import { Telegram } from "./Telegram";
import { MemoryMaintenance } from "./MemoryMaintenance";
import { MemoryGraphPanel } from "./MemoryGraph";
import { KnowledgeGraphPanel } from "./KnowledgeGraph";
import { TimerCountdown } from "./TimerCountdownPanel";
import { SemanticMemory } from "./SemanticMemory";
import { Workouts } from "./Workouts";
import { AppleHealth } from "./AppleHealth";
import { LocalMCP } from "./LocalMCP";
import { ExecutionPlans } from "./ExecutionPlans";
import { UsageInsights } from "./UsageInsights";
import { SelfReport } from "./SelfReport";
import { ExecutionHistory } from "./ExecutionHistory";
import { Observability } from "./Observability";
import { Autonomy, AutonomyStop } from "./Autonomy";
import { AlwaysOnPanel } from "./AlwaysOnPanel";
import { TelegramChannelPanel } from "./TelegramChannelPanel";
import { ConnectorLivePanel } from "./ConnectorLivePanel";
import { AgentModePanel } from "./AgentModePanel";
import { lightModeEnabled, pollIntervalMs, setLightMode } from "./lightMode";
import { DraftOrigin, draftOrigin } from "./autonomyView";
import { OpenInWindow, panelView } from "./PanelWindows";
import { emit } from "@tauri-apps/api/event";
import { ORB_EVENT, type OrbSnapshot } from "./orbWindow";
import { ModelInstaller } from "./ModelInstaller";
import { AppUpdatePanel } from "./AppUpdate";
import { IdentityPanel } from "./Identity";
import { UserProfilePanel } from "./UserProfilePanel";
import { GGUFModelsPanel } from "./GGUFModels";
import { LlamaServerPanel } from "./LlamaServer";
import { ScreenTimePanel } from "./ScreenTime";
import { ReviewedAgentsPanel } from "./ReviewedAgentsPanel";
import { ProactivePanel } from "./ProactivePanel";
import { LearningProposalsPanel } from "./LearningProposalsPanel";
import { PdfReaderPanel } from "./PdfReaderPanel";
import { DocumentsPanel } from "./DocumentsPanel";
import { ConnectorsPanel } from "./ConnectorsPanel";
import { GmailDraftPanel } from "./GmailDraft";
import { VoiceDictation } from "./VoiceDictationPanel";
import { appendDictationDraft } from "./voiceDictation";
import { selectRemindersToSpeak, type ReminderCandidate } from "./voiceReminders";
import { invoke } from "@tauri-apps/api/core";
import { isPermissionGranted, requestPermission, sendNotification } from "@tauri-apps/plugin-notification";
import { AlertItem, AuditEntry, Capability, ContextProposal, ConversationMessage, FeedbackEntry, MemoryEntry, MemoryExclusionProposal, NoteListItem, NoteProposal, Productivity, Project, RoutineItem, SessionSummaryResult, TaskItem, activateProject, confirmMemoryContext, confirmMemoryExclusion, confirmNote, confirmNoteDeletion, confirmRoutineCreation, confirmRoutineTask, confirmTaskCompletion, confirmTaskCreation, confirmTaskDeletion, confirmTaskUpdate, createBackup, createProject, discardMemoryContext, getAuditLog, getConversationHistory, getCoreHealth, getLocalAlerts, getMemorySettings, getProductivity, getResponseFeedback, getSpeechStatus, getVoiceStatus, listMemory, listNotes, listProjects, listRoutines, listTasks, previewBackup, proposeMemoryContext, proposeMemoryExclusion, proposeNote, proposeNoteDeletion, proposeRoutine, proposeRoutineTask, proposeTask, proposeTaskCompletion, proposeTaskDeletion, proposeTaskUpdate, readNote, recordResponseFeedback, restoreBackup, searchLocal, searchMemory, setMemoryRetention, speakText, submitTurn, summarizeSession, transcribeVoice } from "./core";

const stateLabel: Record<Capability["state"], string> = {
  ready: "Pronta",
  degraded: "Degradada",
  disabled: "Desativada",
  failed: "Falhou"
};

type View = "overview" | "conversation" | "notes" | "tasks" | "memory" | "system" | "meetings" | "productivity" | "health" | "vision" | "research" | "developer" | "earth";
const VIEWS: readonly View[] = ["overview", "conversation", "notes", "tasks", "memory", "system", "meetings", "productivity", "health", "vision", "research", "developer", "earth"];
const PANEL = typeof window === "undefined" ? null : (panelView(window.location.hash, VIEWS) as View | null);

/** Tells the floating orb window (if open) how the orb moves. Carries no text; failures outside Tauri are ignored. */
function driveFloatingOrb(snapshot: OrbSnapshot): void { void emit(ORB_EVENT, snapshot).catch(() => undefined); }

async function wavFromBlob(blob: Blob): Promise<number[]> {
  const context = new AudioContext({ sampleRate: 16000 });
  try {
  const buffer = await context.decodeAudioData(await blob.arrayBuffer()); const samples = buffer.getChannelData(0); const output = new ArrayBuffer(44 + samples.length * 2); const view = new DataView(output);
  const write = (offset: number, value: string) => [...value].forEach((character, index) => view.setUint8(offset + index, character.charCodeAt(0)));
  write(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); write(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, buffer.sampleRate, true); view.setUint32(28, buffer.sampleRate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, "data"); view.setUint32(40, samples.length * 2, true);
  samples.forEach((sample, index) => view.setInt16(44 + index * 2, Math.max(-1, Math.min(1, sample)) * 0x7fff, true)); return Array.from(new Uint8Array(output));
  } finally { await context.close(); }
}

export function App() {
  const [activeView, setActiveView] = useState<View>(PANEL ?? "conversation");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [providerBusy, setProviderBusy] = useState(false);
  const [researchArea, setResearchArea] = useState<"sources" | "monitors">("sources");
  const [command, setCommand] = useState<(ConversationCommand & { origin_epoch: number; expires_at: number }) | null>(null);
  const [agentTurn, setAgentTurn] = useState<AgentTurn | null>(null);
  const [commandZone, setCommandZone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const conversationEpoch = useRef(0);
  const submitting = useRef(false);
  const [taskFocusId, setTaskFocusId] = useState("");
  const [meetingFocusId, setMeetingFocusId] = useState("");
  const [plansOpen, setPlansOpen] = useState(false);
  const [agendaOpen, setAgendaOpen] = useState(false);
  const [calendarsOpen, setCalendarsOpen] = useState(false);
  const [semanticOpen, setSemanticOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState("");
  const [switchingProject, setSwitchingProject] = useState(false);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [text, setText] = useState("");
  // docs/AUTONOMY.md: a draft copied from outside never runs on its own.
  const [textOrigin, setTextOrigin] = useState<DraftOrigin>("user");
  const [notice, setNotice] = useState("Conectando ao core local…");
  const [busy, setBusy] = useState(false);
  const [commandWorking, setCommandWorking] = useState(false);
  const [orbAlert, setOrbAlert] = useState(0);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [feedbackByMessage, setFeedbackByMessage] = useState<Record<string, FeedbackEntry>>({});
  const [downReasonDraft, setDownReasonDraft] = useState<Record<string, string>>({});
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [sessionSummary, setSessionSummary] = useState<SessionSummaryResult | null>(null);
  const [summaryBusy, setSummaryBusy] = useState(false);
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
  const [voiceRemindersEnabled, setVoiceRemindersEnabled] = useState(() => localStorage.getItem("jarvis.voice_reminders") === "true");
  const reminderBaseline = useRef<Set<string> | null>(null);
  const spokenReminders = useRef<Set<string>>(new Set());
  const [lightMode, setLightModeState] = useState(() => lightModeEnabled());
  const [voiceEnabled, setVoiceEnabled] = useState(() => lightModeEnabled() ? localStorage.getItem("jarvis.voice") === "true" : localStorage.getItem("jarvis.voice") !== "false");
  const [recording, setRecording] = useState(false);
  const [wakeBusy, setWakeBusy] = useState(false);
  const wakeBusyRef = useRef(false);
  wakeBusyRef.current = wakeBusy;
  const [wakeState, setWakeState] = useState<WakeState>({ phase: "off", level: null, notice: "", halted: false });
  const [wakeRestart, setWakeRestart] = useState(0);
  const [historyOpen, setHistoryOpen] = useState(() => { try { return localStorage.getItem("jarvis.history") === "open"; } catch { return false; } });
  const [voiceModalOpen, setVoiceModalOpen] = useState(false);
  const talkKey = useRef({ start: () => {}, stop: () => {} });
  const [voiceDetail, setVoiceDetail] = useState("Verificando worker local…");
  const [speechDetail, setSpeechDetail] = useState("Verificando fala local…");
  const [speaking, setSpeaking] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const recordingIntent = useRef(0);

  async function refreshNotes() {
    setNotes(await listNotes());
  }
  async function refreshTasks() { setTasks(await listTasks()); }

  useEffect(() => {
    let stopped = false;
    let pending = false;
    const timer = setInterval(async () => {
      if (pending || switchingProject || !activeProjectId) return;
      pending = true;
      try {
        const [items, summary, currentAlerts, audit] = await Promise.all([listTasks(), getProductivity(), getLocalAlerts(), getAuditLog()]);
        if (!stopped) { setTasks(items); setProductivity(summary); setAlerts(currentAlerts); setAuditEntries(audit); }
        if (voiceRemindersEnabled && !stopped) {
          try {
            const hub = await invoke<{ items: ReminderCandidate[] }>("productivity_hub", { action: "read" });
            if (!stopped) {
              const selection = selectRemindersToSpeak(hub.items ?? [], reminderBaseline.current, spokenReminders.current);
              reminderBaseline.current = selection.nextBaseline;
              spokenReminders.current = selection.nextSpoken;
              if (selection.toSpeak.length > 0) {
                void speakText(selection.toSpeak[0].speech).catch(() => { /* Keep silent on Piper failure without looping. */ });
              }
            }
          } catch { /* Voice reminder polling stays non-fatal. */ }
        }
      } catch { /* Explicit refresh reports connectivity; background polling preserves the current screen. */ }
      finally { pending = false; }
    }, pollIntervalMs(lightMode, 5000));
    return () => { stopped = true; clearInterval(timer); };
  }, [activeProjectId, switchingProject, voiceRemindersEnabled, lightMode]);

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
      const projectState = await listProjects();
      setProjects(projectState.projects);
      setActiveProjectId(projectState.active_id);
      setNotice("Core local conectado.");
    } catch (error) {
      setNotice(`Falha ao carregar o core local: ${String(error)}`);
    }
  }
  async function onActivateProject(projectId: string) {
    if (switchingProject) return;
    if (projectId === "__create") {
      const name = window.prompt("Nome do novo projeto");
      if (!name?.trim()) return;
      try { const project = await createProject(name.trim()); setProjects((current) => [...current, project]); setNotice(`Projeto “${project.name}” criado. Selecione-o quando desejar trabalhar nele.`); }
      catch { setNotice("Não foi possível criar o projeto."); }
      return;
    }
    if (projectId === activeProjectId) return;
    conversationEpoch.current++;
    setSwitchingProject(true);
    try {
      const project = await activateProject(projectId);
      setConfirmedContextId(null);
      setContextProposal(null);
      setSelectedMemory(new Set());
      setMemoryEntries(null);
      setManagedMemory([]);
      setFeedbackByMessage({});
      setDownReasonDraft({});
      setActiveProjectId(project.id);
      setCommand(null);
      setText(""); setTextOrigin("user");
      setTaskFocusId(""); setMeetingFocusId("");
      setPlansOpen(false);
      setAgendaOpen(false);
      setCalendarsOpen(false);
      setSemanticOpen(false);
      reminderBaseline.current = null;
      spokenReminders.current = new Set();
      setNotice(`Projeto “${project.name}” selecionado. Carregando dados isolados…`);
      await refresh();
    } catch { setNotice("Não foi possível trocar de projeto. Seus dados atuais permanecem preservados."); }
    finally { setSwitchingProject(false); }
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
  async function onRestoreBackup() { if (!backupPreview) return; try { const value=await restoreBackup(backupPath.trim()); setBackupPreview(null); conversationEpoch.current++; setCommand(null); setConfirmedContextId(null); setNotice(`Restauração concluída. Backup de segurança: ${value.safety_backup}`); await refresh(); } catch { setNotice("A restauração falhou; seus dados atuais não foram confirmados como alterados."); } }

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
    if (activeView !== "conversation" || !activeProjectId) return;
    let active = true;
    getResponseFeedback()
      .then((snap) => {
        if (!active) return;
        setFeedbackByMessage(snap.by_message ?? {});
        setDownReasonDraft(
          Object.fromEntries(
            Object.entries(snap.by_message ?? {}).map(([id, item]) => [id, item.reason ?? ""]),
          ),
        );
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [activeView, activeProjectId]);

  async function onFeedback(messageId: string, verdict: "up" | "down", reason = "") {
    if (feedbackBusy) return;
    setFeedbackBusy(true);
    try {
      const snap = await recordResponseFeedback(messageId, verdict, reason);
      setFeedbackByMessage(snap.by_message ?? {});
      if (verdict === "down") {
        setDownReasonDraft((current) => ({ ...current, [messageId]: snap.by_message?.[messageId]?.reason ?? reason }));
      }
    } catch (failure) {
      setNotice(`Não foi possível registrar feedback: ${String(failure)}`);
    } finally {
      setFeedbackBusy(false);
    }
  }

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
  async function onVoiceReminders(enabled: boolean) {
    if (enabled) {
      const status = await getSpeechStatus();
      if (!status.ready) { setNotice(`Fala local indisponível: ${status.detail}`); return; }
      reminderBaseline.current = null;
      spokenReminders.current = new Set();
    } else {
      reminderBaseline.current = null;
    }
    localStorage.setItem("jarvis.voice_reminders", String(enabled)); setVoiceRemindersEnabled(enabled);
  }
  async function onVoiceEnabled(enabled: boolean) {
    if (enabled) {
      try { const stream = await navigator.mediaDevices.getUserMedia({ audio: true }); stream.getTracks().forEach((track) => track.stop()); }
      catch { setNotice("Microfone não foi autorizado ou não está disponível."); return; }
    }
    localStorage.setItem("jarvis.voice", String(enabled)); setVoiceEnabled(enabled);
  }
  async function startRecording() {
    if (!voiceEnabled || recording) return;
    const intent = ++recordingIntent.current;
    setRecording(true);
    // The always-on listener owns the microphone; `recording` makes it let go (it is disabled while recording), so wait for that.
    for (let waited = 0; wakeBusyRef.current && waited < 1500; waited += 50) {
      await new Promise(resolve => setTimeout(resolve, 50));
      if (intent !== recordingIntent.current) return;
    }
    if (wakeBusyRef.current) { setRecording(false); setNotice("O microfone ainda está em uso pela escuta. Tente de novo."); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (intent !== recordingIntent.current) { stream.getTracks().forEach(track => track.stop()); return; }
      const chunks: Blob[] = []; const value = new MediaRecorder(stream);
      value.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
      value.onstop = async () => { stream.getTracks().forEach((track) => track.stop()); setRecording(false); try { setNotice("Transcrevendo localmente…"); const transcription = await transcribeVoice(await wavFromBlob(new Blob(chunks, { type: value.mimeType }))); if (transcription) { setText(transcription); setTextOrigin("user"); } setNotice(transcription ? "Transcrição pronta. Revise e envie quando desejar." : "VAD não detectou fala. O rascunho foi preservado; tente novamente ou desative o VAD em Sistema → Voz."); } catch (error) { setNotice(`Não foi possível transcrever: ${String(error)}`); } };
      value.start(); recorder.current = value; setRecording(true);
    } catch { if (intent === recordingIntent.current) { setRecording(false); setNotice("Não foi possível iniciar o microfone."); } }
  }
  function stopRecording() { if (recorder.current) { recorder.current.stop(); recorder.current = null; } else { recordingIntent.current++; setRecording(false); } }
  talkKey.current = { start: () => void startRecording(), stop: stopRecording };
  // Space is hold-to-talk on the conversation screen when nothing that uses the key has focus. It is the same recording
  // flow as the "Segure para falar" button: the transcription goes to review, nothing is sent by the key itself.
  useEffect(() => {
    if (activeView !== "conversation" || PANEL || voiceModalOpen) return;
    let held = false;
    const usesSpace = (target: EventTarget | null) => target instanceof HTMLElement && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT", "BUTTON", "SUMMARY", "A"].includes(target.tagName));
    const down = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.repeat || held || usesSpace(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
      event.preventDefault(); held = true; talkKey.current.start();
    };
    const up = (event: KeyboardEvent) => { if (event.code !== "Space" || !held) return; event.preventDefault(); held = false; talkKey.current.stop(); };
    window.addEventListener("keydown", down); window.addEventListener("keyup", up);
    return () => { window.removeEventListener("keydown", down); window.removeEventListener("keyup", up); if (held) talkKey.current.stop(); };
  }, [activeView, voiceModalOpen]);
  async function onSpeak(textToSpeak: string, voice?: string) { if (speaking) return; setSpeaking(true); try { await speakText(textToSpeak, voice); } catch { setNotice("Não foi possível reproduzir a fala local. Verifique o Piper."); } finally { setSpeaking(false); } }
  async function onSessionSummary() {
    if (summaryBusy) return;
    setSummaryBusy(true);
    try {
      setSessionSummary(await summarizeSession());
    } catch {
      setNotice("Não foi possível resumir a sessão longa.");
    } finally {
      setSummaryBusy(false);
    }
  }
  async function onTestNotification() { if (notificationsEnabled) sendNotification({ title: "Jarvis 3", body: "Notificações locais estão ativas." }); }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    await submitRequest(text.trim(), textOrigin, true);
  }
  async function submitRequest(request: string, origin: DraftOrigin, clearDraft: boolean, speakReply = false) {
    if (!request) return;
    if (!activeProjectId || busy || switchingProject || command || submitting.current) {
      if (!clearDraft) {
        setText(current => (current ? `${current}\n${request}` : request).slice(0, 10_000));
        setNotice("Não foi possível enviar a fala agora; ela foi preservada no rascunho para revisão.");
      }
      return;
    }
    const epoch = conversationEpoch.current;
    submitting.current = true;
    setBusy(true);
    try {
      const turn = await submitTurn(request, clearDraft ? confirmedContextId ?? undefined : undefined, activeProjectId, commandZone, origin);
      if (epoch !== conversationEpoch.current) return;
      setMessages((current) => [...current, {
        id: `${turn.id}-user`, turn_id: turn.id, role: "user", content: request, kind: "deterministic"
      }, turn.response]);
      // A request spoken to the always-on listener is answered aloud with the local Piper voice (never a typed one).
      if (speakReply && turn.response.content) void onSpeak(clip(turn.response.content, 400));
      if (clearDraft) { setText(""); setTextOrigin("user"); }
      if (clearDraft && turn.context_consumed !== false) setConfirmedContextId(null);
      setCommand(turn.command ? { ...turn.command, origin_epoch: epoch, expires_at: Date.now() + turn.command.expires_in * 1000 } : null);
      setAgentTurn(turn.routing === "agent" ? (turn.agent ?? { reply: turn.response.content }) : null);
      if (turn.autonomy?.auto) {
        // The core already ran it under the autonomy policy; show the result and refresh the panels.
        const receipt = turn.autonomy.receipt;
        await onCommandFinished(receipt ? { ...receipt, message: `Feito sozinho (nível ${turn.autonomy.level}): ${receipt.message}` } : null, epoch);
        if (!receipt) setNotice(turn.autonomy.receipt_error ?? "Resultado indisponível; confira os dados e a auditoria antes de repetir.");
        return;
      }
      setNotice(turn.command ? (turn.autonomy && !turn.autonomy.auto && turn.autonomy.reason !== "level_3" ? `${turn.autonomy.message} Revise o cartão.` : "Comando local preparado; revise o cartão. Nenhuma ação executada.") : turn.routing === "agent" ? (turn.agent?.fallback_notice || "Modo agente: veja os passos abaixo.") : turn.routing ? "Consulta/esclarecimento local; nenhuma alteração executada. Contexto selecionado não foi usado." : `Turno ${turn.id.slice(0, 8)} respondido; sem ações automáticas.`);
    } catch {
      if (epoch === conversationEpoch.current) {
        if (!clearDraft) setText(current => (current ? `${current}\n${request}` : request).slice(0, 10_000));
        setNotice("Não foi possível enviar o turno ao core local. Confira o histórico antes de repetir.");
        setOrbAlert(current => current + 1);
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  async function onCommandFinished(receipt: NoteReceipt | null, epoch: number) {
    if (epoch !== conversationEpoch.current) return;
    setCommand(null);
    setNotice(receipt ? receipt.message + (receipt.history_recorded === false ? " O histórico não pôde ser atualizado; confira dados e auditoria." : "") : "Revisão fechada; confira os dados/auditoria antes de repetir se a confirmação foi interrompida.");
    try {
      const [history, nextNotes, nextTasks, activity] = await Promise.all([getConversationHistory(), listNotes(), listTasks(), getAuditLog()]);
      if (epoch !== conversationEpoch.current) return;
      setMessages(history); setNotes(nextNotes); setTasks(nextTasks); setAuditEntries(activity);
    } catch { if (epoch === conversationEpoch.current) setNotice("Resultado recebido ou revisão fechada, mas a atualização dos painéis falhou. Confira o estado antes de repetir."); }
  }

  const lastReply = [...messages].reverse().find((message) => message.role === "assistant");
  const lastAsk = [...messages].reverse().find((message) => message.role === "user");
  const replyFigure = lastReply ? highlightOf(lastReply.content) : null;
  const stageBubble: StageBubble | null = lastAsk ? { text: clip(lastAsk.content, 140), source: lastReply ? sourceLabel(lastReply.kind) : undefined } : null;
  const stageCards: StageCard[] = [
    ...(command ? [{ id: "pending", title: "Aguardando você", body: "Há um comando para confirmar logo abaixo. Nada é executado sem o seu clique.", tone: "light" as const }] : []),
    ...(lastReply ? [{ id: "reply", title: "Resposta", value: replyFigure?.value, body: clip(replyFigure ? replyFigure.rest : lastReply.content, 160), tone: "dark" as const }] : []),
    ...(productivity && (productivity.open > 0 || productivity.overdue > 0) ? [{ id: "tasks", title: "Tarefas abertas", value: String(productivity.open), body: `${productivity.due_today} para hoje${productivity.overdue ? ` · ${productivity.overdue} atrasadas` : ""}`, tone: "dark" as const }] : []),
  ];
  useEffect(() => {
    if (PANEL) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") { event.preventDefault(); setPaletteOpen(open => !open); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const navigation: { id: View; label: string; hint: string }[] = [
    { id: "overview", label: "Visão geral", hint: "Hoje" },
    { id: "conversation", label: "Conversa", hint: "Falar com Jarvis" },
    { id: "notes", label: "Notas", hint: "Registrar e consultar" },
    { id: "tasks", label: "Tarefas", hint: "Planejar e concluir" },
    { id: "memory", label: "Memória", hint: "Contexto sob controle" },
    { id: "meetings", label: "Reuniões", hint: "Transcrições e atas" },
    { id: "productivity", label: "Produtividade", hint: "Foco e caixa de entrada" },
    { id: "health", label: "Saúde", hint: "Treinos e Apple Saúde" },
    { id: "vision", label: "Visão", hint: "Imagem revisada, análise local" },
    { id: "research", label: "Pesquisa", hint: "Web e fontes revisadas" },
    { id: "developer", label: "Desenvolvedor", hint: "Cópia Git isolada" },
    { id: "earth", label: "Olho de Deus", hint: "Dados públicos, sob revisão" },
    { id: "system", label: "Sistema", hint: "Backup e privacidade" }
  ];

  return (
    <main className={PANEL ? "app-shell panel-mode" : `app-shell navigation-closed ${activeView === "conversation" ? "assistant-view" : ""}${activeView === "conversation" && (historyOpen || command) ? " history-open" : ""}`}>
      {!PANEL && <WindowControls />}
      {!PANEL && <TimerCountdown />}
      {!PANEL && activeView === "conversation" && <button className="quiet-button voice-gear" type="button" aria-haspopup="dialog" aria-label="Voz do Jarvis" onClick={() => setVoiceModalOpen(true)}>⚙ Voz</button>}
      {voiceModalOpen && <VoiceModal speaking={speaking} onSpeak={onSpeak} onClose={() => setVoiceModalOpen(false)} onOpenSettings={() => { setVoiceModalOpen(false); setActiveView("system"); }} />}
      {!PANEL && activeView === "conversation" && <button className="quiet-button history-toggle" type="button" aria-expanded={historyOpen || !!command} aria-label={historyOpen ? "Fechar histórico" : "Abrir histórico"} onClick={() => setHistoryOpen(open => { try { localStorage.setItem("jarvis.history", open ? "closed" : "open"); } catch { /* ignore */ } return !open; })}>Histórico</button>}
      {!PANEL && <button className="quiet-button palette-toggle" type="button" aria-haspopup="dialog" aria-label="Ir para uma tela" title="Ir para… (Ctrl+K)" onClick={() => setPaletteOpen(true)}>Ir para…</button>}
      {paletteOpen && <CommandPalette items={navigation} disabled={providerBusy} onSelect={id => setActiveView(id as View)} onClose={() => setPaletteOpen(false)} />}
      <div className="workspace">
        <header className="topbar"><div><p className="eyebrow">PROJETO ATUAL · {projects.find((project) => project.id === activeProjectId)?.name ?? "CARREGANDO"}</p><h1>{navigation.find((item) => item.id === activeView)?.label}</h1></div><div className="topbar-actions">{!PANEL && <label className="toggle"><input type="checkbox" checked={lightMode} onChange={event => { const on = event.target.checked; setLightMode(on); setLightModeState(on); if (on) { localStorage.setItem("jarvis.voice", "false"); setVoiceEnabled(false); } }} /> Modo leve</label>}{!PANEL && <AutonomyStop />}<select aria-label="Projeto ativo" value={activeProjectId} onChange={(event) => void onActivateProject(event.target.value)} disabled={switchingProject || providerBusy || busy || projects.length === 0}>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}<option value="__create">+ Criar projeto…</option></select><button type="button" className="quiet-button" disabled={providerBusy} onClick={() => void refresh()}>↻ Atualizar</button></div></header>
        <p className="notice" role="status">{notice}</p>
        {!PANEL && <ProfileUnlock />}
        {!PANEL && <OpenInWindow view={activeView} />}
      {activeView === "tasks" && <Schedules key={activeProjectId} />}
      {activeView === "vision" && activeProjectId && <Vision key={activeProjectId} projectId={activeProjectId} />}
      {activeView === "research" && activeProjectId && <><div className="row-actions research-areas" role="group" aria-label="Área de pesquisa"><button className={researchArea === "sources" ? "" : "secondary"} aria-pressed={researchArea === "sources"} onClick={() => setResearchArea("sources")}>Pesquisa e síntese</button><button className={researchArea === "monitors" ? "" : "secondary"} aria-pressed={researchArea === "monitors"} onClick={() => setResearchArea("monitors")}>Monitorar páginas</button></div>{researchArea === "sources" ? <Research key={activeProjectId} projectId={activeProjectId} /> : <PageMonitors key={activeProjectId} projectId={activeProjectId} />}</>}
      {activeView === "research" && activeProjectId && <details><summary>Navegador passo a passo — entrar e preencher formulários, cada passo revisado</summary><BrowserFormsPanel key={`browser-${activeProjectId}`} /></details>}
      {activeView === "tasks" && <details open={agendaOpen} onToggle={event => setAgendaOpen(event.currentTarget.open)}><summary>Agenda — compromissos, horários e lembretes</summary>{agendaOpen && <Agenda key={activeProjectId} transcript={text} />}</details>}
      {activeView === "tasks" && activeProjectId && <details open={calendarsOpen} onToggle={event => setCalendarsOpen(event.currentTarget.open)}><summary>Calendários externos — Google Calendar e Outlook</summary>{calendarsOpen && <ExternalCalendars key={activeProjectId} projectId={activeProjectId} />}</details>}
      {activeView === "tasks" && <details open={plansOpen} onToggle={event => setPlansOpen(event.currentTarget.open)}><summary>Planos de execução MCP — revisar e acompanhar etapas</summary>{plansOpen && <ExecutionPlans key={activeProjectId} />}</details>}
      {activeView === "tasks" && activeProjectId && <details><summary>Agentes revisados de vários passos — plano visível, teto e confirmação por passo</summary><ReviewedAgentsPanel key={`agents-${activeProjectId}`} /></details>}
      {activeView === "tasks" && <TaskProgress key={`progress-${activeProjectId}-${taskFocusId}`} tasks={tasks} onChanged={refresh} initialTaskId={taskFocusId} onOpenMeeting={id => { setMeetingFocusId(id); setActiveView("meetings"); }} />}
      {activeView === "overview" && activeProjectId && <ProjectNotebook key={activeProjectId} tasks={tasks} />}
      {activeView === "system" && <LocalAISettings key={`ai-${activeProjectId}`} onSaved={refresh} />}
      {activeView === "system" && activeProjectId && <AIProviders key={`providers-${activeProjectId}`} projectId={activeProjectId} onBusyChange={setProviderBusy} />}
      {activeView === "developer" && activeProjectId && <Developer key={activeProjectId} />}
      {activeView === "earth" && <Earth />}
      {activeView === "system" && <Autonomy />}
      {activeView === "system" && activeProjectId && <AlwaysOnPanel projectId={activeProjectId} />}
      {activeView === "system" && activeProjectId && <AgentModePanel projectId={activeProjectId} />}
      {activeView === "system" && <Profiles />}
      {activeView === "system" && <details><summary>Identidade do Jarvis — nome, tom, valores e limites</summary><IdentityPanel /></details>}
      {activeView === "system" && activeProjectId && <details><summary>Perfil do usuário — preferências de trabalho ligadas à Identidade</summary><UserProfilePanel key={`user-profile-${activeProjectId}`} /></details>}
      {activeView === "system" && activeProjectId && <details><summary>Importar do Jarvis 2.0 — fatos, projetos, reuniões, agenda e treinos, com revisão</summary><LegacyImport key={`legacy-${activeProjectId}`} /></details>}
      {activeView === "system" && <details><summary>Instalador de modelos — todos os modelos e como instalar cada um</summary><ModelInstaller /></details>}
      {activeView === "system" && <details><summary>Atualização do aplicativo — instalador assinado, com revisão</summary><AppUpdatePanel /></details>}
      {activeView === "system" && <details><summary>Modelos GGUF locais — importar e apagar arquivos .gguf</summary><GGUFModelsPanel /></details>}
      {activeView === "system" && <details><summary>Servidor llama.cpp local — iniciar e parar o llama-server</summary><LlamaServerPanel /></details>}
      {activeView === "system" && <details><summary>Tempo de tela — programas em foco por dia</summary><ScreenTimePanel /></details>}
      {activeView === "system" && <details><summary>Plugins — código de terceiros aprovado por arquivo</summary><Plugins /></details>}
      {activeView === "system" && <details><summary>Aprendizado proposto e seleção revisada de plugins</summary><LearningProposalsPanel key={`learning-${activeProjectId}`} /></details>}
      {activeView === "system" && <VoiceSettings key={`voice-${activeProjectId}`} onSaved={refresh} />}
      {activeView === "system" && <details><summary>Calibração do microfone — medir ruído e nível da voz</summary><MicCalibrationPanel /></details>}
      {activeView === "system" && <LocalMCP key={`mcp-${activeProjectId}`} />}
      {activeView === "meetings" && <Meetings key={`${activeProjectId}-${meetingFocusId}`} projectId={activeProjectId} initialMeetingId={meetingFocusId} onOpenTask={id => { setTaskFocusId(id); setActiveView("tasks"); }} />}
      {activeView === "productivity" && <ProductivityHub key={activeProjectId} onOpenTask={id => { setTaskFocusId(id); setActiveView("tasks"); }} />}
      {activeView === "productivity" && activeProjectId && <details><summary>Telegram — envio revisado do resumo local</summary><Telegram key={`telegram-${activeProjectId}`} projectId={activeProjectId} onUseText={value => { setText(value.slice(0, 10_000)); setTextOrigin(draftOrigin(textOrigin, value, true)); setActiveView("conversation"); }} /></details>}
      {activeView === "productivity" && activeProjectId && <TelegramChannelPanel projectId={activeProjectId} />}
      {activeView === "memory" && <MemoryMaintenance key={activeProjectId} onChanged={async () => { setMemoryEntries(null); setSelectedMemory(new Set()); setContextProposal(null); await refreshManagedMemory(); }} />}
      {activeView === "memory" && <details><summary>Mapa de relações — itens que falam das mesmas coisas</summary><MemoryGraphPanel key={`graph-${activeProjectId}`} /></details>}
      {activeView === "memory" && <details><summary>Grafo de conhecimento — fatos das suas notas, cada um revisado</summary><KnowledgeGraphPanel key={`knowledge-${activeProjectId}`} /></details>}
      {activeView === "memory" && <details><summary>Leitor passivo de PDF — extrair texto local sem executar scripts</summary><PdfReaderPanel /></details>}
      {activeView === "memory" && activeProjectId && <details><summary>Memória de documentos — indexar pastas locais em trechos sob revisão</summary><DocumentsPanel key={`docs-${activeProjectId}`} /></details>}
      {activeView === "memory" && activeProjectId && <details><summary>Conectores pessoais — Gmail, Outlook, Drive, Contatos e Tasks somente leitura</summary><ConnectorsPanel key={`connectors-${activeProjectId}`} /></details>}
      {activeView === "memory" && activeProjectId && <ConnectorLivePanel key={`live-${activeProjectId}`} />}
      {activeView === "memory" && activeProjectId && <GmailDraftPanel key={`gmail-draft-${activeProjectId}`} />}
      {activeView === "memory" && <details open={semanticOpen} onToggle={event => setSemanticOpen(event.currentTarget.open)}><summary>Busca por significado — embeddings locais opcionais</summary>{semanticOpen && <SemanticMemory key={activeProjectId} contextLocked={!!contextProposal || confirmedContextId !== null} onResults={entries => { setMemoryEntries(entries); setSelectedMemory(new Set()); setContextProposal(null); setNotice("Resultados disponíveis na seleção de contexto. Selecione até oito e revise antes de confirmar."); }} />}</details>}
      {activeView === "health" && <div key={activeProjectId}><AppleHealth /><Workouts /></div>}

        {activeView === "overview" && <div className="view-grid overview">
          <section className="hero-panel"><p className="eyebrow">CENTRO DE COMANDO</p><h2>Seu dia, sem ruído.</h2><p>Converse, acompanhe prazos e mantenha seus dados no computador.</p><div className="hero-actions"><button type="button" onClick={() => setActiveView("conversation")}>Abrir conversa</button><button type="button" className="secondary" onClick={() => setActiveView("tasks")}>Ver tarefas</button></div></section>
          <section className="system-pulse"><span className="orb" aria-hidden="true" /><div><small>ESTADO DO ASSISTENTE</small><strong>{notice.includes("conectado") ? "Pronto" : "Verificando"}</strong><p>Processamento e dados locais.</p></div></section>
          {activeProjectId && <UsageInsights key={activeProjectId} />}
          {activeProjectId && <SelfReport key={activeProjectId} />}
          {activeProjectId && <ExecutionHistory key={`history-${activeProjectId}`} />}
          {activeProjectId && <Observability key={`observability-${activeProjectId}`} />}
          {activeProjectId && <ProactivePanel key={`proactive-${activeProjectId}`} onChanged={() => { void refresh(); }} />}
          {productivity && <section className="wide"><h2>Resumo de produtividade</h2><div className="metrics"><span><small>Abertas</small>{productivity.open}</span><span><small>Hoje</small>{productivity.due_today}</span><span><small>Próximos 7 dias</small>{productivity.due_next_7_days}</span><span><small>Concluídas</small>{productivity.completed}</span><span className={productivity.overdue ? "metric-warning" : ""}><small>Vencidas</small>{productivity.overdue}</span></div></section>}
          <section className="wide"><div className="section-heading"><div><h2>Alertas</h2><p>O que pede sua atenção agora.</p></div><button type="button" className="text-button" onClick={() => setActiveView("tasks")}>Abrir tarefas →</button></div><ul className="compact-list">{alerts.filter((alert) => !dismissedAlerts.has(alert.id)).length === 0 ? <li>Nenhum alerta ativo.</li> : alerts.filter((alert) => !dismissedAlerts.has(alert.id)).map((alert) => <li key={alert.id}><div><strong>{alert.title}</strong><small>{alert.kind === "overdue" ? "Vencida" : alert.kind === "today" ? "Prazo hoje" : "Próxima"} · {alert.due_date}</small></div><button type="button" className="secondary small" onClick={() => setDismissedAlerts((current) => new Set([...current, alert.id]))}>Dispensar</button></li>)}</ul></section>
          <section className="wide"><h2>Busca rápida</h2><form className="inline-form" onSubmit={onSearch}><input value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Buscar notas e tarefas" maxLength={200} /><button type="submit">Buscar</button></form>{searchResult && <div className="search-results"><p><strong>Notas</strong> {searchResult.notes.map((item) => item.preview).join(" · ") || "nenhuma"}</p><p><strong>Tarefas</strong> {searchResult.tasks.map((item) => item.title).join(" · ") || "nenhuma"}</p></div>}</section>
        </div>}

{activeView === "conversation" && <><AssistantOrb stillOrb={lightMode} onDrive={PANEL || lightMode ? undefined : driveFloatingOrb} tools={commandWorking ? 1 : 0} effort={providerBusy ? "hard" : "easy"} alertKey={orbAlert} recording={recording} speaking={speaking} busy={busy || providerBusy} wakeActive={wakeBusy} wake={wakeState} cards={stageCards} bubble={stageBubble} voiceEnabled={voiceEnabled} onToggleVoice={() => { if (voiceEnabled && wakeState.halted) setWakeRestart(value => value + 1); else void onVoiceEnabled(!voiceEnabled); }} /><div className="conversation-layout"><section className="conversation-panel">{command && <ConversationCommandReview onWorkingChange={setCommandWorking} key={command.approval.approval_id} command={command} disabled={busy || switchingProject} expiresAt={command.expires_at} onFinished={receipt => onCommandFinished(receipt, command.origin_epoch)} />}{agentTurn && <aside className="proposal"><strong>Modo agente</strong>{agentTurn.fallback_notice && <p role="status">{agentTurn.fallback_notice}</p>}<ol>{(agentTurn.rounds ?? []).map((step, index) => <li key={`${step.tool}-${index}`}>{step.tool || "passo"}{step.pending ? " · pede confirmação" : ""}</li>)}</ol>{(agentTurn.pending ?? []).map(item => <div key={item.id}><p>{item.message || item.tool}</p><button type="button" disabled={busy} onClick={() => void (async () => { try { const result = await invoke<{ message?: string }>("agent_mode", { action: "pending", parameters: { action: "confirm", id: item.id } }); setNotice(result.message || "Ação do agente confirmada."); setAgentTurn(current => current ? { ...current, pending: (current.pending ?? []).filter(pending => pending.id !== item.id) } : current); } catch (error) { setNotice(String(error)); } })()}>Confirmar ação do agente</button><button type="button" className="secondary" disabled={busy} onClick={() => void (async () => { await invoke("agent_mode", { action: "pending", parameters: { action: "dismiss", id: item.id } }); setAgentTurn(current => current ? { ...current, pending: (current.pending ?? []).filter(pending => pending.id !== item.id) } : current); })()}>Dispensar</button></div>)}</aside>}<ProviderChat key={`provider-chat-${activeProjectId}`} projectId={activeProjectId} draft={text} onDraftChange={setText} disabled={busy || switchingProject || !!command} onFinished={refresh} onBusyChange={setProviderBusy}><form className="composer" onSubmit={onSubmit}><textarea disabled={busy || !!command || switchingProject} aria-label="Mensagem para Jarvis" value={text} onChange={(event) => { setText(event.target.value); setTextOrigin(current => draftOrigin(current, event.target.value)); }} placeholder="O que você deseja fazer?" maxLength={10_000} /><details><summary>Fuso horário dos comandos</summary><label className="command-zone">Fuso IANA para datas e horários dos comandos<input value={commandZone} maxLength={100} disabled={busy || !!command || switchingProject} onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }} onChange={event => setCommandZone(event.target.value)} /></label></details><div><button type="submit" disabled={busy || !!command || switchingProject || !activeProjectId || !text.trim()}>{busy ? "Enviando…" : "Enviar mensagem"}</button></div></form></ProviderChat><div className="section-heading"><div><h2>Conversa</h2><p>Revise antes de enviar. As ações seguem a política de autonomia.</p></div><span className="live-chip"><i /> JARVIS</span></div><div className="conversation" aria-live="polite">{messages.length === 0 ? <p>Nenhuma conversa anterior nesta sessão.</p> : messages.map((message) => {
          const fb = feedbackByMessage[message.id];
          return <article key={message.id} className={`message message-${message.role}`}><strong>{message.role === "user" ? "Você" : "Jarvis"}</strong>{message.role === "assistant" && <small>{message.kind === "local_ai_context" ? "IA local · contexto confirmado utilizado" : message.kind === "cloud_ai" ? "IA cloud · envio revisado" : message.kind === "local_ai" ? "IA local" : "Resposta local"}</small>}<p>{message.content}</p>{message.role === "assistant" && <div className="row-actions"><button type="button" className="secondary small" onClick={() => void onSpeak(message.content)} disabled={speaking}>{speaking ? "Reproduzindo…" : "Ouvir"}</button><button type="button" className="secondary small" aria-pressed={fb?.verdict === "up"} disabled={feedbackBusy} onClick={() => void onFeedback(message.id, "up")}>👍 Útil</button><button type="button" className="secondary small" aria-pressed={fb?.verdict === "down"} disabled={feedbackBusy} onClick={() => void onFeedback(message.id, "down", downReasonDraft[message.id] ?? fb?.reason ?? "")}>👎 Não útil</button></div>}{message.role === "assistant" && fb?.verdict === "down" && <div className="inline-form"><input aria-label="Motivo opcional do feedback negativo" maxLength={280} placeholder="Motivo opcional (até 280 caracteres)" value={downReasonDraft[message.id] ?? ""} disabled={feedbackBusy} onChange={(event) => setDownReasonDraft((current) => ({ ...current, [message.id]: event.target.value }))} /><button type="button" className="secondary small" disabled={feedbackBusy} onClick={() => void onFeedback(message.id, "down", downReasonDraft[message.id] ?? "")}>Salvar motivo</button></div>}</article>;
        })}</div><details><summary>Comandos locais por texto ou voz transcrita</summary><p>Ex.: “crie uma tarefa para estudar Rust amanhã”, “anote minha ideia”, “minha agenda”, “lembre-me de beber água em 20 minutos”. Consultas não alteram dados; escritas exigem o cartão de confirmação. Digite “ajuda comandos” para outros formatos. Contexto de memória não é usado por comandos locais.</p></details></section>
          <aside className="context-dock"><details className="context-drawer"><summary>Voz e contexto</summary><p>{voiceDetail}</p><label className="toggle"><input type="checkbox" checked={voiceEnabled} onChange={(event) => void onVoiceEnabled(event.target.checked)} /> Microfone local</label><button type="button" disabled={!voiceEnabled || wakeBusy} onPointerDown={() => void startRecording()} onPointerUp={stopRecording} onPointerLeave={stopRecording}>{recording ? "Gravando… solte" : "Segure para falar"}</button><GlobalPushToTalk available={voiceEnabled} onPress={() => void startRecording()} onRelease={stopRecording} /><WakeListener key={activeProjectId} autoStart={voiceEnabled} restartToken={wakeRestart} onState={setWakeState} disabled={!voiceEnabled || recording || speaking || busy || providerBusy || switchingProject || !!command || !activeProjectId} onBusy={setWakeBusy} onDraft={draft => setText(current => (current ? `${current}\n${draft}` : draft).slice(0, 10_000))} onCommand={spoken => { void submitRequest(spoken, "user", false, true); }} /><details><summary>Ditado de texto local — transcrever e revisar antes de inserir</summary><VoiceDictation targetLabel="a conversa" disabled={busy || !!command || switchingProject} wavFromBlob={wavFromBlob} onInsert={addition => setText(current => appendDictationDraft(current, addition))} /></details><hr /><p>{speechDetail}</p><small>Pedidos falados são respondidos em voz alta; nas demais respostas use “Ouvir”.</small><details><summary>Resumo de sessão longa — preserva histórico</summary><button type="button" className="secondary small" disabled={summaryBusy} onClick={() => void onSessionSummary()}>{summaryBusy ? "Resumindo…" : "Gerar resumo da sessão"}</button>{sessionSummary && <div><small>{sessionSummary.total_messages} msgs · ~{sessionSummary.estimated_tokens} tokens · histórico preservado</small><pre>{sessionSummary.needs_summary ? sessionSummary.summary_text : "Sessão abaixo do limiar de compressão; todas as mensagens cabem diretamente."}</pre></div>}</details>{confirmedContextId && <div className="proposal"><strong>Contexto pronto</strong><p>Será usado somente na próxima mensagem.</p><button type="button" className="secondary small" onClick={() => void onDiscardContext()}>Remover</button></div>}</details></aside></div></>}

        {activeView === "notes" && <div className="split-view"><section><h2>Nova nota</h2><form onSubmit={onProposeNote}><textarea id="note" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Registre algo para consultar depois…" maxLength={10_000} /><button type="submit" disabled={busy || !note.trim() || proposal !== null}>Preparar nota</button></form><details><summary>Ditado de texto local — transcrever e revisar antes de inserir</summary><VoiceDictation targetLabel="a nota" disabled={busy || proposal !== null} wavFromBlob={wavFromBlob} onInsert={addition => setNote(current => appendDictationDraft(current, addition))} /></details>{proposal && <div className="proposal"><p>{proposal.summary}</p><button type="button" onClick={() => void onConfirmNote()} disabled={busy}>Confirmar e salvar</button></div>}</section><section><h2>Notas salvas</h2><ul className="saved-notes">{notes.length === 0 ? <li>Nenhuma nota salva.</li> : notes.map((saved) => <li key={saved.id}><button type="button" onClick={() => void onOpenNote(saved.id)}>{saved.preview || "Nota sem texto"}</button><button type="button" className="danger small" onClick={() => void onProposeDeletion(saved.id)} disabled={busy || deleteProposal !== null}>Excluir</button></li>)}</ul>{openedNote && <pre className="note-content">{openedNote}</pre>}{deleteProposal && <div className="proposal"><p>{deleteProposal.summary}</p><button type="button" className="danger" onClick={() => void onConfirmDeletion()} disabled={busy}>Confirmar exclusão</button></div>}</section></div>}

        {activeView === "tasks" && <div className="view-grid"><section><h2>Nova tarefa</h2><form onSubmit={onProposeTask}><input value={taskTitle} onChange={(event) => setTaskTitle(event.target.value)} placeholder="O que precisa ser feito?" maxLength={500} /><label htmlFor="task-due">Prazo opcional</label><input id="task-due" type="date" value={taskDueDate} onChange={(event) => setTaskDueDate(event.target.value)} /><button type="submit" disabled={busy || !taskTitle.trim() || taskProposal !== null}>Preparar tarefa</button></form>{taskProposal && <div className="proposal"><p>{taskProposal.summary}</p><button type="button" onClick={() => void onConfirmTask()} disabled={busy}>Confirmar</button></div>}</section><section><h2>Agenda</h2><input aria-label="Data da agenda" type="date" value={agendaDate} onChange={(event) => { setAgendaDate(event.target.value); setTaskDueDate(event.target.value); }} />{agendaDate && <ul className="compact-list">{tasks.filter((task) => task.due_date === agendaDate).length === 0 ? <li>Nenhuma tarefa nessa data.</li> : tasks.filter((task) => task.due_date === agendaDate).map((task) => <li key={task.id}><span className={task.status === "completed" ? "completed" : ""}>{task.title}</span><small>{task.status === "open" ? "Aberta" : "Concluída"}</small></li>)}</ul>}</section><section className="wide"><div className="section-heading"><h2>Tarefas</h2><label className="task-filter">Exibir <select value={taskFilter} onChange={(event) => setTaskFilter(event.target.value as "all" | "open" | "completed")}><option value="all">Todas</option><option value="open">Abertas</option><option value="completed">Concluídas</option></select></label></div><ul className="compact-list">{tasks.filter((task) => taskFilter === "all" || task.status === taskFilter).length === 0 ? <li>Nenhuma tarefa neste filtro.</li> : tasks.filter((task) => taskFilter === "all" || task.status === taskFilter).map((task) => <li key={task.id}><div><strong className={task.status === "completed" ? "completed" : ""}>{task.title}</strong><small>{task.due_date ? `Prazo: ${task.due_date}` : "Sem prazo"}</small></div><div className="row-actions">{task.status === "open" && <button type="button" className="small" onClick={() => void onCompleteTask(task.id)} disabled={busy || taskProposal !== null}>Concluir</button>}<button type="button" className="secondary small" onClick={() => void onEditTask(task)} disabled={busy || taskProposal !== null}>Editar</button><button type="button" className="danger small" onClick={() => void onDeleteTask(task.id)} disabled={busy || taskProposal !== null}>Excluir</button></div></li>)}</ul></section><section className="wide"><h2>Rotinas</h2><form className="inline-form" onSubmit={onRoutine}><input value={routineTitle} onChange={(e) => setRoutineTitle(e.target.value)} placeholder="Ex.: Revisar agenda" maxLength={500} /><select value={routineFrequency} onChange={(e) => setRoutineFrequency(e.target.value)}><option value="weekly">Semanal</option><option value="monthly">Mensal</option></select><button type="submit">Preparar rotina</button></form><ul className="compact-list">{routines.map((routine) => <li key={routine.id}><span>{routine.title} · {routine.frequency === "weekly" ? "semanal" : "mensal"}</span><button type="button" className="secondary small" onClick={() => void onRoutineTask(routine.id)}>Gerar tarefa</button></li>)}</ul>{routineProposal && <div className="proposal"><p>{routineProposal.summary}</p><button type="button" onClick={() => void onConfirmRoutine()}>Confirmar</button></div>}</section></div>}

{activeView === "memory" && <div className="view-grid"><section className="wide"><h2>Recuperar contexto</h2><p>Selecione manualmente o que poderá ser usado apenas na próxima pergunta à IA local.</p><form className="inline-form" onSubmit={onMemorySearch}><input value={memoryQuery} onChange={(event) => setMemoryQuery(event.target.value)} placeholder="Buscar contexto local" maxLength={200} /><button type="submit">Recuperar</button></form>{memoryEntries && <ul className="audit">{memoryEntries.length === 0 ? <li>Nenhum contexto encontrado.</li> : memoryEntries.map((entry) => <li key={entry.id}><label className="memory-entry"><input type="checkbox" checked={selectedMemory.has(entry.id)} onChange={() => toggleMemory(entry.id)} disabled={confirmedContextId !== null} /><span><strong>{entry.source === "project" ? "Projeto" : entry.source === "note" ? "Nota" : entry.source === "task" ? "Tarefa" : "Conversa"} · {entry.title}</strong><span>{entry.excerpt}</span></span></label></li>)}</ul>}{memoryEntries && <button type="button" onClick={() => void onPrepareContext()} disabled={selectedMemory.size === 0 || contextProposal !== null || confirmedContextId !== null}>Preparar contexto selecionado</button>}{contextProposal && <div className="proposal"><p>Enviar {contextProposal.entries.length} item(ns) apenas para a próxima pergunta?</p><ul className="audit">{contextProposal.entries.map(entry => <li key={entry.id}><strong>{entry.title}</strong><span>{entry.excerpt}</span></li>)}</ul><button type="button" onClick={() => void onConfirmContext()}>Confirmar contexto</button><button type="button" className="secondary" onClick={() => setContextProposal(null)}>Cancelar</button></div>}</section><section className="wide"><h2>Gerenciar índice</h2><p>Excluir aqui remove somente a referência do índice; o conteúdo original é preservado.</p><div className="inline-form"><label>Conversas retidas <select value={retention} onChange={(event) => setRetention(Number(event.target.value))}><option value={0}>Nenhuma</option><option value={25}>25</option><option value={50}>50</option><option value={100}>100</option></select></label><button type="button" onClick={() => void onSetRetention()}>Salvar</button><button type="button" className="secondary" onClick={() => void refreshManagedMemory()}>Listar índice</button></div><ul className="audit">{managedMemory.map((entry) => <li key={entry.id}><strong>{entry.source} · {entry.title}</strong><span>{entry.excerpt}</span><button type="button" className="danger small" onClick={() => void onRemoveMemory(entry.id)}>Excluir do índice</button></li>)}</ul>{memoryRemoval && <div className="proposal"><p>Excluir “{memoryRemoval.entry.title}” somente do índice?</p><button type="button" className="danger" onClick={() => void onConfirmMemoryRemoval()}>Confirmar exclusão</button><button type="button" className="secondary" onClick={() => setMemoryRemoval(null)}>Cancelar</button></div>}</section></div>}

        {activeView === "system" && <div className="view-grid"><section><h2>Backup local</h2><p>Exporta as notas, tarefas e bancos do projeto atual para ZIP.</p><button type="button" onClick={() => void onBackup()}>Criar backup ZIP</button><hr /><label htmlFor="restore-path">Restaurar de um ZIP</label><div className="inline-form"><input id="restore-path" value={backupPath} onChange={(event) => setBackupPath(event.target.value)} placeholder="C:\\caminho\\backup.zip" /><button type="button" className="secondary" onClick={() => void onPreviewBackup()} disabled={!backupPath.trim()}>Ver prévia</button></div>{backupPreview && <div className="proposal"><p>Backup de {backupPreview.created_at ?? "data desconhecida"}, com {backupPreview.files.length} arquivos.</p><button type="button" className="danger" onClick={() => void onRestoreBackup()}>Confirmar restauração</button></div>}</section><section><h2>Notificações</h2><label className="toggle"><input type="checkbox" checked={notificationsEnabled} onChange={(event) => void onNotifications(event.target.checked)} /> Ativar notificações do Windows</label><button type="button" className="secondary" onClick={() => void onTestNotification()} disabled={!notificationsEnabled}>Testar notificação</button><hr /><label className="toggle"><input type="checkbox" checked={voiceRemindersEnabled} onChange={(event) => void onVoiceReminders(event.target.checked)} /> Ler novos lembretes da agenda com voz local (Piper)</label><small>Somente para lembretes entregues depois que esta opção é ligada, enquanto o projeto permanece aberto; sem Edge TTS.</small></section><section className="wide"><h2>Recursos locais</h2><ul className="capabilities">{capabilities.length === 0 ? <li>Nenhum recurso reportado.</li> : capabilities.map((capability) => <li key={capability.name}><strong>{capability.name}</strong><span className={`state state-${capability.state}`}>{stateLabel[capability.state]}</span><small>{capability.detail}</small></li>)}</ul></section><section className="wide"><h2>Auditoria</h2><ul className="audit">{auditEntries.length === 0 ? <li>Nenhuma ação registrada.</li> : auditEntries.map((entry, index) => <li key={`${entry.occurred_at}-${index}`}><strong>{entry.kind} · {entry.state}</strong><span>{entry.message}</span><small>{entry.occurred_at}</small></li>)}</ul></section></div>}
      </div>
    </main>
  );
}
