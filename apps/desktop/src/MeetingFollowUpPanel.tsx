import type { TaskItem } from "./core";
import { followUpLabels, meetingFollowUps, type MeetingRecord } from "./meetingFollowUp";

export function MeetingFollowUp({ meeting, tasks, error, disabled, onOpenTask, onRefresh }: { meeting: MeetingRecord; tasks: TaskItem[] | null; error: string; disabled: boolean; onOpenTask: (id: string) => void; onRefresh: () => void }) {
  if (!tasks || error) return <section className="wide"><h3>Acompanhamento dos encaminhamentos</h3><p role="status">{error || "Carregando tarefas atuais…"}</p><button disabled={disabled} onClick={onRefresh}>Atualizar acompanhamento</button></section>;
  const entries = meetingFollowUps(meeting, tasks);
  const completed = entries.filter(item => item.state === "completed").length;
  return <section className="wide"><h3>Acompanhamento dos encaminhamentos</h3><p>{completed} de {entries.length} tarefa(s) concluída(s). Status, responsável e prazo refletem a tarefa atual.</p>
    <button disabled={disabled} onClick={onRefresh}>Atualizar acompanhamento</button>
    {!entries.length && <p>Nenhuma tarefa vinculada. Confirme uma tarefa nas ações revisáveis desta reunião.</p>}
    <ul className="audit">{entries.map(({ suggestion, task, state }) => <li key={suggestion.id}>
      <strong>{task?.title ?? suggestion.text}</strong><span>Estado: {followUpLabels[state]}</span>
      {suggestion.applying && !suggestion.applied && <p>Confirmação interrompida; confira a tarefa e a auditoria. Não confirmada como registrada.</p>}
      {task ? <><span>Responsável: {task.assignee || "Não informado"} · Prazo: {task.due_date || "Não informado"}</span><span>Etapas: {task.steps.filter(step => step.done).length}/{task.steps.length}</span><button disabled={disabled} onClick={() => onOpenTask(task.id)}>Abrir tarefa</button></> : <span>Tarefa excluída ou não disponível no projeto atual. Nenhuma tarefa será recriada.</span>}
    </li>)}</ul>
  </section>;
}
