import { useEffect, useRef, useState } from "react";
import { finishConversationCommand, type ConversationCommand, type NoteReceipt } from "./core";

const capabilities: Record<string, string> = { notes: "Nota", tasks: "Tarefa", agenda: "Compromisso/lembrete", media: "Volume e mídia", desktop: "Abrir no computador" };
const actions: Record<string, string> = { create: "Criar", complete: "Concluir", reopen: "Reabrir", delete: "Excluir", apply: "Alterar agenda", set_volume: "Definir volume", set_mute: "Silenciar/ativar som", key: "Enviar tecla de mídia", session: "Controlar sessão de mídia", open_search: "Abrir busca no YouTube", open_video: "Abrir vídeo do YouTube", open_folder: "Abrir pasta", open_download: "Abrir último download", open_site: "Abrir site", open_app: "Abrir aplicativo", close_app: "Fechar aplicativo", close_packaged: "Fechar aplicativo da Store", open_start_app: "Abrir pelo menu Iniciar", open_site_in: "Abrir site em outro navegador", screenshot: "Capturar tela", lock_screen: "Bloquear tela" };

export function ConversationCommandReview({ command, expiresAt, disabled, onFinished, onWorkingChange }: { command: ConversationCommand; expiresAt: number; disabled: boolean; onFinished: (receipt: NoteReceipt | null) => Promise<void>; onWorkingChange?: (working: boolean) => void }) {
  const deadline = expiresAt;
  const [now, setNow] = useState(Date.now);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState("");
  // Lets the stage orb show the "tool" state while a confirmed command runs.
  useEffect(() => { onWorkingChange?.(busy); return () => onWorkingChange?.(false); }, [busy, onWorkingChange]);
  const working = useRef(false), active = useRef(false);
  useEffect(() => { active.current = true; const timer = setInterval(() => setNow(Date.now()), 1000); return () => { active.current = false; clearInterval(timer); }; }, []);
  const expired = now >= deadline;
  async function finish(action: "confirm" | "discard") {
    if (working.current || disabled || expired || uncertain) return;
    working.current = true; setBusy(true); setNotice("");
    try {
      const receipt = await finishConversationCommand(action, command.approval.approval_id, command.project_id);
      if (active.current) {
        if (receipt.history_recorded === false) setNotice("Recibo recebido, mas o histórico não pôde ser atualizado. Confira auditoria e dados.");
        await onFinished(receipt);
      }
    } catch {
      if (active.current) {
        setUncertain(action === "confirm");
        setNotice(action === "confirm" ? "Resultado indisponível. A ação pode ter ocorrido; confira o painel e a auditoria antes de repetir. Não há nova tentativa automática." : "Não foi possível descartar. Tente novamente ou feche a revisão; fechar não confirma a ação.");
      }
    } finally { working.current = false; if (active.current) setBusy(false); }
  }
  return <aside className="proposal conversation-command" aria-label="Revisão do comando local">
    <h3>{actions[command.preview.action] || command.preview.action} · {capabilities[command.preview.capability] || command.preview.capability}</h3>
    <p>{command.approval.summary}</p><p>Confira todos os dados antes de confirmar. Alterar a mensagem não altera esta proposta: descarte e envie uma nova.</p>
    <pre className="note-content">{JSON.stringify(command.preview.data, null, 2)}</pre>
    {command.preview.action === "delete" && <p role="alert">Exclusão sem desfazer automático. Confira o ID e considere um backup antes de confirmar.</p>}
    <p>{expired ? "Revisão expirada. Feche e envie uma nova mensagem." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos. O core revalida a expiração e o alvo.`}</p>
    <div className="row-actions"><button className={command.preview.action === "delete" ? "danger" : ""} disabled={disabled || busy || expired || uncertain} onClick={() => void finish("confirm")}>Confirmar somente este comando</button><button className="secondary" disabled={disabled || busy || expired || uncertain} onClick={() => void finish("discard")}>Descartar comando</button>{(expired || uncertain || notice) && <button disabled={disabled || busy} onClick={() => void onFinished(null)}>Fechar revisão sem repetir</button>}</div>
    <p role="status" aria-live="polite">{busy ? "Processando; não repita a confirmação…" : notice}</p>
    <small>“Sim” ou “confirmo” na conversa não executam ações. Histórico não restaura aprovações após reiniciar.</small>
    <small>Mensagens, consultas e prévias permanecem no histórico da conversa mesmo ao descartar o comando. Descartar não apaga esse histórico.</small>
  </aside>;
}
