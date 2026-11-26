import type { TaskItem } from "./core";
import type { MeetingSuggestion } from "./MeetingSuggestions";

export type MeetingRecord = { id: string; title: string; transcript: string; draft: string; created_at: string; suggestions?: MeetingSuggestion[]; speaker_labels?: Record<string, string> };

export function extractSpeakerTags(transcript: string): string[] {
  const seen: string[] = [];
  for (const line of transcript.split(/\r?\n/)) {
    const match = /^\[(Locutor (?:[1-9]|1[0-2]))(?:\s+—[^\]]*)?\]/.exec(line);
    if (match && !seen.includes(match[1])) seen.push(match[1]);
  }
  return seen;
}

export function renderMeetingTranscript(transcript: string, speakerLabels?: Record<string, string>): string {
  if (!speakerLabels || Object.keys(speakerLabels).length === 0) return transcript;
  return transcript.split(/\r?\n/).map(line => {
    const match = /^\[(Locutor (?:[1-9]|1[0-2]))\]\s*(.*)$/.exec(line);
    if (match && speakerLabels[match[1]]) return `[${match[1]} — ${speakerLabels[match[1]]}] ${match[2]}`.trimEnd();
    return line;
  }).join("\n");
}
export type FollowUpState = "open" | "completed" | "paused" | "cancelled" | "unavailable";
export const followUpLabels: Record<FollowUpState, string> = { open: "Aberta", completed: "Concluída", paused: "Pausada", cancelled: "Cancelada", unavailable: "Indisponível" };

// The persisted suggestion ID is also the task ID. Join within the active project only.
export function meetingFollowUps(meeting: MeetingRecord, tasks: TaskItem[]) {
  const byId = new Map(tasks.map(task => [task.id, task]));
  return (meeting.suggestions ?? []).filter(item => item.kind === "task" && (item.applied || item.applying)).map(suggestion => {
    const task = byId.get(suggestion.id);
    const state: FollowUpState = !task ? "unavailable" : task.status === "completed" ? "completed" : task.phase === "paused" ? "paused" : task.phase === "cancelled" ? "cancelled" : "open";
    return { suggestion, task, state };
  });
}

export function taskMeetingOrigin(meetings: MeetingRecord[], taskId: string) {
  return meetings.find(meeting => meeting.suggestions?.some(item => item.id === taskId && item.kind === "task" && (item.applied || item.applying)));
}
