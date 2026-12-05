import { useEffect, useRef } from "react";
import type { WakeState } from "./WakeListener";

export type StageCard = { id: string; title: string; body: string; tone: "light" | "dark" };

type Props = {
  cards?: StageCard[];
  recording: boolean; speaking: boolean; busy: boolean; wakeActive: boolean;
  wake?: WakeState; voiceEnabled?: boolean; onToggleVoice?: () => void;
};

const POINTS = 3400;
const BARS = [0.5, 0.8, 1, 0.7, 0.45];

// Dots on a sphere, turned slowly around the vertical axis. Static when the user asks for reduced motion.
function ParticleSphere({ energy }: { energy: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const level = useRef(energy);
  level.current = energy;
  useEffect(() => {
    const element = canvas.current; const context = element?.getContext("2d");
    if (!element || !context) return;
    const size = 420, ratio = Math.min(window.devicePixelRatio || 1, 2);
    element.width = size * ratio; element.height = size * ratio; context.scale(ratio, ratio);
    // Seeded uniform points on the sphere: reads as fine grain, not as a regular lattice.
    let seed = 7;
    const random = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
    const base = Array.from({ length: POINTS }, () => {
      const y = random() * 2 - 1, radius = Math.sqrt(1 - y * y), angle = random() * Math.PI * 2;
      return [Math.cos(angle) * radius, y, Math.sin(angle) * radius] as const;
    });
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let frame = 0, turn = 0, smooth = 0;
    const draw = () => {
      smooth += (level.current - smooth) * 0.08;
      turn += 0.0035 + smooth * 0.01;
      const scale = size * (0.4 + smooth * 0.03), center = size / 2, sin = Math.sin(turn), cos = Math.cos(turn);
      context.clearRect(0, 0, size, size);
      for (const [x, y, z] of base) {
        const rx = x * cos - z * sin, rz = x * sin + z * cos, depth = (rz + 1) / 2;
        const edge = Math.sqrt(rx * rx + y * y);
        const alpha = Math.max(0, (0.28 + depth * 0.72) * (1 - Math.pow(edge, 6) * 0.85));
        context.fillStyle = `rgba(226,240,238,${alpha.toFixed(3)})`;
        const dot = 0.6 + depth * 0.8;
        context.fillRect(center + rx * scale - dot / 2, center + y * scale - dot / 2, dot, dot);
      }
    };
    const loop = () => { if (!document.hidden) draw(); frame = requestAnimationFrame(loop); };
    if (still) draw(); else frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, []);
  return <canvas ref={canvas} className="assistant-canvas" aria-hidden="true" />;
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
    case "listening": return { label: "Escutando", hint: "Bata duas palmas e fale.", level: wake.level };
    case "command": return wake.notice.includes("Fale agora")
      ? { label: "Fale agora", hint: wake.notice, level: null }
      : { label: wake.notice.includes("Abrindo") ? "Abrindo o microfone" : "Respondendo", hint: wake.notice, level: null };
    case "transcribing": return { label: "Transcrevendo", hint: "Transcrevendo localmente.", level: null };
    default: return { label: "Aguardando", hint: "Como posso ajudar?", level: null };
  }
}

export function AssistantOrb(props: Props) {
  const { recording, speaking, busy, wakeActive, wake, voiceEnabled, onToggleVoice, cards = [] } = props;
  const { label, hint, level } = describe(props);
  const active = recording || speaking || busy || wakeActive;
  const energy = level !== null ? Math.min(level / 25, 1) : active ? 0.5 : 0;
  const bars = BARS.map(weight => Math.max(0.18, Math.min(1, weight * (0.25 + energy))));
  const toggleable = !!onToggleVoice;
  const content = <>
    <span className={`assistant-indicator${active ? " live" : ""}${voiceEnabled === false || wake?.halted ? " off" : ""}`} />
    <strong>JARVIS</strong><span className="assistant-label">{label}</span>
    {level !== null && <span className="assistant-level">{level}%</span>}
    <span className="assistant-wave" aria-hidden="true">{bars.map((height, index) => <i key={index} style={{ height: `${Math.round(height * 14)}px` }} />)}</span>
  </>;
  return <div className="assistant-stage">
    {toggleable
      ? <button type="button" className="assistant-pill quiet-button" aria-pressed={voiceEnabled !== false && !wake?.halted} aria-label={`JARVIS: ${label}. ${voiceEnabled === false || wake?.halted ? "Ligar escuta" : "Pausar escuta"}`} onClick={onToggleVoice}>{content}</button>
      : <div className="assistant-pill">{content}</div>}
    <div className={`assistant-sphere${active ? " active" : ""}`} aria-hidden="true"><ParticleSphere energy={energy} /></div>
    <p role="status">{hint}</p>
    {cards.length > 0 && <ul className="stage-cards" aria-label="Contexto do momento">
      {cards.slice(0, 3).map((card, index) => <li key={card.id} className={`stage-card stage-card-${card.tone} slot-${index}`}><strong>{card.title}</strong><span>{card.body}</span></li>)}
    </ul>}
  </div>;
}
