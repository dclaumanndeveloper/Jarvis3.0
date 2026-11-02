import type { TaskItem } from "./core";
import type { MeetingSuggestion } from "./MeetingSuggestions";

export type MeetingRecord = { id: string; title: string; transcript: string; draft: string; created_at: string; suggestions?: MeetingSuggestion[] };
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
