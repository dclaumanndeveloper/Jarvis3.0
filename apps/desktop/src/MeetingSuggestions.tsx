import { useState } from "react";

export type MeetingSuggestion = { id: string; kind: "task" | "decision" | "question"; text: string; assignee: string; due_date: string; evidence: string; applied: boolean; applying?: boolean };

export function MeetingSuggestions({ items, disabled, onPrepare }: { items: MeetingSuggestion[]; disabled: boolean; onPrepare: (item: MeetingSuggestion) => void }) {
  return <div><p>Selecione um item por vez. Confira a citação: a IA pode interpretar incorretamente. Campos vazios significam “não informado”.</p>
    {!items.length && <p>Nenhuma sugestão encontrada.</p>}
    {items.map(item => <Suggestion key={item.id} item={item} disabled={disabled} onPrepare={onPrepare} />)}
  </div>;
}

function Suggestion({ item, disabled, onPrepare }: { item: MeetingSuggestion; disabled: boolean; onPrepare: (item: MeetingSuggestion) => void }) {
  const [text, setText] = useState(item.text);
  const [assignee, setAssignee] = useState(item.assignee);
  const [due, setDue] = useState(item.due_date);
  const blocked = disabled || item.applied || !!item.applying;
  return <article className="proposal"><h4>{item.kind === "task" ? "Tarefa sugerida" : item.kind === "decision" ? "Decisão sugerida" : "Pendência / dúvida"}{item.applied ? " · Registrada" : ""}</h4>
    <blockquote>{item.evidence}</blockquote>
    <label>Texto revisado<textarea disabled={blocked} maxLength={500} value={text} onChange={event => setText(event.target.value)} /></label>
    {item.kind === "task" && <div className="row-actions"><label>Responsável (opcional)<input disabled={blocked} maxLength={120} placeholder="Não informado" value={assignee} onChange={event => setAssignee(event.target.value)} /></label><label>Prazo (opcional)<input disabled={blocked} type="date" value={due} onChange={event => setDue(event.target.value)} /></label></div>}
    {item.kind !== "question" && <button disabled={blocked || !text.trim()} onClick={() => onPrepare({ ...item, text, assignee, due_date: due })}>Revisar {item.kind === "task" ? "criação da tarefa" : "registro da decisão"}</button>}
    {item.kind === "question" && <p>Apenas para esclarecimento; nenhuma ação será criada.</p>}
    {item.applying && <p>Confirmação interrompida. Confira tarefas e decisões; repetição bloqueada por segurança.</p>}
  </article>;
}
