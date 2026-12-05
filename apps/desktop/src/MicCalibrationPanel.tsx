import { useEffect, useRef, useState } from "react";
import { captureMicrophone } from "./microphoneCapture";
import { analyze, measure, MIN_SECONDS, wavToSamples, type Assessment, type Measure } from "./micCalibration";

const SECONDS = 3, RATE = 16000;
type Phase = "idle" | "ambient" | "speech";

const explain = (error: unknown): string => {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "O microfone foi negado. Permita o acesso nas configurações de privacidade do sistema e tente de novo.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "Nenhum microfone foi encontrado. Conecte um e tente de novo.";
  if (name === "NotReadableError") return "O microfone está em uso por outro programa ou indisponível.";
  return error instanceof Error ? error.message.slice(0, 300) : "Não foi possível medir o microfone.";
};
const fmt = (db: number) => (db <= -120 ? "sem sinal" : `${db.toFixed(1).replace(".", ",")} dBFS`);

export function MicCalibrationPanel() {
  const [phase, setPhase] = useState<Phase>("idle"), [left, setLeft] = useState(0), [notice, setNotice] = useState("");
  const [ambient, setAmbient] = useState<Measure | null>(null), [speech, setSpeech] = useState<Measure | null>(null);
  const stop = useRef<(() => Promise<void>) | null>(null), cancelled = useRef(false), mounted = useRef(false);

  useEffect(() => { mounted.current = true; return () => { mounted.current = false; cancelled.current = true; void stop.current?.(); }; }, []);

  // One capture window. The audio clock can lag the wall clock (observed on a cold audio start), so the
  // window may hold less audio than SECONDS. Returns null when cancelled.
  async function capture(): Promise<Float32Array | null> {
    const chunks: Float32Array[] = [];
    let failure: unknown = null;
    const release = await captureMicrophone(async audio => { chunks.push(wavToSamples(audio)); }, error => { failure = error; });
    stop.current = release;
    const started = Date.now();
    while (!cancelled.current && !failure && Date.now() - started < SECONDS * 1000) {
      if (mounted.current) setLeft(Math.max(0, Math.ceil(SECONDS - (Date.now() - started) / 1000)));
      await new Promise(resolve => setTimeout(resolve, 150));
    }
    stop.current = null;
    await release();
    if (cancelled.current) return null;
    if (failure) throw failure;
    const total = chunks.reduce((sum, item) => sum + item.length, 0);
    const samples = new Float32Array(total);
    let offset = 0; for (const item of chunks) { samples.set(item, offset); offset += item.length; }
    return samples;
  }

  async function record(which: "ambient" | "speech") {
    if (phase !== "idle") return;
    setNotice(""); cancelled.current = false; setPhase(which); setLeft(SECONDS);
    try {
      let samples = await capture();
      // Measuring again has no effect outside the screen: nothing is recorded, stored or sent.
      if (samples && samples.length > 0 && samples.length < MIN_SECONDS * RATE) { setLeft(SECONDS); samples = await capture(); }
      if (!samples) { if (mounted.current) setNotice("Medição cancelada. Nada foi guardado."); return; }
      if (!samples.length) throw new Error("Nenhum áudio foi capturado.");
      const result = measure(samples, RATE);
      if (!mounted.current) return;
      if (which === "ambient") { setAmbient(result); setSpeech(null); } else setSpeech(result);
    } catch (error) { if (mounted.current) setNotice(explain(error)); }
    finally { stop.current = null; if (mounted.current) { setPhase("idle"); setLeft(0); } }
  }
  async function cancel() { cancelled.current = true; await stop.current?.(); }
  function reset() { setAmbient(null); setSpeech(null); setNotice(""); }

  let assessment: Assessment | null = null, assessError = "";
  if (ambient) { try { assessment = analyze(ambient, speech); } catch (error) { assessment = null; assessError = explain(error); } }
  const busy = phase !== "idle";

  return <section className="wide" aria-labelledby="mic-title">
    <h2 id="mic-title">Calibração do microfone</h2>
    <p role="note">Mede o ruído do ambiente e o nível da sua voz, 3 segundos de cada, e diz se o microfone está baixo, alto, estourando ou com muito ruído. O áudio é analisado na hora, só neste computador: <strong>nada é gravado, guardado ou enviado</strong>, só os números abaixo ficam na tela. O Jarvis não altera o ganho do sistema nem nenhuma configuração.</p>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void record("ambient")}>1. Medir o ruído do ambiente (fique em silêncio)</button>
      <button disabled={busy || !ambient} onClick={() => void record("speech")}>2. Medir a minha voz (fale normalmente)</button>
      {busy && <button className="secondary" onClick={() => void cancel()}>Cancelar</button>}
      {(ambient || speech) && !busy && <button className="secondary" onClick={reset}>Limpar resultados</button>}
    </div>
    {busy && <p role="status" aria-live="polite">{phase === "ambient" ? "Medindo o ambiente: fique em silêncio" : "Medindo a voz: fale normalmente"}… {left} s</p>}
    {notice && <p role="alert">{notice}</p>}
    {ambient && <table><caption>Medições</caption><thead><tr><th scope="col">Medição</th><th scope="col">Nível médio</th><th scope="col">Pico</th><th scope="col">No máximo do sinal</th></tr></thead>
      <tbody>{([["Ambiente", ambient], ["Voz", speech]] as const).map(([name, item]) => item && <tr key={name}><th scope="row">{name}</th><td>{fmt(item.rmsDb)}</td><td>{fmt(item.peakDb)}</td><td>{(item.clipped * 100).toFixed(2).replace(".", ",")}%</td></tr>)}</tbody></table>}
    {assessError && !busy && <p role="alert">{assessError} Repita a medição.</p>}
    {assessment && <div aria-live="polite"><h3>{assessment.headline}</h3><ul>{assessment.findings.map(text => <li key={text}>{text}</li>)}</ul>
      {!speech && assessment.tone !== "bad" && <p>Falta medir a voz (passo 2) para avaliar o nível e a relação sinal-ruído.</p>}</div>}
    <details><summary>Como ler os números</summary>
      <p>dBFS é o nível em relação ao máximo que o microfone consegue registrar (0 dBFS): quanto mais negativo, mais baixo. Voz em volume normal costuma ficar entre cerca de -30 e -12 dBFS de nível médio. A relação sinal-ruído é a diferença entre o nível da voz e o do ambiente e é aproximada: pausas na fala a reduzem. Ambiente abaixo de -60 dBFS é silencioso; acima de -30, muito ruidoso. Estourar o sinal (corte) piora a transcrição mesmo com bom nível médio.</p></details>
  </section>;
}
