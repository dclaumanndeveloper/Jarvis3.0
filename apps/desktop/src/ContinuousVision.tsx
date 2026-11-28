import { useEffect, useRef, useState } from "react";
import { ContinuousVision, GESTURE_LABELS, MAX_MINUTES, MIN_MINUTES, type Mode, type SessionState, type StopReason, type VisionEvent, videoSampler } from "./visionMotion";

const reasons: Record<StopReason, string> = {
  user: "Parada por você.", time_limit: "Tempo esgotado: a sessão parou sozinha.", track_ended: "A câmera ou o compartilhamento foi encerrado.",
  hidden: "Parada porque a janela do Jarvis saiu de vista.", error: "Parada por erro ao ler a imagem.", unmounted: "Parada ao sair do painel.",
};
type Logged = { at: string; text: string };

/** Opt-in, time-boxed camera/screen session for motion and heuristic gestures. Nothing is stored or sent. */
export function ContinuousVisionPanel({ onGesture }: { onGesture?: (label: string) => void }) {
  const [source, setSource] = useState<"camera" | "screen">("camera"), [mode, setMode] = useState<Mode>("gestures"), [minutes, setMinutes] = useState(2);
  const [state, setState] = useState<SessionState | null>(null), [events, setEvents] = useState<Logged[]>([]), [notice, setNotice] = useState("");
  const [now, setNow] = useState(Date.now()), [starting, setStarting] = useState(false);
  const session = useRef<ContinuousVision | null>(null);
  const video = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    const element = document.createElement("video"); element.muted = true; element.playsInline = true; video.current = element;
    const canvas = document.createElement("canvas");
    const log = (event: VisionEvent) => {
      const text = event.kind === "motion" ? `Movimento detectado (${Math.round(event.score * 100)}% da imagem mudou)` : `Gesto: ${GESTURE_LABELS[event.gesture]}`;
      setEvents(current => [{ at: new Date().toLocaleTimeString(), text }, ...current].slice(0, 12));
      if (event.kind === "gesture") onGesture?.(GESTURE_LABELS[event.gesture]);
    };
    session.current = new ContinuousVision(async () => {
      const devices = navigator.mediaDevices;
      const stream = source === "camera"
        ? await devices.getUserMedia({ audio: false, video: { width: { ideal: 320 }, height: { ideal: 240 } } })
        : await devices.getDisplayMedia({ audio: false, video: true });
      element.srcObject = stream; await element.play().catch(() => {});
      return stream;
    }, videoSampler(element, canvas), log, next => { setState(next); if (!next.active) { element.pause(); element.srcObject = null; } });
    const hidden = () => { if (document.hidden) session.current?.stop("hidden"); };
    document.addEventListener("visibilitychange", hidden);
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => { document.removeEventListener("visibilitychange", hidden); clearInterval(timer); session.current?.stop("unmounted"); element.pause(); element.srcObject = null; };
  }, [source]);

  async function start() {
    setNotice(""); setEvents([]); setStarting(true);
    try {
      const devices = navigator.mediaDevices;
      if (source === "camera" && !devices?.getUserMedia) throw new Error("Câmera indisponível neste WebView.");
      if (source === "screen" && !devices?.getDisplayMedia) throw new Error("Compartilhamento de tela indisponível neste WebView.");
      await session.current?.start(mode, minutes);
    } catch (failure) { setNotice(String(failure).slice(0, 300)); session.current?.stop("error"); }
    finally { setStarting(false); }
  }

  const active = !!state?.active;
  const left = active && state?.endsAt ? Math.max(0, Math.ceil((state.endsAt - now) / 1000)) : 0;
  return <section className="wide" aria-labelledby="continuous-vision-title">
    {active && <div className="capture-indicator" role="alert"><span aria-hidden="true">●</span><strong>{source === "camera" ? "Câmera ativa" : "Tela compartilhada ativa"}</strong><span>{mode === "gestures" ? "gestos" : "movimento"} · {Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")} restantes</span><button type="button" onClick={() => session.current?.stop("user")}>Parar agora</button></div>}
    <h2 id="continuous-vision-title">Visão contínua (opcional, com limite de tempo)</h2>
    <p>Acompanha movimento ou <strong>gestos simples</strong> pela câmera ou por uma tela que você compartilhar, por até {MAX_MINUTES} minutos. Cada amostra vira uma grade de 32 × 24 tons de cinza que só é comparada com a anterior: <strong>nenhum quadro é guardado, mostrado, enviado ao core ou a um modelo</strong>. Um aviso fica visível enquanto estiver ativa, e ela para na hora com <em>Parar agora</em>, ao acabar o tempo, ao sair do painel ou ao minimizar o Jarvis.</p>
    <p>Os gestos são uma <strong>heurística de movimento</strong>, não reconhecimento de mãos: aceno (vai e volta na horizontal) e deslizar para os lados ou para cima e para baixo. Um gesto só aparece aqui como aviso; nada é executado por gesto.</p>
    <fieldset disabled={active || starting}><legend>Sessão</legend>
      <label>Origem<select value={source} onChange={event => setSource(event.target.value as "camera" | "screen")}><option value="camera">Câmera</option><option value="screen">Tela ou janela que você escolher</option></select></label>
      <label>O que acompanhar<select value={mode} onChange={event => setMode(event.target.value as Mode)}><option value="gestures">Gestos (5 amostras por segundo)</option><option value="motion">Movimento (1 amostra por segundo)</option></select></label>
      <label>Limite de tempo<select value={minutes} onChange={event => setMinutes(Number(event.target.value))}>{Array.from({ length: MAX_MINUTES - MIN_MINUTES + 1 }, (_, i) => i + MIN_MINUTES).map(value => <option key={value} value={value}>{value} min</option>)}</select></label>
      <button type="button" onClick={() => void start()}>Começar visão contínua</button>
    </fieldset>
    {active && <button type="button" onClick={() => session.current?.stop("user")}>Parar agora</button>}
    {notice && <p role="status">{notice}</p>}
    {!active && state?.reason && <p role="status">{reasons[state.reason]} Câmera e tela foram liberadas e a última amostra foi descartada.</p>}
    {events.length > 0 && <ol aria-label="Avisos da visão contínua" aria-live="polite">{events.map((item, index) => <li key={`${index}-${item.at}`}>{item.at} · {item.text}</li>)}</ol>}
  </section>;
}
