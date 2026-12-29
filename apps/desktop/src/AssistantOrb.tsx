import { useCallback, useEffect, useRef, useState } from "react";
import { NeuralOrb } from "./neuralOrb";
import { OrbParams, resolveOrbState, type Effort, type HudPhase, type OrbState } from "./orbStates";
import type { WakeState } from "./WakeListener";
import { IDLE_SNAPSHOT, sameSnapshot, type OrbSnapshot } from "./orbWindow";

export type StageCard = { id: string; title: string; body: string; tone: "light" | "dark"; value?: string };
export type StageBubble = { text: string; source?: string };

type Props = {
  cards?: StageCard[]; bubble?: StageBubble | null;
  recording: boolean; speaking: boolean; busy: boolean; wakeActive: boolean;
  wake?: WakeState; voiceEnabled?: boolean; onToggleVoice?: () => void; stillOrb?: boolean;
  /** Orb detail: how heavy the work is, tools running now, and a counter that bumps on each failure. */
  effort?: Effort; tools?: number; alertKey?: number;
  /** Called when the orb's motion changes, and once with an idle snapshot on unmount; feeds the floating orb window. */
  onDrive?: (snapshot: OrbSnapshot) => void;
};

const POINTS = 5200;
const BARS = [0.5, 0.8, 1, 0.7, 0.45];
type Mode = "idle" | "listen" | "think" | "speak";

// One set of dots on a sphere, always the same, so there is never a pop between states. What changes is the motion:
// idle breathes slowly, listening swells with the microphone level, thinking spins faster with an inward ripple,
// speaking pulses in rhythm. The rim is brighter than the middle, which is what gives the ball its shape.
function ParticleSphere({ energy, mode }: { energy: number; mode: Mode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const live = useRef({ energy, mode });
  live.current = { energy, mode };
  useEffect(() => {
    const element = canvas.current; const context = element?.getContext("2d");
    if (!element || !context) return;
    const size = 460, ratio = Math.min(window.devicePixelRatio || 1, 2);
    element.width = size * ratio; element.height = size * ratio; context.scale(ratio, ratio);
    const golden = Math.PI * (3 - Math.sqrt(5));
    let seed = 11;
    const random = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
    // Fibonacci lattice with a little jitter: even coverage that still reads as grain.
    const points = Array.from({ length: POINTS }, (_, index) => {
      const y = 1 - ((index + 0.5) / POINTS) * 2, radius = Math.sqrt(1 - y * y), angle = index * golden;
      const jitter = 0.012;
      return { x: Math.cos(angle) * radius + (random() - 0.5) * jitter, y: y + (random() - 0.5) * jitter, z: Math.sin(angle) * radius + (random() - 0.5) * jitter, phase: random() * Math.PI * 2 };
    });
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const center = size / 2, radius0 = size * 0.36;
    let frame = 0, spin = 0, level = 0, talk = 0, clock = 0, last = performance.now();
    const draw = (now: number) => {
      const dt = Math.min((now - last) / 1000, 0.05); last = now; clock += still ? 0 : dt;
      const { energy: target, mode: current } = live.current;
      level += (target - level) * Math.min(1, dt * 5);
      const speed = current === "think" ? 0.55 : current === "speak" ? 0.22 + talk * 0.5 : 0.14 + level * 0.25;
      if (!still) spin += dt * speed;
      const sin = Math.sin(spin), cos = Math.cos(spin);
      // Speech has no audio feed here, so the voice is modelled: ~4 syllables a second, grouped in words, with short pauses.
      const syllable = Math.pow(0.5 + 0.5 * Math.sin(clock * 26 + Math.sin(clock * 3.1) * 1.5), 1.4);
      const word = 0.5 + 0.5 * Math.sin(clock * 5.3 + 1.2 * Math.sin(clock * 1.7));
      const goal = current === "speak" ? Math.min(1, (0.2 + 0.8 * syllable) * (0.35 + 0.65 * word)) : 0;
      talk += (goal - talk) * Math.min(1, dt * (goal > talk ? 28 : 9));
      const pulse = current === "think" ? 0.5 + 0.5 * Math.sin(clock * 3) : 0;
      const swell = current === "listen" ? level : current === "speak" ? talk : 0;
      const breathe = 1 + 0.012 * Math.sin(clock * 0.9) + swell * (current === "speak" ? 0.09 : 0.05);
      context.clearRect(0, 0, size, size);
      const glow = context.createRadialGradient(center, center, radius0 * 0.2, center, center, radius0 * 1.5);
      glow.addColorStop(0, `rgba(120,200,185,${(0.05 + swell * 0.1).toFixed(3)})`); glow.addColorStop(1, "rgba(120,200,185,0)");
      context.fillStyle = glow; context.fillRect(0, 0, size, size);
      for (const point of points) {
        const rx = point.x * cos - point.z * sin, rz = point.x * sin + point.z * cos;
        // A slow wave travels over the surface; it grows with the mode's energy.
        const wave = Math.sin(point.y * 4.2 + rx * 2.4 - clock * (current === "think" ? -2.6 : 1.4) + point.phase * 0.35);
        // While speaking each dot is thrown outward by a different amount, so the surface bristles with the voice.
        const spike = current === "speak" ? talk * 0.16 * Math.pow(0.5 + 0.5 * Math.sin(point.phase * 5 + clock * 13 + point.y * 7), 2) : 0;
        const push = 1 + wave * (0.006 + (current === "idle" ? 0 : current === "speak" ? 0.012 + talk * 0.05 : 0.03 + swell * 0.05)) * (current === "think" ? 1 + pulse : 1) + spike;
        const scale = radius0 * breathe * push;
        const depth = (rz + 1) / 2, edge = Math.sqrt(rx * rx + point.y * point.y);
        const rim = Math.pow(edge, 3) * 0.55;
        const alpha = Math.min(1, 0.14 + depth * 0.5 + rim + (current === "idle" ? 0 : 0.08 + level * 0.15)) * (rz < -0.2 ? 0.55 : 1);
        const dot = 0.55 + depth * 0.75 + (current === "idle" ? 0 : level * 0.3) + (current === "speak" ? spike * 5 : 0);
        context.fillStyle = `rgba(228,242,240,${alpha.toFixed(3)})`;
        context.fillRect(center + rx * scale - dot / 2, center + point.y * scale - dot / 2, dot, dot);
      }
    };
    const loop = (now: number) => { if (!document.hidden) draw(now); frame = requestAnimationFrame(loop); };
    if (still) draw(performance.now()); else frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, []);
  return <canvas ref={canvas} className="assistant-canvas" aria-hidden="true" />;
}

type SphereProps = { energy: number; mode: Mode; wakeBeat: boolean; effort?: Effort; tools?: number; alertKey?: number; still?: boolean };
const NEURAL_SIZE = 460;
const ORB_ACCENT = "#22d3ee";

// WebGL2 orb (see neuralOrb.ts). It maps the stage's four modes onto the orb's states and tells the parent when WebGL2
// or float render targets are missing, so the 2D sphere above takes over instead.
function NeuralSphere({ energy, mode, wakeBeat, effort, tools, alertKey, onUnavailable }: SphereProps & { onUnavailable: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const live = useRef({ energy, mode, wakeBeat, effort, tools, alertKey });
  live.current = { energy, mode, wakeBeat, effort, tools, alertKey };
  useEffect(() => {
    const element = canvas.current;
    const orb = element ? NeuralOrb.create(element) : null;
    if (!element || !orb) { onUnavailable(); return; }
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    element.width = element.height = Math.round(NEURAL_SIZE * ratio);
    const params = new OrbParams();
    let frame = 0, last = 0, state: OrbState = "idle", since = 0;
    let wakeAt = -Infinity, doneAt = -Infinity, errorAt = -Infinity, previous: Mode = "idle", wasBeat = false, seenAlert = live.current.alertKey;
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      if (document.hidden || orb.contextLost) return;
      const { energy: level, mode: current, wakeBeat: beat, effort: work, tools: running, alertKey: alert } = live.current;
      if (alert !== seenAlert) { seenAlert = alert; errorAt = now; }
      if (beat && !wasBeat) wakeAt = now;
      wasBeat = beat;
      if (previous === "think" && current !== "think") doneAt = now;
      previous = current;
      const phase: HudPhase = current === "speak" ? "speaking" : current === "think" ? "thinking" : current === "listen" ? "listening" : "idle";
      const next = resolveOrbState({ phase, effort: work ?? "normal", tools: running ?? 0, wakeAt, doneAt, errorAt, now });
      if (next !== state) { state = next; since = now; }
      const dt = last ? (now - last) / 1000 : 0; last = now;
      // Speech has no audio feed here: model ~4 syllables a second, like the 2D sphere.
      const voice = current === "speak" ? 0.35 + 0.65 * Math.abs(Math.sin(now / 1000 * 13)) * (0.6 + 0.4 * Math.sin(now / 1000 * 3)) : 0;
      orb.render({
        t: now / 1000, dt, params: params.step(state, dt), stateAge: (now - since) / 1000,
        amp: voice, listen: current === "listen" ? level : 0,
        sinceWake: (now - wakeAt) / 1000, sinceDone: (now - doneAt) / 1000, accent: ORB_ACCENT,
      });
    };
    frame = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(frame); orb.dispose(); };
  }, [onUnavailable]);
  return <canvas ref={canvas} className="assistant-canvas" aria-hidden="true" />;
}

// The neural orb is animated continuously, so reduced motion keeps the still 2D sphere.
export function Sphere(props: SphereProps) {
  const [neuralFailed, setNeuralFailed] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const unavailable = useCallback(() => setNeuralFailed(true), []);
  return neuralFailed || props.still
    ? <ParticleSphere energy={props.still ? 0 : props.energy} mode={props.still ? "idle" : props.mode} />
    : <NeuralSphere {...props} onUnavailable={unavailable} />;
}

function describe(props: Props): { label: string; hint: string; level: number | null } {
  const { recording, speaking, busy, wake, voiceEnabled } = props;
  if (recording) return { label: "Gravando", hint: "Solte para transcrever.", level: null };
  if (speaking) return { label: "Respondendo", hint: "Reproduzindo a resposta.", level: null };
  if (busy) return { label: "Processando", hint: "Processando o pedido.", level: null };
  if (voiceEnabled === false) return { label: "Voz pausada", hint: "Toque em JARVIS para ligar a escuta.", level: null };
  if (wake?.halted) return { label: "Escuta parada", hint: `${wake.notice} Toque em JARVIS para retomar.`, level: null };
  switch (wake?.phase) {
    case "starting": return { label: "Iniciando", hint: wake.notice, level: null };
    case "listening": return { label: "Escutando", hint: "Bata duas palmas ou segure Espaço e fale.", level: wake.level };
    case "command": return wake.notice.includes("Fale agora")
      ? { label: "Fale agora", hint: wake.notice, level: null }
      : { label: wake.notice.includes("Abrindo") ? "Abrindo o microfone" : "Respondendo", hint: wake.notice, level: null };
    case "transcribing": return { label: "Transcrevendo", hint: "Transcrevendo localmente.", level: null };
    default: return { label: "Aguardando", hint: "Como posso ajudar?", level: null };
  }
}

export function AssistantOrb(props: Props) {
  const { recording, speaking, busy, wakeActive, wake, voiceEnabled, onToggleVoice, cards = [], bubble = null, effort, tools = 0, alertKey } = props;
  const { label, hint, level } = describe(props);
  const active = recording || speaking || busy || wakeActive;
  const mode: Mode = speaking ? "speak" : busy || tools > 0 || wake?.phase === "transcribing" ? "think" : recording || level !== null || wake?.phase === "command" ? "listen" : "idle";
  const energy = level !== null ? Math.min(level / 25, 1) : mode === "idle" ? 0 : 0.5;
  const bars = BARS.map(weight => Math.max(0.18, Math.min(1, weight * (0.25 + energy))));
  const toggleable = !!onToggleVoice;
  const wakeBeat = wake?.phase === "command";
  const lastDrive = useRef<OrbSnapshot | null>(null);
  const onDrive = props.onDrive;
  useEffect(() => {
    if (!onDrive) return;
    const next: OrbSnapshot = { mode, energy, effort, tools, alertKey: alertKey ?? 0, wakeBeat };
    if (lastDrive.current && sameSnapshot(lastDrive.current, next)) return;
    lastDrive.current = next;
    onDrive(next);
  }, [onDrive, mode, energy, effort, tools, alertKey, wakeBeat]);
  useEffect(() => () => { if (onDrive) onDrive(IDLE_SNAPSHOT); }, [onDrive]);
  const content = <>
    <span className={`assistant-indicator${active ? " live" : ""}${voiceEnabled === false || wake?.halted ? " off" : ""}`} />
    <strong>JARVIS</strong><span className="assistant-label">{label}</span>
    {level !== null && <span className="assistant-level">{level}%</span>}
    <span className="assistant-wave" aria-hidden="true">{bars.map((height, index) => <i key={index} style={{ height: `${Math.round(height * 14)}px` }} />)}</span>
  </>;
  return <div className="assistant-stage">
    {bubble && <div className="stage-bubble" aria-label="O que você pediu"><span className="stage-bubble-text">{bubble.text}</span>{bubble.source && <span className="stage-bubble-source">{bubble.source}</span>}</div>}
    {toggleable
      ? <button type="button" className="assistant-pill quiet-button" aria-pressed={voiceEnabled !== false && !wake?.halted} aria-label={`JARVIS: ${label}. ${voiceEnabled === false || wake?.halted ? "Ligar escuta" : "Pausar escuta"}`} onClick={onToggleVoice}>{content}</button>
      : <div className="assistant-pill">{content}</div>}
    <div className={`assistant-sphere${active ? " active" : ""}`} aria-hidden="true"><Sphere energy={energy} mode={mode} wakeBeat={wake?.phase === "command"} effort={effort} tools={tools} alertKey={alertKey} still={props.stillOrb} /></div>
    <p role="status">{hint}</p>
    {cards.length > 0 && <ul className="stage-cards" aria-label="Contexto do momento">
      {cards.slice(0, 3).map((card, index) => <li key={card.id} className={`stage-card stage-card-${card.tone} slot-${index}`}><strong>{card.title}</strong>{card.value && <b className="stage-value">{card.value}</b>}{card.body && <span>{card.body}</span>}</li>)}
    </ul>}
  </div>;
}
