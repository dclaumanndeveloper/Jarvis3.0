import { FormEvent, useEffect, useState } from "react";
import { Capability, ConversationMessage, NoteProposal, confirmNote, getConversationHistory, getCoreHealth, proposeNote, submitTurn } from "./core";

const stateLabel: Record<Capability["state"], string> = {
  ready: "Pronta",
  degraded: "Degradada",
  disabled: "Desativada",
  failed: "Falhou"
};

export function App() {
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [text, setText] = useState("");
  const [notice, setNotice] = useState("Conectando ao core local…");
  const [busy, setBusy] = useState(false);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [note, setNote] = useState("");
  const [proposal, setProposal] = useState<NoteProposal | null>(null);

  async function refresh() {
    try {
      const health = await getCoreHealth();
      setCapabilities(health.capabilities);
      setMessages(await getConversationHistory());
      setNotice("Core local conectado.");
    } catch {
      setNotice("Core local indisponível. Nenhuma ação será executada.");
    }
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
    } catch {
      setProposal(null);
      setNotice("A aprovação da nota falhou ou expirou.");
    } finally { setBusy(false); }
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const request = text.trim();
    if (!request || busy) return;
    setBusy(true);
    try {
      const turn = await submitTurn(request);
      setMessages((current) => [...current, {
        id: `${turn.id}-user`, turn_id: turn.id, role: "user", content: request, kind: "deterministic"
      }, turn.response]);
      setText("");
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
              <p>{message.content}</p>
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
    </main>
  );
}
