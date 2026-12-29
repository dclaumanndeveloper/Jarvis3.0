import { invoke } from "@tauri-apps/api/core";

export type Capability = {
  name: string;
  state: "disabled" | "ready" | "degraded" | "failed";
  detail: string;
};

export type CoreHealth = {
  status: "ok";
  capabilities: Capability[];
};

export type TurnCreated = {
  id: string;
  status: "responded";
  response: ConversationMessage;
  command?: ConversationCommand | null;
  routing?: "query" | "proposal" | "clarification" | "agent" | "approved_plan" | null;
  context_consumed?: boolean;
  autonomy?: AutonomyDecision | null;
  agent?: AgentTurn | null;
};
export type AgentTurn = {
  reply?: string;
  rounds?: { tool?: string; observation?: unknown; pending?: unknown; write?: boolean }[];
  pending?: { id: string; tool?: string; message?: string; reason?: string }[];
  fallback?: boolean;
  fallback_notice?: string;
};
export type AutonomyDecision = {
  auto: boolean; level: number; group: string | null; reason: string; message: string;
  receipt?: (NoteReceipt & { id: string }) | null; receipt_error?: string;
};

export type ConversationCommand = { approval: NoteProposal; preview: { capability: string; action: string; data: Record<string, unknown> }; project_id: string; expires_in: number };
export const finishConversationCommand = (action: "confirm" | "discard", approvalId: string, projectId: string) => invoke<NoteReceipt & { history_recorded?: boolean }>("conversation_commands", { action, approvalId, projectId });

export type ConversationMessage = {
  id: string;
  turn_id: string;
  role: "user" | "assistant";
  content: string;
  kind: "deterministic" | "local_ai" | "local_ai_context" | "cloud_ai";
};

// The token and URL remain in Rust memory. React only invokes named commands.
export const getCoreHealth = () => invoke<CoreHealth>("core_health");
export type Project = { id: string; name: string };
export const listProjects = () => invoke<{ active_id: string; projects: Project[] }>("list_projects");
export const createProject = (name: string) => invoke<Project>("create_project", { name });
export const activateProject = (projectId: string) => invoke<Project>("activate_project", { projectId });
export const submitTurn = (text: string, contextId?: string, projectId?: string, timeZone?: string, origin?: "user" | "external") => invoke<TurnCreated>("submit_turn", { text, contextId, projectId, timeZone, origin });
export const getConversationHistory = () => invoke<ConversationMessage[]>("conversation_history");

export type FeedbackEntry = { verdict: "up" | "down"; reason: string; updated_at: string };
export type FeedbackSnapshot = {
  version: number;
  project_id: string;
  total: number;
  up: number;
  down: number;
  by_message: Record<string, FeedbackEntry>;
};
export const getResponseFeedback = () => invoke<FeedbackSnapshot>("response_feedback", { action: "status" });
export const recordResponseFeedback = (messageId: string, verdict: "up" | "down", reason = "") =>
  invoke<FeedbackSnapshot>("response_feedback", { action: "record", payload: { message_id: messageId, verdict, reason } });

export type NoteProposal = { approval_id: string; proposal_id: string; summary: string };
export type NoteReceipt = { state: "dispatched" | "confirmed" | "failed" | "uncertain"; message: string; history_recorded?: boolean; job_id?: string };
export const proposeNote = (content: string) => invoke<NoteProposal>("propose_note", { content });
export const confirmNote = (approvalId: string) => invoke<NoteReceipt>("confirm_note", { approvalId });
export type NoteListItem = { id: string; preview: string };
export const listNotes = () => invoke<NoteListItem[]>("list_notes");
export const readNote = (noteId: string) => invoke<{ content: string }>("read_note", { noteId });
export const proposeNoteDeletion = (noteId: string) => invoke<NoteProposal>("propose_note_deletion", { noteId });
export const confirmNoteDeletion = (approvalId: string) => invoke<NoteReceipt>("confirm_note_deletion", { approvalId });
export type TaskItem = { id: string; title: string; status: "open" | "completed"; due_date: string; assignee: string; phase: "active" | "paused" | "cancelled"; steps: { id: string; title: string; done: boolean }[] };
export const listTasks = () => invoke<TaskItem[]>("list_tasks");
export const proposeTask = (title: string, dueDate: string) => invoke<NoteProposal>("propose_task", { title, dueDate });
export const proposeTaskCompletion = (taskId: string) => invoke<NoteProposal>("propose_task_completion", { taskId });
export const confirmTaskCreation = (approvalId: string) => invoke<NoteReceipt>("confirm_task_creation", { approvalId });
export const confirmTaskCompletion = (approvalId: string) => invoke<NoteReceipt>("confirm_task_completion", { approvalId });
export const proposeTaskDeletion = (taskId: string) => invoke<NoteProposal>("propose_task_deletion", { taskId });
export const proposeTaskUpdate = (taskId: string, title: string, dueDate: string) => invoke<NoteProposal>("propose_task_update", { taskId, title, dueDate });
export const confirmTaskDeletion = (approvalId: string) => invoke<NoteReceipt>("confirm_task_deletion", { approvalId });
export const confirmTaskUpdate = (approvalId: string) => invoke<NoteReceipt>("confirm_task_update", { approvalId });
export type Productivity = { open: number; completed: number; overdue: number; due_today: number; due_next_7_days: number };
export const getProductivity = () => invoke<Productivity>("productivity_summary");
export const createBackup = () => invoke<{ path: string }>("create_backup");
export const previewBackup = (path: string) => invoke<{ created_at: string | null; files: string[] }>("preview_backup", { path });
export const restoreBackup = (path: string) => invoke<{ safety_backup: string }>("restore_backup", { path });
export type AuditEntry = { kind: string; state: string; message: string; occurred_at: string };
export const getAuditLog = () => invoke<AuditEntry[]>("audit_log");
export const searchLocal = (query: string, status: string) => invoke<{ notes: NoteListItem[]; tasks: TaskItem[] }>("search_local", { query, status });
export type MemoryEntry = { id: string; source: "note" | "task" | "conversation" | "project"; title: string; excerpt: string };
export const searchMemory = (query: string) => invoke<MemoryEntry[]>("search_memory", { query });
export type ContextProposal = { approval_id: string; entries: MemoryEntry[] };
export const proposeMemoryContext = (entryIds: string[]) => invoke<ContextProposal>("propose_memory_context", { entryIds });
export const confirmMemoryContext = (approvalId: string) => invoke<{ context_id: string; message: string }>("confirm_memory_context", { approvalId });
export const discardMemoryContext = (contextId: string) => invoke<void>("discard_memory_context", { contextId });
export const listMemory = () => invoke<MemoryEntry[]>("list_memory");
export const getMemorySettings = () => invoke<{ conversation_retention: number }>("get_memory_settings");
export const setMemoryRetention = (conversationRetention: number) => invoke<{ conversation_retention: number }>("set_memory_retention", { conversationRetention });
export type MemoryExclusionProposal = { approval_id: string; entry: MemoryEntry };
export const proposeMemoryExclusion = (entryId: string) => invoke<MemoryExclusionProposal>("propose_memory_exclusion", { entryId });
export const confirmMemoryExclusion = (approvalId: string) => invoke<void>("confirm_memory_exclusion", { approvalId });
export type RoutineItem = { id: string; title: string; frequency: "weekly" | "monthly" };
export const listRoutines = () => invoke<RoutineItem[]>("list_routines");
export const proposeRoutine = (title:string, frequency:string) => invoke<NoteProposal>("propose_routine", {title, frequency});
export const proposeRoutineTask = (routineId:string) => invoke<NoteProposal>("propose_routine_task", {routineId});
export const confirmRoutineCreation = (approvalId:string) => invoke<NoteReceipt>("confirm_routine_creation", {approvalId});
export const confirmRoutineTask = (approvalId:string) => invoke<NoteReceipt>("confirm_routine_task", {approvalId});
export type AlertItem = { id:string; title:string; due_date:string; kind:"overdue"|"today"|"upcoming" };
export const getLocalAlerts = () => invoke<AlertItem[]>("local_alerts");
export const getVoiceStatus = () => invoke<{ ready: boolean; detail: string }>("voice_status");
export const transcribeVoice = (audio: number[], jobId: string = crypto.randomUUID()) => invoke<string>("transcribe_voice", { audio, jobId });
export const cancelVoiceTranscription = (jobId: string) => invoke<void>("cancel_voice_transcription", { jobId });
export type SpeakerSegment = { speaker: string; start_ms: number; end_ms: number; text?: string };
export type SpeakerInspectionResult = { segments: SpeakerSegment[]; speakers: string[]; centroids: number[][]; disclaimer: string };
export type LabeledTranscriptionResult = { text: string; segments: SpeakerSegment[]; speakers: string[]; centroids: number[][]; disclaimer: string };
export const inspectVoiceSpeakers = (audio: number[], maxSpeakers: number = 4, jobId: string = crypto.randomUUID()) => invoke<SpeakerInspectionResult>("inspect_voice_speakers", { audio, maxSpeakers, jobId });
export const transcribeVoiceLabeled = (audio: number[], maxSpeakers: number = 4, centroids: number[][] = [], jobId: string = crypto.randomUUID()) => invoke<LabeledTranscriptionResult>("transcribe_voice_labeled", { audio, maxSpeakers, centroids, jobId });
export const getSpeechStatus = () => invoke<{ ready: boolean; detail: string }>("speech_status");
export const speakText = (text: string, voice?: string) => invoke<void>("speak_text", { text, voice: voice ?? null });
export const setGlobalPushToTalk = (enabled: boolean) => invoke<void>("global_ptt", { enabled });
export const profiles = <T,>(action: string, parameters: object = {}) => invoke<T>("profiles", { action, parameters });
/** Opens another profile now (or unlocks the one chosen at opening); the core restarts on its folder. */
export const switchProfile = <T,>(id: string, password?: string) => invoke<T>("switch_profile", { id, password: password || null });
export type SessionSummaryResult = {
  history_preserved: boolean;
  total_messages: number;
  summarized_count: number;
  kept_recent_count: number;
  estimated_tokens: number;
  token_threshold: number;
  needs_summary: boolean;
  summary_text: string;
  redactions_count: number;
};
export const summarizeSession = (payload?: { token_threshold?: number; keep_recent?: number; limit?: number }) =>
  invoke<SessionSummaryResult>("session_summary", { payload: payload ?? {} });
