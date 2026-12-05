type Props = { recording: boolean; speaking: boolean; busy: boolean; wakeActive: boolean };

export function AssistantOrb({ recording, speaking, busy, wakeActive }: Props) {
  const status = recording ? "Gravando" : speaking ? "Reproduzindo" : busy ? "Processando" : wakeActive ? "Voz ativada" : "Aguardando";
  return <div className="assistant-stage">
    <div className="assistant-pill"><span className="assistant-indicator" /> <strong>JARVIS</strong><span>{status}</span><span className="assistant-wave" aria-hidden="true">▂▃▅▃▂</span></div>
    <div className={`assistant-sphere${recording || speaking || busy || wakeActive ? " active" : ""}`} aria-hidden="true"><div className="assistant-particles" /></div>
    <p>Como posso ajudar?</p>
  </div>;
}
