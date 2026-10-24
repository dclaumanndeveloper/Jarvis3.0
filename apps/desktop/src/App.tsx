import { FormEvent, useEffect, useState } from "react";
import { Capability, getCoreHealth, submitTurn } from "./core";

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

  async function refresh() {
    try {
      const health = await getCoreHealth();
      setCapabilities(health.capabilities);
      setNotice("Core local conectado.");
    } catch {
      setNotice("Core local indisponível. Nenhuma ação será executada.");
    }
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
      setText("");
      setNotice(`Turno ${turn.id.slice(0, 8)} recebido; ainda não há ação automática.`);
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

      <section aria-labelledby="turn-heading">
        <h2 id="turn-heading">Enviar turno</h2>
        <form onSubmit={onSubmit}>
          <label htmlFor="turn">O que você deseja fazer?</label>
          <textarea id="turn" value={text} onChange={(event) => setText(event.target.value)} maxLength={10_000} />
          <button type="submit" disabled={busy || !text.trim()}>{busy ? "Enviando…" : "Enviar"}</button>
        </form>
      </section>
    </main>
  );
}
