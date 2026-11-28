/**
 * Continuous vision, opt-in and time-boxed (Phase 10).
 *
 * The camera or a shared screen is sampled as a tiny grayscale grid (32 × 24) that only lives long
 * enough to be compared with the previous sample. No frame, pixel buffer or image is kept, sent to
 * the core or written anywhere: what leaves this module is a motion score, a centroid and the name of
 * a heuristic gesture. Stopping releases every track at once and forgets the last grid.
 */

export const GRID_WIDTH = 32;
export const GRID_HEIGHT = 24;
export const MIN_MINUTES = 1;
export const MAX_MINUTES = 10;
export const MODES = { motion: 1000, gestures: 200 } as const; // milliseconds between samples
export type Mode = keyof typeof MODES;
export type Gesture = "wave" | "swipe_left" | "swipe_right" | "swipe_up" | "swipe_down";
export const GESTURE_LABELS: Record<Gesture, string> = {
  wave: "Aceno", swipe_left: "Deslizar para a esquerda", swipe_right: "Deslizar para a direita",
  swipe_up: "Deslizar para cima", swipe_down: "Deslizar para baixo",
};

/** Luminance 0..1 of an RGBA buffer already scaled to the grid. */
export function toGray(rgba: ArrayLike<number>, width: number, height: number): Float32Array {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 || rgba.length !== width * height * 4) throw new Error("Amostra visual inválida.");
  const gray = new Float32Array(width * height);
  for (let i = 0; i < gray.length; i++) gray[i] = (0.2126 * rgba[i * 4] + 0.7152 * rgba[i * 4 + 1] + 0.0722 * rgba[i * 4 + 2]) / 255;
  return gray;
}

export type Motion = { score: number; cx: number | null; cy: number | null };

/** Share of grid cells whose luminance changed by more than ``threshold``, and their centroid (0..1). */
export function motion(previous: Float32Array, current: Float32Array, width: number, height: number, threshold = 0.08): Motion {
  if (previous.length !== current.length || current.length !== width * height) throw new Error("Amostras de tamanhos diferentes.");
  let changed = 0, sx = 0, sy = 0;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const i = y * width + x;
    if (Math.abs(current[i] - previous[i]) > threshold) { changed++; sx += x; sy += y; }
  }
  if (!changed) return { score: 0, cx: null, cy: null };
  return { score: changed / current.length, cx: (sx / changed + 0.5) / width, cy: (sy / changed + 0.5) / height };
}

/**
 * Heuristic gestures from the last centroids (oldest first), sampled every 200 ms.
 * A wave needs at least two direction reversals in x (left-right-left), each leg moving at least ``amplitude``;
 * a swipe needs one monotonic displacement of at least 0.35 of the frame in four or more samples.
 */
export function detectGesture(points: { cx: number | null; cy: number | null }[], amplitude = 0.08): Gesture | null {
  const valid = points.filter((p): p is { cx: number; cy: number } => p.cx !== null && p.cy !== null);
  if (valid.length < 4) return null;
  let reversals = 0, direction = 0, anchor = valid[0].cx;
  for (const point of valid.slice(1)) {
    const delta = point.cx - anchor;
    if (Math.abs(delta) < amplitude) continue;
    const sign = Math.sign(delta);
    if (direction && sign !== direction) reversals++;
    direction = sign; anchor = point.cx;
  }
  if (reversals >= 2) return "wave";
  const first = valid[0], last = valid[valid.length - 1];
  const dx = last.cx - first.cx, dy = last.cy - first.cy;
  const monotonic = (axis: "cx" | "cy", sign: number) => valid.every((p, i) => i === 0 || Math.sign(p[axis] - valid[i - 1][axis]) !== -sign);
  if (Math.abs(dx) >= 0.35 && Math.abs(dx) > 2 * Math.abs(dy) && monotonic("cx", Math.sign(dx))) return dx < 0 ? "swipe_left" : "swipe_right";
  if (Math.abs(dy) >= 0.35 && Math.abs(dy) > 2 * Math.abs(dx) && monotonic("cy", Math.sign(dy))) return dy < 0 ? "swipe_up" : "swipe_down";
  return null;
}

export type Sample = (stream: MediaStream) => { rgba: ArrayLike<number>; width: number; height: number } | null;
export type Timers = {
  now: () => number;
  every: (callback: () => void, ms: number) => unknown;
  after: (callback: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
};
export const realTimers: Timers = {
  now: () => Date.now(),
  every: (callback, ms) => setInterval(callback, ms),
  after: (callback, ms) => setTimeout(callback, ms),
  clear: handle => { clearInterval(handle as number); clearTimeout(handle as number); },
};
export type VisionEvent = { kind: "motion"; score: number } | { kind: "gesture"; gesture: Gesture };
export type StopReason = "user" | "time_limit" | "track_ended" | "hidden" | "error" | "unmounted";
export type SessionState = { active: boolean; mode: Mode; endsAt: number | null; samples: number; reason: StopReason | null };

/**
 * One time-boxed session. ``stop`` is synchronous and idempotent: it clears every timer, stops every
 * track and drops the previous grid before returning, so nothing keeps sampling after the click.
 */
export class ContinuousVision {
  private stream: MediaStream | null = null;
  private previous: Float32Array | null = null;
  private handles: unknown[] = [];
  private points: { cx: number | null; cy: number | null }[] = [];
  private lastMotionAt = -Infinity;
  private lastGestureAt = -Infinity;
  private open: () => Promise<MediaStream>;
  private sample: Sample;
  private onEvent: (event: VisionEvent) => void;
  private onState: (state: SessionState) => void;
  private timers: Timers;
  private generation = 0;
  state: SessionState;

  constructor(open: () => Promise<MediaStream>, sample: Sample, onEvent: (event: VisionEvent) => void, onState: (state: SessionState) => void, timers: Timers = realTimers) {
    this.open = open; this.sample = sample; this.onEvent = onEvent; this.onState = onState; this.timers = timers;
    this.state = { active: false, mode: "motion", endsAt: null, samples: 0, reason: null };
  }

  async start(mode: Mode, minutes: number): Promise<void> {
    if (this.state.active || this.stream) throw new Error("Já existe uma sessão de visão contínua ativa.");
    if (!(mode in MODES)) throw new Error("Modo de visão contínua desconhecido.");
    if (!Number.isInteger(minutes) || minutes < MIN_MINUTES || minutes > MAX_MINUTES) throw new Error(`Escolha de ${MIN_MINUTES} a ${MAX_MINUTES} minutos.`);
    const generation = ++this.generation;
    const stream = await this.open();
    if (generation !== this.generation) { release(stream); return; } // stopped while permission was pending
    if (stream.getAudioTracks().length) { release(stream); throw new Error("Visão contínua não deve incluir áudio."); }
    this.stream = stream;
    for (const track of stream.getTracks()) track.addEventListener?.("ended", () => this.stop("track_ended"), { once: true });
    const endsAt = this.timers.now() + minutes * 60_000;
    this.state = { active: true, mode, endsAt, samples: 0, reason: null };
    this.handles.push(this.timers.after(() => this.stop("time_limit"), minutes * 60_000));
    this.handles.push(this.timers.every(() => this.tick(), MODES[mode]));
    this.onState({ ...this.state });
  }

  private tick(): void {
    if (!this.state.active || !this.stream) return;
    let grid: Float32Array;
    try {
      const raw = this.sample(this.stream);
      if (!raw) return;
      grid = toGray(raw.rgba, raw.width, raw.height);
    } catch { this.stop("error"); return; }
    const previous = this.previous;
    this.previous = grid;
    this.state = { ...this.state, samples: this.state.samples + 1 };
    if (!previous) return;
    const now = this.timers.now();
    const result = motion(previous, grid, GRID_WIDTH, GRID_HEIGHT);
    if (this.state.mode === "motion") {
      if (result.score >= 0.05 && now - this.lastMotionAt >= 10_000) { this.lastMotionAt = now; this.onEvent({ kind: "motion", score: Math.round(result.score * 100) / 100 }); }
      return;
    }
    this.points.push({ cx: result.cx, cy: result.cy });
    this.points = this.points.slice(-15); // about three seconds of centroids
    const gesture = detectGesture(this.points);
    if (gesture && now - this.lastGestureAt >= 2_000) {
      this.lastGestureAt = now; this.points = [];
      this.onEvent({ kind: "gesture", gesture });
    }
  }

  stop(reason: StopReason = "user"): void {
    this.generation++;
    for (const handle of this.handles) { try { this.timers.clear(handle); } catch { /* keep clearing */ } }
    this.handles = [];
    if (this.stream) release(this.stream);
    const wasActive = this.state.active;
    this.stream = null; this.previous = null; this.points = [];
    this.state = { ...this.state, active: false, endsAt: null, reason: wasActive ? reason : this.state.reason };
    if (wasActive) this.onState({ ...this.state });
  }
}

function release(stream: MediaStream): void {
  for (const track of stream.getTracks()) { try { track.stop(); } catch { /* release the others too */ } }
}

/** Draws the current video frame on a reusable 32 × 24 canvas and reads it back; nothing else is kept. */
export function videoSampler(video: HTMLVideoElement, canvas: HTMLCanvasElement): Sample {
  canvas.width = GRID_WIDTH; canvas.height = GRID_HEIGHT;
  return () => {
    if (video.readyState < 2) return null;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) throw new Error("Conversão visual indisponível.");
    context.drawImage(video, 0, 0, GRID_WIDTH, GRID_HEIGHT);
    const data = context.getImageData(0, 0, GRID_WIDTH, GRID_HEIGHT).data;
    context.clearRect(0, 0, GRID_WIDTH, GRID_HEIGHT);
    return { rgba: data, width: GRID_WIDTH, height: GRID_HEIGHT };
  };
}
